import json
import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config as cfg

MODELS = ["naive7", "rolling7", "rolling14"]
LABEL = {"naive7": "Базовая: как 7 дней назад", "rolling7": "Среднее 7 предыдущих дней",
         "rolling14": "Среднее 14 предыдущих дней"}
COLORS = {"naive7": "#E15759", "rolling7": "#4C78A8", "rolling14": "#59A14F"}
RESULTS = cfg.DATA_DIR / "forecast_results.json"

st.set_page_config(page_title="Прогноз продаж", page_icon="📈", layout="wide")


def num(value):
    return f"{value:,.0f}".replace(",", " ")


@st.cache_data(show_spinner=False)
def load_json(path, mtime):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@st.cache_data(show_spinner=False)
def load_csv(path, mtime, **kwargs):
    return pd.read_csv(path, **kwargs)


st.title("📈 Прогноз продаж")

if not RESULTS.exists():
    st.error("Нет результатов прогноза. Выполните: python forecast.py")
    st.stop()

res = load_json(RESULTS, os.path.getmtime(RESULTS))
test = load_csv(cfg.DATA_DIR / "test_forecasts.csv", os.path.getmtime(RESULTS), parse_dates=["date"])
daily = load_csv(cfg.DATA_DIR / "daily_revenue.csv", os.path.getmtime(RESULTS), parse_dates=["date"])
T, ND = res["test_metrics"], res["next_day"]

tab_forecast, tab_patterns = st.tabs(["Прогноз", "Закономерности"])

# ---------- Вкладка: прогноз ----------
with tab_forecast:
    st.warning("**Данные синтетические (вымышленные).** Прогноз учебный: это оценка по простым моделям, "
               "а не обещание будущей выручки. Реальные продажи зависят от акций, праздников и других факторов.")
    st.info("**Сценарий:** прогноз на **один день вперёд с ежедневным обновлением**. Для каждого дня теста "
            "модель видит только факты до предыдущего дня. Это не прогноз месяца из одной точки.")

    st.subheader(f"Точность на последних {res['split']['test'][2]} днях ({res['split']['test'][0]} .. "
                 f"{res['split']['test'][1]})")
    base = T["naive7"]["mae"]
    cols = st.columns(3)
    for col, m in zip(cols, MODELS):
        delta = (T[m]["mae"] / base - 1) * 100
        col.metric(f"MAE: {LABEL[m]}", f"{num(T[m]['mae'])} ₸/день",
                   delta=None if m == "naive7" else f"{delta:+.1f}% к базовой", delta_color="inverse")
    st.caption("MAE это среднее абсолютное отклонение прогноза от факта в тенге за день: чем меньше, тем лучше. "
               f"Окно скользящего среднего ({res['window_selection']['chosen_window']} дн.) выбрано на валидации, "
               "а не на тесте.")
    if res["paired_difference_naive_minus_alt"]["within_noise"]:
        st.caption("Разница между базовой моделью и скользящим средним на этих 30 днях лежит в пределах "
                   "шума: по одному тесту нельзя уверенно сказать, какая модель лучше.")

    chosen = st.multiselect("Модели на графике", MODELS, default=MODELS, format_func=LABEL.get)
    context = daily.tail(60)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=context["date"], y=context["revenue"], name="Факт", mode="lines",
                             line=dict(color="#222222", width=3)))
    for m in chosen:
        fig.add_trace(go.Scatter(x=test["date"], y=test[f"forecast_{m}"], name=LABEL[m], mode="lines+markers",
                                 line=dict(color=COLORS[m], dash="dash")))
    start = str(test["date"].iloc[0].date())
    fig.add_shape(type="line", x0=start, x1=start, y0=0, y1=1, yref="paper",
                  line=dict(color="gray", dash="dot"))
    fig.add_annotation(x=start, y=1, yref="paper", text="начало теста", showarrow=False, xanchor="left")
    fig.update_layout(title="Факт и прогнозы на 1 день вперёд", xaxis_title="Дата",
                      yaxis_title="Выручка за день, тенге", legend_orientation="h")
    st.plotly_chart(fig)

    st.subheader(f"Прогноз на следующий день: {ND['target_date']}")
    nd_cols = st.columns(3)
    best = res["selection"]["best_by_test"]
    for col, m in zip(nd_cols, MODELS):
        col.metric(LABEL[m] + (" (выбрана по тесту)" if m == best else ""), f"{num(ND[m])} ₸")
    st.caption("Это оценка выручки одного дня, а не месяца. Модели не знают о возможной смене уровня "
               "на границе месяцев.")

    st.subheader("Таблица тестовых прогнозов")
    table = test.copy()
    table["date"] = table["date"].dt.strftime("%Y-%m-%d")
    shown = ["date", "actual"] + [f"forecast_{m}" for m in MODELS] + [f"abs_error_{m}" for m in MODELS]
    st.dataframe(table[shown].round(0), hide_index=True)
    st.download_button("Скачать таблицу (CSV)", table.to_csv(index=False).encode("utf-8-sig"),
                       file_name="test_forecasts.csv", mime="text/csv")

# ---------- Вкладка: закономерности ----------
with tab_patterns:
    st.caption("Данные синтетические: закономерности заданы параметрами генератора.")
    wp = load_csv(cfg.DATA_DIR / "weekday_pattern.csv", os.path.getmtime(RESULTS))
    mo = load_csv(cfg.DATA_DIR / "monthly_summary.csv", os.path.getmtime(RESULTS))
    ew = load_csv(cfg.DATA_DIR / "error_by_weekday.csv", os.path.getmtime(RESULTS))
    em = load_csv(cfg.DATA_DIR / "error_by_month.csv", os.path.getmtime(RESULTS))

    left, right = st.columns(2)
    with left:
        fig_w = go.Figure(go.Bar(x=wp["weekday"], y=wp["index"],
                                 error_y=dict(type="data", array=wp["se2"]), marker_color="#76B7B2"))
        fig_w.add_hline(y=1, line_color="black")
        fig_w.update_layout(title="Недельный ритм: выручка дня к средней месяца (±2 ст. ошибки)",
                            yaxis_range=[0.8, 1.2], yaxis_title="Индекс")
        st.plotly_chart(fig_w)
    with right:
        fig_m = go.Figure(go.Bar(x=mo["month"], y=mo["mean_daily_revenue"], marker_color="#F28E2B"))
        fig_m.update_layout(title="Средняя дневная выручка по месяцам", yaxis_title="Тенге в день")
        st.plotly_chart(fig_m)

    st.subheader("Ошибка моделей по всему году (описательно)")
    c1, c2 = st.columns(2)
    with c1:
        fig = go.Figure([go.Bar(x=ew["weekday"], y=ew[m], name=LABEL[m], marker_color=COLORS[m]) for m in MODELS])
        fig.update_layout(title="MAE по дням недели", barmode="group", yaxis_title="Тенге")
        st.plotly_chart(fig)
    with c2:
        fig = go.Figure([go.Bar(x=em["month"], y=em[m], name=LABEL[m], marker_color=COLORS[m]) for m in MODELS])
        fig.update_layout(title="MAE по месяцам", barmode="group", yaxis_title="Тенге")
        st.plotly_chart(fig)
