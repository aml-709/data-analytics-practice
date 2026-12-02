import json
import os

import pandas as pd
import plotly.express as px
import streamlit as st

from config import CLEAN_DIR, REPORT_URL, REPORTS_DIR

REPORT_PATH = CLEAN_DIR / "cleaning_report.json"
SALES_PATH = CLEAN_DIR / "sales.csv"
RECON_PATH = REPORTS_DIR / "revenue_reconciliation.json"

st.set_page_config(page_title="Качество данных и продажи", page_icon="🧹", layout="wide")


def num(value):
    return f"{value:,.0f}".replace(",", " ")


@st.cache_data(show_spinner=False)
def load_json(path, mtime):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@st.cache_data(show_spinner="Загрузка данных...")
def load_clean(path, mtime):
    return pd.read_csv(path, usecols=["sale_id", "order_id", "date", "category", "quantity",
                                      "price", "status"], parse_dates=["date"])


st.title("🧹 Качество данных и анализ продаж")
st.caption("Вымышленные данные. На странице нет персональных данных: показаны только "
           "агрегированные количества. Строки карантина здесь не отображаются.")

if not os.path.exists(REPORT_PATH) or not os.path.exists(SALES_PATH):
    st.error("Нет результатов очистки. Выполните по порядку: "
             "python corrupt_sales.py, затем python clean_sales.py")
    st.stop()

report = load_json(REPORT_PATH, os.path.getmtime(REPORT_PATH))

# ---------- Блок 1: качество данных ----------
st.subheader("Результат очистки")
o = report["outcomes"]
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Входных строк", num(report["input_rows"]))
c2.metric("Принято", num(o["clean"]))
c3.metric("Дубли удалены", num(o["duplicates"]))
c4.metric("В карантине", num(o["quarantine"]))
c5.metric("Доля отклонённых", f"{report['quarantine_share'] * 100:.2f}%",
          help="Доля строк в карантине от всех входных строк. Дубли в эту долю не входят.")

st.caption(f"Баланс: {num(report['input_rows'])} = {num(o['clean'])} + "
           f"{num(o['duplicates'])} + {num(o['quarantine'])}.")

reasons = pd.DataFrame(
    list(report["quarantine_by_primary_reason"].items()), columns=["Причина", "Строк"]
).sort_values("Строк")
fig_reasons = px.bar(reasons, x="Строк", y="Причина", orientation="h",
                     title="Причины отклонения (основная причина строки)")
st.plotly_chart(fig_reasons)

left, right = st.columns(2)
with left:
    st.markdown("**Исправлено в принятых строках**")
    fixes = pd.DataFrame(list(report["corrections_applied_to_clean_rows"].items()),
                         columns=["Исправление", "Строк"])
    st.dataframe(fixes, hide_index=True)
with right:
    st.markdown("**Отчёт об очистке**")
    st.link_button("Открыть отчёт на GitHub", REPORT_URL)
    st.download_button("Скачать cleaning_report.json",
                       json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"),
                       file_name="cleaning_report.json", mime="application/json")

# ---------- Блок 2: выручка до и после ----------
if os.path.exists(RECON_PATH):
    recon = load_json(RECON_PATH, os.path.getmtime(RECON_PATH))
    st.subheader("Выручка до порчи и после очистки")
    r1, r2, r3 = st.columns(3)
    r1.metric("Исходная выручка (день 6)", f"{num(recon['original_paid_revenue'])} ₸")
    r2.metric("По очищенному набору", f"{num(recon['clean_paid_revenue'])} ₸")
    r3.metric("Расхождение", f"{num(recon['difference'])} ₸",
              delta=f"-{recon['difference_percent']}%", delta_color="off")
    st.info("Очищенная сумма не является «истинной» выручкой: это сумма принятых строк. "
            "Расхождение объясняется строками карантина, значения которых недостоверны.")

# ---------- Блок 3: анализ очищенных данных ----------
st.subheader("Продажи по очищенным данным")
sales = load_clean(SALES_PATH, os.path.getmtime(SALES_PATH))

categories = sorted(sales["category"].unique())
selected = st.sidebar.multiselect("Категории", categories, default=categories)
filtered = sales[sales["category"].isin(selected)]

if filtered.empty:
    st.info("Нет данных для выбранных категорий.")
    st.stop()

paid = filtered[filtered["status"] == "paid"].copy()
paid["revenue"] = paid["price"].astype("int64") * paid["quantity"].astype("int64")
if paid.empty:
    st.warning("В выборке нет оплаченных продаж.")
    st.stop()

checks = paid.groupby("order_id")["revenue"].sum()
m1, m2, m3 = st.columns(3)
m1.metric("Строк", num(len(filtered)))
m2.metric("Выручка (оплаченные)", f"{num(paid['revenue'].sum())} ₸")
m3.metric("Средний чек (по заказам)", f"{num(checks.mean())} ₸")

monthly = paid.groupby(pd.Grouper(key="date", freq="MS"))["revenue"].sum().reset_index()
st.plotly_chart(px.line(monthly, x="date", y="revenue", markers=True,
                        title="Выручка по месяцам",
                        labels={"date": "Месяц", "revenue": "Выручка, тенге"}))
