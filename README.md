## Задание 1 — Архитектура и структура данных

### Сущности
- **products** — товар (единый).
- **marketplace_skus** — маппинг: один товар → разные ID на Ozon/WB.
- **purchases** — поступления (каждая партия отдельно — для FIFO).
- **sales** — продажи на маркетплейсах.
- **expenses** — расходы, привязанные к продаже.
- **fifo_layers** — слои FIFO: остаток партии.
- **sale_cost_details** — детализация: какая партия ушла в какую продажу.

### Структура БД (SQL)
```sql
CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE marketplace_skus (id INTEGER PRIMARY KEY, product_id INTEGER REFERENCES products(id),
  marketplace TEXT CHECK (marketplace IN ('ozon','wb')), marketplace_sku TEXT, UNIQUE (marketplace, marketplace_sku));
CREATE TABLE purchases (id INTEGER PRIMARY KEY, product_id INTEGER REFERENCES products(id),
  date TEXT, qty INTEGER CHECK (qty > 0), unit_cost REAL CHECK (unit_cost >= 0));
CREATE TABLE sales (id INTEGER PRIMARY KEY, product_id INTEGER REFERENCES products(id),
  marketplace TEXT, date TEXT, qty INTEGER CHECK (qty > 0), unit_price REAL CHECK (unit_price >= 0));
CREATE TABLE expenses (id INTEGER PRIMARY KEY, sale_id INTEGER REFERENCES sales(id),
  commission REAL DEFAULT 0, logistics REAL DEFAULT 0, advertising REAL DEFAULT 0);
CREATE TABLE fifo_layers (id INTEGER PRIMARY KEY, purchase_id INTEGER REFERENCES purchases(id),
  product_id INTEGER REFERENCES products(id), qty_remaining INTEGER CHECK (qty_remaining >= 0), unit_cost REAL);
CREATE TABLE sale_cost_details (id INTEGER PRIMARY KEY, sale_id INTEGER REFERENCES sales(id),
  purchase_id INTEGER REFERENCES purchases(id), qty INTEGER CHECK (qty > 0), unit_cost REAL);

## Ограничения
- Нет интеграции с реальными API Ozon/WB (только структура/проект).
- Нет возвратов и налогов в коде (описаны в улучшениях).
- UI — 3 вкладки: Аналитика / Поступления / Продажи.