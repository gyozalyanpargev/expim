"""FIFO-движок: расчёт себестоимости продаж и остатков."""
from __future__ import annotations

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from .models import (
    Purchase, Sale, Expense, FifoLayer, SaleCostDetail, Product,
)


VALID_MARKETPLACES = ("ozon", "wb")


class FifoError(Exception):
    def __init__(self, msg: str, code: int = 400):
        self.msg = msg
        self.code = code


def add_purchase(db: Session, product_id: int, date: str, qty: int, unit_cost: float) -> Purchase:
    if qty <= 0:
        raise FifoError("Количество должно быть > 0")
    if unit_cost < 0:
        raise FifoError("Цена закупки не может быть отрицательной")
    p = Purchase(product_id=product_id, date=date, qty=qty, unit_cost=unit_cost)
    db.add(p)
    db.flush()
    db.add(FifoLayer(purchase_id=p.id, product_id=product_id, qty_remaining=qty, unit_cost=unit_cost))
    return p


def consume_fifo(db: Session, product_id: int, qty: int) -> list[tuple[int, int, float]]:
    """Списывает qty единиц по FIFO. Возвращает список (purchase_id, qty, unit_cost)."""
    layers = db.execute(
        select(FifoLayer)
        .where(FifoLayer.product_id == product_id, FifoLayer.qty_remaining > 0)
        .order_by(FifoLayer.purchase_id)
    ).scalars().all()

    need = qty
    plan: list[tuple[FifoLayer, int]] = []
    for layer in layers:
        if need <= 0:
            break
        take = min(layer.qty_remaining, need)
        plan.append((layer, take))
        need -= take
    if need > 0:
        raise FifoError(f"Недостаточно остатка для списания (не хватает {need} ед.)", 409)

    details: list[tuple[int, int, float]] = []
    for layer, take in plan:
        layer.qty_remaining -= take
        details.append((layer.purchase_id, take, layer.unit_cost))
    return details


def add_sale(db: Session, product_id: int, marketplace: str, date: str,
             qty: int, unit_price: float,
             commission: float = 0.0, logistics: float = 0.0, advertising: float = 0.0) -> Sale:
    if qty <= 0:
        raise FifoError("Количество должно быть > 0")
    if unit_price < 0:
        raise FifoError("Цена продажи не может быть отрицательной")
    if commission < 0 or logistics < 0 or advertising < 0:
        raise FifoError("Расходы (комиссия, логистика, реклама) не могут быть отрицательными")
    if marketplace not in VALID_MARKETPLACES:
        raise FifoError(f"Некорректный маркетплейс '{marketplace}' (допустимы: {', '.join(VALID_MARKETPLACES)})")
    details = consume_fifo(db, product_id, qty)
    s = Sale(product_id=product_id, marketplace=marketplace, date=date, qty=qty, unit_price=unit_price)
    db.add(s)
    db.flush()
    for purchase_id, dq, unit_cost in details:
        db.add(SaleCostDetail(sale_id=s.id, purchase_id=purchase_id, qty=dq, unit_cost=unit_cost))
    db.add(Expense(sale_id=s.id, commission=commission, logistics=logistics, advertising=advertising))
    return s


def dashboard(db: Session, date_from: str | None = None, date_to: str | None = None) -> dict:
    """Сводка: выручка, себестоимость, расходы, прибыль, маржа + разрезы."""
    q_sales = select(Sale)
    if date_from:
        q_sales = q_sales.where(Sale.date >= date_from)
    if date_to:
        q_sales = q_sales.where(Sale.date <= date_to)
    sales = db.execute(q_sales).scalars().all()
    sale_ids = [s.id for s in sales]

    exp_map: dict[int, Expense] = {}
    if sale_ids:
        for e in db.execute(select(Expense).where(Expense.sale_id.in_(sale_ids))).scalars():
            exp_map[e.sale_id] = e

    cost_map: dict[int, float] = {sid: 0.0 for sid in sale_ids}
    if sale_ids:
        rows = db.execute(
            select(SaleCostDetail.sale_id, func.sum(SaleCostDetail.qty * SaleCostDetail.unit_cost))
            .where(SaleCostDetail.sale_id.in_(sale_ids))
            .group_by(SaleCostDetail.sale_id)
        ).all()
        for sid, total in rows:
            cost_map[sid] = float(total or 0)

    revenue = sum(s.qty * s.unit_price for s in sales)
    cost = sum(cost_map.get(s.id, 0) for s in sales)
    expenses = sum(e.commission + e.logistics + e.advertising for e in exp_map.values())
    profit = revenue - cost - expenses
    margin = (profit / revenue * 100) if revenue else 0.0

    by_product: dict[int, dict] = {}
    by_mp: dict[str, dict] = {}
    for s in sales:
        e = exp_map.get(s.id)
        ex = (e.commission + e.logistics + e.advertising) if e else 0
        c = cost_map.get(s.id, 0)
        r = s.qty * s.unit_price
        by_product.setdefault(s.product_id, {"revenue": 0, "cost": 0, "expenses": 0, "qty": 0})
        by_product[s.product_id]["revenue"] += r
        by_product[s.product_id]["cost"] += c
        by_product[s.product_id]["expenses"] += ex
        by_product[s.product_id]["qty"] += s.qty
        by_mp.setdefault(s.marketplace, {"revenue": 0, "cost": 0, "expenses": 0})
        by_mp[s.marketplace]["revenue"] += r
        by_mp[s.marketplace]["cost"] += c
        by_mp[s.marketplace]["expenses"] += ex

    # остатки
    stock_rows = db.execute(
        select(FifoLayer.product_id, func.sum(FifoLayer.qty_remaining),
               func.sum(FifoLayer.qty_remaining * FifoLayer.unit_cost))
        .where(FifoLayer.qty_remaining > 0)
        .group_by(FifoLayer.product_id)
    ).all()
    stock = {pid: {"qty": int(q or 0), "value": float(v or 0)} for pid, q, v in stock_rows}

    return {
        "revenue": round(revenue, 2),
        "cost": round(cost, 2),
        "expenses": round(expenses, 2),
        "profit": round(profit, 2),
        "margin_pct": round(margin, 2),
        "by_product": by_product,
        "by_marketplace": by_mp,
        "stock": stock,
        "sales": [
            {
                "id": s.id, "date": s.date, "marketplace": s.marketplace,
                "product_id": s.product_id, "qty": s.qty, "unit_price": s.unit_price,
                "cost": cost_map.get(s.id, 0),
                "expenses": (lambda e: (e.commission + e.logistics + e.advertising) if e else 0)(exp_map.get(s.id)),
            } for s in sales
        ],
    }