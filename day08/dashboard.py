import os

import pandas as pd
import plotly.express as px
import streamlit as st

import config as cfg

SEGMENTS = ["Новые", "Постоянные", "В зоне риска", "Прочие"]
COLORS = {"Новые": "#59A14F", "Постоянные": "#4C78A8", "В зоне риска": "#E15759", "Прочие": "#9D9D9D"}
CUSTOMERS_PATH = cfg.DATA_DIR / "customer_segments.csv"
SUMMARY_PATH = cfg.DATA_DIR / "segments_summary.csv"

st.set_page_config(page_title="Сегментация клиентов", page_icon="👥", layout="wide")


def num(value):
    return f"{value:,.0f}".replace(",", " ")


@st.cache_data(show_spinner=False)
def load_csv(path, mtime, **kwargs):
    return pd.read_csv(path, **kwargs)


st.title("👥 Продажи и сегментация клиентов")
st.caption("Вымышленные данные. Клиенты обозначены числовыми номерами, контактных данных нет.")

if not (os.path.exists(CUSTOMERS_PATH) and os.path.exists(SUMMARY_PATH)):
    st.error("Нет результатов сегментации. Выполните: python segment.py")
    st.stop()

customers = load_csv(CUSTOMERS_PATH, os.path.getmtime(CUSTOMERS_PATH))
summary = load_csv(SUMMARY_PATH, os.path.getmtime(SUMMARY_PATH))
summary = summary[summary["segment"] != "Итого"].set_index("segment").reindex(SEGMENTS)

tab_sales, tab_seg = st.tabs(["Продажи", "Сегментация клиентов"])

# ---------- Вкладка 1: продажи ----------
with tab_sales:
    if not os.path.exists(cfg.CLEAN_SALES_PATH):
        st.info("Очищенные продажи дня 7 не найдены.")
    else:
        sales = load_csv(cfg.CLEAN_SALES_PATH, os.path.getmtime(cfg.CLEAN_SALES_PATH),
                         usecols=["sale_id", "order_id", "date", "quantity", "price", "status"],
                         parse_dates=["date"])
        paid = sales[sales["status"] == "paid"].copy()
        paid["revenue"] = paid["price"].astype("int64") * paid["quantity"].astype("int64")
        c1, c2, c3 = st.columns(3)
        c1.metric("Строк в очищенных данных", num(len(sales)))
        c2.metric("Оплаченных заказов", num(paid["order_id"].nunique()))
        c3.metric("Выручка (оплаченные)", f"{num(paid['revenue'].sum())} ₸")
        monthly = paid.groupby(pd.Grouper(key="date", freq="MS"))["revenue"].sum().reset_index()
        st.plotly_chart(px.line(monthly, x="date", y="revenue", markers=True,
                                title="Выручка по месяцам",
                                labels={"date": "Месяц", "revenue": "Выручка, тенге"}))

# ---------- Вкладка 2: сегментация ----------
with tab_seg:
    st.markdown(
        f"**Правила (приоритет сверху вниз):** в зоне риска: не покупали более {cfg.AT_RISK_DAYS} дн. "
        f"при {cfg.AT_RISK_MIN_ORDERS}+ заказах; постоянные: от {cfg.REGULAR_ORDERS} заказов; "
        f"новые: первая покупка не более {cfg.NEW_DAYS} дн. назад; прочие: остальные.")

    selected = st.multiselect("Сегменты", SEGMENTS, default=SEGMENTS)
    if not selected:
        st.info("Выберите хотя бы один сегмент.")
    else:
        # Сегменты уже рассчитаны в segment.py: фильтр только выбирает готовые строки
        chosen = summary.loc[selected]
        filtered = customers[customers["segment"].isin(selected)]
        total_revenue = summary["revenue"].sum()

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Клиентов", num(chosen["customers"].sum()))
        m2.metric("Выручка", f"{num(chosen['revenue'].sum())} ₸")
        orders = chosen["orders"].sum()
        m3.metric("Средний чек (по заказам)", f"{num(chosen['revenue'].sum() / orders) if orders else 0} ₸")
        m4.metric("Доля выручки магазина", f"{chosen['revenue'].sum() / total_revenue * 100:.1f}%")

        table = chosen.reset_index()[["segment", "customers", "customers_share_pct", "orders",
                                      "revenue", "revenue_share_pct", "avg_check"]]
        table.columns = ["Сегмент", "Клиентов", "Доля клиентов, %", "Заказов",
                         "Выручка, тенге", "Доля выручки, %", "Средний чек, тенге"]
        st.dataframe(table, hide_index=True)

        left, right = st.columns(2)
        with left:
            bar = chosen.reset_index()
            st.plotly_chart(px.bar(bar, x="segment", y="customers", color="segment",
                                   color_discrete_map=COLORS, title="Клиенты по сегментам",
                                   labels={"segment": "Сегмент", "customers": "Клиентов"}))
        with right:
            st.plotly_chart(px.pie(bar, names="segment", values="revenue", color="segment",
                                   color_discrete_map=COLORS, title="Доли выручки"))

        st.plotly_chart(px.scatter(
            filtered, x="recency", y="monetary", color="segment", color_discrete_map=COLORS,
            log_y=True, opacity=0.4, title="Давность и сумма покупок (Recency-Monetary)",
            labels={"recency": "Recency, дней с последней покупки",
                    "monetary": "Monetary, тенге (лог. шкала)", "segment": "Сегмент"}))

        st.download_button("Скачать клиентов выбранных сегментов (CSV)",
                           filtered.to_csv(index=False).encode("utf-8-sig"),
                           file_name="selected_customers.csv", mime="text/csv")
