"""Сборка summary.json из файлов этапов. Читает артефакты, ничего не пересчитывает заново,
кроме индивидуальной метрики."""
import copy
import csv
import platform
import sys

import checks
import config as cfg

CHART_FILES = {
    "day06": ["category_share.png", "monthly_revenue.png", "order_check_distribution.png", "top10_products.png"],
    "day08": ["segments.png", "recency_monetary.png", "pause_distribution.png"],
    "day10": ["forecast_vs_actual.png", "weekday_pattern.png", "monthly_pattern.png"],
}
CHART_DIRS = {"day06": cfg.DAYS[6] / "charts", "day08": cfg.DAYS[8] / "charts", "day10": cfg.DAYS[10] / "charts"}


def chart_paths():
    return {day: [checks.rel(CHART_DIRS[day] / f) for f in files] for day, files in CHART_FILES.items()}


def run_block(started_at, finished_at, duration):
    return {"started_at": started_at, "finished_at": finished_at, "duration_s": round(duration, 2),
            "python": platform.python_version(), "platform": platform.platform()}


def collect_daily(rule):
    report = checks.read_json(cfg.CLEAN_DIR / "cleaning_report.json")
    recon = checks.read_json(cfg.RECON_JSON)
    seg = checks.read_json(cfg.SEGMENTS_JSON)
    fc = checks.read_json(cfg.FORECAST_JSON)
    manifest = checks.read_json(cfg.MANIFEST_PATH)
    o = report["outcomes"]
    best = fc["selection"]["best_by_test"]
    return {
        "data": {
            "raw_rows": manifest["source_rows"], "corrupted_rows": report["input_rows"],
            "clean_rows": o["clean"], "duplicate_rows": o["duplicates"], "quarantine_rows": o["quarantine"],
            "corrupted_share": manifest["affected_share"],
        },
        "cleaning": {
            "input_rows": report["input_rows"], "clean": o["clean"], "duplicates": o["duplicates"],
            "quarantine": o["quarantine"], "quarantine_share": report["quarantine_share"],
            "duplicates_share": report["duplicates_share"], "balance_ok": report["balance"]["ok"],
            "rules_version": report["rules_version"],
            "quarantine_by_reason": report["quarantine_by_primary_reason"],
        },
        "revenue": {
            "original_paid": recon["original_paid_revenue"], "clean_paid": recon["clean_paid_revenue"],
            "lost_in_quarantine": recon["difference"], "lost_percent": recon["difference_percent"],
            "explained_by_quarantine": recon["explained_by_quarantine"], "unexplained": recon["unexplained"],
            "duplicates_not_double_counted": recon["duplicates_paid_revenue_not_double_counted"],
        },
        "segments": {
            "as_of": seg["as_of"], "customers": seg["data"]["customers"], "orders": seg["data"]["orders"],
            "at_risk_days": seg["params"]["at_risk_days"],
            "table": [{k: r[k] for k in ("segment", "customers", "customers_share_pct", "revenue", "revenue_share_pct")}
                      for r in seg["summary"] if r["segment"] != "Итого"],
        },
        "forecast": {
            "scenario": fc["scenario"], "period_end": fc["data"]["period_end"],
            "test_period": fc["split"]["test"][:2], "test_days": fc["split"]["test"][2],
            "mean_daily_revenue_test": fc["mean_daily_revenue_test"],
            "mae": {m: v["mae"] for m, v in fc["test_metrics"].items()},
            "mae_pct_of_mean": {m: v["mae_pct_of_mean"] for m, v in fc["test_metrics"].items()},
            "chosen_window": fc["window_selection"]["chosen_window"], "best_model": best,
            "same_winner_on_validation": fc["selection"]["same_winner"],
            "difference_within_noise_on_test": fc["paired_difference_naive_minus_alt"]["within_noise"],
            "next_day": fc["next_day"],
        },
        "custom": {
            "metric": {**checks.revenue_concentration(cfg.SEGMENTS_CSV), "source": checks.rel(cfg.SEGMENTS_CSV)},
            "rule": rule,
        },
        "charts": chart_paths(),
        "files": {checks.rel(p): checks.sha256_file(p) for p in (
            cfg.RAW_PATH, cfg.CORRUPTED_PATH, cfg.CLEAN_DIR / "sales.csv", cfg.CLEAN_DIR / "quarantine.csv",
            cfg.SEGMENTS_CSV, cfg.FORECAST_CSV)},
    }


def collect_benchmark():
    gen = checks.read_json(cfg.BENCH_DIR / "generation_report.json")
    load = checks.read_json(cfg.BENCH_DIR / "load_report.json")
    bench = checks.read_json(cfg.BENCH_DIR / "benchmark_report.json")
    with open(cfg.BENCH_DIR / "benchmark_summary.csv", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return {
        "data": {"rows": gen["rows"], "batches": gen["batches"], "csv_sha256": gen["csv_sha256"],
                 "csv_size_bytes": gen["csv_size_bytes"], "paid_revenue": gen["paid_revenue"],
                 "date_min": gen["date_min"], "date_max": gen["date_max"],
                 "sale_id_unique": gen["sale_id_unique_1_to_n"], "db_rows": load["sql"]["count"],
                 "db_distinct_sale_id": load["sql"]["distinct_sale_id"], "db_size_bytes": load["db_size_bytes"]},
        "queries": {"q1_start": bench["parameters"]["q1_start"],
                    "q2_period": [bench["parameters"]["q2_start"], bench["parameters"]["q2_end"]],
                    "selectivity": bench["selectivity"],
                    "plans": {st: {q: v["plan"] for q, v in d["queries"].items()}
                              for st, d in bench["stages"].items()},
                    "indexes": {st: d["indexes"] for st, d in bench["stages"].items()}},
        "correctness": {"load_checks": load["checks"], **bench["correctness"]},
        "timings": {  # зависят от компьютера и нагрузки: в сравнение запусков не входят
            "load_seconds": load["load_seconds"],
            "create_index_seconds": {st: d["create_index_seconds"] for st, d in bench["stages"].items()},
            "queries": [{"stage": r["stage"], "query": r["query"], "median_s": float(r["median_s"]),
                         "speedup_vs_before": float(r["speedup_vs_before"])} for r in rows],
            "insert_slowdown": bench["insert_overhead"]["slowdown"],
            "insert_size_growth": bench["insert_overhead"]["size_growth"],
            "environment": bench["environment"],
        },
    }


def sql_experiment_block():
    """Краткая выдержка прошлого запуска benchmark для сводки daily (или None)."""
    if not cfg.BENCH_SUMMARY_PATH.exists():
        return None
    b = checks.read_json(cfg.BENCH_SUMMARY_PATH)
    if b.get("status") != "ok":
        return None
    return {"source": checks.rel(cfg.BENCH_SUMMARY_PATH), "run_started_at": b["run"]["started_at"],
            "seed": b["seed"], "rows": b["data"]["rows"], "selectivity": b["queries"]["selectivity"]}


def stable_view(summary):
    """Часть сводки, которая обязана совпасть у двух одинаковых запусков:
    без времени запуска, длительностей, замеров и выдержки из другого режима."""
    view = copy.deepcopy(summary)
    for key in ("run", "stages", "timings", "sql_experiment", "warnings"):
        view.pop(key, None)
    return view


def diff_paths(a, b, prefix=""):
    """Пути, по которым два словаря различаются."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += diff_paths(a.get(k), b.get(k), f"{prefix}{k}.")
        return out
    return [] if a == b else [prefix.rstrip(".")]


def environment_note():
    return f"Python {sys.version.split()[0]}"
