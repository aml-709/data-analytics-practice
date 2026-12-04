"""Тесты дня 9 на небольших данных (временные папки, файлы проекта не меняются).

Запуск: python test_day9.py   (или: python -m pytest test_day9.py)
"""
import csv
import hashlib
import sqlite3
import statistics
import sys
import tempfile
import traceback
from pathlib import Path

import config as cfg
from benchmark import PARAMS, connect, csv_expected, parse_queries, query_plan, user_indexes
from generate_million import count_header_lines, csv_totals, generate_csv, sha256_of
from load_million import PAID_REVENUE_SQL, load_csv_to_db

N, BATCH = 60_000, 25_000          # три пакета: 25 000 + 25 000 + 10 000


def make_csv(tmp, seed=cfg.SEED):
    path = Path(tmp) / "sales.csv"
    batches = generate_csv(path, n_rows=N, batch_size=BATCH, seed=seed)
    return path, batches


def test_generator_exact_rows_unique_ids_single_header():
    with tempfile.TemporaryDirectory() as tmp:
        path, batches = make_csv(tmp)
        totals = csv_totals(path, n_rows=N, batch_size=BATCH)
        assert batches == 3
        assert totals["rows"] == N
        assert totals["sale_id_unique_1_to_n"] and totals["duplicate_sale_ids"] == 0
        assert totals["header_ok_in_every_batch"] and totals["nulls"] == 0
        assert totals["dates_in_expected_range"]
        assert count_header_lines(path) == 1, "заголовок должен быть только в первом пакете"


def test_generator_is_reproducible():
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b, \
            tempfile.TemporaryDirectory() as c:
        pa, _ = make_csv(a)
        pb, _ = make_csv(b)
        pc, _ = make_csv(c, seed=cfg.SEED + 1)
        assert sha256_of(pa) == sha256_of(pb), "один seed должен давать одинаковый файл"
        assert sha256_of(pa) != sha256_of(pc), "другой seed должен давать другой файл"


def test_batch_loading_matches_csv_totals():
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = make_csv(tmp)
        report = load_csv_to_db(path, Path(tmp) / "large.db", batch_size=BATCH)
        totals = csv_totals(path, n_rows=N, batch_size=BATCH)
        assert report["batches"] == 3 and report["rows_loaded"] == N
        assert report["sql"]["count"] == totals["rows"] == N
        assert report["sql"]["distinct_sale_id"] == N
        assert report["sql"]["paid_revenue"] == totals["paid_revenue"]
        assert (report["sql"]["date_min"], report["sql"]["date_max"]) == \
               (totals["date_min"], totals["date_max"])


def test_loader_never_touches_shop_db():
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = make_csv(tmp)
        try:
            load_csv_to_db(path, Path(tmp) / "shop.db", batch_size=BATCH)
        except ValueError:
            pass
        else:
            raise AssertionError("загрузка в файл с именем shop.db должна быть запрещена")
    shop = cfg.BASE_DIR.parent / "shop.db"
    if shop.exists():     # проект первых дней: файл не должен меняться
        before = hashlib.sha256(shop.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            path, _ = make_csv(tmp)
            load_csv_to_db(path, Path(tmp) / "large.db", batch_size=BATCH)
        assert hashlib.sha256(shop.read_bytes()).hexdigest() == before


def test_queries_file_is_parsed():
    q = parse_queries()
    for name in ("q1", "q2", "create_index", "drop_index", "count_q1", "count_q2"):
        assert name in q and q[name]["sql"], name
    assert ":q1_start" in q["q1"]["sql"] and ":q2_start" in q["q2"]["sql"]
    assert "--" not in q["q1"]["sql"], "комментарии не должны попадать в SQL"
    assert "CREATE INDEX idx_sales_status_date ON sales_large(status, date)" in q["create_index"]["sql"]


def test_index_changes_plan_but_not_results():
    q = parse_queries()
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = make_csv(tmp)
        db = Path(tmp) / "large.db"
        load_csv_to_db(path, db, batch_size=BATCH)
        con = connect(db)
        expected = csv_expected(path)

        before, plans_before = {}, {}
        for name in ("q1", "q2"):
            before[name] = con.execute(q[name]["sql"], PARAMS).fetchall()
            plans_before[name] = " | ".join(query_plan(con, q[name]["sql"]))
            assert [tuple(r) for r in before[name]] == expected[name], \
                f"{name}: результат SQL не совпал с расчётом по CSV"
            assert "SCAN" in plans_before[name] and "idx_" not in plans_before[name]

        con.execute(q["create_index"]["sql"])
        for name in ("q1", "q2"):
            after = con.execute(q[name]["sql"], PARAMS).fetchall()
            assert after == before[name], f"{name}: индекс изменил результат"
            plan = " | ".join(query_plan(con, q[name]["sql"]))
            assert "idx_sales_status_date" in plan, f"{name}: индекс не использован в плане"
            assert "SCAN sales_large" not in plan
        con.execute(q["drop_index"]["sql"])
        assert user_indexes(con) == []

        con.execute(q["create_covering_index"]["sql"])
        for name in ("q1", "q2"):
            assert con.execute(q[name]["sql"], PARAMS).fetchall() == before[name]
            assert "COVERING INDEX" in " | ".join(query_plan(con, q[name]["sql"]))
        con.close()


def test_second_query_is_more_selective_and_period_is_seven_days():
    q = parse_queries()
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = make_csv(tmp)
        db = Path(tmp) / "large.db"
        load_csv_to_db(path, db, batch_size=BATCH)
        con = connect(db)
        total = con.execute("SELECT COUNT(*) FROM sales_large").fetchone()[0]
        n1 = con.execute(q["count_q1"]["sql"], PARAMS).fetchone()[0]
        n2 = con.execute(q["count_q2"]["sql"], PARAMS).fetchone()[0]
        con.close()
    assert n2 / total < 0.10 < n1 / total, "второй запрос должен быть заметно селективнее первого"
    from datetime import date
    assert (date.fromisoformat(cfg.Q2_END) - date.fromisoformat(cfg.Q2_START)).days == 6


def test_saved_benchmark_files_are_consistent():
    runs_path = cfg.RESULTS_DIR / "benchmark_runs.csv"
    summary_path = cfg.RESULTS_DIR / "benchmark_summary.csv"
    if not runs_path.exists():
        return                                  # бенчмарк ещё не запускался
    runs = {}
    with open(runs_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            runs.setdefault((r["stage"], r["query"]), []).append(float(r["seconds"]))
    assert all(len(v) == cfg.REPEATS for v in runs.values()), "должно быть 5 измерений на каждую пару"
    assert {k[1] for k in runs} == {"q1", "q2"} and {"before", "index"} <= {k[0] for k in runs}
    with open(summary_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            median = statistics.median(runs[(r["stage"], r["query"])])
            assert abs(float(r["median_s"]) - median) < 1e-5, "медиана в summary не совпадает с запусками"
            assert r["result_equals_before"] == "True"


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
