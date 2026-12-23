# EXPIM — прототип управленческой аналитики

**Стек:** Python 3.12+, FastAPI, SQLite, SQLAlchemy 2.x, Jinja2, pytest.

## Запуск

pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000

Открыть: http://127.0.0.1:8000

Тесты:
pytest -q
→ 3 passed.

Данные из ТЗ загружаются автоматически при первом запуске (app/seed.py).
Кнопка «↺ Сброс к ТЗ» в шапке возвращает эталонные данные.
Кнопка «Весь период» снимает фильтр по датам.

## Что реализовано

**3 вкладки:**

1. Аналитика — KPI (выручка, себестоимость FIFO, расходы, прибыль, маржинальность), таблица «По товарам», таблица «По маркетплейсам», блок «Детализация FIFO и финансовых показателей» (по каждой продаже: выручка − FIFO − расходы = прибыль (маржа%)), блок «Формулы».
2. Операции — таблица «Все продажи (детализация FIFO)» + форма «Оформить продажу»; таблица «Все поступления» + форма «Оформить поступление».
3. Журнал — единый список приходов и продаж с FIFO-деталями (из каких партий сложилась себестоимость).

**Фильтр по периоду** (date_from / date_to) в шапке.
**Кнопки:** «Весь период» — снять фильтр; «↺ Сброс к ТЗ» — вернуть эталонные данные.

**Дополнительно (сверх ТЗ):**
- Блок «Детализация FIFO и финансовых показателей» — расшифровка по каждой продаже.
- Блок «Формулы» — как считались показатели.
- Журнал операций — единая история приходов и продаж.

## Задание 1 — Архитектура и структура данных

### Сущности
- products — товар (единый).
- marketplace_skus — маппинг: один товар → разные ID на Ozon/WB.
- purchases — поступления (каждая партия отдельно — для FIFO).
- sales — продажи на маркетплейсах.
- expenses — расходы, привязанные к продаже.
- fifo_layers — слои FIFO: остаток партии.
- sale_cost_details — детализация: какая партия ушла в какую продажу.

### Структура БД (SQL)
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

### Связи
- purchases.product_id → products.id
- sales.product_id → products.id
- expenses.sale_id → sales.id
- fifo_layers.purchase_id → purchases.id, fifo_layers.product_id → products.id
- sale_cost_details.sale_id → sales.id, sale_cost_details.purchase_id → purchases.id
- marketplace_skus.product_id → products.id

### Ключевые решения
- FIFO через слои: fifo_layers хранит остаток каждой партии, sale_cost_details — детализацию (какая партия ушла в какую продажу). Себестоимость = Σ(qty × unit_cost).
- Маппинг SKU: marketplace_skus позволяет один товар продавать на Ozon и WB под разными ID.
- Расходы привязаны к продаже (expenses.sale_id) — по ТЗ «расходы относятся к указанным продажам».
- Данные задним числом: date приходит из формы/API, не генерируется. При изменении — пересчёт FIFO для затронутых продаж.

### Интеграция с API Ozon/WB (проект)
- Отдельные коннекторы integrations/ozon.py, integrations/wb.py.
- Пишут в marketplace_skus, sales, expenses с external_id.
- Идемпотентность: UNIQUE(marketplace, external_id) + ON CONFLICT DO NOTHING.
- Изменения задним числом: external_updated_at → UPDATE + пересчёт FIFO для затронутых sale_id.

### Расширяемость
- Новые модули — новые таблицы/сервисы поверх products/purchases/sales, без ломки основы.
- Например, «возвраты» → returns, «аудит» → audit_log, «аналитика» → daily_metrics.

### Схема архитектуры (Mermaid)
flowchart LR
    OZ[Ozon API] --> INT[Integrations]
    WB[WB API] --> INT
    INT --> DB[(SQLite)]
    DB --> CORE[Core: products, purchases, sales, expenses]
    CORE --> FIFO[FIFO Engine]
    FIFO --> ANALYTICS[Analytics]
    ANALYTICS --> UI[Web UI]
    UI --> OWNER[Руководитель]

## Задание 2 — Прототип

- Данные из ТЗ — app/seed.py (Товар А, Товар Б; поступления 01.12, 03.12, 04.12; продажи 05.12, 06.12, 07.12; расходы).
- FIFO-себестоимость: 1×800 + 1×1000 = 1800 и т.д.
- KPI: выручка 6 900 ₽, себестоимость 4 000 ₽, расходы 1 290 ₽, прибыль 1 610 ₽, маржа 23.3%.
- Остатки: Товар А — 1 шт / 1 000 ₽, Товар Б — 3 шт / 1 800 ₽.
- Фильтр по периоду: работает (напр. 05.12–06.12 → 4 500 / 2 800 / 850 / 850 / 18.9%).
- Формы: «Оформить продажу», «Оформить поступление» — с автообновлением.
- SQL-запрос: SQL_REPORT.sql.
- Тесты: tests/test_fifo.py — 3 passed (FIFO, прибыль/маржа, пересчёт).

## Задание 3 — Развитие и эксплуатация

### 1. Интеграции
- Получение данных: фоновые задачи (Celery/APScheduler) или cron; коннекторы ozon.py, wb.py; запись в sales/returns/expenses с external_id.
- Повторное получение: UNIQUE(marketplace, external_id) + ON CONFLICT DO NOTHING (или DO UPDATE при изменении).
- Изменения задним числом: external_updated_at; при более новой версии — UPDATE + пересчёт FIFO для затронутых sale_id.
- Контроль полноты: сверка количества/сумм с отчётом маркетплейса, алерты при расхождении.

### 2. Производительность (40 сек → секунды)
- Проверить: EXPLAIN ANALYZE тяжёлых запросов; отсутствие индексов на date, product_id, marketplace; N+1; пересчёт FIFO на лету при каждом отчёте.
- Решения: индексы; материализованные view / daily_metrics; кэш отчётов; инкрементальный пересчёт; агрегация в SQL; партиционирование по дате.

### 3. Стабильность
- Тестирование: pytest (unit + integration), фикстуры, тесты на FIFO, прибыль, идемпотентность.
- CI/CD: GitHub Actions — pytest, ruff, mypy, миграции, smoke-тест запуска.
- Обновления: миграции backwards-compatible; feature flags; blue-green deploy.
- Защита от некорректных показателей: golden-тесты (эталонные цифры из ТЗ), reconcile (сумма себестоимости = сумма по FIFO), алерты при расхождении.

### 4. Работа с ИИ
- Инструменты: LLM (Claude/ChatGPT) — генерация кода, схема БД, тесты; Copilot — автодополнение.
- Организация: ТЗ → разбивка на задачи → генерация → ручная проверка (запуск, тесты, сценарии).
- Самостоятельно: архитектура, FIFO-модель, UX (вкладки, KPI, «Сброс к ТЗ», «Весь период», формулы).
- Ошибки ИИ: FOR UPDATE на SQLite (не работает) — поймал при ревью; TemplateResponse со старым API — поймал при запуске; сырой SQL в тесте без text() — поймал при прогоне. Проверка — тесты + ручной прогон.

### 5. Улучшения (сверх ТЗ)
1. Возвраты — таблица returns + пересчёт FIFO (возврат возвращает партию в слой). Ценность: маркетплейсы часто возвращают.
2. Налоги / НДС — учёт налогов, разных валют. Ценность: поставщики могут быть в валюте.
3. ABC/XYZ-анализ — категоризация товаров по прибыльности/оборачиваемости. Ценность: руководитель видит «локомотивы» и «балласт».
4. Аудит изменений — кто, когда, что изменил. Ценность: доверие к цифрам.
5. Алерты — маржа < X%, остаток < Y, расходы > Z. Ценность: проактивное управление.

## Ограничения
- Нет интеграции с реальными API Ozon/WB (только структура/проект).
- Нет возвратов и налогов в коде (описаны в улучшениях).
- UI — 3 вкладки: Аналитика / Операции / Журнал.
