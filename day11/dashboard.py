"""Дашборд аналитической системы. Запуск: python -m streamlit run dashboard.py

Читает только готовые файлы конвейера (output/summary.json и output/summary_benchmark.json),
ничего не пересчитывает и не показывает персональных данных (строки карантина не выводятся).
"""
import json

import pandas as pd
import plotly.express as px
import streamlit as st

import config as cfg

st.set_page_config(page_title="Аналитическая система", layout="wide")

STATUS = {"ok": "ОК", "failed": "ОШИБКА", "skipped": "пропущен", "not_run": "не запускался"}
MODEL_NAMES = {"naive7": "Как 7 дней назад (базовая)", "rolling7": "Среднее 7 дней", "rolling14": "Среднее 14 дней"}
STAGE_NAMES = {"before": "без индекса", "index": "индекс из задания", "covering_extra": "покрывающий индекс"}


def num(x):
    return f"{x:,.0f}".replace(",", " ")


def pct(x, d=1):
    return f"{x * 100:.{d}f}%".replace(".", ",")


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def kpi(col, label, value, source, explain):
    """Показатель с пояснением (значок «?») и подписью источника."""
    col.metric(label, value, help=explain)
    col.caption(f"Источник: {source}")


def show_chart(rel_path, caption):
    p = cfg.ROOT / rel_path
    if p.exists():
        st.image(str(p), caption=caption)
    else:
        st.caption(f"График не найден: {rel_path}. Запустите конвейер заново.")


def daily_or_message():
    """Сводка daily или None с понятным сообщением на месте вкладки."""
    s = load(cfg.SUMMARY_PATH)
    if s is None:
        st.info("Сводки ещё нет. Запустите из папки day11: `python pipeline.py --mode daily`")
        return None
    if s["status"] != "ok":
        st.error(f"Последний запуск остановлен на этапе «{s['error']['stage']}»: {s['error']['reason']}. "
                 "Показатели не выводятся, чтобы не показывать устаревшие значения.")
        return None
    return s


daily, bench = load(cfg.SUMMARY_PATH), load(cfg.BENCH_SUMMARY_PATH)

st.title("Аналитическая система: данные, очистка, клиенты, SQL, прогноз")
st.caption("Данные синтетические (вымышленный магазин). Выручка в тенге. Источник каждого показателя указан под ним.")

with st.sidebar:
    st.header("Последний запуск")
    if daily:
        st.write(f"Режим: daily · {STATUS[daily['status']]}")
        st.write(f"Начало: {daily['run']['started_at']}")
        st.write(f"Длительность: {daily['run']['duration_s']} с")
        st.write(f"Seed: {daily['seed']}")
        for w in daily.get("warnings", []):
            st.warning(w)
    else:
        st.write("Запусков режима daily нет.")
    st.code("python pipeline.py --mode daily\npython pipeline.py --mode benchmark", language="powershell")

tab_main, tab_quality, tab_clients, tab_sql, tab_fc = st.tabs(
    ["Сводка", "Качество данных", "Клиенты", "SQL-эксперимент", "Прогноз"])

# ------------------------------------------------------------------ сводка
with tab_main:
    s = daily_or_message()
    if s:
        c, r, f, m = s["cleaning"], s["revenue"], s["forecast"], s["custom"]["metric"]
        a, b, d = st.columns(3)
        kpi(a, "Строк на входе очистки", num(c["input_rows"]),
            "day07/data/clean/cleaning_report.json",
            "Исходные 100 000 строк плюс внесённые повторы; столько строк получила очистка.")
        kpi(b, "Принято", num(c["clean"]), "day07/data/clean/cleaning_report.json",
            "Строки, прошедшие все правила очистки; на них считаются сегменты и прогноз.")
        kpi(d, "В карантине", f"{num(c['quarantine'])} ({pct(c['quarantine_share'], 2)})",
            "day07/data/clean/cleaning_report.json",
            "Строки с недостоверными значениями. Они не исправляются и не заполняются средним.")
        a, b, d = st.columns(3)
        kpi(a, "Выручка после очистки", f"{num(r['clean_paid'])} ₸", "day07/reports/revenue_reconciliation.json",
            "Сумма оплаченных принятых строк. Это не «истинная» выручка: часть карантина могла быть настоящими продажами.")
        kpi(b, "MAE лучшей модели", f"{num(f['mae'][f['best_model']])} ₸/день",
            "day10/data/forecast_results.json",
            "Средняя абсолютная ошибка прогноза на 1 день вперёд на 30 тестовых днях.")
        kpi(d, "Концентрация выручки (своя метрика)", pct(m["value"]), m["source"],
            f"Доля выручки, которую приносят {pct(m['top_share_of_clients'], 0)} самых доходных клиентов ({num(m['top_clients'])} чел.).")
        st.subheader("Этапы конвейера")
        st.dataframe(pd.DataFrame([{"Этап": x["title"], "Статус": STATUS.get(x["status"], x["status"]),
                                    "Секунд": x["seconds"]} for x in s["stages"]]),
                     hide_index=True)
        if s.get("tests"):
            st.success("Тесты прошли: " + ", ".join(f"{k}: {v['passed']} из {v['total']}" for k, v in s["tests"].items()))
        else:
            st.caption("Тесты в этом запуске не выполнялись (ключ --skip-tests).")
        st.caption("Источник: output/summary.json. Сводка записывается только после успешного прохода всех этапов.")

# ------------------------------------------------------------------ качество данных
with tab_quality:
    s = daily_or_message()
    if s:
        c, r, rule = s["cleaning"], s["revenue"], s["custom"]["rule"]
        a, b, d = st.columns(3)
        kpi(a, "Принято", f"{pct(c['clean'] / c['input_rows'], 2)}", "cleaning_report.json",
            "Доля входных строк, принятых в очищенный набор.")
        kpi(b, "Дубли", f"{num(c['duplicates'])} ({pct(c['duplicates_share'], 2)})", "cleaning_report.json",
            "Повторы строк; удалены без потери выручки, но убирают двойной учёт.")
        kpi(d, "Баланс строк", "сходится" if c["balance_ok"] else "НЕ СХОДИТСЯ", "cleaning_report.json",
            "Вход = принято + дубли + карантин: каждая строка получает ровно один исход.")
        st.subheader("Причины карантина")
        reasons = pd.DataFrame(sorted(c["quarantine_by_reason"].items(), key=lambda kv: kv[1]),
                               columns=["Причина", "Строк"])
        if reasons.empty:
            st.info("Карантин пуст.")
        else:
            st.plotly_chart(px.bar(reasons, x="Строк", y="Причина", orientation="h"))
            st.caption("Источник: cleaning_report.json, поле quarantine_by_primary_reason. "
                       "Строки карантина не выводятся: в них могут быть чужие данные.")
        st.subheader("Сверка выручки до и после очистки")
        a, b, d = st.columns(3)
        kpi(a, "До очистки", f"{num(r['original_paid'])} ₸", "revenue_reconciliation.json", "Оплаченная выручка исходного набора.")
        kpi(b, "После очистки", f"{num(r['clean_paid'])} ₸", "revenue_reconciliation.json", "Оплаченная выручка принятых строк.")
        kpi(d, "Не объяснено", f"{num(r['unexplained'])} ₸", "revenue_reconciliation.json",
            "Расхождение минус потери в карантине. Должно быть 0.")
        st.write(f"Потеряно в карантине {num(r['lost_in_quarantine'])} ₸ ({str(r['lost_percent']).replace('.', ',')}%). "
                 "Эти строки показываются отдельно, а не заполняются нулём или средним.")
        st.subheader("Автоматическое правило (своё): доля карантина")
        a, b = st.columns([1, 2])
        kpi(a, "Доля карантина", pct(rule["value"], 2), "output/summary.json, custom.rule",
            "Если выше порога остановки, конвейер прекращает работу и не заменяет принятые данные.")
        level = {"ok": "в норме", "warn": "ВЫШЕ ПРЕДУПРЕЖДЕНИЯ", "stop": "ПРЕВЫШЕН ПОРОГ ОСТАНОВКИ"}[rule["status"]]
        b.write(f"Статус: **{level}**. {rule['description']}.")
        st.progress(min(rule["value"] / rule["max_threshold"], 1.0), text=f"{pct(rule['value'], 2)} из допустимых {pct(rule['max_threshold'], 0)}")

# ------------------------------------------------------------------ клиенты
with tab_clients:
    s = daily_or_message()
    if s:
        sg, m = s["segments"], s["custom"]["metric"]
        table = pd.DataFrame(sg["table"])
        if table.empty:
            st.info("Сегментов нет: в очищенных данных нет оплаченных заказов.")
        else:
            a, b, d = st.columns(3)
            kpi(a, "Клиентов", num(sg["customers"]), "day08/data/segmentation_results.json",
                "Клиенты с хотя бы одним оплаченным заказом; каждый попадает ровно в один сегмент.")
            kpi(b, "Дата наблюдения", sg["as_of"], "day08/data/segmentation_results.json",
                "День после последнего оплаченного заказа; зафиксирована по данным, а не по сегодняшней дате.")
            kpi(d, "Концентрация выручки", pct(m["value"]), m["source"], m["definition"] + ".")
            show = table.rename(columns={"segment": "Сегмент", "customers": "Клиентов", "customers_share_pct": "Доля клиентов, %",
                                         "revenue": "Выручка, ₸", "revenue_share_pct": "Доля выручки, %"})
            st.dataframe(show, hide_index=True)
            long = table.melt(id_vars="segment", value_vars=["customers_share_pct", "revenue_share_pct"])
            long["variable"] = long["variable"].map({"customers_share_pct": "Доля клиентов", "revenue_share_pct": "Доля выручки"})
            st.plotly_chart(px.bar(long, x="segment", y="value", color="variable", barmode="group",
                                   labels={"segment": "Сегмент", "value": "%", "variable": ""}))
            st.caption(f"Источник: segmentation_results.json. Порог зоны риска: {sg['at_risk_days']} дней.")
            st.info("Ограничение: в синтетических данных давность покупки не предсказывает возврат, "
                    "поэтому «зона риска» описывает паузы между заказами, а не реальный отток.")
        show_chart(s["charts"]["day08"][0], "Сегменты (day08/charts)")

# ------------------------------------------------------------------ SQL
with tab_sql:
    if bench is None:
        st.info("Эксперимент на 1 000 000 строк ещё не запускался. Из папки day11: "
                "`python pipeline.py --mode benchmark`")
    elif bench["status"] != "ok":
        st.error(f"Режим benchmark остановлен на этапе «{bench['error']['stage']}»: {bench['error']['reason']}")
    else:
        d, q, t = bench["data"], bench["queries"], bench["timings"]
        a, b, c = st.columns(3)
        kpi(a, "Строк в базе", num(d["db_rows"]), "day09/results/load_report.json",
            "Загружено пакетами по 50 000 строк; уникальных sale_id столько же, дублей нет.")
        kpi(b, "Запрос 1: доля строк", pct(q["selectivity"]["q1"]["share"]), "benchmark_report.json",
            "Чем больше строк отбирает фильтр, тем меньше пользы от индекса.")
        kpi(c, "Запрос 2: доля строк", pct(q["selectivity"]["q2"]["share"]), "benchmark_report.json",
            "Узкий фильтр: индекс помогает.")
        rows = pd.DataFrame(t["queries"])
        if not rows.empty:
            rows["Стадия"] = rows["stage"].map(STAGE_NAMES).fillna(rows["stage"])
            st.plotly_chart(px.bar(rows, x="query", y="speedup_vs_before", color="Стадия", barmode="group",
                                   labels={"query": "Запрос", "speedup_vs_before": "Ускорение относительно «без индекса», раз"}),
                            )
            st.caption("Источник: day09/results/benchmark_summary.csv. Значение ниже 1 означает замедление. "
                       "Время зависит от компьютера, поэтому сравнивайте отношения.")
        a, b = st.columns(2)
        kpi(a, "Замедление вставки с индексом", f"{str(round(t['insert_slowdown'], 2)).replace('.', ',')}×",
            "benchmark_report.json, insert_overhead", "Индекс ускоряет чтение, но замедляет запись и увеличивает файл.")
        ok = (all(bench["correctness"]["sql_before_equals_csv"].values())
              and bench["correctness"]["results_equal_across_stages"])
        kpi(b, "Результаты запросов", "совпали на всех стадиях" if ok else "РАЗНЫЕ",
            "benchmark_report.json, correctness", "Индекс не должен менять ответ, только скорость.")
        with st.expander("План запросов (EXPLAIN QUERY PLAN)"):
            for stage, plans in q["plans"].items():
                st.markdown(f"**{STAGE_NAMES.get(stage, stage)}**")
                for name, plan in plans.items():
                    st.code(f"{name}: " + " / ".join(plan))

# ------------------------------------------------------------------ прогноз
with tab_fc:
    s = daily_or_message()
    if s:
        f = s["forecast"]
        st.write(f"Сценарий: {f['scenario']}. Тест: {f['test_period'][0]} .. {f['test_period'][1]} ({f['test_days']} дней).")
        mae = pd.DataFrame([{"Модель": MODEL_NAMES.get(m, m), "MAE, ₸/день": v,
                             "% от средней выручки": f["mae_pct_of_mean"][m] * 100} for m, v in f["mae"].items()])
        if mae.empty:
            st.info("Метрик прогноза нет.")
        else:
            a, b, c = st.columns(3)
            kpi(a, "Лучшая модель", MODEL_NAMES.get(f["best_model"], f["best_model"]), "forecast_results.json, selection",
                "Выбрана по тестовому MAE; проверено, что та же модель выигрывает и на валидации."
                if f["same_winner_on_validation"] else "Выбрана по тестовому MAE; на валидации победила другая модель.")
            kpi(b, "MAE", f"{num(f['mae'][f['best_model']])} ₸/день", "forecast_results.json, test_metrics",
                "Средняя абсолютная ошибка: на сколько тенге в день прогноз в среднем ошибается.")
            kpi(c, "Прогноз на " + f["next_day"]["target_date"], f"{num(f['next_day'][f['best_model']])} ₸",
                "forecast_results.json, next_day",
                "Оценка на следующий день после данных. Модели не знают о смене уровня на границе месяца.")
            st.plotly_chart(px.bar(mae, x="Модель", y="MAE, ₸/день"))
            st.caption("Источник: day10/data/forecast_results.json.")
            if f["difference_within_noise_on_test"]:
                st.warning("На 30 тестовых днях разница между базовой моделью и скользящим средним лежит в пределах шума: "
                           "по одному тесту нельзя уверенно сказать, что скользящее среднее лучше.")
            st.dataframe(mae.round(1), hide_index=True)
        show_chart(s["charts"]["day10"][0], "Прогноз и факт на тесте (day10/charts)")
