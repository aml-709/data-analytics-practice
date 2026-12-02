"""Сверка выручки: исходные данные дня 6 и очищенный набор.

Запуск: python reconcile_revenue.py
Результат: reports/revenue_reconciliation.json и .md

Очищенная сумма не является «истинной» выручкой: это сумма принятых строк.
Расхождение с исходной выручкой полностью объясняется строками карантина,
по которым мы не знаем достоверные значения.
"""
import json

import pandas as pd

from config import CLEAN_DIR, ORIGINAL_PATH, REPORTS_DIR


def paid_revenue(df):
    price = pd.to_numeric(df["price"])
    qty = pd.to_numeric(df["quantity"])
    return (price * qty).where(df["status"].eq("paid"), 0)


def reconcile(original_path=ORIGINAL_PATH, clean_dir=CLEAN_DIR):
    orig = pd.read_csv(original_path, dtype={"status": str})
    orig["revenue"] = paid_revenue(orig)
    clean = pd.read_csv(clean_dir / "sales.csv", dtype={"status": str})
    clean["revenue"] = paid_revenue(clean)
    quarantine = pd.read_csv(clean_dir / "quarantine.csv", dtype=str, keep_default_na=False)
    duplicates = pd.read_csv(clean_dir / "duplicates.csv")

    orig_total = int(round(orig["revenue"].sum()))
    clean_total = int(round(clean["revenue"].sum()))
    diff = orig_total - clean_total

    # Строки, которых нет в очищенном наборе
    clean_ids = set(clean["sale_id"])
    lost = orig[~orig["sale_id"].isin(clean_ids)].copy()

    # Причина по sale_id из карантина (у строк без sale_id связи с исходником нет)
    q = quarantine[quarantine["sale_id"].str.fullmatch(r"[1-9]\d*")].copy()
    q["sale_id"] = q["sale_id"].astype(int)
    reason_by_id = dict(zip(q["sale_id"], q["primary_reason"]))
    no_id_reason = "missing_sale_id (связь по sale_id невозможна)"
    lost["reason"] = lost["sale_id"].map(reason_by_id).fillna(no_id_reason)

    by_reason = (lost.groupby("reason")
                 .agg(rows=("sale_id", "size"),
                      paid_rows=("revenue", lambda s: int((s > 0).sum())),
                      lost_revenue=("revenue", "sum"))
                 .sort_values("lost_revenue", ascending=False))
    explained = int(round(by_reason["lost_revenue"].sum()))
    unexplained = diff - explained

    # Значения принятых строк не отличаются от исходных
    merged = clean.merge(orig, on="sale_id", suffixes=("_clean", "_orig"), how="left")
    changed = int(((merged["price_clean"] != merged["price_orig"])
                   | (merged["quantity_clean"] != merged["quantity_orig"])
                   | (merged["status_clean"] != merged["status_orig"])).sum())
    not_in_original = int(merged["price_orig"].isna().sum())

    # Сколько выручки добавили бы дубли, если бы их не удалили
    dup_revenue = int(orig[orig["sale_id"].isin(set(duplicates["sale_id"]))]["revenue"].sum())

    report = {
        "original_paid_revenue": orig_total,
        "clean_paid_revenue": clean_total,
        "difference": diff,
        "difference_percent": round(diff / orig_total * 100, 3) if orig_total else 0.0,
        "explained_by_quarantine": explained,
        "unexplained": unexplained,
        "lost_by_reason": {
            reason: {"rows": int(r.rows), "paid_rows": int(r.paid_rows),
                     "lost_revenue": int(round(r.lost_revenue))}
            for reason, r in by_reason.iterrows()
        },
        "lost_rows_total": int(len(lost)),
        "duplicates_paid_revenue_not_double_counted": dup_revenue,
        "clean_rows_with_values_different_from_original": changed,
        "clean_rows_not_found_in_original": not_in_original,
    }
    return report


def to_markdown(r):
    def n(v):
        return f"{v:,}".replace(",", " ")

    lines = [
        "# Сверка выручки до порчи данных и после очистки",
        "",
        "Выручка = цена × количество, только оплаченные (`paid`) позиции.",
        "",
        "| Показатель | Значение, тенге |",
        "|------------|-----------------|",
        f"| Исходная выручка (день 6, до внесения ошибок) | {n(r['original_paid_revenue'])} |",
        f"| Выручка по очищенному набору | {n(r['clean_paid_revenue'])} |",
        f"| Расхождение | {n(r['difference'])} ({r['difference_percent']}%) |",
        f"| Объяснено строками карантина | {n(r['explained_by_quarantine'])} |",
        f"| Необъяснённый остаток | {n(r['unexplained'])} |",
        "",
        "## Потери по причинам",
        "",
        "| Причина | Строк потеряно | из них оплаченных | Потеря выручки, тенге |",
        "|---------|----------------|-------------------|-----------------------|",
    ]
    for reason, v in r["lost_by_reason"].items():
        lines.append(f"| {reason} | {v['rows']} | {v['paid_rows']} | {n(v['lost_revenue'])} |")
    lines += [
        "",
        "## Как читать результат",
        f"- Очищенная сумма **не является «истинной» выручкой**. Это сумма принятых строк. "
        f"{r['lost_rows_total']} строк отправлены в карантин, потому что их значения недостоверны, "
        "а восстанавливать их наугад нельзя. Часть этих строк могла быть настоящими оплаченными продажами.",
        f"- Дубли не уменьшают выручку: удаление {n(r['duplicates_paid_revenue_not_double_counted'])} "
        "тенге дублирующих продаж только убрало двойной учёт.",
        f"- Исправления формата (регистр, пробелы, запятая в цене, формат даты) не меняют значений: "
        f"принятых строк с отличием от исходника: {r['clean_rows_with_values_different_from_original']}.",
        "- Сверка возможна только в учебном примере, где известен исходный чистый файл. "
        "В реальной работе исходная сумма неизвестна, поэтому нужно показывать потери в карантине.",
        "",
    ]
    return "\n".join(lines)


def main():
    report = reconcile()
    REPORTS_DIR.mkdir(exist_ok=True)
    with open(REPORTS_DIR / "revenue_reconciliation.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(REPORTS_DIR / "revenue_reconciliation.md", "w", encoding="utf-8", newline="\n") as f:
        f.write(to_markdown(report))
    print(to_markdown(report))
    assert report["unexplained"] == 0, "расхождение выручки не объяснено карантином"
    assert report["clean_rows_with_values_different_from_original"] == 0
    assert report["clean_rows_not_found_in_original"] == 0


if __name__ == "__main__":
    main()
