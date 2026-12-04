"""Сравнение двух запросов до и после индекса на одной и той же базе.

Запуск: python benchmark.py
Условия: одна база, один и тот же PRAGMA cache_size, 1 прогревочный запуск
(не учитывается) и 5 измеряемых, итог - медиана. Время считается от execute()
до fetchall(). EXPLAIN QUERY PLAN показывает план, а не время.

Порядок: без индекса -> обязательный индекс idx_sales_status_date (удаляется) ->
ДОПОЛНИТЕЛЬНО покрывающий индекс idx_sales_covering (удаляется). В конце база
возвращается в исходное состояние (DROP INDEX + VACUUM).
"""
import csv
import json
import os
import platform
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

import pandas as pd

import config as cfg
from load_million import SCHEMA

PARAMS = {"q1_start": cfg.Q1_START, "q2_start": cfg.Q2_START, "q2_end": cfg.Q2_END}
QUERY_NAMES = ("q1", "q2")
STAGES = [("before", None, None),
          ("index", "create_index", "drop_index"),
          ("covering_extra", "create_covering_index", "drop_covering_index")]


def parse_queries(path=cfg.QUERIES_PATH):
    """Блоки '-- name: <имя>' из queries.sql -> {имя: {'sql', 'description'}}."""
    blocks, name, lines = {}, None, []
    for line in Path(path).read_text(encoding="utf-8").splitlines() + ["-- name: __end__"]:
        if line.startswith("-- name:"):
            if name:
                comments = [l[2:].strip() for l in lines if l.startswith("--")]
                sql = "\n".join(l for l in lines if l.strip() and not l.startswith("--")).strip()
                blocks[name] = {"sql": sql, "description": " ".join(comments)}
            name, lines = line.split(":", 1)[1].strip(), []
        elif name:
            lines.append(line)
    return blocks


def connect(db_path):
    con = sqlite3.connect(db_path, isolation_level=None)   # автокоммит: DDL выполняется сразу
    con.execute(f"PRAGMA cache_size = -{cfg.CACHE_SIZE_KIB}")
    return con


def db_sizes(con, db_path):
    page_size = con.execute("PRAGMA page_size").fetchone()[0]
    pages = con.execute("PRAGMA page_count").fetchone()[0]
    free = con.execute("PRAGMA freelist_count").fetchone()[0]
    return {"file_bytes": os.path.getsize(db_path), "page_size": page_size,
            "pages": pages, "free_pages": free}


def user_indexes(con):
    return [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'")]


def time_query(con, sql, repeats=cfg.REPEATS, warmup=cfg.WARMUP):
    for _ in range(warmup):
        con.execute(sql, PARAMS).fetchall()
    times, rows = [], None
    for _ in range(repeats):
        t0 = time.perf_counter()
        rows = con.execute(sql, PARAMS).fetchall()
        times.append(time.perf_counter() - t0)
    return times, rows


def query_plan(con, sql):
    return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, PARAMS).fetchall()]


def csv_expected(csv_path=cfg.CSV_PATH):
    """Независимый расчёт обоих запросов прямо по CSV (проверка корректности SQL)."""
    q1, q2 = {}, {}
    for chunk in pd.read_csv(csv_path, chunksize=cfg.BATCH_SIZE):
        paid = chunk[chunk["status"] == "paid"].copy()
        paid["revenue"] = paid["price"].astype("int64") * paid["quantity"].astype("int64")
        for target, part in ((q1, paid[paid["date"] >= cfg.Q1_START]),
                             (q2, paid[(paid["date"] >= cfg.Q2_START) & (paid["date"] <= cfg.Q2_END)])):
            for cat, val in part.groupby("category")["revenue"].sum().items():
                target[cat] = target.get(cat, 0) + int(val)
    return {"q1": sorted(q1.items(), key=lambda kv: -kv[1]),
            "q2": sorted(q2.items(), key=lambda kv: -kv[1])}


def insert_overhead(csv_path, create_sql, n_rows=cfg.INSERT_ROWS, repeats=cfg.INSERT_REPEATS):
    """Сколько стоит вставка n_rows строк без индекса и с индексом (медиана по повторам)."""
    rows = list(pd.read_csv(csv_path, nrows=n_rows).itertuples(index=False, name=None))
    result = {}
    for variant in ("no_index", "with_index"):
        times, size = [], 0
        for _ in range(repeats):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "t.db"
                con = connect(path)
                con.execute(SCHEMA)
                if variant == "with_index":
                    con.execute(create_sql)
                t0 = time.perf_counter()
                con.execute("BEGIN")
                con.executemany("INSERT INTO sales_large VALUES (?,?,?,?,?,?,?,?,?)", rows)
                con.execute("COMMIT")
                times.append(time.perf_counter() - t0)
                size = os.path.getsize(path)
                con.close()
        result[variant] = {"times": times, "median": statistics.median(times), "file_bytes": size}
    result["rows"] = len(rows)
    result["slowdown"] = result["with_index"]["median"] / result["no_index"]["median"]
    result["size_growth"] = result["with_index"]["file_bytes"] / result["no_index"]["file_bytes"]
    return result


def run_benchmark(db_path=cfg.DB_PATH, repeats=cfg.REPEATS, warmup=cfg.WARMUP):
    queries = parse_queries()
    con = connect(db_path)

    # Чистое исходное состояние: без пользовательских индексов
    if user_indexes(con):
        for name in user_indexes(con):
            con.execute(f'DROP INDEX "{name}"')
        con.execute("VACUUM")

    total_rows = con.execute("SELECT COUNT(*) FROM sales_large").fetchone()[0]
    selectivity = {}
    for qn in QUERY_NAMES:
        matched = con.execute(queries[f"count_{qn}"]["sql"], PARAMS).fetchone()[0]
        selectivity[qn] = {"matched_rows": matched, "share": matched / total_rows}

    stages, baseline = {}, {}
    for stage, create, drop in STAGES:
        create_seconds = None
        if create:
            t0 = time.perf_counter()
            con.execute(queries[create]["sql"])
            create_seconds = time.perf_counter() - t0
        info = {"create_index_seconds": create_seconds, "sizes": db_sizes(con, db_path),
                "indexes": user_indexes(con), "queries": {}}
        for qn in QUERY_NAMES:
            times, rows = time_query(con, queries[qn]["sql"], repeats, warmup)
            if stage == "before":
                baseline[qn] = rows
            info["queries"][qn] = {
                "times": times, "median": statistics.median(times),
                "min": min(times), "max": max(times),
                "result": rows, "result_equals_before": rows == baseline[qn],
                "plan": query_plan(con, queries[qn]["sql"]),
            }
        stages[stage] = info
        if drop:
            con.execute(queries[drop]["sql"])

    expected = csv_expected()
    sql_vs_csv = {qn: [tuple(r) for r in baseline[qn]] == expected[qn] for qn in QUERY_NAMES}

    # Возвращаем базу в исходное состояние
    for name in user_indexes(con):
        con.execute(f'DROP INDEX "{name}"')
    con.execute("VACUUM")
    final_size = os.path.getsize(db_path)
    page_size = con.execute("PRAGMA page_size").fetchone()[0]
    journal = con.execute("PRAGMA journal_mode").fetchone()[0]
    con.close()

    index_sql = queries["create_index"]["sql"]
    insert = insert_overhead(cfg.CSV_PATH, index_sql)

    return {
        "environment": {
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "platform": platform.platform(), "cpu_count": os.cpu_count(),
            "page_size": page_size, "journal_mode": journal,
            "cache_size_kib": cfg.CACHE_SIZE_KIB, "warmup_runs": warmup, "measured_runs": repeats,
        },
        "parameters": {**PARAMS, "seed": cfg.SEED, "rows": total_rows},
        "queries_sql": {qn: queries[qn]["sql"] for qn in QUERY_NAMES},
        "selectivity": selectivity,
        "stages": stages,
        "correctness": {
            "csv_expected": {qn: [list(r) for r in expected[qn]] for qn in QUERY_NAMES},
            "sql_before_equals_csv": sql_vs_csv,
            "results_equal_across_stages": all(
                stages[s]["queries"][qn]["result_equals_before"]
                for s, _, _ in STAGES for qn in QUERY_NAMES),
        },
        "db_file_bytes_restored": final_size,
        "insert_overhead": insert,
    }


def write_results(report):
    cfg.RESULTS_DIR.mkdir(exist_ok=True)
    stages = report["stages"]

    with open(cfg.RESULTS_DIR / "benchmark_runs.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["stage", "query", "run", "seconds"])
        for stage, info in stages.items():
            for qn, q in info["queries"].items():
                for i, t in enumerate(q["times"], 1):
                    w.writerow([stage, qn, i, f"{t:.6f}"])

    with open(cfg.RESULTS_DIR / "benchmark_summary.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["stage", "query", "median_s", "min_s", "max_s", "speedup_vs_before",
                    "result_equals_before"])
        for stage, info in stages.items():
            for qn, q in info["queries"].items():
                base = stages["before"]["queries"][qn]["median"]
                w.writerow([stage, qn, f"{q['median']:.6f}", f"{q['min']:.6f}", f"{q['max']:.6f}",
                            f"{base / q['median']:.2f}", q["result_equals_before"]])

    with open(cfg.RESULTS_DIR / "query_plans.txt", "w", encoding="utf-8", newline="\n") as f:
        for qn in QUERY_NAMES:
            f.write(f"=== {qn}: {report['queries_sql'][qn].splitlines()[0]} ...\n")
            for stage, info in stages.items():
                f.write(f"--- {stage} (индексы: {', '.join(info['indexes']) or 'нет'})\n")
                for line in info["queries"][qn]["plan"]:
                    f.write(f"    {line}\n")
            f.write("\n")

    with open(cfg.RESULTS_DIR / "benchmark_report.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    if not cfg.DB_PATH.exists():
        raise SystemExit("Нет базы. Выполните: python generate_million.py и python load_million.py")
    report = run_benchmark()
    write_results(report)

    c = report["correctness"]
    print("Условия:", report["environment"])
    print("Селективность:", {k: f"{v['share'] * 100:.1f}% ({v['matched_rows']} строк)"
                             for k, v in report["selectivity"].items()})
    print("\nМедианы (5 запусков), секунды:")
    for qn in QUERY_NAMES:
        base = report["stages"]["before"]["queries"][qn]["median"]
        for stage, info in report["stages"].items():
            q = info["queries"][qn]
            print(f"  {qn} {stage:15s} {q['median']:.4f}  (x{base / q['median']:.2f})  "
                  f"план: {' | '.join(q['plan'])}")
    for stage, info in report["stages"].items():
        size = info["sizes"]["file_bytes"] / 1e6
        extra = "" if info["create_index_seconds"] is None else f", CREATE INDEX {info['create_index_seconds']:.2f} с"
        print(f"  размер базы [{stage}]: {size:.1f} МБ{extra}")
    ins = report["insert_overhead"]
    print(f"\nВставка {ins['rows']} строк: без индекса {ins['no_index']['median']:.2f} с, "
          f"с индексом {ins['with_index']['median']:.2f} с (x{ins['slowdown']:.2f}); "
          f"размер файла x{ins['size_growth']:.2f}")
    print("\nРезультаты запросов одинаковы на всех стадиях:", c["results_equal_across_stages"])
    print("Результаты SQL совпадают с расчётом по CSV:", c["sql_before_equals_csv"])
    assert c["results_equal_across_stages"], "результаты запросов отличаются после создания индекса"
    assert all(c["sql_before_equals_csv"].values()), "результаты SQL не совпали с расчётом по CSV"


if __name__ == "__main__":
    main()
