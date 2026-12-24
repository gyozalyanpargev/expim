import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.models import Base, Product, MarketplaceSku, Sale, Expense, FifoLayer, SaleCostDetail
from app import fifo, seed as seed_mod
from app.main import app, get_db


def _make_engine(db_path):
    eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _set_pragma(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(eng)
    return eng


@pytest.fixture()
def db(tmp_path):
    eng = _make_engine(tmp_path / "test.db")
    Session = sessionmaker(eng, expire_on_commit=False)
    with Session() as s:
        yield s


@pytest.fixture()
def client(tmp_path):
    eng = _make_engine(tmp_path / "api_test.db")
    Session = sessionmaker(eng, expire_on_commit=False)
    with Session() as s:
        seed_mod.seed(s)

    def _override_get_db():
        with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as c:
            yield c, Session
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_fifo_cost(db):
    a = Product(name="А"); db.add(a); db.flush()
    fifo.add_purchase(db, a.id, "2024-12-01", 1, 800)
    fifo.add_purchase(db, a.id, "2024-12-03", 3, 1000)
    s = fifo.add_sale(db, a.id, "ozon", "2024-12-05", 2, 1500, commission=300, logistics=100, advertising=150)

    details = db.execute(
        select(SaleCostDetail.qty, SaleCostDetail.unit_cost)
        .where(SaleCostDetail.sale_id == s.id)
    ).all()

    # 1 × 800 + 1 × 1000 = 1800
    assert sum(q * c for q, c in details) == 1800


def test_profit_and_margin(db):
    a = Product(name="А"); db.add(a); db.flush()
    fifo.add_purchase(db, a.id, "2024-12-01", 1, 800)
    fifo.add_purchase(db, a.id, "2024-12-03", 3, 1000)
    fifo.add_sale(db, a.id, "ozon", "2024-12-05", 2, 1500, commission=300, logistics=100, advertising=150)
    d = fifo.dashboard(db)
    assert d["revenue"] == 3000
    assert d["cost"] == 1800
    assert d["expenses"] == 550
    assert d["profit"] == 650
    assert abs(d["margin_pct"] - 21.67) < 0.1


def test_add_sale_recalculates(db):
    a = Product(name="А"); db.add(a); db.flush()
    fifo.add_purchase(db, a.id, "2024-12-01", 1, 800)
    fifo.add_purchase(db, a.id, "2024-12-03", 3, 1000)
    fifo.add_sale(db, a.id, "ozon", "2024-12-05", 1, 1500, commission=100)
    d1 = fifo.dashboard(db)
    fifo.add_sale(db, a.id, "wb", "2024-12-06", 1, 1500, commission=100)
    d2 = fifo.dashboard(db)
    assert d2["revenue"] > d1["revenue"]
    assert d2["cost"] == 800 + 1000   # вторая продажа пошла по следующей партии


def test_sale_exceeds_stock_returns_409_and_keeps_layers(db):
    a = Product(name="А"); db.add(a); db.flush()
    fifo.add_purchase(db, a.id, "2024-12-01", 2, 800)
    db.commit()

    with pytest.raises(fifo.FifoError) as exc_info:
        fifo.add_sale(db, a.id, "ozon", "2024-12-05", 5, 1500)
    assert exc_info.value.code == 409

    remaining = db.execute(
        select(FifoLayer.qty_remaining).where(FifoLayer.product_id == a.id)
    ).scalar_one()
    assert remaining == 2


def test_api_sale_exceeds_stock_409(client):
    c, _ = client
    r = c.post("/api/sales", data={
        "product_id": 1,
        "marketplace": "ozon",
        "date": "2024-12-09",
        "qty": 999,
        "unit_price": 1500,
    })
    assert r.status_code == 409
    assert "error" in r.json()


@pytest.mark.parametrize("kwargs", [
    {"qty": 0, "unit_price": 100},
    {"qty": -1, "unit_price": 100},
    {"qty": 1, "unit_price": -10},
    {"qty": 1, "unit_price": 100, "commission": -1},
    {"qty": 1, "unit_price": 100, "logistics": -5},
    {"qty": 1, "unit_price": 100, "advertising": -0.01},
    {"qty": 1, "unit_price": 100, "marketplace": "yandex"},
    {"qty": 1, "unit_price": 100, "marketplace": "<script>alert(1)</script>"},
])
def test_add_sale_validation(db, kwargs):
    a = Product(name="А"); db.add(a); db.flush()
    fifo.add_purchase(db, a.id, "2024-12-01", 5, 500)
    params = {
        "product_id": a.id,
        "marketplace": "ozon",
        "date": "2024-12-05",
        "qty": 1,
        "unit_price": 1000,
    }
    params.update(kwargs)
    with pytest.raises(fifo.FifoError) as exc_info:
        fifo.add_sale(db, **params)
    assert exc_info.value.code == 400


@pytest.mark.parametrize("payload", [
    {"unit_price": -100},
    {"commission": -10},
    {"logistics": -10},
    {"advertising": -10},
    {"marketplace": "unknown"},
])
def test_api_sales_validation_400(client, payload):
    c, _ = client
    data = {
        "product_id": 1,
        "marketplace": "ozon",
        "date": "2024-12-09",
        "qty": 1,
        "unit_price": 1500,
        "commission": 0,
        "logistics": 0,
        "advertising": 0,
    }
    data.update(payload)
    r = c.post("/api/sales", data=data)
    assert r.status_code == 400
    assert "error" in r.json()


def test_api_purchase_invalid_product_fk_400(client):
    c, _ = client
    r = c.post("/api/purchases", data={
        "product_id": 99999,
        "date": "2024-12-09",
        "qty": 1,
        "unit_cost": 500,
    })
    assert r.status_code == 400
    assert "error" in r.json()


def test_main_engine_has_foreign_keys_enabled():
    from sqlalchemy import text
    from app.main import engine as main_engine

    with main_engine.connect() as conn:
        fk = conn.execute(text("PRAGMA foreign_keys")).scalar()
    assert fk == 1


def test_db_constraints_and_foreign_keys(db):
    a = Product(name="А"); db.add(a); db.flush()

    # Недопустимый marketplace в MarketplaceSku
    db.add(MarketplaceSku(product_id=a.id, marketplace="yandex", marketplace_sku="SKU1"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()

    # Несуществующий product_id (проверка PRAGMA foreign_keys=ON)
    db.add(Sale(product_id=99999, marketplace="ozon", date="2024-12-05", qty=1, unit_price=100))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()

    # Отрицательные расходы в Expense
    a = Product(name="Б"); db.add(a); db.flush()
    s = Sale(product_id=a.id, marketplace="wb", date="2024-12-05", qty=1, unit_price=100)
    db.add(s); db.flush()
    db.add(Expense(sale_id=s.id, commission=-1, logistics=0, advertising=0))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_date_filtering(db):
    seed_mod.seed(db)
    d = fifo.dashboard(db, date_from="2024-12-05", date_to="2024-12-06")
    assert d["revenue"] == 4500
    assert d["cost"] == 2800
    assert d["expenses"] == 850
    assert d["profit"] == 850
    assert abs(d["margin_pct"] - 18.89) < 0.05
    assert len(d["sales"]) == 2


def test_reset_to_tz_clears_marketplace_skus_and_restores_data(client):
    c, Session = client
    with Session() as s:
        prod = s.execute(select(Product).limit(1)).scalar_one()
        s.add(MarketplaceSku(product_id=prod.id, marketplace="ozon", marketplace_sku="OZ-123"))
        fifo.add_purchase(s, prod.id, "2024-12-10", 10, 500)
        s.commit()

    r = c.post("/api/reset")
    assert r.status_code == 200
    assert r.json()["ok"] is True

    with Session() as s:
        assert s.execute(select(MarketplaceSku)).all() == []

    d = c.get("/api/dashboard").json()
    assert d["revenue"] == 6900
    assert d["cost"] == 4000
    assert d["expenses"] == 1290
    assert d["profit"] == 1610
    assert abs(d["margin_pct"] - 23.33) < 0.05


def test_fifo_single_sale_across_three_layers(db):
    a = Product(name="А"); db.add(a); db.flush()
    p1 = fifo.add_purchase(db, a.id, "2024-12-01", 2, 500)
    p2 = fifo.add_purchase(db, a.id, "2024-12-02", 3, 700)
    p3 = fifo.add_purchase(db, a.id, "2024-12-03", 4, 1000)

    s = fifo.add_sale(db, a.id, "ozon", "2024-12-05", 7, 1500,
                      commission=200, logistics=100, advertising=50)

    details = db.execute(
        select(SaleCostDetail.purchase_id, SaleCostDetail.qty, SaleCostDetail.unit_cost)
        .where(SaleCostDetail.sale_id == s.id)
        .order_by(SaleCostDetail.id)
    ).all()

    assert details == [
        (p1.id, 2, 500.0),
        (p2.id, 3, 700.0),
        (p3.id, 2, 1000.0),
    ]
    assert sum(q * c for _, q, c in details) == 5100.0

    remaining = db.execute(
        select(FifoLayer.purchase_id, FifoLayer.qty_remaining)
        .where(FifoLayer.product_id == a.id)
        .order_by(FifoLayer.purchase_id)
    ).all()
    assert remaining == [(p1.id, 0), (p2.id, 0), (p3.id, 2)]

    d = fifo.dashboard(db)
    assert d["cost"] == 5100.0
    assert d["stock"][a.id] == {"qty": 2, "value": 2000.0}


@pytest.mark.xfail(
    strict=True,
    reason="Известный дефект в app/fifo.py: приход задним числом не пересчитывает FIFO и слои сортируются по purchase_id вместо Purchase.date",
)
def test_backdated_purchase_recalculates_fifo_chronologically(db):
    a = Product(name="А"); db.add(a); db.flush()
    fifo.add_purchase(db, a.id, "2024-12-03", 3, 1000)
    fifo.add_sale(db, a.id, "ozon", "2024-12-05", 2, 1500, commission=100)

    # Приход задним числом раньше продажи: 1 шт по 600 вместо 1000
    fifo.add_purchase(db, a.id, "2024-12-01", 1, 600)

    d = fifo.dashboard(db)
    # Ожидаемый пересчёт FIFO: 1 × 600 + 1 × 1000 = 1600, прибыль = 3000 - 1600 - 100 = 1300
    assert d["cost"] == 1600.0
    assert d["profit"] == 1300.0


def test_zero_revenue_margin_no_division_by_zero(db):
    a = Product(name="А"); db.add(a); db.flush()
    fifo.add_purchase(db, a.id, "2024-12-01", 2, 500)
    fifo.add_sale(db, a.id, "wb", "2024-12-05", 2, 0,
                  commission=50, logistics=100, advertising=25)

    d = fifo.dashboard(db)
    assert d["revenue"] == 0.0
    assert d["cost"] == 1000.0
    assert d["expenses"] == 175.0
    assert d["profit"] == -1175.0
    assert d["margin_pct"] == 0.0


def test_stock_independent_of_date_filter(db):
    seed_mod.seed(db)
    full = fifo.dashboard(db)
    narrow = fifo.dashboard(db, date_from="2024-12-05", date_to="2024-12-06")

    # Выручка и прибыль отфильтрованы
    assert narrow["revenue"] == 4500
    assert narrow["profit"] == 850
    assert narrow["revenue"] < full["revenue"]
    assert narrow["profit"] < full["profit"]

    # Складские остатки не зависят от фильтра дат
    assert narrow["stock"] == full["stock"]
    assert len(narrow["stock"]) == 2
    values_by_qty = sorted((v["qty"], v["value"]) for v in narrow["stock"].values())
    assert values_by_qty == [(1, 1000.0), (3, 1800.0)]


def test_api_sale_invalid_product_fk_not_500(client):
    c, _ = client
    r = c.post("/api/sales", data={
        "product_id": 99999,
        "marketplace": "ozon",
        "date": "2024-12-09",
        "qty": 1,
        "unit_price": 1500,
    })
    assert r.status_code in (400, 409)
    assert r.status_code != 500
    assert "error" in r.json()


def test_api_journal_entries_and_type_filter(client):
    c, _ = client
    r = c.get("/api/journal")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 6  # 3 поступления + 3 продажи из seed.py

    # Сортировка по дате desc
    dates = [row["date"] for row in rows]
    assert dates == sorted(dates, reverse=True)

    # Фильтр по приходам
    purchases = c.get("/api/journal?type_filter=purchase").json()
    assert len(purchases) == 3
    assert all(row["type"] == "purchase" for row in purchases)
    assert all(row["details"].startswith("Партия #") for row in purchases)

    # Фильтр по продажам и проверка FIFO-детализации
    sales = c.get("/api/journal?type_filter=sale").json()
    assert len(sales) == 3
    assert all(row["type"] == "sale" for row in sales)
    assert any("1×800" in row["details"] and "1×1000" in row["details"] for row in sales)
    assert all(row["marketplace"] in ("ozon", "wb") for row in sales)