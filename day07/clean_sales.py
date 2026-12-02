"""Автоматическая очистка повреждённого CSV с продажами.

Запуск: python clean_sales.py [--src data/sales_corrupted.csv] [--out-dir data/clean]

Каждая входная строка получает ровно один исход:
  clean       - принята (возможно, после явного исправления формата);
  duplicate   - повтор уже принятого sale_id (удалён, записан в duplicates.csv);
  quarantine  - недостоверна, не исправляется, записана в quarantine.csv с причиной.
Сырой файл никогда не изменяется. Значения не заполняются наугад.
Результат детерминирован: повторная обработка того же входа даёт те же файлы.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from config import ALLOWED_CATEGORIES, ALLOWED_STATUSES, CLEAN_DIR, COLUMNS, CORRUPTED_PATH

RULES_VERSION = "1.0"
MIN_REF_ROWS = 5          # минимум строк товара для эталонной цены
MIN_REF_SHARE = 0.5       # доля строк с самой частой ценой товара
MIN_YEAR, MAX_YEAR = 2000, 2100

OUTPUT_FILES = ("sales.csv", "quarantine.csv", "duplicates.csv", "cleaning_report.json")


def sha256_of(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fmt_price(value):
    """Цена без лишних нулей: 12345.0 -> '12345', 12.5 -> '12.5'."""
    text = f"{value:.2f}"
    if text.endswith(".00"):
        return text[:-3]
    return text[:-1] if text.endswith("0") else text


def _bool(series):
    return series.fillna(False).astype(bool)


def clean_dataframe(raw):
    """Основная логика. raw - DataFrame из строк с нормализованными именами столбцов."""
    n = len(raw)
    S = {c: raw[c].str.strip() for c in COLUMNS}   # значения без пробелов по краям
    R = {}                                         # причина -> булева маска (по порядку важности)

    def add(label, mask):
        R[label] = _bool(mask)

    parsed = {}   # разобранные значения

    for col in COLUMNS:
        s = S[col]
        blank = s.eq("")
        if col in ("sale_id", "order_id", "customer_id", "product_id"):
            ok = _bool(s.str.fullmatch(r"[1-9]\d*"))
            add(f"missing_{col}", blank)
            add(f"invalid_{col}", ~blank & ~ok)
            parsed[col] = ok
        elif col == "date":
            iso = _bool(s.str.fullmatch(r"\d{4}-\d{2}-\d{2}"))
            dot = _bool(s.str.fullmatch(r"\d{2}\.\d{2}\.\d{4}"))
            p_iso = pd.to_datetime(s.where(iso), format="%Y-%m-%d", errors="coerce")
            p_dot = pd.to_datetime(s.where(dot), format="%d.%m.%Y", errors="coerce")
            date = p_iso.fillna(p_dot)
            in_range = date.dt.year.between(MIN_YEAR, MAX_YEAR)
            add("missing_date", blank)
            add("invalid_date", ~blank & date.isna())
            add("date_out_of_range", date.notna() & ~_bool(in_range))
            parsed["date"] = date
            parsed["date_dotted"] = dot & p_dot.notna()
        elif col == "category":
            canon_map = {c.lower(): c for c in ALLOWED_CATEGORIES}
            canon = s.str.lower().map(canon_map)
            add("missing_category", blank)
            add("unknown_category", ~blank & canon.isna())
            parsed["category"] = canon
        elif col == "quantity":
            digits = _bool(s.str.fullmatch(r"\d+"))
            negative = _bool(s.str.fullmatch(r"-\d+"))
            num = pd.to_numeric(s.where(digits), errors="coerce")
            add("missing_quantity", blank)
            add("non_positive_quantity", (digits & num.eq(0)) | negative)
            add("invalid_quantity", ~blank & ~digits & ~negative)
            parsed["quantity"] = num
        elif col == "price":
            plain = _bool(s.str.fullmatch(r"\d+(\.\d{1,2})?"))
            comma = _bool(s.str.fullmatch(r"\d+,\d{1,2}"))
            negative = _bool(s.str.fullmatch(r"-\d+([.,]\d{1,2})?"))
            valid_fmt = plain | comma
            num = pd.to_numeric(s.where(valid_fmt).str.replace(",", ".", regex=False),
                                errors="coerce")
            add("missing_price", blank)
            add("negative_price", negative)
            add("invalid_price", ~blank & ~valid_fmt & ~negative)
            parsed["price"] = num
            parsed["price_comma"] = comma
        elif col == "status":
            norm = s.str.lower()
            add("missing_status", blank)
            add("unknown_status", ~blank & ~norm.isin(ALLOWED_STATUSES))
            parsed["status"] = norm

    # Смысловое правило: цена товара должна совпадать с эталонной ценой каталога.
    # Эталон - самая частая цена товара среди строк без других проблем.
    base_bad = pd.DataFrame(R).any(axis=1)
    ref_src = pd.DataFrame({"pid": S["product_id"][~base_bad],
                            "price": parsed["price"][~base_bad]})
    counts = ref_src.groupby(["pid", "price"]).size().rename("n").reset_index()
    total = counts.groupby("pid")["n"].sum().rename("total")
    best = (counts.sort_values(["pid", "n", "price"], ascending=[True, False, True])
            .drop_duplicates("pid").set_index("pid").join(total))
    best = best[(best["total"] >= MIN_REF_ROWS) & (best["n"] / best["total"] >= MIN_REF_SHARE)]
    ref_price = S["product_id"].map(best["price"])
    add("price_differs_from_catalog",
        parsed["price"].notna() & parsed["product_id"] & ref_price.notna()
        & (parsed["price"] != ref_price))

    # ---- исход каждой строки ----
    mat = pd.DataFrame(R)
    any_bad = mat.any(axis=1)
    primary = pd.Series(np.where(any_bad, mat.astype(int).idxmax(axis=1), ""), index=raw.index)
    all_reasons = pd.Series("", index=raw.index, dtype=object)
    labels = np.array(mat.columns)
    for i in raw.index[any_bad]:
        all_reasons[i] = ";".join(labels[mat.loc[i].to_numpy()])

    valid = ~any_bad
    sid = S["sale_id"]
    dup = valid & _bool(sid.where(valid).duplicated(keep="first"))
    kept = valid & ~dup

    # ---- нормализованные значения ----
    price_str = parsed["price"].map(lambda p: fmt_price(p) if pd.notna(p) else "")
    N = pd.DataFrame({
        "sale_id": sid,
        "order_id": S["order_id"],
        "customer_id": S["customer_id"],
        "date": parsed["date"].dt.strftime("%Y-%m-%d"),
        "product_id": S["product_id"],
        "category": parsed["category"],
        "quantity": parsed["quantity"].astype("Int64").astype("string"),
        "price": price_str,
        "status": parsed["status"],
    })[COLUMNS]

    # ---- дубли: совпадает ли содержимое с принятой строкой ----
    key = N[COLUMNS[0]].fillna("").astype(str)
    for c in COLUMNS[1:]:
        key = key + "|" + N[c].fillna("").astype(str)
    first_pos = pd.Series(kept.index[kept], index=sid[kept])
    dup_of = sid[dup].map(first_pos)
    differs = key[dup].to_numpy() != key[dup_of.to_numpy()].to_numpy()

    clean = N[kept].copy()
    duplicates = pd.DataFrame({
        "input_row": dup[dup].index + 1,
        "sale_id": sid[dup].to_numpy(),
        "duplicate_of_input_row": dup_of.to_numpy() + 1,
        "content_differs": differs,
    })
    quarantine = raw[any_bad].copy()
    quarantine.insert(0, "all_reasons", all_reasons[any_bad])
    quarantine.insert(0, "primary_reason", primary[any_bad])
    quarantine.insert(0, "input_row", quarantine.index + 1)

    # ---- исправления, применённые к принятым строкам ----
    other_cols = [c for c in COLUMNS if c not in ("status", "category")]
    ws_other = np.zeros(n, dtype=bool)
    for c in other_cols:
        ws_other |= (raw[c] != S[c]).to_numpy()
    corrections = {
        "status_normalized": int((raw["status"] != parsed["status"])[kept].sum()),
        "category_normalized": int((raw["category"] != parsed["category"])[kept].sum()),
        "price_comma_converted": int(parsed["price_comma"][kept].sum()),
        "date_dotted_converted": int(parsed["date_dotted"][kept].sum()),
        "whitespace_trimmed_other_fields": int(ws_other[kept.to_numpy()].sum()),
    }

    by_primary = quarantine["primary_reason"].value_counts()
    by_primary = {k: int(v) for k, v in sorted(by_primary.items(), key=lambda kv: (-kv[1], kv[0]))}
    by_any = {k: int(v) for k, v in sorted(mat.sum().items(), key=lambda kv: (-kv[1], kv[0])) if v}

    assert len(clean) + len(duplicates) + len(quarantine) == n, "нарушен баланс строк"
    stats = {
        "input_rows": n,
        "outcomes": {"clean": len(clean), "duplicates": len(duplicates),
                     "quarantine": len(quarantine)},
        "quarantine_by_primary_reason": by_primary,
        "quarantine_by_any_reason": by_any,
        "quarantine_rows_with_several_reasons": int((mat.sum(axis=1) > 1).sum()),
        "duplicates_with_different_content": int(differs.sum()),
        "corrections_applied_to_clean_rows": corrections,
    }
    return clean, quarantine, duplicates, stats


def clean_file(src, out_dir=CLEAN_DIR):
    """Читает src, пишет результаты в out_dir, возвращает отчёт (dict)."""
    src, out_dir = Path(src), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = [(out_dir / name).resolve() for name in OUTPUT_FILES]
    if src.resolve() in targets:
        raise ValueError("Выходной файл совпадает с исходным: сырьё перезаписывать нельзя.")

    raw = pd.read_csv(src, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    original_columns = list(raw.columns)
    raw.columns = raw.columns.str.strip().str.lower()
    missing = [c for c in COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"В файле нет обязательных столбцов: {missing}")
    raw = raw[COLUMNS]
    header_fixed = original_columns != COLUMNS

    clean, quarantine, duplicates, stats = clean_dataframe(raw)
    stats["corrections_applied_to_clean_rows"]["header_normalized"] = int(header_fixed)

    n = stats["input_rows"]
    report = {
        "rules_version": RULES_VERSION,
        "source_file": src.name,
        "source_sha256": sha256_of(src),
        **stats,
        "balance": {
            "input": n,
            "clean_plus_duplicates_plus_quarantine": n,
            "ok": True,
        },
        "quarantine_share": round(stats["outcomes"]["quarantine"] / n, 6) if n else 0.0,
        "duplicates_share": round(stats["outcomes"]["duplicates"] / n, 6) if n else 0.0,
        "clean_share": round(stats["outcomes"]["clean"] / n, 6) if n else 0.0,
    }

    csv_opts = dict(index=False, encoding="utf-8", lineterminator="\n")
    clean.to_csv(out_dir / "sales.csv", **csv_opts)
    quarantine.to_csv(out_dir / "quarantine.csv", **csv_opts)
    duplicates.to_csv(out_dir / "duplicates.csv", **csv_opts)
    with open(out_dir / "cleaning_report.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--src", default=str(CORRUPTED_PATH))
    parser.add_argument("--out-dir", default=str(CLEAN_DIR))
    args = parser.parse_args()
    if not Path(args.src).exists():
        raise SystemExit(f"Нет входного файла {args.src}. Сначала выполните: python corrupt_sales.py")

    before = sha256_of(args.src)
    report = clean_file(args.src, args.out_dir)
    assert sha256_of(args.src) == before, "сырой файл был изменён!"

    o = report["outcomes"]
    print(f"Вход: {report['input_rows']}")
    print(f"  принято (clean):   {o['clean']}")
    print(f"  дубли:             {o['duplicates']}")
    print(f"  карантин:          {o['quarantine']} ({report['quarantine_share'] * 100:.2f}%)")
    print("Баланс: вход = clean + дубли + карантин ->", report["balance"]["ok"])
    print("Причины карантина:")
    for reason, count in report["quarantine_by_primary_reason"].items():
        print(f"  {reason:28s} {count}")
    print("Исправления в принятых строках:", report["corrections_applied_to_clean_rows"])
    print("Файлы записаны в", args.out_dir)


if __name__ == "__main__":
    main()
