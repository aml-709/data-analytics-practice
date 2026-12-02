"""Анализ 100 000 продаж: показатели, три+ графика, выводы и README.

Запуск: python analyze_sales.py
"""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from config import CHARTS_DIR, DATA_PATH, README_PATH, SEED
from sales_metrics import (category_share, load_sales, order_revenue,
                           paid_with_revenue, revenue_over_time, summary,
                           top_products, validate)

if not DATA_PATH.exists():
    raise SystemExit("Нет файла данных. Сначала выполните: python generate_sales.py")

CHARTS_DIR.mkdir(exist_ok=True)


def fmt(value):
    return f"{value:,.0f}".replace(",", " ")


def pct(value, digits=1):
    return f"{value * 100:.{digits}f}".replace(".", ",") + "%"


def signed(value, digits=1):
    return f"{value:+.{digits}f}".replace(".", ",") + "%"


# ---------- 1. Загрузка и проверка инвариантов ----------
sales = load_sales()
validate(sales, n_rows=100_000)
paid = paid_with_revenue(sales)
assert paid["status"].eq("paid").all()

# ---------- 2. Показатели ----------
s = summary(sales, paid)
by_month = revenue_over_time(paid, "MS")
assert by_month["revenue"].sum() == paid["revenue"].sum() == s["revenue"], \
    "сумма месячных выручек не равна общей выручке"
assert by_month["rows"].sum() == len(paid)
assert by_month["orders"].sum() == s["paid_orders"]

checks = order_revenue(paid)
top10 = top_products(paid, 10)
cats = category_share(paid)
gross_all = int((sales["price"].astype("int64") * sales["quantity"].astype("int64")).sum())
top10_share = top10["revenue"].sum() / s["revenue"]

print(f"Строк: {fmt(s['rows'])}")
print(f"Уникальных заказов: {fmt(s['orders'])}")
print(f"Уникальных клиентов: {fmt(s['customers'])}")
print(f"Доля возвратов (по строкам): {pct(s['returned_share'])}")
print(f"Доля отмен (по строкам): {pct(s['cancelled_share'])}")
print(f"Общая выручка: {fmt(s['revenue'])} тенге")
print(f"Средний чек (по заказам): {fmt(s['avg_check'])} тенге")
print("\nВыручка по месяцам:")
print(by_month.to_string(index=False))

# ---------- 3. Графики ----------
# 3.1 Помесячная динамика
fig, ax = plt.subplots(figsize=(10, 5))
labels = by_month["date"].dt.strftime("%m.%Y")
ax.plot(labels, by_month["revenue"] / 1e6, marker="o", color="#E15759")
ax.set_title("Выручка по месяцам, 2025 (только оплаченные продажи)")
ax.set_xlabel("Месяц")
ax.set_ylabel("Выручка, млн тенге")
ax.grid(alpha=0.3)
plt.xticks(rotation=45, ha="right")
fig.tight_layout()
fig.savefig(CHARTS_DIR / "monthly_revenue.png", dpi=150)
plt.close(fig)

# 3.2 Топ-10 товаров
fig, ax = plt.subplots(figsize=(10, 5.5))
top_labels = [f"Товар №{pid} ({c})" for pid, c in zip(top10["product_id"], top10["category"])]
ax.barh(top_labels[::-1], (top10["revenue"] / 1e6)[::-1], color="#4C78A8")
ax.set_title("Топ-10 товаров по выручке")
ax.set_xlabel("Выручка, млн тенге")
fig.tight_layout()
fig.savefig(CHARTS_DIR / "top10_products.png", dpi=150)
plt.close(fig)

# 3.3 Доли категорий
fig, ax = plt.subplots(figsize=(7, 7))
ax.pie(cats["revenue"], labels=cats["category"], autopct="%1.1f%%", startangle=90)
ax.set_title("Доли категорий в выручке")
fig.tight_layout()
fig.savefig(CHARTS_DIR / "category_share.png", dpi=150)
plt.close(fig)

# 3.4 Распределение чеков
fig, ax = plt.subplots(figsize=(10, 5))
ax.hist(checks / 1000, bins=60, color="#59A14F")
ax.axvline(checks.mean() / 1000, color="red", linestyle="--", label=f"Среднее: {fmt(checks.mean())} ₸")
ax.axvline(checks.median() / 1000, color="black", linestyle=":", label=f"Медиана: {fmt(checks.median())} ₸")
ax.set_title("Распределение чеков (выручка по заказу)")
ax.set_xlabel("Чек, тыс. тенге")
ax.set_ylabel("Число заказов")
ax.legend()
fig.tight_layout()
fig.savefig(CHARTS_DIR / "order_check_distribution.png", dpi=150)
plt.close(fig)

# ---------- 4. Первые и последние три месяца ----------
first3 = paid[paid["date"] < "2025-04-01"]
last3 = paid[paid["date"] >= "2025-10-01"]
f_rev, l_rev = int(first3["revenue"].sum()), int(last3["revenue"].sum())
f_ord, l_ord = first3["order_id"].nunique(), last3["order_id"].nunique()
f_chk, l_chk = order_revenue(first3).mean(), order_revenue(last3).mean()
rev_change = (l_rev / f_rev - 1) * 100
ord_change = (l_ord / f_ord - 1) * 100
chk_change = (l_chk / f_chk - 1) * 100
driver = "числом заказов" if abs(ord_change) > abs(chk_change) else "размером чека"

# ---------- 5. Выводы ----------
top_cat = cats.iloc[0]
top_cat_rows = paid["category"].eq(top_cat["category"]).mean()
excluded = 1 - s["revenue"] / gross_all

conclusions = [
    f"Динамика. Выручка за октябрь-декабрь составила {fmt(l_rev)} тенге против {fmt(f_rev)} тенге "
    f"за январь-март ({signed(rev_change)}). Число оплаченных заказов изменилось на {signed(ord_change)}, "
    f"средний чек на {signed(chk_change)}: разница определяется в основном {driver}.",
    f"Категории. Категория «{top_cat['category']}» даёт {pct(top_cat['share'])} выручки при "
    f"{pct(top_cat_rows)} оплаченных строк, а десять лучших товаров приносят {pct(top10_share)} выручки.",
    f"Возвраты и отмены. Возвращено {pct(s['returned_share'])} и отменено {pct(s['cancelled_share'])} "
    f"позиций. Их исключение уменьшает выручку на {pct(excluded)} "
    f"(с {fmt(gross_all)} до {fmt(s['revenue'])} тенге), поэтому показатель без фильтра по статусу завышен.",
]

print("\nСравнение первых и последних трёх месяцев:")
print(f"  выручка: {fmt(f_rev)} -> {fmt(l_rev)} ({signed(rev_change)})")
print(f"  заказы:  {f_ord} -> {l_ord} ({signed(ord_change)})")
print(f"  чек:     {fmt(f_chk)} -> {fmt(l_chk)} ({signed(chk_change)})")
print("\nВыводы:")
for i, text in enumerate(conclusions, 1):
    print(f"{i}. {text}")

# ---------- 6. README ----------
top10_rows = "\n".join(
    f"| {i} | №{r.product_id} | {r.category} | {fmt(r.revenue)} | {int(r.units)} |"
    for i, r in enumerate(top10.itertuples(), 1)
)
cat_rows = "\n".join(
    f"| {r.category} | {fmt(r.revenue)} | {pct(r.share)} |" for r in cats.itertuples()
)
month_rows = "\n".join(
    f"| {r.date:%m.%Y} | {fmt(r.revenue)} | {r.rows} | {r.orders} |" for r in by_month.itertuples()
)
concl_md = "\n".join(f"{i}. {t}" for i, t in enumerate(conclusions, 1))

readme = f"""# День 6. Анализ 100 000 продаж интернет-магазина

Расширение проекта «Аналитика интернет-магазина»: воспроизводимый набор из 100 000 строк продаж, проверяемые показатели, графики и дашборд с выбором периода и категории. Все данные **вымышленные**, создаются генератором. Файлы дней 1-5 лежат в корне репозитория и не изменялись.

**Seed (индивидуальное условие): {SEED:04d}**

## Запуск
Команды выполняются из папки `day06`:
```
python -m pip install -r requirements.txt
python generate_sales.py
python analyze_sales.py
python check_day6.py
python -m streamlit run dashboard.py
```
- `generate_sales.py` создаёт `data/sales_100k.csv` (при одинаковом seed файл одинаковый);
- `analyze_sales.py` считает показатели, строит графики и обновляет этот README;
- `check_day6.py` проверяет воспроизводимость, инварианты и корректность расчётов;
- `dashboard.py` запускает дашборд с фильтрами по периоду и категориям.

Чтобы сменить seed, измените `SEED` в `config.py` и повторите первые три команды.

## Модель данных
Одна строка набора — одна позиция заказа.

| Поле | Описание |
|------|----------|
| sale_id | Уникальный номер строки |
| order_id | Номер заказа (в заказе может быть несколько позиций) |
| customer_id | Клиент; у одного заказа всегда один клиент |
| date | Дата заказа; у одного заказа всегда одна дата |
| product_id | Товар (каталог из 200 товаров, у товара одна категория и одна цена) |
| category | Электроника, Книги, Дом, Спорт |
| quantity | Количество, 1-5 |
| price | Цена за единицу, тенге |
| status | paid, returned или cancelled |

Выручка позиции = цена × количество. В выручку входят только оплаченные позиции (`paid`), возвраты и отмены исключены. Средний чек считается по заказам: сначала выручка суммируется внутри заказа, затем берётся среднее по заказам.

Отличия от стартового кода: у каждого заказа один клиент и одна дата (по заданию), добавлен каталог товаров (`product_id`) с фиксированной ценой, цены зависят от категории, популярность товаров неравномерна, спрос растёт к концу года.

## Ключевые показатели
| Показатель | Значение |
|------------|----------|
| Строк | {fmt(s['rows'])} |
| Уникальных заказов | {fmt(s['orders'])} |
| Уникальных клиентов | {fmt(s['customers'])} |
| Доля возвратов (по строкам) | {pct(s['returned_share'])} |
| Доля отмен (по строкам) | {pct(s['cancelled_share'])} |
| Общая выручка | {fmt(s['revenue'])} тенге |
| Средний чек (по заказам) | {fmt(s['avg_check'])} тенге |
| Оплаченных заказов | {fmt(s['paid_orders'])} |

### Строки и заказы
Число строк ({fmt(s['rows'])}) больше числа заказов ({fmt(s['orders'])}), потому что в одном заказе может быть несколько товаров. Если считать средний чек по строкам, получится средняя стоимость одной позиции ({fmt(s['revenue'] / s['paid_rows'])} тенге), а не стоимость покупки; чек считается только по заказам.

## Выручка по месяцам
| Месяц | Выручка, тенге | Строк | Заказов |
|-------|----------------|-------|---------|
{month_rows}

Сумма месячных выручек равна общей выручке ({fmt(s['revenue'])} тенге), это проверяется в программе.

## Топ-10 товаров по выручке
| № | Товар | Категория | Выручка, тенге | Продано, шт. |
|---|-------|-----------|----------------|--------------|
{top10_rows}

## Доли категорий
| Категория | Выручка, тенге | Доля |
|-----------|----------------|------|
{cat_rows}

## Выводы
{concl_md}

**Оговорка:** данные синтетические. Сезонность, цены, популярность товаров и доли статусов заданы параметрами генератора, поэтому выводы описывают модель, а не реальный рынок. Модель упрощена: статус задан для позиции, а не для заказа целиком, клиенты и товары не связаны никакими предпочтениями.

## Графики
![Выручка по месяцам](charts/monthly_revenue.png)
![Топ-10 товаров](charts/top10_products.png)
![Доли категорий](charts/category_share.png)
![Распределение чеков](charts/order_check_distribution.png)

## Дашборд
В `dashboard.py` можно выбрать период и категории. Показатели (строки, заказы, клиенты, выручка, средний чек, доля возвратов), графики и таблица пересчитываются по выбранной выборке. Если выборка пустая или в ней нет оплаченных продаж, показывается сообщение вместо ошибки.
"""
README_PATH.write_text(readme, encoding="utf-8")
print("\nГрафики сохранены в charts/, README.md обновлён.")
