"""Конвейер аналитической системы (дни 6-10).

  python pipeline.py --mode daily       # 100 000 строк: данные -> очистка -> сегменты -> прогноз
  python pipeline.py --mode benchmark   # эксперимент на 1 000 000 строк: SQLite и индексы

Этапы идут по очереди. Перед этапом проверяется вход, после него выход. При первой ошибке
конвейер останавливается и называет этап и причину; следующие этапы не запускаются, а
summary.json получает статус failed и не содержит показателей прошлого запуска.
"""
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import checks
import config as cfg
import summary as sm
from checks import Checker, StageFailure

TESTS_RE = re.compile(r"Пройдено:\s*(\d+)\s*из\s*(\d+)")


# ------------------------------------------------------------------ запуск скриптов
def run_script(day, script, args=(), timeout=None):
    """Запускает скрипт этапа в его папке. Возвращает (код, stdout, stderr)."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    try:
        r = subprocess.run([sys.executable, script, *args], cwd=cfg.DAYS[day], env=env, text=True,
                           encoding="utf-8", errors="replace", capture_output=True,
                           timeout=timeout or cfg.STAGE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise StageFailure(f"day{day:02d}/{script}", f"превышен лимит времени {timeout or cfg.STAGE_TIMEOUT_S} с")
    return r.returncode, r.stdout, r.stderr


def run_or_fail(stage, day, script, args=()):
    code, out, err = run_script(day, script, args)
    if code:
        tail = (err.strip() or out.strip()).splitlines()[-3:]
        raise StageFailure(stage, f"{script} завершился с кодом {code}: " + " | ".join(tail))
    return out


def log_event(**fields):
    cfg.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(cfg.LOG_PATH, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **fields}, ensure_ascii=False) + "\n")


class Ctx:
    """Состояние запуска: seed, параметры командной строки, значения между этапами."""

    def __init__(self, mode, seed, quarantine_max=None, skip_tests=False):
        self.mode, self.seed = mode, seed
        self.quarantine_max, self.skip_tests = quarantine_max, skip_tests
        self.warnings, self.state, self.details = [], {}, {}
        self.tests, self.rule, self.since = {}, None, 0.0


# ------------------------------------------------------------------ общие этапы
def st_preflight(ctx):
    ck = Checker("preflight")
    ck.add("Python 3.9+", sys.version_info >= (3, 9), platform.python_version())
    for mod in ("pandas", "numpy", "matplotlib"):
        try:
            __import__(mod)
            ck.add(f"библиотека {mod}", True)
        except ImportError:
            ck.add(f"библиотека {mod}", False, "не установлена: python -m pip install -r requirements.txt")
    need = {"daily": [(6, "generate_sales.py"), (6, "analyze_sales.py"), (7, "corrupt_sales.py"),
                      (7, "clean_sales.py"), (7, "reconcile_revenue.py"), (8, "segment.py"), (10, "forecast.py")],
            "benchmark": [(9, "generate_million.py"), (9, "load_million.py"), (9, "benchmark.py")]}[ctx.mode]
    for day, script in need:
        ck.add(f"есть day{day:02d}/{script}", (cfg.DAYS[day] / script).exists(), "папка или файл дня не найдены")
    try:
        ck.add("seed читается из day06/config.py", ctx.seed is not None, str(ctx.seed))
    except Exception as exc:                                  # noqa: BLE001
        ck.add("seed читается из day06/config.py", False, str(exc))
    try:
        cfg.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        probe = cfg.OUTPUT_DIR / ".write_test"
        probe.write_text("ok")
        probe.unlink()
        ck.add("папка output доступна для записи", True)
    except OSError as exc:
        ck.add("папка output доступна для записи", False, str(exc))
    ck.raise_if_failed()
    if ctx.seed == cfg.SEED_PLACEHOLDER:
        ctx.warnings.append("seed 42 — заглушка из стартового кода: укажите свой seed в day06/config.py")
    ctx.details["checks"] = len(ck.items)


def st_guard(ctx):
    big, why = checks.large_unignored_files()
    if big is None:
        ctx.warnings.append(f"проверка больших файлов пропущена: {why}")
        ctx.details["skipped"] = why
        return "skipped"
    if big:
        raise StageFailure("guard", "большие файлы не в .gitignore (git add . добавит их в репозиторий): "
                           + ", ".join(big))
    ctx.details["limit_mb"] = cfg.LARGE_FILE_MB


# ------------------------------------------------------------------ режим daily
def st_generate(ctx):
    run_or_fail("generate", 6, "generate_sales.py")
    ck = Checker("generate")
    checks.check_fresh(ck, [cfg.RAW_PATH], ctx.since)
    ck.raise_if_failed()
    ck = Checker("generate")
    ctx.details["rows"] = checks.check_raw_sales(ck, cfg.RAW_PATH, cfg.DAILY_ROWS)
    ck.raise_if_failed()
    ctx.state["raw_sha"] = checks.sha256_file(cfg.RAW_PATH)


def st_analyze(ctx):
    ck = Checker("analyze")
    ck.add("вход: исходный файл дня 6 на месте", cfg.RAW_PATH.exists())
    ck.raise_if_failed()
    run_or_fail("analyze", 6, "analyze_sales.py")
    ck = Checker("analyze")
    checks.check_fresh(ck, [cfg.DAYS[6] / "charts" / f for f in sm.CHART_FILES["day06"]], ctx.since)
    ck.raise_if_failed()


def st_corrupt(ctx):
    ck = Checker("corrupt")
    ck.add("вход: исходные данные не менялись после генерации",
           cfg.RAW_PATH.exists() and checks.sha256_file(cfg.RAW_PATH) == ctx.state["raw_sha"])
    ck.raise_if_failed()
    run_or_fail("corrupt", 7, "corrupt_sales.py")
    ck = Checker("corrupt")
    checks.check_fresh(ck, [cfg.CORRUPTED_PATH, cfg.MANIFEST_PATH], ctx.since)
    ck.add("исходный файл дня 6 не изменён", checks.sha256_file(cfg.RAW_PATH) == ctx.state["raw_sha"])
    ck.raise_if_failed()
    manifest = checks.read_json(cfg.MANIFEST_PATH)
    rows = sum(1 for _ in open(cfg.CORRUPTED_PATH, encoding="utf-8-sig")) - 1
    ck = Checker("corrupt")
    ck.add("строк в повреждённом файле = манифесту", rows == manifest["output_rows"], f"{rows} и {manifest['output_rows']}")
    ck.add("манифест относится к этому набору", manifest["source_rows"] == cfg.DAILY_ROWS)
    ck.add("повреждено не менее 2% строк", manifest["affected_share"] >= 0.02, f"{manifest['affected_share']:.3f}")
    ck.raise_if_failed()
    ctx.details.update(rows=rows, affected_share=manifest["affected_share"])


def st_clean(ctx):
    """Очистка во временную папку; принятые файлы заменяются, только если все проверки прошли."""
    ck = Checker("clean")
    ck.add("вход: повреждённый файл существует", cfg.CORRUPTED_PATH.exists() and cfg.CORRUPTED_PATH.stat().st_size > 0)
    ck.raise_if_failed()
    shutil.rmtree(cfg.STAGING_DIR, ignore_errors=True)
    cfg.STAGING_DIR.mkdir(parents=True)
    run_or_fail("clean", 7, "clean_sales.py", ["--src", str(cfg.CORRUPTED_PATH), "--out-dir", str(cfg.STAGING_DIR)])
    names = ["sales.csv", "quarantine.csv", "duplicates.csv", "cleaning_report.json"]
    ck = Checker("clean")
    checks.check_fresh(ck, [cfg.STAGING_DIR / n for n in names], ctx.since)
    ck.raise_if_failed()
    report = checks.read_json(cfg.STAGING_DIR / "cleaning_report.json")
    ck = Checker("clean")
    ck.add("отчёт относится к этому входному файлу", report["source_sha256"] == checks.sha256_file(cfg.CORRUPTED_PATH))
    info = checks.check_clean_outputs(ck, cfg.STAGING_DIR, report)
    ck.raise_if_failed()

    rule = checks.quarantine_rule(report, limit=ctx.quarantine_max)
    ctx.rule = rule
    if rule["status"] == "stop":
        raise StageFailure("clean", (f"правило «{rule['name']}»: карантин {rule['value']:.2%} выше порога "
                                     f"{rule['max_threshold']:.2%}; принятые данные не заменены").replace(".", ","))
    if rule["status"] == "warn":
        ctx.warnings.append(f"карантин {rule['value']:.2%} выше порога предупреждения {rule['warn_threshold']:.0%}")

    cfg.CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("quarantine.csv", "duplicates.csv", "cleaning_report.json", "sales.csv"):   # sales.csv последним
        os.replace(cfg.STAGING_DIR / name, cfg.CLEAN_DIR / name)
    shutil.rmtree(cfg.STAGING_DIR, ignore_errors=True)
    ctx.state["clean_paid"] = info["paid_revenue"]
    ctx.details.update(clean=info["clean_rows"], quarantine_share=rule["value"], rule=rule["status"])


def st_reconcile(ctx):
    ck = Checker("reconcile")
    ck.add("вход: принятые строки на месте", (cfg.CLEAN_DIR / "sales.csv").exists())
    ck.raise_if_failed()
    run_or_fail("reconcile", 7, "reconcile_revenue.py")
    ck = Checker("reconcile")
    checks.check_fresh(ck, [cfg.RECON_JSON], ctx.since)
    ck.raise_if_failed()
    ck = Checker("reconcile")
    checks.check_reconciliation(ck, checks.read_json(cfg.RECON_JSON), ctx.state["clean_paid"])
    ck.raise_if_failed()


def st_segment(ctx):
    ck = Checker("segment")
    ck.add("вход: принятые строки на месте", (cfg.CLEAN_DIR / "sales.csv").exists())
    ck.raise_if_failed()
    run_or_fail("segment", 8, "segment.py")
    ck = Checker("segment")
    checks.check_fresh(ck, [cfg.SEGMENTS_JSON, cfg.SEGMENTS_CSV]
                       + [cfg.DAYS[8] / "charts" / f for f in sm.CHART_FILES["day08"]], ctx.since)
    ck.raise_if_failed()
    ck = Checker("segment")
    checks.check_segments(ck, checks.read_json(cfg.SEGMENTS_JSON), cfg.SEGMENTS_CSV,
                          ctx.state["clean_paid"], ctx.seed)
    ck.raise_if_failed()


def st_forecast(ctx):
    ck = Checker("forecast")
    ck.add("вход: принятые строки на месте", (cfg.CLEAN_DIR / "sales.csv").exists())
    ck.raise_if_failed()
    run_or_fail("forecast", 10, "forecast.py")
    ck = Checker("forecast")
    checks.check_fresh(ck, [cfg.FORECAST_JSON, cfg.FORECAST_CSV]
                       + [cfg.DAYS[10] / "charts" / f for f in sm.CHART_FILES["day10"]], ctx.since)
    ck.raise_if_failed()
    ck = Checker("forecast")
    checks.check_forecast(ck, checks.read_json(cfg.FORECAST_JSON), ctx.seed)
    ck.raise_if_failed()


def run_tests(ctx, items, stage):
    if ctx.skip_tests:
        return "skipped"
    for day, script in items:
        out = run_or_fail(stage, day, script)
        m = TESTS_RE.search(out)
        if not m or m.group(1) != m.group(2):
            raise StageFailure(stage, f"day{day:02d}/{script}: не все тесты пройдены "
                                      f"({m.group(0) if m else 'итог не найден'})")
        ctx.tests[f"day{day:02d}"] = {"passed": int(m.group(1)), "total": int(m.group(2))}


def st_tests(ctx):
    return run_tests(ctx, [(7, "test_clean_sales.py"), (8, "test_segments.py"), (10, "test_forecast.py")], "tests")


# ------------------------------------------------------------------ режим benchmark
def st_generate_million(ctx):
    run_or_fail("generate_million", 9, "generate_million.py")
    ck = Checker("generate_million")
    checks.check_fresh(ck, [cfg.DAYS[9] / "data" / "sales_1m.csv", cfg.BENCH_DIR / "generation_report.json"], ctx.since)
    ck.raise_if_failed()


def st_load_million(ctx):
    ck = Checker("load_million")
    ck.add("вход: CSV на 1 000 000 строк существует", (cfg.DAYS[9] / "data" / "sales_1m.csv").exists())
    ck.raise_if_failed()
    run_or_fail("load_million", 9, "load_million.py")
    ck = Checker("load_million")
    checks.check_fresh(ck, [cfg.DAYS[9] / "data" / "shop_large.db", cfg.BENCH_DIR / "load_report.json"], ctx.since)
    ck.raise_if_failed()


def st_benchmark(ctx):
    ck = Checker("benchmark")
    ck.add("вход: база существует", (cfg.DAYS[9] / "data" / "shop_large.db").exists())
    ck.raise_if_failed()
    run_or_fail("benchmark", 9, "benchmark.py")
    ck = Checker("benchmark")
    checks.check_fresh(ck, [cfg.BENCH_DIR / n for n in ("benchmark_report.json", "benchmark_runs.csv",
                                                         "benchmark_summary.csv", "query_plans.txt")], ctx.since)
    ck.raise_if_failed()
    ck = Checker("benchmark")
    checks.check_benchmark(ck, checks.read_json(cfg.BENCH_DIR / "generation_report.json"),
                           checks.read_json(cfg.BENCH_DIR / "load_report.json"),
                           checks.read_json(cfg.BENCH_DIR / "benchmark_report.json"), cfg.BENCH_ROWS)
    ck.raise_if_failed()


def st_tests_day9(ctx):
    return run_tests(ctx, [(9, "test_day9.py")], "tests")


STAGES = {
    "daily": [("preflight", "проверка окружения", st_preflight), ("generate", "день 6: генерация 100k", st_generate),
              ("analyze", "день 6: показатели и графики", st_analyze), ("corrupt", "день 7: повреждения", st_corrupt),
              ("clean", "день 7: очистка", st_clean), ("reconcile", "день 7: сверка выручки", st_reconcile),
              ("segment", "день 8: сегментация", st_segment), ("forecast", "день 10: прогноз", st_forecast),
              ("tests", "тесты дней 7, 8, 10", st_tests), ("guard", "защита от больших файлов", st_guard)],
    "benchmark": [("preflight", "проверка окружения", st_preflight),
                  ("generate_million", "день 9: генерация 1m", st_generate_million),
                  ("load_million", "день 9: загрузка в SQLite", st_load_million),
                  ("benchmark", "день 9: замеры запросов", st_benchmark),
                  ("tests", "тесты дня 9", st_tests_day9), ("guard", "защита от больших файлов", st_guard)],
}


# ------------------------------------------------------------------ запуск
def run_pipeline(mode, quarantine_max=None, skip_tests=False, stages=None, seed=None, verbose=True):
    """Выполняет этапы режима. Возвращает summary (dict); статус в summary['status']."""
    seed = cfg.read_seed() if seed is None else seed
    ctx = Ctx(mode, seed, quarantine_max, skip_tests)
    plan = stages or STAGES[mode]
    started, t0 = datetime.now().isoformat(timespec="seconds"), time.perf_counter()
    records = [{"name": n, "title": t, "status": "not_run", "seconds": None} for n, t, _ in plan]
    error = None
    if verbose:
        print(f"Режим {mode}, seed {seed}")
    for i, (name, title, fn) in enumerate(plan):
        ctx.details, ctx.since = {}, time.time()
        t = time.perf_counter()
        try:
            status = fn(ctx) or "ok"
            records[i].update(status=status, seconds=round(time.perf_counter() - t, 2), **ctx.details)
            log_event(mode=mode, stage=name, status=status, seconds=records[i]["seconds"], **ctx.details)
            if verbose:
                print(f"[{i + 1}/{len(plan)}] {title}: {'пропущен' if status == 'skipped' else 'OK'} "
                      f"({records[i]['seconds']} с)")
        except StageFailure as exc:
            error = {"stage": name, "reason": exc.reason}
        except Exception as exc:                                       # noqa: BLE001 - любая ошибка = остановка
            error = {"stage": name, "reason": f"{type(exc).__name__}: {exc}"}
        if error:
            records[i].update(status="failed", seconds=round(time.perf_counter() - t, 2), error=error["reason"])
            log_event(mode=mode, stage=name, status="failed", error=error["reason"])
            shutil.rmtree(cfg.STAGING_DIR, ignore_errors=True)
            if verbose:
                print(f"[{i + 1}/{len(plan)}] {title}: ОШИБКА\nКонвейер остановлен на этапе «{name}»: {error['reason']}",
                      file=sys.stderr)
            break

    finished = datetime.now().isoformat(timespec="seconds")
    result = {"schema": 1, "status": "failed" if error else "ok", "mode": mode,
              "run": sm.run_block(started, finished, time.perf_counter() - t0), "seed": seed,
              "seed_is_placeholder": seed == cfg.SEED_PLACEHOLDER, "error": error,
              "warnings": ctx.warnings, "stages": records}
    if not error:
        if mode == "daily":
            result.update(sm.collect_daily(ctx.rule))
            result["tests"] = ctx.tests
            result["sql_experiment"] = sm.sql_experiment_block()
        else:
            result.update(sm.collect_benchmark())
            result["tests"] = ctx.tests
    path = cfg.SUMMARY_PATH if mode == "daily" else cfg.BENCH_SUMMARY_PATH
    checks.write_json_atomic(path, result)
    if verbose:
        print(f"Итог: {result['status']}; сводка: {checks.rel(path)}")
        for w in ctx.warnings:
            print("Предупреждение:", w)
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--mode", choices=sorted(STAGES), required=True)
    p.add_argument("--skip-tests", action="store_true", help="не запускать тесты дней (быстрее)")
    p.add_argument("--quarantine-max", type=float, default=None,
                   help="порог доли карантина, при превышении конвейер останавливается (по умолчанию из config.py)")
    args = p.parse_args(argv)
    result = run_pipeline(args.mode, args.quarantine_max, args.skip_tests)
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
