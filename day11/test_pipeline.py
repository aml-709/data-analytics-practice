"""Тесты конвейера: проверки данных, остановка при ошибке, устаревшие файлы, атомарная запись,
индивидуальная метрика и правило.

Запуск: python test_pipeline.py   (или: python -m pytest test_pipeline.py)
Тесты не трогают output/summary.json: пути на время теста заменяются временными.
"""
import copy
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import pandas as pd

import checks
import config as cfg
import pipeline as pl
import summary as sm
from checks import Checker, StageFailure


class Sandbox:
    """Подменяет выходные пути конвейера временной папкой."""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.old = {k: getattr(cfg, k) for k in ("OUTPUT_DIR", "SUMMARY_PATH", "BENCH_SUMMARY_PATH", "LOG_PATH", "STAGING_DIR")}
        cfg.OUTPUT_DIR, cfg.SUMMARY_PATH, cfg.LOG_PATH = t, t / "summary.json", t / "log.jsonl"
        cfg.BENCH_SUMMARY_PATH, cfg.STAGING_DIR = t / "bench.json", t / ".staging"
        return t

    def __exit__(self, *exc):
        for k, v in self.old.items():
            setattr(cfg, k, v)
        self.tmp.cleanup()


def failing_ck(fn, *args):
    ck = Checker("t")
    fn(ck, *args)
    return [c["name"] for c in ck.items if not c["ok"]]


# ---------------------------------------------------------------- индивидуальные метрика и правило
def test_quarantine_rule_levels():
    report = {"input_rows": 1000, "outcomes": {"quarantine": 30}}
    assert checks.quarantine_rule(report)["status"] == "ok"
    assert checks.quarantine_rule({**report, "outcomes": {"quarantine": 70}})["status"] == "warn"
    assert checks.quarantine_rule({**report, "outcomes": {"quarantine": 150}})["status"] == "stop"
    assert checks.quarantine_rule(report, limit=0.02)["status"] == "stop"      # порог из командной строки
    assert checks.quarantine_rule({"input_rows": 0, "outcomes": {"quarantine": 0}})["value"] == 0.0


def test_revenue_concentration_known_values():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "seg.csv"
        pd.DataFrame({"monetary": [900] + [10] * 9}).to_csv(p, index=False)    # всего 990, верхние 10% = 900
        m = checks.revenue_concentration(p, share=0.1)
        assert m["top_clients"] == 1 and abs(m["value"] - 900 / 990) < 1e-5
        assert checks.revenue_concentration(p, share=1.0)["value"] == 1.0


# ---------------------------------------------------------------- проверки данных
def test_raw_sales_detects_duplicate_ids_and_wrong_size():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "s.csv"
        pd.DataFrame({"sale_id": [1, 2, 2, 4]}).to_csv(p, index=False)
        bad = failing_ck(checks.check_raw_sales, p, 4)
        assert "sale_id уникален" in bad and "sale_id = 1..N без пропусков в нумерации" in bad
        assert "число строк" in failing_ck(checks.check_raw_sales, p, 5)
        pd.DataFrame({"sale_id": [1, 2, 3, 4]}).to_csv(p, index=False)
        assert failing_ck(checks.check_raw_sales, p, 4) == []


def test_fresh_check_detects_missing_empty_and_stale_files():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        ok, stale, empty = d / "ok.csv", d / "stale.csv", d / "empty.csv"
        ok.write_text("x")
        stale.write_text("x")
        empty.write_text("")
        old = time.time() - 3600
        os.utime(stale, (old, old))
        since = time.time() - 60
        assert failing_ck(checks.check_fresh, [ok], since) == []
        assert len(failing_ck(checks.check_fresh, [stale, empty, d / "none.csv"], since)) == 3


def _tiny_clean_dir(d, extra_clean_row=None):
    rules = cfg.load_module(cfg.DAYS[7] / "config.py", "day07_config")
    row = dict(sale_id=1, order_id=1, customer_id=1, date="2025-01-01", product_id=1,
               category="Дом", quantity=1, price=100, status="paid")
    clean = pd.DataFrame([row, {**row, "sale_id": 2}] + ([extra_clean_row] if extra_clean_row else []))[list(rules.COLUMNS)]
    clean.to_csv(d / "sales.csv", index=False)
    q = pd.DataFrame([{"input_row": 3, "primary_reason": "x", "all_reasons": "x", **{**row, "sale_id": 3}}])
    q.to_csv(d / "quarantine.csv", index=False)
    pd.DataFrame([{**row}]).to_csv(d / "duplicates.csv", index=False)
    return {"input_rows": 4, "outcomes": {"clean": 2, "quarantine": 1, "duplicates": 1}}


def test_clean_outputs_pass_on_consistent_files_and_fail_on_broken_balance():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        report = _tiny_clean_dir(d)
        assert failing_ck(checks.check_clean_outputs, d, report) == []
        assert any("баланс" in n for n in failing_ck(checks.check_clean_outputs, d, {**report, "input_rows": 5}))
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        report = _tiny_clean_dir(d, extra_clean_row=dict(sale_id=2, order_id=2, customer_id=1, date="2025-01-01",
                                                          product_id=1, category="Дом", quantity=-1, price=-5, status="paid"))
        bad = failing_ck(checks.check_clean_outputs, d, {**report, "input_rows": 5, "outcomes": {"clean": 3, "quarantine": 1, "duplicates": 1}})
        assert "sale_id уникален в принятых" in bad and "цена не отрицательна" in bad and "количество положительно" in bad


def test_segments_check_detects_shares_not_summing_to_100():
    if not (cfg.SEGMENTS_JSON.exists() and cfg.SEGMENTS_CSV.exists() and (cfg.CLEAN_DIR / "sales.csv").exists()):
        return
    res = checks.read_json(cfg.SEGMENTS_JSON)
    clean_paid = checks.paid_revenue(pd.read_csv(cfg.CLEAN_DIR / "sales.csv"))
    assert failing_ck(checks.check_segments, res, cfg.SEGMENTS_CSV, clean_paid, res["seed"]) == []
    broken = copy.deepcopy(res)
    broken["summary"][0]["revenue_share_pct"] += 5
    assert "доли выручки = 100%" in failing_ck(checks.check_segments, broken, cfg.SEGMENTS_CSV, clean_paid, res["seed"])
    assert "seed этапа = seed конвейера" in failing_ck(checks.check_segments, res, cfg.SEGMENTS_CSV, clean_paid, res["seed"] + 1)


# ---------------------------------------------------------------- запись и сравнение
def test_atomic_write_keeps_old_file_on_failure():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "summary.json"
        checks.write_json_atomic(p, {"v": 1})
        try:
            checks.write_json_atomic(p, {"v": object()})        # не сериализуется
            raise AssertionError("ожидалась ошибка записи")
        except TypeError:
            pass
        assert checks.read_json(p) == {"v": 1}
        assert [x.name for x in Path(d).iterdir()] == ["summary.json"], "остался временный файл"


def test_stable_view_ignores_timings_but_not_values():
    a = {"run": {"started_at": "1"}, "stages": [1], "timings": {"x": 1}, "sql_experiment": {"a": 1},
         "warnings": ["w"], "revenue": {"clean_paid": 10}}
    b = copy.deepcopy(a)
    b["run"], b["timings"], b["stages"] = {"started_at": "2"}, {"x": 2}, [2]
    assert sm.stable_view(a) == sm.stable_view(b) and sm.diff_paths(sm.stable_view(a), sm.stable_view(b)) == []
    b["revenue"]["clean_paid"] = 11
    assert sm.diff_paths(sm.stable_view(a), sm.stable_view(b)) == ["revenue.clean_paid"]


def test_tests_summary_regex():
    assert pl.TESTS_RE.search("Пройдено: 12 из 12").groups() == ("12", "12")
    assert pl.TESTS_RE.search("Пройдено: 11 из 12").groups() == ("11", "12")


# ---------------------------------------------------------------- остановка при ошибке
def _ok(ctx):
    ctx.details["rows"] = 5


def _bad(ctx):
    raise StageFailure("bad", "входной файл повреждён")


def _never(ctx):
    raise AssertionError("этот этап не должен запускаться")


def test_pipeline_stops_at_first_failure_and_drops_old_metrics():
    with Sandbox() as t:
        checks.write_json_atomic(cfg.SUMMARY_PATH, {"status": "ok", "revenue": {"clean_paid": 1}})   # «прошлый запуск»
        s = pl.run_pipeline("daily", stages=[("a", "A", _ok), ("b", "B", _bad), ("c", "C", _never)],
                            seed=7, verbose=False)
        assert s["status"] == "failed" and s["error"] == {"stage": "b", "reason": "входной файл повреждён"}
        assert [r["status"] for r in s["stages"]] == ["ok", "failed", "not_run"]
        saved = checks.read_json(cfg.SUMMARY_PATH)
        assert saved["status"] == "failed" and "revenue" not in saved, "устаревшие показатели не должны остаться"
        assert (t / "log.jsonl").read_text(encoding="utf-8").count("\n") == 2     # a и b записаны, c нет


def test_unexpected_exception_is_reported_with_stage_name():
    def boom(ctx):
        raise KeyError("price")
    with Sandbox():
        s = pl.run_pipeline("daily", stages=[("x", "X", boom)], seed=7, verbose=False)
        assert s["status"] == "failed" and s["error"]["stage"] == "x" and "KeyError" in s["error"]["reason"]


def test_script_error_shows_exit_code_and_stderr_tail():
    try:
        pl.run_or_fail("demo", 6, "no_such_script_xyz.py")
        raise AssertionError("ожидалась остановка")
    except StageFailure as exc:
        assert exc.stage == "demo" and "no_such_script_xyz.py" in exc.reason and "кодом" in exc.reason


def test_clean_stage_stops_on_quarantine_rule_and_keeps_previous_clean_files():
    """Правило доли карантина: при превышении порога принятые файлы не заменяются."""
    target = cfg.CLEAN_DIR / "sales.csv"
    if not (cfg.CORRUPTED_PATH.exists() and target.exists()):
        return
    before = checks.sha256_file(target)
    with Sandbox():
        s = pl.run_pipeline("daily", quarantine_max=0.01, seed=cfg.read_seed(), verbose=False,
                            stages=[("clean", "очистка", pl.st_clean)])
        assert s["status"] == "failed" and s["error"]["stage"] == "clean"
        assert "Доля карантина" in s["error"]["reason"] and "не заменены" in s["error"]["reason"]
        assert not cfg.STAGING_DIR.exists(), "временная папка очистки должна быть удалена"
    assert checks.sha256_file(target) == before


# ---------------------------------------------------------------- большие файлы
def test_large_file_guard_finds_only_unignored_files():
    if subprocess.run(["git", "--version"], capture_output=True).returncode:
        return
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        (d / ".gitignore").write_text("data/\n")
        (d / "data").mkdir()
        (d / "data" / "big.csv").write_bytes(b"x" * 2_000_000)
        (d / "oops.db").write_bytes(b"x" * 2_000_000)
        (d / "small.txt").write_bytes(b"x")
        big, why = checks.large_unignored_files(d, limit_mb=1)
        assert why == "" and len(big) == 1 and big[0].startswith("oops.db")
    with tempfile.TemporaryDirectory() as d:
        big, why = checks.large_unignored_files(d, limit_mb=1)     # не репозиторий: проверка пропускается явно
        assert big is None and why


# ---------------------------------------------------------------- итоговая сводка
def test_saved_summary_has_required_fields_and_existing_charts():
    if not cfg.SUMMARY_PATH.exists():
        return
    s = checks.read_json(cfg.SUMMARY_PATH)
    if s["status"] != "ok":
        return
    for key in ("run", "seed", "data", "cleaning", "revenue", "segments", "forecast", "charts", "custom"):
        assert key in s, f"в summary.json нет раздела {key}"
    assert s["run"]["started_at"] and s["seed"] == cfg.read_seed()
    assert s["cleaning"]["clean"] + s["cleaning"]["duplicates"] + s["cleaning"]["quarantine"] == s["cleaning"]["input_rows"]
    assert s["revenue"]["unexplained"] == 0
    for paths in s["charts"].values():
        for p in paths:
            assert (cfg.ROOT / p).exists(), f"график не найден: {p}"
    assert s["custom"]["metric"]["value"] > 0 and s["custom"]["rule"]["status"] in ("ok", "warn")


# ---------------------------------------------------------------- дашборд (пустые состояния)
def _run_dashboard():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(cfg.BASE_DIR / "dashboard.py"), default_timeout=60).run()


def test_dashboard_empty_state_without_summary():
    try:
        import streamlit  # noqa: F401
    except ImportError:
        return
    with Sandbox():                       # во временной папке сводок нет
        at = _run_dashboard()
        assert not at.exception
        assert sum("Сводки ещё нет" in i.value for i in at.info) >= 4      # 4 вкладки на данных daily
        assert any("benchmark" in i.value for i in at.info)               # вкладка SQL


def test_dashboard_shows_failure_instead_of_stale_numbers():
    try:
        import streamlit  # noqa: F401
    except ImportError:
        return
    with Sandbox():
        pl.run_pipeline("daily", stages=[("clean", "очистка", _bad)], seed=7, verbose=False)
        at = _run_dashboard()
        assert not at.exception
        assert any("остановлен на этапе" in e.value and "clean" in e.value for e in at.error)
        assert len(at.metric) == 0, "при ошибке показатели не выводятся"


def test_dashboard_renders_real_summary():
    try:
        import streamlit  # noqa: F401
    except ImportError:
        return
    if not cfg.SUMMARY_PATH.exists() or checks.read_json(cfg.SUMMARY_PATH)["status"] != "ok":
        return
    at = _run_dashboard()
    assert not at.exception and len(at.tabs) == 5 and len(at.metric) >= 15
    assert not at.error


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("OK  ", name)
        except Exception:                                                    # noqa: BLE001
            failed += 1
            print("FAIL", name)
            traceback.print_exc()
    print(f"\nПройдено: {len(tests) - failed} из {len(tests)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
