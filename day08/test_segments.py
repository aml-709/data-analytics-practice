"""Тесты сегментации.

Запуск: python test_segments.py   (или: python -m pytest test_segments.py)
"""
import sys
import traceback

import numpy as np
import pandas as pd

import config as cfg
from segment import (SEGMENTS, assign_segments, build_rfm, compare_thresholds,
                     load_sales, prepare_orders, resolve_order_customers,
                     round_shares, summarize)


def make_sales(rows):
    """rows: (sale_id, order_id, customer_id, date, quantity, price, status)"""
    df = pd.DataFrame(rows, columns=["sale_id", "order_id", "customer_id", "date",
                                     "quantity", "price", "status"])
    df["date"] = pd.to_datetime(df["date"])
    df["product_id"] = 1
    df["category"] = "Дом"
    return df


# ---------- RFM ----------
def test_frequency_counts_orders_not_lines():
    sales = make_sales([
        (1, 100, 1, "2025-01-01", 1, 1000, "paid"),   # заказ 100: три строки
        (2, 100, 1, "2025-01-01", 2, 500, "paid"),
        (3, 100, 1, "2025-01-01", 1, 200, "paid"),
        (4, 101, 1, "2025-02-01", 1, 1000, "paid"),
    ])
    orders, _, _, _ = prepare_orders(sales)
    rfm, _ = build_rfm(orders)
    assert rfm.loc[1, "frequency"] == 2, "Frequency должен считать заказы, а не строки"
    assert rfm.loc[1, "lines"] == 4
    assert rfm.loc[1, "monetary"] == 1000 + 1000 + 200 + 1000


def test_only_paid_rows_are_used():
    sales = make_sales([
        (1, 100, 1, "2025-01-01", 1, 1000, "paid"),
        (2, 101, 1, "2025-02-01", 1, 9999, "returned"),
        (3, 102, 1, "2025-03-01", 1, 9999, "cancelled"),
    ])
    orders, _, _, info = prepare_orders(sales)
    rfm, as_of = build_rfm(orders)
    assert rfm.loc[1, "monetary"] == 1000 and rfm.loc[1, "frequency"] == 1
    assert info["paid_lines_total"] == 1


def test_as_of_is_day_after_last_paid_order():
    sales = make_sales([
        (1, 100, 1, "2025-01-01", 1, 1000, "paid"),
        (2, 101, 2, "2025-06-10", 1, 1000, "paid"),
        (3, 102, 3, "2025-12-31", 1, 1000, "cancelled"),   # позже, но не paid
    ])
    orders, _, _, _ = prepare_orders(sales)
    rfm, as_of = build_rfm(orders)
    assert as_of == pd.Timestamp("2025-06-11")
    assert rfm.loc[2, "recency"] == 1 and rfm.loc[1, "recency"] == (as_of - pd.Timestamp("2025-01-01")).days


# ---------- сегменты ----------
def test_segment_priority_and_boundaries():
    cases = {  # id: (recency, frequency, days_since_first, ожидаемый сегмент)
        1: (91, 5, 200, "В зоне риска"),    # давность строго больше порога
        2: (90, 5, 200, "Постоянные"),      # ровно на пороге: ещё не в зоне риска
        3: (200, 1, 300, "Прочие"),         # один заказ: зона риска требует от 2
        4: (200, 2, 300, "В зоне риска"),
        5: (10, 3, 20, "Постоянные"),       # приоритет «постоянные» выше «новых»
        6: (10, 1, 30, "Новые"),            # 30 дней - ещё новый
        7: (10, 1, 31, "Прочие"),
        8: (10, 2, 100, "Прочие"),
        9: (95, 1, 20, "Новые"),            # новый, зона риска не подходит (1 заказ)
    }
    rfm = pd.DataFrame(
        {"recency": [v[0] for v in cases.values()], "frequency": [v[1] for v in cases.values()],
         "days_since_first": [v[2] for v in cases.values()]}, index=list(cases))
    seg, overlaps = assign_segments(rfm)
    for cid, (_, _, _, expected) in cases.items():
        assert seg[cid] == expected, f"клиент {cid}: ожидали {expected}, получили {seg[cid]}"
    assert seg.isin(SEGMENTS).all() and len(seg) == len(cases)
    assert overlaps["matches_several_rules"] >= 1


# ---------- согласованность customer_id ----------
def test_customer_conflicts_majority_and_exclusion():
    sales = make_sales([
        (1, 1, 5, "2025-01-01", 1, 100, "paid"),
        (2, 1, 5, "2025-01-01", 1, 100, "paid"),
        (3, 1, 7, "2025-01-01", 1, 100, "paid"),    # заказ 1: клиенты 5,5,7 -> 5
        (4, 2, 5, "2025-01-02", 1, 500, "paid"),
        (5, 2, 7, "2025-01-02", 1, 500, "paid"),    # заказ 2: 5,7 поровну -> исключить
        (6, 3, 9, "2025-01-03", 1, 300, "paid"),    # заказ 3: согласован
    ])
    mapping, conflicts = resolve_order_customers(sales)
    assert mapping[1] == 5 and mapping[3] == 9 and 2 not in mapping.index
    decisions = dict(zip(conflicts["order_id"], conflicts["decision"]))
    assert decisions == {1: "assigned_majority", 2: "excluded"}
    orders, _, _, info = prepare_orders(sales)
    assert set(orders["order_id"]) == {1, 3}
    assert info["orders_excluded"] == 1 and info["paid_revenue_excluded"] == 1000
    assert info["paid_revenue_total"] == info["paid_revenue_used"] + info["paid_revenue_excluded"]


# ---------- доли ----------
def test_round_shares_sum_to_exactly_100():
    rng = np.random.default_rng(0)
    for _ in range(200):
        k = int(rng.integers(2, 8))
        shares = rng.dirichlet(np.ones(k))
        rounded = round_shares(shares)
        assert round(float(rounded.sum()), 1) == 100.0
        assert np.all(np.abs(rounded - shares * 100) < 0.1 + 1e-9)
    assert round_shares([1 / 3, 1 / 3, 1 / 3]).sum().round(1) == 100.0
    assert round_shares([0, 0, 0]).sum() == 0


# ---------- реальные данные ----------
def _pipeline():
    sales = load_sales()
    orders, kept, conflicts, info = prepare_orders(sales)
    rfm, as_of = build_rfm(orders)
    rfm["segment"], _ = assign_segments(rfm)
    return sales, orders, kept, info, rfm, as_of


def test_real_data_invariants():
    sales, orders, kept, info, rfm, as_of = _pipeline()
    assert rfm.index.is_unique
    assert len(rfm) == orders["customer_id"].nunique()
    assert int(rfm["monetary"].sum()) == info["paid_revenue_used"]
    assert info["paid_revenue_total"] == info["paid_revenue_used"] + info["paid_revenue_excluded"]
    assert int(rfm["frequency"].sum()) == orders["order_id"].nunique() < len(kept)
    assert as_of == orders["date"].max() + pd.Timedelta(days=1)
    summary = summarize(rfm)
    body = summary[summary["segment"] != "Итого"]
    assert int(body["customers"].sum()) == len(rfm)
    assert int(body["revenue"].sum()) == int(rfm["monetary"].sum())
    assert round(float(body["customers_share_pct"].sum()), 1) == 100.0
    assert round(float(body["revenue_share_pct"].sum()), 1) == 100.0


def test_saved_files_match_recomputation():
    _, _, _, _, rfm, _ = _pipeline()
    saved = pd.read_csv(cfg.DATA_DIR / "customer_segments.csv").set_index("customer_id")
    assert saved.index.is_unique and len(saved) == len(rfm)
    assert (saved["segment"] == rfm["segment"].reindex(saved.index)).all(), \
        "customer_segments.csv устарел: заново выполните python segment.py"
    assert (saved["monetary"] == rfm["monetary"].reindex(saved.index)).all()


def test_pipeline_is_deterministic():
    a = _pipeline()[4]
    b = _pipeline()[4]
    assert a.equals(b)


def test_threshold_comparison_is_monotonic():
    sales, orders, kept, info, rfm, as_of = _pipeline()
    rows, stats, gaps = compare_thresholds(rfm, orders, as_of, [60, 90, 120])
    counts = [r["customers"] for r in rows]
    shares = [r["normal_pauses_longer_share"] for r in rows]
    assert counts == sorted(counts, reverse=True)
    assert shares == sorted(shares, reverse=True)
    assert 60 <= cfg.AT_RISK_DAYS <= 120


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
