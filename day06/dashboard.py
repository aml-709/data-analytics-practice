import os

import pandas as pd
import plotly.express as px
import streamlit as st

from config import DATA_PATH
from sales_metrics import (category_share, filter_sales, load_sales,
                           order_revenue, paid_with_revenue,
                           revenue_over_time, summary, top_products)

st.set_page_config(page_title="Анализ 100 000 продаж", page_icon="📈", layout="wide")


def money(value):
    return f"{value:,.0f} ₸".replace(",", " ")


@st.cache_data(show_spinner="Загрузка данных...")
def get_sales(mtime):
    """mtime — время изменения файла: при пересоздании CSV кэш сбрасывается."""
    return load_sales(DATA_PATH)


st.title("📈 Анализ 100 000 продаж интернет-магазина")
st.caption("Вымышленные данные. В выручку входят только оплаченные продажи; "
           "возвраты и отмены исключены.")

if not os.path.exists(DATA_PATH):
    st.error("Файл data/sales_100k.csv не найден. Выполните команду: python generate_sales.py")
    st.stop()

sales = get_sales(os.path.getmtime(DATA_PATH))

# ---------- Фильтры ----------
st.sidebar.header("Фильтры")
min_date = sales["date"].min().date()
max_date = sales["date"].max().date()

period = st.sidebar.date_input(
    "Период",
    value=(min_date, max_date),
    min_value=min_date,
    max_value=max_date,
)
# Пока пользователь выбирает конец периода, date_input возвращает одну дату
if not (isinstance(period, (tuple, list)) and len(period) == 2):
    st.info("Выберите начальную и конечную дату периода.")
    st.stop()
start, end = period

all_categories = sorted(sales["category"].astype(str).unique())
selected = st.sidebar.multiselect("Категории", all_categories, default=all_categories)

filtered = filter_sales(sales, start, end, selected)

# ---------- Пустая выборка ----------
if filtered.empty:
    st.info("Нет данных для выбранных фильтров. Расширьте период или выберите категории.")
    st.stop()

paid = paid_with_revenue(filtered)
m = summary(filtered, paid)

# ---------- Показатели ----------
st.subheader("Основные показатели")
c1, c2, c3 = st.columns(3)
c1.metric("Строк", f"{m['rows']:,}".replace(",", " "))
c2.metric("Уникальных заказов", f"{m['orders']:,}".replace(",", " "))
c3.metric("Уникальных клиентов", f"{m['customers']:,}".replace(",", " "))
c4, c5, c6 = st.columns(3)
c4.metric("Выручка (оплаченные)", money(m["revenue"]))
c5.metric("Средний чек (по заказам)", money(m["avg_check"]))
c6.metric("Доля возвратов", f"{m['returned_share'] * 100:.1f}%")

if paid.empty:
    st.warning("В выбранной выборке нет оплаченных продаж, графики выручки недоступны.")
    st.stop()

# ---------- Графики ----------
st.subheader("Графики")

# Для коротких периодов показываем дни, для длинных — месяцы
days = (pd.Timestamp(end) - pd.Timestamp(start)).days + 1
freq, freq_name = ("D", "по дням") if days <= 62 else ("MS", "по месяцам")
timeline = revenue_over_time(paid, freq)

fig_time = px.line(
    timeline, x="date", y="revenue", markers=True,
    title=f"Выручка {freq_name}",
    labels={"date": "Дата", "revenue": "Выручка, тенге"},
)
st.plotly_chart(fig_time)

left, right = st.columns(2)
with left:
    top = top_products(paid, 10)
    top["label"] = "Товар №" + top["product_id"].astype(str)
    fig_top = px.bar(
        top.sort_values("revenue"), x="revenue", y="label", orientation="h",
        color="category", title="Топ-10 товаров по выручке",
        labels={"revenue": "Выручка, тенге", "label": "Товар", "category": "Категория"},
    )
    st.plotly_chart(fig_top)
with right:
    cats = category_share(paid)
    fig_cat = px.pie(cats, names="category", values="revenue", title="Доли категорий в выручке")
    st.plotly_chart(fig_cat)

checks = order_revenue(paid).rename("check").reset_index()
fig_checks = px.histogram(
    checks, x="check", nbins=50, title="Распределение чеков",
    labels={"check": "Чек, тенге", "count": "Число заказов"},
)
st.plotly_chart(fig_checks)

# ---------- Таблица ----------
st.subheader(f"Выручка {freq_name}")
table = timeline.copy()
table["date"] = table["date"].dt.strftime("%Y-%m-%d")
table = table.rename(columns={"date": "Период", "revenue": "Выручка", "rows": "Строк", "orders": "Заказов"})
st.dataframe(table, hide_index=True)
st.download_button(
    "Скачать таблицу CSV",
    table.to_csv(index=False).encode("utf-8-sig"),
    file_name="revenue_report.csv",
    mime="text/csv",
)
