"""Прогноз дневной выручки на 1 день вперёд и сравнение с базовой моделью.

Запуск: python forecast.py

СЦЕНАРИЙ: прогноз на ОДИН день вперёд с ежедневным обновлением. Для каждого дня
теста модель видит только факты до предыдущего дня (включая более ранние дни теста),
как если бы прогноз пересчитывался каждое утро. Это не прогноз всего месяца из одной точки.
"""
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import config as cfg

WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
NAIVE = f"naive{cfg.BASELINE_LAG}"
ROLLING = [f"rolling{w}" for w in cfg.WINDOWS]
MODELS = [NAIVE] + ROLLING
COLORS = {"actual": "#222222", NAIVE: "#E15759", "rolling7": "#4C78A8", "rolling14": "#59A14F"}


# ------------------------------------------------------------------ данные
def load_daily(path=cfg.CLEAN_SALES_PATH):
    """Дневная выручка оплаченных продаж. Пропущенные дни заполняются нулём
    только внутри проверенного периода данных (от первой до последней даты набора)."""
    sales = pd.read_csv(path, parse_dates=["date"], dtype={"status": str})
    period_start, period_end = sales["date"].min().normalize(), sales["date"].max().normalize()
    paid = sales[sales["status"] == "paid"].copy()
    paid["revenue"] = paid["price"].astype("int64") * paid["quantity"].astype("int64")
    by_day = paid.groupby(paid["date"].dt.normalize())["revenue"].sum()

    full = pd.date_range(period_start, period_end, freq="D")
    missing = full.difference(by_day.index)
    if len(missing) > 0.05 * len(full):
        raise ValueError(f"Слишком много дней без оплаченных продаж ({len(missing)}): "
                         "проверьте период и качество данных")
    other_rows = set(sales["date"].dt.normalize()) & set(missing)
    daily = by_day.reindex(full, fill_value=0).astype("int64")
    daily.index.name = "date"
    info = {
        "period_start": str(period_start.date()), "period_end": str(period_end.date()),
        "days": len(full), "days_with_paid_sales": int(len(by_day)),
        "missing_days_filled_with_zero": [str(d.date()) for d in missing],
        "missing_days_with_other_rows": len(other_rows),
    }
    return daily, info


# ------------------------------------------------------------------ модели
def forecast_naive(daily, lag=cfg.BASELINE_LAG):
    """Базовая: «как lag дней назад». Использует только прошлое."""
    return daily.shift(lag)


def forecast_rolling(daily, window):
    """Среднее window предыдущих дней. shift(1): текущий и будущие дни не используются."""
    return daily.shift(1).rolling(window).mean()


def build_forecasts(daily):
    out = pd.DataFrame({"actual": daily})
    out[NAIVE] = forecast_naive(daily)
    for w in cfg.WINDOWS:
        out[f"rolling{w}"] = forecast_rolling(daily, w)
    return out


def mae(actual, forecast):
    actual, forecast = np.asarray(actual, float), np.asarray(forecast, float)
    assert not np.isnan(forecast).any() and not np.isnan(actual).any(), "в прогнозах есть NaN"
    return float(np.mean(np.abs(actual - forecast)))


def metrics(frame, models=MODELS):
    """MAE, MAE в % от средней выручки и смещение (факт - прогноз) по каждой модели."""
    mean_actual = float(frame["actual"].mean())
    result = {}
    for m in models:
        m_mae = mae(frame["actual"], frame[m])
        result[m] = {"mae": m_mae, "mae_pct_of_mean": m_mae / mean_actual,
                     "bias": float((frame["actual"] - frame[m]).mean())}
    return result


def split(daily, test_days=cfg.TEST_DAYS, validation_days=cfg.VALIDATION_DAYS):
    """Разделение по времени: обучение | валидация (конец обучения) | тест (последние дни)."""
    train, test = daily.iloc[:-test_days], daily.iloc[-test_days:]
    validation = train.iloc[-validation_days:]
    return train, validation, test


def select_window(daily, windows=cfg.WINDOWS):
    """Окно выбирается ТОЛЬКО по валидации внутри обучающей части, тест не используется."""
    train, validation, _ = split(daily)
    scores = {}
    for w in windows:
        f = forecast_rolling(train, w)
        scores[w] = mae(train.loc[validation.index], f.loc[validation.index])
    chosen = min(windows, key=lambda w: (scores[w], w))
    return chosen, scores


# ------------------------------------------------------------------ анализ
def weekday_pattern(daily):
    """Недельный ритм: выручка дня / средняя выручка его месяца, среднее по дням недели."""
    month_mean = daily.groupby(daily.index.to_period("M")).transform("mean")
    ratio = daily / month_mean
    g = ratio.groupby(ratio.index.dayofweek).agg(["mean", "std", "count"])
    g["se2"] = 2 * g["std"] / np.sqrt(g["count"])
    g["differs_from_1"] = (g["mean"] - 1).abs() > g["se2"]
    out = g.rename_axis("weekday_num").reset_index().rename(columns={"mean": "index", "count": "days"})
    out.insert(1, "weekday", [WEEKDAYS[i] for i in out["weekday_num"]])
    return out[["weekday_num", "weekday", "index", "se2", "days", "differs_from_1"]]


def monthly_summary(daily):
    g = daily.groupby(daily.index.to_period("M")).agg(["sum", "count", "mean"])
    g.columns = ["revenue", "days", "mean_daily_revenue"]
    g = g.reset_index().rename(columns={"date": "month"})
    g["month"] = g["month"].astype(str)
    g["change_vs_prev_month_pct"] = g["mean_daily_revenue"].pct_change() * 100
    return g


def backtest_errors(forecasts):
    """Описательный разбор ошибок по всему периоду (не используется для выбора модели)."""
    bt = forecasts.dropna().copy()
    abs_err = pd.DataFrame({m: (bt["actual"] - bt[m]).abs() for m in MODELS})
    by_weekday = abs_err.groupby(bt.index.dayofweek).mean()
    by_weekday.insert(0, "weekday", [WEEKDAYS[i] for i in by_weekday.index])
    by_month = abs_err.groupby(bt.index.to_period("M")).mean()
    by_month.index = by_month.index.astype(str)
    first7 = bt.index.day <= 7
    boundary = {m: {"first_7_days_of_month": float(abs_err.loc[first7, m].mean()),
                    "other_days": float(abs_err.loc[~first7, m].mean())} for m in MODELS}
    return by_weekday.reset_index(drop=True), by_month.reset_index(names="month"), boundary, bt


def leakage_demo(daily):
    """Демонстрация утечки: прогноз с «подглядыванием» в будущие дни против честного."""
    _, _, test = split(daily)
    shifts = [daily.shift(k) for k in (1, 2, 3)] + [daily.shift(-k) for k in (1, 2, 3)]
    leaky = sum(shifts) / 6                     # 3 дня до и 3 дня ПОСЛЕ целевого дня
    honest = daily.shift(1).rolling(6).mean()   # 6 дней только до целевого дня
    days = test.index[leaky.loc[test.index].notna()]
    return {"days": int(len(days)),
            "mae_leaky": mae(daily.loc[days], leaky.loc[days]),
            "mae_honest": mae(daily.loc[days], honest.loc[days])}


def next_day(daily, chosen_window):
    """Оценки на ОДИН следующий день (не на месяц)."""
    target = daily.index[-1] + pd.Timedelta(days=1)
    return {
        "target_date": str(target.date()),
        NAIVE: float(daily.loc[target - pd.Timedelta(days=cfg.BASELINE_LAG)]),
        **{f"rolling{w}": float(daily.iloc[-w:].mean()) for w in cfg.WINDOWS},
    }


def paired_difference(frame, model_a, model_b):
    """Средняя разница абсолютных ошибок (a - b) и 2 стандартные ошибки."""
    d = (frame["actual"] - frame[model_a]).abs() - (frame["actual"] - frame[model_b]).abs()
    return float(d.mean()), float(2 * d.std(ddof=1) / np.sqrt(len(d)))


# ------------------------------------------------------------------ графики
def fmt(value):
    return f"{value:,.0f}".replace(",", " ")


def draw_forecast(forecasts, test_index, path):
    ctx = forecasts.loc[forecasts.index[-(cfg.TEST_DAYS * 2):]]
    fig, ax = plt.subplots(figsize=(11, 5.5))
    ax.plot(ctx.index, ctx["actual"] / 1e6, color=COLORS["actual"], linewidth=2, label="Факт")
    labels = {NAIVE: "Базовая: как 7 дней назад", "rolling7": "Среднее 7 предыдущих дней",
              "rolling14": "Среднее 14 предыдущих дней"}
    for m in MODELS:
        ax.plot(test_index, forecasts.loc[test_index, m] / 1e6, color=COLORS[m],
                linestyle="--", marker="o", markersize=3, label=labels[m])
    ax.axvline(test_index[0], color="gray", linestyle=":")
    ax.text(test_index[0], ax.get_ylim()[1], "  начало теста", va="top", color="gray")
    ax.set_title("Факт и прогнозы на 1 день вперёд (тест: последние 30 дней)")
    ax.set_xlabel("Дата")
    ax.set_ylabel("Выручка за день, млн тенге")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def draw_weekday(pattern, by_weekday, path):
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6))
    axes[0].bar(pattern["weekday"], pattern["index"], yerr=pattern["se2"], capsize=4, color="#76B7B2")
    axes[0].axhline(1, color="black", linewidth=1)
    axes[0].set_ylim(0.8, 1.2)
    axes[0].set_title("Недельный ритм: выручка дня к средней месяца\n(столбики: среднее, усы: ±2 ст. ошибки)")
    x = np.arange(len(by_weekday))
    for i, m in enumerate(MODELS):
        axes[1].bar(x + (i - 1) * 0.27, by_weekday[m] / 1e6, width=0.27, color=COLORS[m], label=m)
    axes[1].set_xticks(x, by_weekday["weekday"])
    axes[1].set_title("MAE по дням недели (весь год, описательно)")
    axes[1].set_ylabel("MAE, млн тенге")
    axes[1].legend()
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def draw_monthly(monthly, by_month, path):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.6))
    axes[0].bar(monthly["month"].str[5:], monthly["mean_daily_revenue"] / 1e6, color="#F28E2B")
    axes[0].set_title("Средняя дневная выручка по месяцам 2025")
    axes[0].set_xlabel("Месяц")
    axes[0].set_ylabel("млн тенге в день")
    x = np.arange(len(by_month))
    for i, m in enumerate(MODELS):
        axes[1].bar(x + (i - 1) * 0.27, by_month[m] / 1e6, width=0.27, color=COLORS[m], label=m)
    axes[1].set_xticks(x, by_month["month"].str[5:])
    axes[1].set_title("MAE по месяцам (описательно)")
    axes[1].set_xlabel("Месяц")
    axes[1].set_ylabel("MAE, млн тенге")
    axes[1].legend()
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ------------------------------------------------------------------ запуск
def main():
    if not cfg.CLEAN_SALES_PATH.exists():
        raise SystemExit("Нет очищенных продаж дня 7. Выполните в day07: "
                         "python corrupt_sales.py и python clean_sales.py")
    cfg.DATA_DIR.mkdir(exist_ok=True)
    cfg.CHARTS_DIR.mkdir(exist_ok=True)

    daily, info = load_daily()
    forecasts = build_forecasts(daily)
    train, validation, test = split(daily)
    assert len(test) == cfg.TEST_DAYS and test.index.min() > train.index.max()
    test_fc = forecasts.loc[test.index]
    assert not test_fc.isna().any().any(), "в тестовых прогнозах есть NaN"

    chosen, window_scores = select_window(daily)
    val_fc = forecasts.loc[validation.index]
    test_metrics, val_metrics = metrics(test_fc), metrics(val_fc)
    alt = f"rolling{chosen}"

    # выбор модели на следующий день: по тестовому MAE (как требует задание)
    candidates = [NAIVE, alt]
    best_test = min(candidates, key=lambda m: test_metrics[m]["mae"])
    best_val = min(candidates, key=lambda m: val_metrics[m]["mae"])
    diff_mean, diff_2se = paired_difference(test_fc, NAIVE, alt)

    # ---- таблицы ----
    table = pd.DataFrame({"date": test.index.strftime("%Y-%m-%d"), "actual": test_fc["actual"].to_numpy()})
    for m in MODELS:
        table[f"forecast_{m}"] = test_fc[m].to_numpy()
    for m in MODELS:
        table[f"error_{m}"] = (test_fc["actual"] - test_fc[m]).to_numpy()
    for m in MODELS:
        table[f"abs_error_{m}"] = (test_fc["actual"] - test_fc[m]).abs().to_numpy()
    csv_opts = dict(index=False, encoding="utf-8", lineterminator="\n")
    table.to_csv(cfg.DATA_DIR / "test_forecasts.csv", **csv_opts)
    daily.rename("revenue").reset_index().assign(
        date=lambda d: d["date"].dt.strftime("%Y-%m-%d")).to_csv(cfg.DATA_DIR / "daily_revenue.csv", **csv_opts)

    pattern = weekday_pattern(daily)
    monthly = monthly_summary(daily)
    by_weekday, by_month, boundary, bt = backtest_errors(forecasts)
    bt_diff_mean, bt_diff_2se = paired_difference(bt, NAIVE, alt)
    pattern.to_csv(cfg.DATA_DIR / "weekday_pattern.csv", **csv_opts)
    monthly.to_csv(cfg.DATA_DIR / "monthly_summary.csv", **csv_opts)
    by_weekday.to_csv(cfg.DATA_DIR / "error_by_weekday.csv", **csv_opts)
    by_month.to_csv(cfg.DATA_DIR / "error_by_month.csv", **csv_opts)

    draw_forecast(forecasts, test.index, cfg.CHARTS_DIR / "forecast_vs_actual.png")
    draw_weekday(pattern, by_weekday, cfg.CHARTS_DIR / "weekday_pattern.png")
    draw_monthly(monthly, by_month, cfg.CHARTS_DIR / "monthly_pattern.png")

    results = {
        "seed": cfg.SEED,
        "scenario": "прогноз на 1 день вперёд с ежедневным обновлением",
        "data": info,
        "split": {
            "train": [str(train.index[0].date()), str(train.index[-1].date()), len(train)],
            "validation": [str(validation.index[0].date()), str(validation.index[-1].date()), len(validation)],
            "test": [str(test.index[0].date()), str(test.index[-1].date()), len(test)],
        },
        "mean_daily_revenue_test": float(test.mean()),
        "window_selection": {"scores_validation_mae": {str(w): s for w, s in window_scores.items()},
                             "chosen_window": chosen},
        "validation_metrics": val_metrics,
        "test_metrics": test_metrics,
        "alternative_model": alt,
        "selection": {"candidates": candidates, "best_by_test": best_test, "best_by_validation": best_val,
                      "same_winner": best_test == best_val},
        "paired_difference_naive_minus_alt": {"mean": diff_mean, "two_se": diff_2se,
                                              "within_noise": abs(diff_mean) < diff_2se},
        "next_day": next_day(daily, chosen),
        "weekday_pattern": json.loads(pattern.to_json(orient="records", force_ascii=False)),
        "backtest": {"days": int(len(bt)), "period": [str(bt.index[0].date()), str(bt.index[-1].date())],
                     "metrics": metrics(bt), "boundary_effect": boundary,
                     "paired_difference_naive_minus_alt": {
                         "mean": bt_diff_mean, "two_se": bt_diff_2se,
                         "within_noise": abs(bt_diff_mean) < bt_diff_2se}},
        "leakage_demo": leakage_demo(daily),
    }
    with open(cfg.DATA_DIR / "forecast_results.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
        f.write("\n")

    # ---- вывод ----
    print(f"Период: {info['period_start']} .. {info['period_end']} ({info['days']} дн.), "
          f"заполнено нулём дней: {len(info['missing_days_filled_with_zero'])}")
    print(f"Обучение {len(train)} дн. | валидация {len(validation)} дн. | тест {len(test)} дн. "
          f"({test.index[0].date()} .. {test.index[-1].date()})")
    print("Выбор окна по валидации (MAE):", {w: round(s) for w, s in window_scores.items()},
          "-> окно", chosen)
    print("\nMAE на тесте, тенге/день:")
    for m in MODELS:
        t, v = test_metrics[m], val_metrics[m]
        print(f"  {m:10s} тест {fmt(t['mae'])} ({t['mae_pct_of_mean'] * 100:.1f}% от средней), "
              f"смещение {fmt(t['bias'])}; валидация {fmt(v['mae'])}")
    print(f"Победитель по тесту: {best_test}; по валидации: {best_val}")
    print(f"Разница ошибок базовая - {alt}: {fmt(diff_mean)} ± {fmt(diff_2se)} (2 ст. ошибки)")
    print("Следующий день:", {k: (fmt(v) if isinstance(v, float) else v) for k, v in results["next_day"].items()})
    print("Утечка (демо):", results["leakage_demo"])


if __name__ == "__main__":
    main()
