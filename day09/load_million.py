"""Пакетная загрузка CSV в отдельную SQLite-базу с контролем итогов.

Запуск: python load_million.py
База data/shop_large.db создаётся заново; shop.db первых дней не затрагивается.
"""
import json
import sqlite3
import time

import pandas as pd

import config as cfg
from generate_million import csv_totals

SCHEMA = """
CREATE TABLE sales_large (
    sale_id     INTEGER PRIMARY KEY,
    order_id    INTEGER NOT NULL,
    customer_id INTEGER NOT NULL,
    date        TEXT    NOT NULL,
    product_id  INTEGER NOT NULL,
    category    TEXT    NOT NULL,
    quantity    INTEGER NOT NULL,
    price       INTEGER NOT NULL,
    status      TEXT    NOT NULL
)"""

PAID_REVENUE_SQL = "SELECT COALESCE(SUM(price * quantity), 0) FROM sales_large WHERE status = 'paid'"


def load_csv_to_db(csv_path, db_path, batch_size=cfg.BATCH_SIZE):
    """Загружает пакетами, после каждого пакета сверяет COUNT. Возвращает отчёт."""
    if db_path.name == "shop.db":
        raise ValueError("shop.db первых дней трогать нельзя")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-journal", "-wal", "-shm"):
        p = db_path.with_name(db_path.name + suffix)
        if p.exists():
            p.unlink()

    started = time.perf_counter()
    loaded, batches = 0, 0
    con = sqlite3.connect(db_path)
    try:
        con.execute(SCHEMA)
        for chunk in pd.read_csv(csv_path, chunksize=batch_size):
            chunk.to_sql("sales_large", con, if_exists="append", index=False)
            loaded += len(chunk)
            batches += 1
            in_db = con.execute("SELECT COUNT(*) FROM sales_large").fetchone()[0]
            assert in_db == loaded, f"после пакета {batches}: в базе {in_db}, прочитано {loaded}"
        con.commit()
        elapsed = time.perf_counter() - started
        sql = {
            "count": con.execute("SELECT COUNT(*) FROM sales_large").fetchone()[0],
            "distinct_sale_id": con.execute("SELECT COUNT(DISTINCT sale_id) FROM sales_large").fetchone()[0],
            "paid_revenue": con.execute(PAID_REVENUE_SQL).fetchone()[0],
            "date_min": con.execute("SELECT MIN(date) FROM sales_large").fetchone()[0],
            "date_max": con.execute("SELECT MAX(date) FROM sales_large").fetchone()[0],
        }
    finally:
        con.close()
    return {"batches": batches, "rows_loaded": loaded, "load_seconds": round(elapsed, 2),
            "db_size_bytes": db_path.stat().st_size, "sql": sql}


def main():
    if not cfg.CSV_PATH.exists():
        raise SystemExit("Нет CSV. Сначала выполните: python generate_million.py")
    report = load_csv_to_db(cfg.CSV_PATH, cfg.DB_PATH)

    csv = csv_totals(cfg.CSV_PATH)       # независимый подсчёт по CSV
    sql = report["sql"]
    checks = {
        "count_csv_equals_sql": csv["rows"] == sql["count"],
        "distinct_sale_id_equals_count": sql["distinct_sale_id"] == sql["count"],
        "paid_revenue_csv_equals_sql": csv["paid_revenue"] == sql["paid_revenue"],
        "date_range_csv_equals_sql": (csv["date_min"], csv["date_max"]) == (sql["date_min"], sql["date_max"]),
        "count_is_n_rows": sql["count"] == cfg.N_ROWS,
    }
    report["csv"] = {"rows": csv["rows"], "paid_revenue": csv["paid_revenue"],
                     "date_min": csv["date_min"], "date_max": csv["date_max"]}
    report["checks"] = checks
    cfg.RESULTS_DIR.mkdir(exist_ok=True)
    with open(cfg.RESULTS_DIR / "load_report.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"Загружено {report['rows_loaded']} строк пакетами ({report['batches']} шт.) "
          f"за {report['load_seconds']} с; размер базы {report['db_size_bytes'] / 1e6:.1f} МБ")
    print(f"COUNT: CSV {csv['rows']} | SQL {sql['count']}")
    print(f"Выручка paid: CSV {csv['paid_revenue']:,} | SQL {sql['paid_revenue']:,}".replace(",", " "))
    for name, ok in checks.items():
        print("  OK  " if ok else "  FAIL", name)
    assert all(checks.values()), "контрольные итоги CSV и SQL не совпали"


if __name__ == "__main__":
    main()
