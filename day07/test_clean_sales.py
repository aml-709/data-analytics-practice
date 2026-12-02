"""Тесты конвейера очистки.

Запуск: python test_clean_sales.py   (или: python -m pytest test_clean_sales.py)
Тесты сами создают временные папки и не меняют файлы проекта.
"""
import hashlib
import json
import re
import sys
import tempfile
import traceback
from pathlib import Path

import pandas as pd

from clean_sales import OUTPUT_FILES, clean_file
from config import (ALLOWED_CATEGORIES, ALLOWED_STATUSES, CORRUPTED_PATH,
                    MANIFEST_PATH, ORIGINAL_PATH)
from corrupt_sales import build_corrupted
from reconcile_revenue import reconcile


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_clean(src, out):
    return clean_file(src, out)


def read(out, name):
    return pd.read_csv(Path(out) / name, dtype=str, keep_default_na=False)


# ---------- генерация повреждений ----------
def test_corruption_is_reproducible_and_big_enough():
    before = sha(ORIGINAL_PATH)
    df1, m1 = build_corrupted()
    df2, m2 = build_corrupted()
    assert df1.equals(df2) and m1 == m2, "одинаковый seed должен давать одинаковый результат"
    assert m1["affected_share"] >= 0.02, "должно быть не менее 2% ошибок"
    assert sha(ORIGINAL_PATH) == before, "исходный файл дня 6 изменён"


def test_corrupted_file_matches_generator():
    df, _ = build_corrupted()
    # файл на диске должен соответствовать генератору при текущем seed
    disk = pd.read_csv(CORRUPTED_PATH, dtype=str, keep_default_na=False)
    assert len(disk) == len(df)
    assert disk.iloc[:, 0].tolist() == df["sale_id"].tolist()


# ---------- сохранность сырья ----------
def test_raw_file_is_never_modified():
    before = sha(CORRUPTED_PATH)
    with tempfile.TemporaryDirectory() as tmp:
        run_clean(CORRUPTED_PATH, tmp)
    assert sha(CORRUPTED_PATH) == before


def test_refuses_to_overwrite_source():
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "sales.csv"
        src.write_text("sale_id,order_id,customer_id,date,product_id,category,quantity,price,status\n",
                       encoding="utf-8")
        try:
            clean_file(src, tmp)
        except ValueError:
            return
        raise AssertionError("очистка не должна перезаписывать исходный файл")


# ---------- идемпотентность ----------
def test_idempotent_same_input():
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        run_clean(CORRUPTED_PATH, a)
        run_clean(CORRUPTED_PATH, b)
        for name in OUTPUT_FILES:
            assert (Path(a) / name).read_bytes() == (Path(b) / name).read_bytes(), name


def test_idempotent_on_cleaned_output():
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        run_clean(CORRUPTED_PATH, a)
        report = run_clean(Path(a) / "sales.csv", b)
        assert (Path(a) / "sales.csv").read_bytes() == (Path(b) / "sales.csv").read_bytes()
        assert report["outcomes"]["quarantine"] == 0 and report["outcomes"]["duplicates"] == 0
        assert all(v == 0 for v in report["corrections_applied_to_clean_rows"].values())


# ---------- свойства очищенных данных ----------
def test_clean_data_properties():
    with tempfile.TemporaryDirectory() as out:
        run_clean(CORRUPTED_PATH, out)
        clean = read(out, "sales.csv")
        assert clean["sale_id"].is_unique, "sale_id должен быть уникален"
        assert (pd.to_numeric(clean["price"]) >= 0).all(), "цена не может быть отрицательной"
        assert (pd.to_numeric(clean["quantity"]) > 0).all(), "количество должно быть положительным"
        assert clean["status"].isin(ALLOWED_STATUSES).all()
        assert clean["category"].isin(ALLOWED_CATEGORIES).all()
        assert clean["date"].str.fullmatch(r"\d{4}-\d{2}-\d{2}").all()
        assert pd.to_datetime(clean["date"], format="%Y-%m-%d", errors="coerce").notna().all()
        assert not (clean == "").any().any(), "в очищенных данных не должно быть пустых полей"


# ---------- баланс строк и журнал ----------
def test_every_input_row_has_exactly_one_outcome():
    with tempfile.TemporaryDirectory() as out:
        report = run_clean(CORRUPTED_PATH, out)
        n = len(pd.read_csv(CORRUPTED_PATH, dtype=str, keep_default_na=False))
        clean_n = len(read(out, "sales.csv"))
        dup = read(out, "duplicates.csv")
        quar = read(out, "quarantine.csv")
        assert n == clean_n + len(dup) + len(quar) == report["input_rows"]
        assert report["balance"]["ok"]
        # номера входных строк в карантине и дублях не пересекаются
        assert not set(dup["input_row"]) & set(quar["input_row"])
        # причины не смешиваются: в журнале каждая причина - отдельная метка
        assert sum(report["quarantine_by_primary_reason"].values()) == len(quar)
        assert all(";" not in k for k in report["quarantine_by_primary_reason"])
        saved = json.loads((Path(out) / "cleaning_report.json").read_text(encoding="utf-8"))
        assert saved == json.loads(json.dumps(report))


# ---------- сверка с «ответами» генератора ----------
def test_cleaning_matches_injected_errors():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    _, fresh = build_corrupted()
    assert manifest == fresh, "manifest устарел: заново выполните corrupt_sales.py"
    with tempfile.TemporaryDirectory() as out:
        report = run_clean(CORRUPTED_PATH, out)
        quar = read(out, "quarantine.csv")
        dup = read(out, "duplicates.csv")
        clean = read(out, "sales.csv")

        expected_quarantine = 0
        for kind, info in manifest["types"].items():
            if info["outcome"] == "quarantine":
                for reason, ids in info["reason_ids"].items():
                    rows = quar[quar["primary_reason"] == reason]
                    if reason == "missing_sale_id":
                        assert len(rows) == len(ids), reason
                    else:
                        assert sorted(rows["sale_id"].astype(int)) == sorted(ids), reason
                    expected_quarantine += len(ids)
        assert len(quar) == expected_quarantine, "в карантине есть лишние строки"

        dup_ids = manifest["types"]["duplicate"]["reason_ids"]["duplicate_sale_id"]
        assert sorted(dup["sale_id"].astype(int)) == sorted(dup_ids)
        assert (dup["content_differs"] == "False").all(), "точные копии не должны отличаться"

        clean_ids = set(clean["sale_id"].astype(int))
        corr = report["corrections_applied_to_clean_rows"]
        fixes = {"status_normalized": "status_normalized",
                 "category_normalized": "category_normalized",
                 "price_comma": "price_comma_converted",
                 "date_dotted": "date_dotted_converted"}
        for kind, key in fixes.items():
            ids = manifest["types"][kind]["reason_ids"][kind]
            assert set(ids) <= clean_ids, f"исправимые строки {kind} должны быть приняты"
            assert corr[key] == len(ids), key


# ---------- выручка ----------
def test_revenue_difference_is_fully_explained():
    with tempfile.TemporaryDirectory() as out:
        run_clean(CORRUPTED_PATH, out)
        r = reconcile(ORIGINAL_PATH, Path(out))
        assert r["unexplained"] == 0, "расхождение выручки должно полностью объясняться карантином"
        assert r["clean_rows_with_values_different_from_original"] == 0, \
            "исправления формата не должны менять значения"
        assert r["clean_rows_not_found_in_original"] == 0
        assert r["clean_paid_revenue"] + r["explained_by_quarantine"] == r["original_paid_revenue"]


# ---------- правила на маленьком примере ----------
def test_rules_on_small_sample():
    header = "sale_id,order_id,customer_id,date,product_id,category,quantity,price,status\n"
    rows = [
        "1,10,5,2025-01-01,7,Дом,2,1000,paid",            # норма
        "2,11,5,15.03.2025,7,дом,1,\"12,50\",PAID",        # дата ДД.ММ.ГГГГ, регистр, запятая
        "3,12,5,2025-01-03,7,Дом,1,\"1,234\",paid",        # неоднозначная запятая -> карантин
        "4,13,5,31.02.2025,7,Дом,1,1000,paid",             # несуществующая дата
        "5,14,5,2025-01-05,7,Дом,1,-1000,paid",            # отрицательная цена
        "1,10,5,2025-01-01,7,Дом,2,1000,paid",             # дубль, содержимое совпадает
        "2,99,5,2025-03-15,7,Дом,1,12.5,paid",             # тот же sale_id, другое содержимое
        ",15,5,2025-01-07,7,Дом,1,1000,paid",              # нет sale_id
        "8,16,5,2025-01-08,7,Дом,0,,refunded",             # три проблемы сразу
    ]
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.csv"
        src.write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
        report = clean_file(src, Path(tmp) / "out")
        out = Path(tmp) / "out"
        clean = read(out, "sales.csv")
        quar = read(out, "quarantine.csv")
        dup = read(out, "duplicates.csv")

        assert clean["sale_id"].tolist() == ["1", "2"]
        row2 = clean[clean["sale_id"] == "2"].iloc[0]
        assert (row2["date"], row2["category"], row2["price"], row2["status"]) == \
               ("2025-03-15", "Дом", "12.5", "paid")
        reasons = dict(zip(quar["input_row"], quar["primary_reason"]))
        assert reasons["3"] == "invalid_price"
        assert reasons["4"] == "invalid_date"
        assert reasons["5"] == "negative_price"
        assert reasons["8"] == "missing_sale_id"
        multi = quar[quar["input_row"] == "9"].iloc[0]
        assert multi["primary_reason"] == "non_positive_quantity"
        assert set(multi["all_reasons"].split(";")) == \
               {"non_positive_quantity", "missing_price", "unknown_status"}
        assert len(dup) == 2
        assert sorted(dup["content_differs"]) == ["False", "True"]
        assert report["balance"]["ok"]
        assert report["outcomes"] == {"clean": 2, "duplicates": 2, "quarantine": 5}


def test_missing_required_column_is_an_error():
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "bad.csv"
        src.write_text("sale_id,price\n1,100\n", encoding="utf-8")
        try:
            clean_file(src, Path(tmp) / "out")
        except ValueError as error:
            assert "обязательных столбцов" in str(error)
            return
        raise AssertionError("отсутствие столбцов должно приводить к ошибке, а не к тихой обработке")


if __name__ == "__main__":
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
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
