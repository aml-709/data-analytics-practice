"""Вносит воспроизводимые повреждения в копию данных дня 6.

Запуск: python corrupt_sales.py
Исходный day06/data/sales_100k.csv не изменяется. Результат:
  data/sales_corrupted.csv       - повреждённый CSV (вход для очистки)
  data/corruption_manifest.json  - «ответы»: какие sale_id были повреждены и как
                                   (используется только в тестах и сверке).
"""
import hashlib
import json

import numpy as np
import pandas as pd

from config import COLUMNS, CORRUPTED_PATH, MANIFEST_PATH, ORIGINAL_PATH, SEED

# Доля исходных строк на каждый тип повреждения (типы не пересекаются по строкам)
RATES = {
    # исправимые: очистка приводит значение к норме, строка попадает в чистые
    "status_normalized": 0.012,        # " PAID", "Paid", "paid "
    "category_normalized": 0.010,      # " Дом ", "дом"
    "price_comma": 0.010,              # "12345,00"
    "date_dotted": 0.010,              # "15.03.2025"
    # неисправимые: строка уходит в карантин
    "missing_value": 0.008,            # пустое поле (одно из обязательных)
    "missing_sale_id": 0.003,
    "invalid_date": 0.004,             # "31.02.2025", "вчера", ...
    "negative_price": 0.004,
    "non_positive_quantity": 0.004,    # 0, -1, -3
    "invalid_quantity": 0.003,         # "три", "n/a", "2.5"
    "unknown_status": 0.004,           # "refunded", "unknown", ...
    "price_differs_from_catalog": 0.004,   # СОБСТВЕННЫЙ ТИП: цена умножена на 1000
    # дубли
    "duplicate": 0.010,                # точные копии строк с тем же sale_id
}
OUTCOME = {k: "clean" for k in
           ["status_normalized", "category_normalized", "price_comma", "date_dotted"]}
OUTCOME.update({k: "quarantine" for k in
                ["missing_value", "missing_sale_id", "invalid_date", "negative_price",
                 "non_positive_quantity", "invalid_quantity", "unknown_status",
                 "price_differs_from_catalog"]})
OUTCOME["duplicate"] = "duplicate"

MESSY_HEADER = [" Sale_ID", "ORDER_ID", "customer_id ", "Date", "product_id",
                " Category", "Quantity", "PRICE ", "Status"]
REQUIRED_FIELDS = ["order_id", "customer_id", "date", "product_id",
                   "category", "quantity", "price", "status"]


def sha256_of(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_corrupted(seed=SEED, src=ORIGINAL_PATH):
    """Возвращает (DataFrame из строк, manifest). Один seed - один результат."""
    rng = np.random.default_rng(seed)
    orig = pd.read_csv(src, dtype=str, keep_default_na=False, encoding="utf-8")
    n = len(orig)
    cols = {c: orig[c].to_numpy(dtype=object).copy() for c in COLUMNS}
    sale_ids = orig["sale_id"].astype(int).to_numpy()

    # Непересекающиеся наборы строк под каждый тип
    perm = rng.permutation(n)
    counts = {k: int(round(r * n)) for k, r in RATES.items()}
    chosen, pos = {}, 0
    for kind, count in counts.items():
        chosen[kind] = perm[pos:pos + count]
        pos += count

    reason_ids = {kind: {} for kind in RATES}

    def record(kind, reason, idx):
        reason_ids[kind].setdefault(reason, []).extend(int(sale_ids[i]) for i in idx)

    # --- исправимые ---
    funcs = [str.upper, str.capitalize, lambda s: " " + s, lambda s: s + " ",
             lambda s: " " + s.upper() + " "]
    idx = chosen["status_normalized"]
    for i, v in zip(idx, rng.integers(0, len(funcs), len(idx))):
        cols["status"][i] = funcs[v](cols["status"][i])
    record("status_normalized", "status_normalized", idx)

    funcs = [lambda s: " " + s, lambda s: s + " ", lambda s: " " + s + " ", str.lower]
    idx = chosen["category_normalized"]
    for i, v in zip(idx, rng.integers(0, len(funcs), len(idx))):
        cols["category"][i] = funcs[v](cols["category"][i])
    record("category_normalized", "category_normalized", idx)

    idx = chosen["price_comma"]
    for i in idx:
        cols["price"][i] = cols["price"][i] + ",00"
    record("price_comma", "price_comma", idx)

    idx = chosen["date_dotted"]
    for i in idx:
        y, m, d = cols["date"][i].split("-")
        cols["date"][i] = f"{d}.{m}.{y}"
    record("date_dotted", "date_dotted", idx)

    # --- неисправимые ---
    idx = chosen["missing_value"]
    fields = rng.integers(0, len(REQUIRED_FIELDS), len(idx))
    blanks = rng.integers(0, 2, len(idx))
    for i, f, b in zip(idx, fields, blanks):
        cols[REQUIRED_FIELDS[f]][i] = "" if b == 0 else "  "
        record("missing_value", f"missing_{REQUIRED_FIELDS[f]}", [i])

    idx = chosen["missing_sale_id"]
    for i in idx:
        cols["sale_id"][i] = ""
    record("missing_sale_id", "missing_sale_id", idx)

    bad_dates = np.array(["31.02.2025", "2025-13-45", "вчера", "00.00.0000",
                          "2025/03/15", "15 марта 2025"], dtype=object)
    idx = chosen["invalid_date"]
    for i, v in zip(idx, rng.integers(0, len(bad_dates), len(idx))):
        cols["date"][i] = bad_dates[v]
    record("invalid_date", "invalid_date", idx)

    idx = chosen["negative_price"]
    for i in idx:
        cols["price"][i] = "-" + cols["price"][i]
    record("negative_price", "negative_price", idx)

    bad_qty = np.array(["0", "-1", "-3"], dtype=object)
    idx = chosen["non_positive_quantity"]
    for i, v in zip(idx, rng.integers(0, len(bad_qty), len(idx))):
        cols["quantity"][i] = bad_qty[v]
    record("non_positive_quantity", "non_positive_quantity", idx)

    bad_qty = np.array(["три", "n/a", "2.5", "abc"], dtype=object)
    idx = chosen["invalid_quantity"]
    for i, v in zip(idx, rng.integers(0, len(bad_qty), len(idx))):
        cols["quantity"][i] = bad_qty[v]
    record("invalid_quantity", "invalid_quantity", idx)

    bad_status = np.array(["refunded", "unknown", "оплачено", "pending", "paid?"], dtype=object)
    idx = chosen["unknown_status"]
    for i, v in zip(idx, rng.integers(0, len(bad_status), len(idx))):
        cols["status"][i] = bad_status[v]
    record("unknown_status", "unknown_status", idx)

    # Собственный тип: ошибка единиц измерения, цена в 1000 раз больше цены товара
    idx = chosen["price_differs_from_catalog"]
    for i in idx:
        cols["price"][i] = str(int(cols["price"][i]) * 1000)
    record("price_differs_from_catalog", "price_differs_from_catalog", idx)

    # --- дубли: точные копии нетронутых строк, вставляются в случайные места ---
    idx = chosen["duplicate"]
    record("duplicate", "duplicate_sale_id", idx)
    keys = np.concatenate([np.arange(n, dtype=float), rng.uniform(0, n, len(idx))])
    order = np.argsort(keys, kind="stable")
    full = {c: np.concatenate([cols[c], cols[c][idx]])[order] for c in COLUMNS}
    df = pd.DataFrame(full, columns=COLUMNS)

    affected = sum(counts.values())
    manifest = {
        "seed": int(seed),
        "source_file": src.name,
        "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
        "source_rows": n,
        "output_rows": len(df),
        "affected_rows": affected,
        "affected_share": round(affected / n, 4),
        "types": {
            kind: {
                "outcome": OUTCOME[kind],
                "count": counts[kind],
                "reason_ids": {r: sorted(ids) for r, ids in sorted(reason_ids[kind].items())},
            }
            for kind in RATES
        },
    }
    return df, manifest


def write_files(df, manifest, csv_path=CORRUPTED_PATH, manifest_path=MANIFEST_PATH):
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv_path, index=False, header=MESSY_HEADER, encoding="utf-8", lineterminator="\n")
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
        f.write("\n")


def main():
    if SEED == 42:
        print("Внимание: используется seed 42 из стартового кода дня 6. "
              "Укажите свой seed в day06/config.py.")
    if CORRUPTED_PATH.resolve() == ORIGINAL_PATH.resolve():
        raise SystemExit("Нельзя перезаписывать исходный файл.")
    before = hashlib.sha256(ORIGINAL_PATH.read_bytes()).hexdigest()
    df, manifest = build_corrupted()
    write_files(df, manifest)
    assert hashlib.sha256(ORIGINAL_PATH.read_bytes()).hexdigest() == before

    print(f"seed: {SEED}")
    print(f"исходных строк: {manifest['source_rows']}, в повреждённом файле: {manifest['output_rows']}")
    print(f"затронуто строк: {manifest['affected_rows']} ({manifest['affected_share'] * 100:.1f}%)")
    for kind, info in manifest["types"].items():
        print(f"  {kind:28s} {info['count']:5d}  -> {info['outcome']}")
    print("Исходный файл не изменён:", ORIGINAL_PATH)


if __name__ == "__main__":
    main()
