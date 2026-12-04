"""Генератор 1 000 000 вымышленных продаж пакетами по 50 000 строк.

Запуск: python generate_million.py
Результат: data/sales_1m.csv и results/generation_report.json.

Один генератор np.random.default_rng(seed) используется последовательно:
сначала для заказов и каталога, затем по очереди для каждого пакета.
При одинаковых seed, числе строк и размере пакета файл всегда одинаковый.
Заголовок записывается только в первый пакет; sale_id уникален от 1 до N.
"""
import hashlib
import json

import numpy as np
import pandas as pd

import config as cfg

CATEGORIES = ["Электроника", "Книги", "Дом", "Спорт"]
PRODUCTS_PER_CATEGORY = 50
PRICE_RANGES = {"Электроника": (5_000, 60_000), "Книги": (500, 5_000),
                "Дом": (1_000, 30_000), "Спорт": (1_000, 25_000)}
MONTH_WEIGHTS = np.array([1.00, 0.95, 1.00, 1.00, 1.05, 1.00,
                          0.95, 1.00, 1.10, 1.15, 1.30, 1.50])
STATUSES = ["paid", "returned", "cancelled"]
STATUS_P = [0.90, 0.06, 0.04]
COLUMNS = ["sale_id", "order_id", "customer_id", "date", "product_id",
           "category", "quantity", "price", "status"]
FIRST_DATE, LAST_DATE = "2025-01-01", "2025-12-31"


def generate_csv(path, n_rows=cfg.N_ROWS, batch_size=cfg.BATCH_SIZE, seed=cfg.SEED):
    """Пишет CSV пакетами. Возвращает число записанных пакетов."""
    rng = np.random.default_rng(seed)
    n_orders = max(1, round(n_rows * cfg.ORDERS_RATIO))
    n_customers = max(1, round(n_rows * cfg.CUSTOMERS_RATIO))
    assert n_rows >= n_orders, "строк должно быть не меньше, чем заказов"

    # Каталог: у товара одна категория и одна цена
    n_products = len(CATEGORIES) * PRODUCTS_PER_CATEGORY
    catalog_category = np.repeat(CATEGORIES, PRODUCTS_PER_CATEGORY)
    low = np.repeat([PRICE_RANGES[c][0] for c in CATEGORIES], PRODUCTS_PER_CATEGORY)
    high = np.repeat([PRICE_RANGES[c][1] for c in CATEGORIES], PRODUCTS_PER_CATEGORY)
    catalog_price = rng.integers(low, high, endpoint=True)
    weights = np.empty(n_products)
    weights[rng.permutation(n_products)] = 1 / np.arange(1, n_products + 1) ** 0.7
    weights /= weights.sum()

    # Заказы: у заказа один клиент и одна дата (небольшие массивы, хранятся целиком)
    days = pd.date_range(FIRST_DATE, LAST_DATE)
    day_w = MONTH_WEIGHTS[days.month.to_numpy() - 1]
    order_customer = rng.integers(1, n_customers + 1, n_orders)
    order_day = rng.choice(len(days), n_orders, p=day_w / day_w.sum())
    date_text = np.array(days.strftime("%Y-%m-%d"))

    # Какой заказ у каждой строки: каждый заказ минимум один раз, порядок перемешан
    extra = rng.integers(1, n_orders + 1, n_rows - n_orders)
    row_order = rng.permutation(np.concatenate([np.arange(1, n_orders + 1), extra]))

    path.parent.mkdir(parents=True, exist_ok=True)
    batches = 0
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for start in range(0, n_rows, batch_size):
            size = min(batch_size, n_rows - start)
            ro = row_order[start:start + size]
            product = rng.choice(n_products, size, p=weights)
            batch = pd.DataFrame({
                "sale_id": np.arange(start + 1, start + size + 1),
                "order_id": ro,
                "customer_id": order_customer[ro - 1],
                "date": date_text[order_day[ro - 1]],
                "product_id": product + 1,
                "category": catalog_category[product],
                "quantity": rng.integers(1, 6, size),
                "price": catalog_price[product],
                "status": rng.choice(STATUSES, size, p=STATUS_P),
            })[COLUMNS]
            batch.to_csv(f, index=False, header=(start == 0), lineterminator="\n")
            batches += 1
    return batches


def csv_totals(path, n_rows=cfg.N_ROWS, batch_size=cfg.BATCH_SIZE):
    """Проверка CSV без загрузки целиком: строки, уникальность sale_id, даты, выручка."""
    seen = np.zeros(n_rows + 1, dtype=bool)
    rows = dup = out_of_range = nulls = 0
    paid_revenue = 0
    status_counts, date_min, date_max = {}, None, None
    header_ok = True
    for chunk in pd.read_csv(path, chunksize=batch_size):
        header_ok &= list(chunk.columns) == COLUMNS
        rows += len(chunk)
        nulls += int(chunk.isna().sum().sum())
        ids = chunk["sale_id"].to_numpy()
        in_range = (ids >= 1) & (ids <= n_rows)
        out_of_range += int((~in_range).sum())
        ids = ids[in_range]
        dup += int(seen[ids].sum()) + (len(ids) - len(np.unique(ids)))
        seen[ids] = True
        paid = chunk[chunk["status"] == "paid"]
        paid_revenue += int((paid["price"].astype("int64") * paid["quantity"].astype("int64")).sum())
        for k, v in chunk["status"].value_counts().items():
            status_counts[k] = status_counts.get(k, 0) + int(v)
        lo, hi = chunk["date"].min(), chunk["date"].max()
        date_min = lo if date_min is None or lo < date_min else date_min
        date_max = hi if date_max is None or hi > date_max else date_max
    return {
        "rows": rows,
        "sale_id_unique_1_to_n": bool(rows == n_rows and dup == 0 and out_of_range == 0
                                      and seen[1:].all()),
        "duplicate_sale_ids": dup,
        "sale_id_out_of_range": out_of_range,
        "nulls": nulls,
        "header_ok_in_every_batch": bool(header_ok),
        "date_min": date_min,
        "date_max": date_max,
        "dates_in_expected_range": bool(date_min >= FIRST_DATE and date_max <= LAST_DATE),
        "status_counts": dict(sorted(status_counts.items())),
        "paid_revenue": paid_revenue,
    }


def count_header_lines(path):
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if line.startswith("sale_id,"))


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main():
    if cfg.SEED == 42:
        print("Внимание: используется seed 42 из стартового кода дня 6. "
              "Укажите свой seed в day06/config.py.")
    batches = generate_csv(cfg.CSV_PATH)
    totals = csv_totals(cfg.CSV_PATH)
    headers = count_header_lines(cfg.CSV_PATH)
    assert totals["rows"] == cfg.N_ROWS, "число строк не равно 1 000 000"
    assert totals["sale_id_unique_1_to_n"], "sale_id не уникален или вне диапазона"
    assert totals["dates_in_expected_range"] and totals["nulls"] == 0
    assert headers == 1, "заголовок должен быть только в первом пакете"

    report = {
        "seed": cfg.SEED, "n_rows": cfg.N_ROWS, "batch_size": cfg.BATCH_SIZE,
        "batches": batches, "header_lines_in_file": headers,
        "csv_size_bytes": cfg.CSV_PATH.stat().st_size,
        "csv_sha256": sha256_of(cfg.CSV_PATH), **totals,
    }
    cfg.RESULTS_DIR.mkdir(exist_ok=True)
    with open(cfg.RESULTS_DIR / "generation_report.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"seed {cfg.SEED}: {totals['rows']} строк, {batches} пакетов по {cfg.BATCH_SIZE}")
    print(f"sale_id уникален и лежит в 1..{cfg.N_ROWS}: {totals['sale_id_unique_1_to_n']}")
    print(f"даты: {totals['date_min']} .. {totals['date_max']}, статусы: {totals['status_counts']}")
    print(f"размер CSV: {report['csv_size_bytes'] / 1e6:.1f} МБ, sha256: {report['csv_sha256'][:16]}")


if __name__ == "__main__":
    main()
