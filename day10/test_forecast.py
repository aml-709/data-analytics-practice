"""Тесты прогноза.

Запуск: python test_forecast.py   (или: python -m pytest test_forecast.py)
"""
import json
import sys
import tempfile
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

import config as cfg
from forecast import (MODELS, NAIVE, build_forecasts, forecast_naive, forecast_rolling,
                      load_daily, mae, next_day, select_window, split)


def synthetic(n=60, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-01-01", periods=n, freq="D", name="date")
    return pd.Series(rng.integers(1_000, 9_000, n), index=idx).astype("int64")


# ---------- модели ----------
def test_baseline_is_value_seven_days_ago():
    y = synthetic()
    f = forecast_naive(y)
    assert f.iloc[:7].isna().all()
    assert (f.iloc[7:].to_numpy() == y.iloc[:-7].to_numpy()).all()


def test_rolling_mean_excludes_current_day():
    y = synthetic()
    f = forecast_rolling(y, 7)
    t = 20
    assert f.iloc[t] == y.iloc[t - 7:t].mean(), "среднее должно считаться по 7 ПРЕДЫДУЩИМ дням"
    assert f.iloc[:7].isna().all() and f.iloc[7:].notna().all()
    assert f.iloc[t] != y.iloc[t - 6:t + 1].mean()


def test_forecast_for_a_day_does_not_depend_on_that_day_or_later():
    y = synthetic()
    for k in (15, 30, 45):
        y2 = y.copy()
        y2.iloc[k:] = 10 ** 9                      # портим текущий и все будущие дни
        for window in cfg.WINDOWS:
            a, b = forecast_rolling(y, window), forecast_rolling(y2, window)
            assert np.array_equal(a.iloc[:k + 1].to_numpy(), b.iloc[:k + 1].to_numpy(), equal_nan=True), \
                f"утечка будущего в скользящем среднем (окно {window}, день {k})"
        a, b = forecast_naive(y), forecast_naive(y2)
        assert np.array_equal(a.iloc[:k + 1].to_numpy(), b.iloc[:k + 1].to_numpy(), equal_nan=True)


# ---------- разделение ----------
def test_split_is_chronological_with_thirty_day_test():
    daily, _ = load_daily()
    train, validation, test = split(daily)
    assert len(test) == cfg.TEST_DAYS == 30
    assert train.index.max() < test.index.min() and validation.index.max() < test.index.min()
    assert validation.index.max() + pd.Timedelta(days=1) == test.index.min()
    assert (test.index[1:] - test.index[:-1] == pd.Timedelta(days=1)).all(), "тест должен быть непрерывным"
    assert len(train) + len(test) == len(daily)
    assert set(train.index).isdisjoint(test.index)


def test_window_selection_ignores_test_days():
    daily, _ = load_daily()
    chosen, scores = select_window(daily)
    changed = daily.copy()
    rng = np.random.default_rng(0)
    changed.iloc[-cfg.TEST_DAYS:] = rng.integers(0, 10 ** 8, cfg.TEST_DAYS)
    chosen2, scores2 = select_window(changed)
    assert chosen == chosen2 and scores == scores2, "выбор окна не должен зависеть от тестовых дней"


# ---------- пропущенные дни ----------
def _sales_csv(tmp, rows):
    path = Path(tmp) / "s.csv"
    pd.DataFrame(rows, columns=["date", "price", "quantity", "status"]).to_csv(path, index=False)
    return path


def test_missing_days_are_filled_with_zero_only_inside_period():
    with tempfile.TemporaryDirectory() as tmp:
        days = pd.date_range("2025-01-01", periods=60, freq="D")
        gap = pd.Timestamp("2025-01-03")
        rows = [(d.strftime("%Y-%m-%d"), 100, 1, "paid") for d in days if d != gap]
        rows.append(("2025-01-03", 70, 1, "cancelled"))          # день есть, оплаченных продаж нет
        daily, info = load_daily(_sales_csv(tmp, rows))
    assert len(daily) == 60 and daily.index.min() == days[0]
    assert daily.index.max() == days[-1], "новые дни за пределами периода добавляться не должны"
    assert daily.loc["2025-01-03"] == 0
    assert info["missing_days_filled_with_zero"] == ["2025-01-03"]
    assert info["missing_days_with_other_rows"] == 1


def test_too_many_missing_days_is_an_error():
    with tempfile.TemporaryDirectory() as tmp:
        rows = [("2025-01-01", 100, 1, "paid"), ("2025-01-30", 100, 1, "paid")]
        try:
            load_daily(_sales_csv(tmp, rows))
        except ValueError:
            return
    raise AssertionError("слишком много пропусков не должно заполняться нулями молча")


# ---------- результаты ----------
def test_no_nan_and_mae_reproducible_from_saved_csv():
    table = pd.read_csv(cfg.DATA_DIR / "test_forecasts.csv")
    results = json.loads((cfg.DATA_DIR / "forecast_results.json").read_text(encoding="utf-8"))
    assert len(table) == 30
    assert not table.isna().any().any(), "в таблице тестовых прогнозов есть NaN"
    for m in MODELS:
        recomputed = mae(table["actual"], table[f"forecast_{m}"])
        assert abs(recomputed - results["test_metrics"][m]["mae"]) < 1e-3, m
        assert np.allclose(table[f"abs_error_{m}"], (table["actual"] - table[f"forecast_{m}"]).abs())
        assert np.allclose(table[f"error_{m}"], table["actual"] - table[f"forecast_{m}"])


def test_saved_table_matches_recomputation():
    daily, _ = load_daily()
    fc = build_forecasts(daily).iloc[-cfg.TEST_DAYS:]
    table = pd.read_csv(cfg.DATA_DIR / "test_forecasts.csv", parse_dates=["date"]).set_index("date")
    assert (table.index == fc.index).all()
    assert (table["actual"] == fc["actual"]).all()
    for m in MODELS:
        assert np.allclose(table[f"forecast_{m}"], fc[m]), \
            "test_forecasts.csv устарел: заново выполните python forecast.py"


def test_next_day_is_one_day_ahead_with_documented_formulas():
    daily, _ = load_daily()
    nd = next_day(daily, 7)
    assert nd["target_date"] == str((daily.index[-1] + pd.Timedelta(days=1)).date())
    assert nd[NAIVE] == daily.iloc[-7], "базовая: значение за 7 дней до целевого дня"
    for w in cfg.WINDOWS:
        assert nd[f"rolling{w}"] == daily.iloc[-w:].mean()


def test_pipeline_is_deterministic():
    daily, _ = load_daily()
    assert build_forecasts(daily).equals(build_forecasts(daily))


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("OK   ", name)
        except Exception:
            failed += 1
            print("FAIL ", name)
            traceback.print_exc()
    print(f"\nПройдено: {len(tests) - failed} из {len(tests)}")
    sys.exit(1 if failed else 0)
