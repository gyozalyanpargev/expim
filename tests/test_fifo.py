import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Product, SaleCostDetail
from app import fifo


@pytest.fixture()
def db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(eng)
    Session = sessionmaker(eng, expire_on_commit=False)
    with Session() as s:
        yield s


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