"""Модели БД для EXPIM: товары, поступления, продажи, расходы, FIFO."""
from datetime import datetime, timezone

from sqlalchemy import (
    String, Integer, Float, ForeignKey, DateTime, CheckConstraint, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)


class MarketplaceSku(Base):
    """Маппинг: один товар — разные ID на Ozon/WB."""
    __tablename__ = "marketplace_skus"
    __table_args__ = (
        UniqueConstraint("marketplace", "marketplace_sku", name="uq_marketplace_sku"),
        CheckConstraint("marketplace IN ('ozon', 'wb')", name="ck_marketplace_sku_mp"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    marketplace: Mapped[str] = mapped_column(String(20))   # 'ozon' | 'wb'
    marketplace_sku: Mapped[str] = mapped_column(String(100))


class Purchase(Base):
    """Поступление. Каждая партия — отдельная строка (для FIFO)."""
    __tablename__ = "purchases"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_purchase_qty"),
        CheckConstraint("unit_cost >= 0", name="ck_purchase_cost"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    date: Mapped[str] = mapped_column(String(10))          # 'YYYY-MM-DD'
    qty: Mapped[int] = mapped_column(Integer)
    unit_cost: Mapped[float] = mapped_column(Float)


class Sale(Base):
    """Продажа на маркетплейсе."""
    __tablename__ = "sales"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_sale_qty"),
        CheckConstraint("unit_price >= 0", name="ck_sale_price"),
        CheckConstraint("marketplace IN ('ozon', 'wb')", name="ck_sale_marketplace"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    marketplace: Mapped[str] = mapped_column(String(20))   # 'ozon' | 'wb'
    date: Mapped[str] = mapped_column(String(10))
    qty: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Float)


class Expense(Base):
    """Расходы, привязанные к продаже (по ТЗ)."""
    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("commission >= 0", name="ck_expense_commission"),
        CheckConstraint("logistics >= 0", name="ck_expense_logistics"),
        CheckConstraint("advertising >= 0", name="ck_expense_advertising"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"))
    commission: Mapped[float] = mapped_column(Float, default=0.0)
    logistics: Mapped[float] = mapped_column(Float, default=0.0)
    advertising: Mapped[float] = mapped_column(Float, default=0.0)


class FifoLayer(Base):
    """Слой FIFO: остаток конкретной партии."""
    __tablename__ = "fifo_layers"
    __table_args__ = (
        CheckConstraint("qty_remaining >= 0", name="ck_fifo_qty"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    qty_remaining: Mapped[int] = mapped_column(Integer)
    unit_cost: Mapped[float] = mapped_column(Float)


class SaleCostDetail(Base):
    """Детализация: какая партия FIFO ушла в какую продажу."""
    __tablename__ = "sale_cost_details"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_sale_cost_qty"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"))
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id"))
    qty: Mapped[int] = mapped_column(Integer)
    unit_cost: Mapped[float] = mapped_column(Float)