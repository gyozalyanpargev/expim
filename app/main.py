from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from fastapi import FastAPI, Request, Depends, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import create_engine, select, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker, Session

from app.models import Base, Product
from app import fifo, seed as seed_mod

DB_PATH = BASE_DIR / "expim.db"
TEMPLATES_DIR = BASE_DIR / "templates"

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


SessionLocal = sessionmaker(engine, expire_on_commit=False)
Base.metadata.create_all(engine)

with SessionLocal() as _db:
    seed_mod.seed(_db)

app = FastAPI(title="EXPIM Analytics")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def get_db():
    with SessionLocal() as db:
        yield db


@app.get("/", response_class=HTMLResponse)
def index(request: Request, date_from: str = "", date_to: str = "", db: Session = Depends(get_db)):
    data = fifo.dashboard(db, date_from or None, date_to or None)
    products = {p.id: p.name for p in db.execute(select(Product)).scalars()}
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "data": data,
            "products": products,
            "date_from": date_from,
            "date_to": date_to,
        },
    )


@app.get("/api/dashboard")
def api_dashboard(date_from: str = "", date_to: str = "", db: Session = Depends(get_db)):
    return fifo.dashboard(db, date_from or None, date_to or None)


@app.post("/api/purchases")
def add_purchase(product_id: int = Form(...), date: str = Form(...),
                 qty: int = Form(...), unit_cost: float = Form(...),
                 db: Session = Depends(get_db)):
    try:
        fifo.add_purchase(db, product_id, date, qty, unit_cost)
        db.commit()
        return {"ok": True}
    except fifo.FifoError as e:
        db.rollback()
        return JSONResponse({"error": e.msg}, status_code=e.code)
    except IntegrityError as e:
        db.rollback()
        return JSONResponse({"error": f"Ошибка целостности данных: {e.orig}"}, status_code=400)


@app.post("/api/sales")
def add_sale(product_id: int = Form(...), marketplace: str = Form(...),
             date: str = Form(...), qty: int = Form(...),
             unit_price: float = Form(...), commission: float = Form(0),
             logistics: float = Form(0), advertising: float = Form(0),
             db: Session = Depends(get_db)):
    try:
        fifo.add_sale(db, product_id, marketplace, date, qty, unit_price,
                      commission, logistics, advertising)
        db.commit()
        return {"ok": True}
    except fifo.FifoError as e:
        db.rollback()
        return JSONResponse({"error": e.msg}, status_code=e.code)
    except IntegrityError as e:
        db.rollback()
        return JSONResponse({"error": f"Ошибка целостности данных: {e.orig}"}, status_code=400)

@app.post("/api/reset")
def reset_to_tz(db: Session = Depends(get_db)):
    """Полный сброс к эталонным данным из ТЗ (одной транзакцией)."""
    from app.models import MarketplaceSku, Purchase, Sale, Expense, FifoLayer, SaleCostDetail
    from sqlalchemy import delete

    try:
        db.execute(delete(SaleCostDetail))
        db.execute(delete(Expense))
        db.execute(delete(FifoLayer))
        db.execute(delete(Sale))
        db.execute(delete(Purchase))
        db.execute(delete(MarketplaceSku))
        db.execute(delete(Product))

        seed_mod.seed(db)   # создаёт товары, поступления, продажи из ТЗ и делает commit
        return {"ok": True, "message": "База сброшена к эталонным данным ТЗ"}
    except Exception as e:
        db.rollback()
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get("/api/purchases")
def get_purchases(db: Session = Depends(get_db)):
    from app.models import Purchase
    rows = db.execute(
        select(Purchase).order_by(Purchase.date.desc(), Purchase.id.desc())
    ).scalars().all()
    return [
        {
            "id": p.id,
            "date": p.date,
            "product_id": p.product_id,
            "qty": p.qty,
            "unit_cost": p.unit_cost,
            "total": round(p.qty * p.unit_cost, 2),
        }
        for p in rows
    ]
@app.get("/api/journal")
def journal(type_filter: str = "", db: Session = Depends(get_db)):
    """Журнал операций: поступления + продажи + FIFO-детализация."""
    from app.models import Purchase, Sale, SaleCostDetail
    from sqlalchemy import select

    rows = []

    # Поступления
    for p in db.execute(select(Purchase).order_by(Purchase.date.desc())).scalars():
        rows.append({
            "date": p.date,
            "type": "purchase",
            "product_id": p.product_id,
            "qty": p.qty,
            "price": p.unit_cost,
            "total": round(p.qty * p.unit_cost, 2),
            "details": f"Партия #{p.id}",
        })

    # Продажи + FIFO-детализация
    sales = db.execute(select(Sale).order_by(Sale.date.desc())).scalars().all()
    for s in sales:
        details = db.execute(
            select(SaleCostDetail).where(SaleCostDetail.sale_id == s.id)
        ).scalars().all()
        fifo_str = " + ".join(f"{d.qty}×{d.unit_cost}" for d in details) if details else "—"
        cost = sum(d.qty * d.unit_cost for d in details)
        rows.append({
            "date": s.date,
            "type": "sale",
            "product_id": s.product_id,
            "qty": s.qty,
            "price": s.unit_price,
            "total": round(s.qty * s.unit_price, 2),
            "cost": round(cost, 2),
            "details": f"FIFO: {fifo_str} = {cost} ₽",
            "marketplace": s.marketplace,
        })

    # фильтр по типу
    if type_filter:
        rows = [r for r in rows if r["type"] == type_filter]

    # сортировка по дате desc
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8006, reload=False)