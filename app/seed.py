"""Загрузка тестовых данных из ТЗ EXPIM."""
from sqlalchemy.orm import Session

from app.models import Product
from app import fifo


def seed(db: Session) -> None:
    if db.query(Product).first():
        return

    a = Product(name="Товар А")
    b = Product(name="Товар Б")
    db.add_all([a, b])
    db.flush()

    # Поступления
    fifo.add_purchase(db, a.id, "2024-12-01", 1, 800)
    fifo.add_purchase(db, a.id, "2024-12-03", 3, 1000)
    fifo.add_purchase(db, b.id, "2024-12-04", 5, 600)

    # Продажи + расходы
    fifo.add_sale(db, a.id, "ozon", "2024-12-05", 2, 1500,
                  commission=300, logistics=100, advertising=150)
    fifo.add_sale(db, a.id, "wb", "2024-12-06", 1, 1500,
                  commission=150, logistics=50, advertising=100)
    fifo.add_sale(db, b.id, "ozon", "2024-12-07", 2, 1200,
                  commission=240, logistics=120, advertising=80)
    db.commit()