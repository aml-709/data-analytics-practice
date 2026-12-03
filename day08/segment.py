"""RFM-сегментация клиентов на очищенных продажах (только paid).

Запуск: python segment.py
Результат: data/customer_segments.csv, data/segments_summary.csv,
           data/order_conflicts.csv, data/segmentation_results.json, charts/*.png
"""
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import config as cfg

SEGMENTS = ["Новые", "Постоянные", "В зоне риска", "Прочие"]
COLORS = {"Новые": "#59A14F", "Постоянные": "#4C78A8",
          "В зоне риска": "#E15759", "Прочие": "#9D9D9D"}


# ---------------------------------------------------------------- подготовка
def load_sales(path=cfg.CLEAN_SALES_PATH):
    return pd.read_csv(path, parse_dates=["date"], dtype={"status": str})


def resolve_order_customers(sales):
    """Согласованность customer_id внутри order_id.

    Правило: если у заказа один клиент - всё в порядке. Если клиентов несколько:
    клиент, которому принадлежит строго больше половины строк заказа, назначается
    всему заказу; если такого нет, заказ исключается из сегментации.
    Возвращает (Series order_id -> customer_id для сохраняемых заказов, таблица конфликтов).
    """
    grouped = sales.groupby("order_id")["customer_id"]
    n_customers = grouped.nunique()
    mapping = grouped.first()[n_customers == 1]
    conflict_ids = n_customers[n_customers > 1].index

    columns = ["order_id", "customer_ids", "lines", "decision", "assigned_customer_id"]
    if len(conflict_ids) == 0:
        return mapping.astype("int64"), pd.DataFrame(columns=columns)

    sub = sales[sales["order_id"].isin(conflict_ids)]
    counts = sub.groupby(["order_id", "customer_id"]).size().rename("n").reset_index()
    counts["total"] = counts.groupby("order_id")["n"].transform("sum")
    counts = counts.sort_values(["order_id", "n", "customer_id"], ascending=[True, False, True])
    top = counts.drop_duplicates("order_id").set_index("order_id")
    majority = top["n"] * 2 > top["total"]
    ids = sub.groupby("order_id")["customer_id"].agg(lambda s: ";".join(map(str, sorted(s.unique()))))

    conflicts = pd.DataFrame({
        "order_id": top.index,
        "customer_ids": ids.loc[top.index].to_numpy(),
        "lines": top["total"].to_numpy(),
        "decision": np.where(majority, "assigned_majority", "excluded"),
        "assigned_customer_id": np.where(majority, top["customer_id"], -1),
    })
    assigned = conflicts[conflicts["decision"] == "assigned_majority"]
    mapping = pd.concat([mapping, pd.Series(assigned["assigned_customer_id"].to_numpy(),
                                            index=assigned["order_id"])])
    conflicts.loc[conflicts["decision"] == "excluded", "assigned_customer_id"] = np.nan
    return mapping.astype("int64"), conflicts[columns]


def prepare_orders(sales):
    """Оплаченные заказы клиентов. Возвращает (orders, paid_lines, conflicts, info)."""
    mapping, conflicts = resolve_order_customers(sales)
    paid = sales[sales["status"].eq("paid")].copy()
    paid["revenue"] = paid["price"].astype("int64") * paid["quantity"].astype("int64")
    total_paid_revenue = int(paid["revenue"].sum())

    kept = paid[paid["order_id"].isin(mapping.index)].copy()
    excluded_revenue = int(paid.loc[~paid["order_id"].isin(mapping.index), "revenue"].sum())
    kept["customer_id"] = kept["order_id"].map(mapping).astype("int64")
    orders = kept.groupby("order_id", as_index=False).agg(
        customer_id=("customer_id", "first"),
        date=("date", "max"),
        amount=("revenue", "sum"),
        lines=("sale_id", "size"),
    )
    info = {
        "paid_lines_total": len(paid),
        "paid_lines_used": len(kept),
        "paid_revenue_total": total_paid_revenue,
        "paid_revenue_used": int(kept["revenue"].sum()),
        "paid_revenue_excluded": excluded_revenue,
        "orders_with_conflicts": len(conflicts),
        "orders_excluded": int((conflicts["decision"] == "excluded").sum()) if len(conflicts) else 0,
    }
    return orders, kept, conflicts, info


def build_rfm(orders):
    """RFM по клиентам. Дата наблюдения - день после последней даты заказа."""
    as_of = orders["date"].max() + pd.Timedelta(days=1)
    rfm = orders.groupby("customer_id").agg(
        first=("date", "min"),
        last=("date", "max"),
        frequency=("order_id", "nunique"),   # уникальные заказы, а не строки
        monetary=("amount", "sum"),
        lines=("lines", "sum"),
    )
    rfm["recency"] = (as_of - rfm["last"]).dt.days
    rfm["days_since_first"] = (as_of - rfm["first"]).dt.days
    return rfm.drop(columns=["first", "last"]), as_of


# ---------------------------------------------------------------- сегменты
def assign_segments(rfm, new_days=cfg.NEW_DAYS, regular_orders=cfg.REGULAR_ORDERS,
                    at_risk_days=cfg.AT_RISK_DAYS, at_risk_min_orders=cfg.AT_RISK_MIN_ORDERS):
    """Ровно один сегмент на клиента. Приоритет: в зоне риска > постоянные > новые > прочие."""
    at_risk = (rfm["recency"] > at_risk_days) & (rfm["frequency"] >= at_risk_min_orders)
    regular = rfm["frequency"] >= regular_orders
    new = rfm["days_since_first"] <= new_days
    segment = np.select([at_risk, regular, new],
                        ["В зоне риска", "Постоянные", "Новые"], default="Прочие")
    hits = at_risk.astype(int) + regular.astype(int) + new.astype(int)
    overlaps = {
        "matches_at_risk": int(at_risk.sum()),
        "matches_regular": int(regular.sum()),
        "matches_new": int(new.sum()),
        "matches_several_rules": int((hits > 1).sum()),
        "matches_no_rule": int((hits == 0).sum()),
    }
    return pd.Series(segment, index=rfm.index, name="segment"), overlaps


def round_shares(shares, decimals=1):
    """Округление долей в процентах методом наибольшего остатка: сумма ровно 100."""
    shares = np.asarray(shares, dtype=float)
    scale = 10 ** decimals
    units = shares * 100 * scale
    floors = np.floor(units + 1e-9)
    target = int(round(units.sum()))
    extra = target - int(floors.sum())
    order = np.argsort(-(units - floors), kind="stable")
    result = floors.copy()
    if extra > 0:
        result[order[:extra]] += 1
    return result / scale


def summarize(rfm):
    """Таблица сегментов: клиенты, выручка, средний чек, доли."""
    g = rfm.groupby("segment").agg(
        customers=("monetary", "size"), orders=("frequency", "sum"), revenue=("monetary", "sum"))
    g = g.reindex(SEGMENTS).fillna(0).astype("int64")
    g["avg_check"] = np.where(g["orders"] > 0, g["revenue"] / g["orders"].replace(0, 1), 0.0).round(0)
    g["avg_revenue_per_customer"] = np.where(
        g["customers"] > 0, g["revenue"] / g["customers"].replace(0, 1), 0.0).round(0)
    total_c, total_r = g["customers"].sum(), g["revenue"].sum()
    g["customers_share_pct"] = round_shares(g["customers"] / total_c if total_c else g["customers"])
    g["revenue_share_pct"] = round_shares(g["revenue"] / total_r if total_r else g["revenue"])
    g.insert(0, "segment", g.index)
    total = {
        "segment": "Итого", "customers": int(total_c), "orders": int(g["orders"].sum()),
        "revenue": int(total_r),
        "avg_check": round(total_r / g["orders"].sum()) if g["orders"].sum() else 0,
        "avg_revenue_per_customer": round(total_r / total_c) if total_c else 0,
        "customers_share_pct": round(float(g["customers_share_pct"].sum()), 1),
        "revenue_share_pct": round(float(g["revenue_share_pct"].sum()), 1),
    }
    return pd.concat([g.reset_index(drop=True), pd.DataFrame([total])], ignore_index=True)


# ---------------------------------------------------------------- порог зоны риска
def order_gaps(orders):
    """Паузы (в днях) между соседними заказами одного клиента."""
    o = orders.sort_values(["customer_id", "date", "order_id"])
    return o.groupby("customer_id")["date"].diff().dt.days.dropna()


def backtest_table(orders, as_of, days=cfg.BACKTEST_DAYS, min_orders=cfg.AT_RISK_MIN_ORDERS):
    """Данные до контрольной даты: давность, число заказов и факт возврата после неё."""
    cutoff = as_of - pd.Timedelta(days=days)
    before = orders[orders["date"] < cutoff]
    after = orders[orders["date"] >= cutoff]
    t = before.groupby("customer_id").agg(last=("date", "max"), freq=("order_id", "nunique"))
    t = t[t["freq"] >= min_orders].copy()
    t["recency"] = (cutoff - t["last"]).dt.days
    t["returned"] = t.index.isin(set(after["customer_id"]))
    return t, cutoff


def compare_thresholds(rfm, orders, as_of, thresholds):
    gaps = order_gaps(orders)
    bt, cutoff = backtest_table(orders, as_of)
    rows = []
    total_customers, total_revenue = len(rfm), rfm["monetary"].sum()
    for x in sorted(thresholds):
        flagged = (rfm["recency"] > x) & (rfm["frequency"] >= cfg.AT_RISK_MIN_ORDERS)
        bf, bn = bt[bt["recency"] > x], bt[bt["recency"] <= x]
        rows.append({
            "threshold": int(x),
            "customers": int(flagged.sum()),
            "customers_share": float(flagged.mean()),
            "revenue": int(rfm.loc[flagged, "monetary"].sum()),
            "revenue_share": float(rfm.loc[flagged, "monetary"].sum() / total_revenue),
            "normal_pauses_longer_share": float((gaps > x).mean()),
            "backtest_flagged": int(len(bf)),
            "backtest_return_flagged": float(bf["returned"].mean()) if len(bf) else None,
            "backtest_return_others": float(bn["returned"].mean()) if len(bn) else None,
        })
    stats = {
        "pauses_count": int(len(gaps)),
        "pause_median": float(gaps.median()),
        "pause_p75": float(gaps.quantile(0.75)),
        "pause_p90": float(gaps.quantile(0.90)),
        "backtest_cutoff": str(cutoff.date()),
        "backtest_customers": int(len(bt)),
        "backtest_return_all": float(bt["returned"].mean()),
    }
    return rows, stats, gaps


# ---------------------------------------------------------------- проверки
def run_checks(sales, orders, kept_paid, info, rfm, as_of, summary, overlaps):
    """Возвращает список проверок (имя, результат, пояснение). Любая неудача - исключение."""
    checks = []

    def check(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        assert ok, f"Проверка не пройдена: {name} ({detail})"

    check("каждый клиент встречается ровно один раз",
          rfm.index.is_unique and len(rfm) == orders["customer_id"].nunique(),
          f"{len(rfm)} строк в RFM = {orders['customer_id'].nunique()} клиентов")

    mon_lines = kept_paid.groupby("customer_id")["revenue"].sum().reindex(rfm.index)
    check("Monetary клиентов = выручка оплаченных строк",
          (mon_lines == rfm["monetary"]).all(), "сравнение по каждому клиенту")
    check("сумма Monetary = выручка оплаченных заказов",
          int(rfm["monetary"].sum()) == info["paid_revenue_used"],
          f"{int(rfm['monetary'].sum()):,} = {info['paid_revenue_used']:,}".replace(",", " "))
    check("вся выручка paid = использованная + исключённая (заказы с неразрешимым клиентом)",
          info["paid_revenue_total"] == info["paid_revenue_used"] + info["paid_revenue_excluded"],
          f"исключено {info['paid_revenue_excluded']} тенге")

    check("Frequency считает заказы, а не строки",
          int(rfm["frequency"].sum()) == orders["order_id"].nunique()
          and int(rfm["frequency"].sum()) <= int(rfm["lines"].sum()),
          f"{int(rfm['frequency'].sum())} заказов при {int(rfm['lines'].sum())} строках")

    check("дата наблюдения = день после последней даты оплаченного заказа",
          as_of == orders["date"].max() + pd.Timedelta(days=1), str(as_of.date()))

    body = summary[summary["segment"] != "Итого"]
    check("каждому клиенту назначен ровно один допустимый сегмент",
          rfm["segment"].notna().all() and rfm["segment"].isin(SEGMENTS).all()
          and int(body["customers"].sum()) == len(rfm),
          f"{int(body['customers'].sum())} клиентов в сегментах из {len(rfm)}")
    check("выручка по сегментам = общая Monetary",
          int(body["revenue"].sum()) == int(rfm["monetary"].sum()), "сумма по сегментам")
    check("доли клиентов в сумме дают 100,0%",
          round(float(body["customers_share_pct"].sum()), 1) == 100.0,
          f"{body['customers_share_pct'].sum():.1f}%")
    check("доли выручки в сумме дают 100,0%",
          round(float(body["revenue_share_pct"].sum()), 1) == 100.0,
          f"{body['revenue_share_pct'].sum():.1f}%")
    r_risk = (rfm["recency"] > cfg.AT_RISK_DAYS) & (rfm["frequency"] >= cfg.AT_RISK_MIN_ORDERS)
    r_reg = (rfm["frequency"] >= cfg.REGULAR_ORDERS) & ~r_risk
    r_new = (rfm["days_since_first"] <= cfg.NEW_DAYS) & ~r_risk & ~r_reg
    r_other = ~(r_risk | r_reg | r_new)
    check("сегменты соответствуют правилам с учётом приоритета (независимый пересчёт)",
          ((rfm["segment"] == "В зоне риска") == r_risk).all()
          and ((rfm["segment"] == "Постоянные") == r_reg).all()
          and ((rfm["segment"] == "Новые") == r_new).all()
          and ((rfm["segment"] == "Прочие") == r_other).all(),
          f"под несколько правил подходят {overlaps['matches_several_rules']} клиентов, "
          "каждый попал ровно в один сегмент")
    return checks


# ---------------------------------------------------------------- графики
def fmt(value):
    return f"{value:,.0f}".replace(",", " ")


def draw_segments(summary, path):
    body = summary[summary["segment"] != "Итого"]
    colors = [COLORS[s] for s in body["segment"]]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.8))
    bars = axes[0].bar(body["segment"], body["customers"], color=colors)
    axes[0].set_title("Клиенты по сегментам")
    axes[0].set_ylabel("Число клиентов")
    for b, v in zip(bars, body["customers"]):
        axes[0].text(b.get_x() + b.get_width() / 2, b.get_height(), fmt(v), ha="center", va="bottom")
    bars = axes[1].bar(body["segment"], body["revenue_share_pct"], color=colors)
    axes[1].set_title("Доля выручки по сегментам")
    axes[1].set_ylabel("Доля выручки, %")
    for b, v in zip(bars, body["revenue_share_pct"]):
        axes[1].text(b.get_x() + b.get_width() / 2, b.get_height(), f"{v:.1f}%", ha="center", va="bottom")
    for ax in axes:
        ax.tick_params(axis="x", rotation=15)
        ax.margins(y=0.12)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def draw_recency_monetary(rfm, path):
    fig, ax = plt.subplots(figsize=(10, 6))
    for seg in SEGMENTS:
        part = rfm[rfm["segment"] == seg]
        ax.scatter(part["recency"], part["monetary"], s=8, alpha=0.4, color=COLORS[seg],
                   label=f"{seg} ({len(part)})")
    ax.axvline(cfg.AT_RISK_DAYS, color="black", linestyle="--", linewidth=1,
               label=f"порог зоны риска: {cfg.AT_RISK_DAYS} дн.")
    ax.set_yscale("log")
    ax.set_title("Давность и сумма покупок клиентов (Recency-Monetary)")
    ax.set_xlabel("Recency: дней с последней покупки")
    ax.set_ylabel("Monetary: суммарная выручка клиента, тенге (лог. шкала)")
    ax.grid(alpha=0.3)
    ax.legend(markerscale=2.5)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def draw_pauses(gaps, stats, path):
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.hist(gaps, bins=60, color="#76B7B2")
    for x, style, label in [(cfg.ALT_AT_RISK_DAYS, ":", f"вариант A: {cfg.ALT_AT_RISK_DAYS} дн."),
                            (cfg.AT_RISK_DAYS, "--", f"выбранный порог: {cfg.AT_RISK_DAYS} дн."),
                            (stats["pause_p75"], "-.", f"75-й процентиль пауз: {stats['pause_p75']:.0f} дн.")]:
        ax.axvline(x, color="black", linestyle=style, label=label)
    ax.set_title("Паузы между соседними заказами одного клиента")
    ax.set_xlabel("Пауза, дней")
    ax.set_ylabel("Число пауз")
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------- запуск
def main():
    if not cfg.CLEAN_SALES_PATH.exists():
        raise SystemExit("Нет очищенных продаж дня 7. Сначала выполните в day07: "
                         "python corrupt_sales.py и python clean_sales.py")
    cfg.DATA_DIR.mkdir(exist_ok=True)
    cfg.CHARTS_DIR.mkdir(exist_ok=True)

    sales = load_sales()
    orders, kept_paid, conflicts, info = prepare_orders(sales)
    rfm, as_of = build_rfm(orders)
    rfm["segment"], overlaps = assign_segments(rfm)
    summary = summarize(rfm)
    checks = run_checks(sales, orders, kept_paid, info, rfm, as_of, summary, overlaps)

    thresholds = sorted({60, 75, 90, 105, 120, cfg.AT_RISK_DAYS, cfg.ALT_AT_RISK_DAYS})
    comparison, gap_stats, gaps = compare_thresholds(rfm, orders, as_of, thresholds)

    # --- файлы ---
    out = rfm.reset_index()[["customer_id", "segment", "recency", "frequency", "monetary",
                             "days_since_first"]].sort_values("customer_id")
    csv_opts = dict(index=False, encoding="utf-8", lineterminator="\n")
    out.to_csv(cfg.DATA_DIR / "customer_segments.csv", **csv_opts)
    summary.to_csv(cfg.DATA_DIR / "segments_summary.csv", **csv_opts)
    conflicts.to_csv(cfg.DATA_DIR / "order_conflicts.csv", **csv_opts)

    draw_segments(summary, cfg.CHARTS_DIR / "segments.png")
    draw_recency_monetary(rfm, cfg.CHARTS_DIR / "recency_monetary.png")
    draw_pauses(gaps, gap_stats, cfg.CHARTS_DIR / "pause_distribution.png")

    results = {
        "seed": cfg.SEED,
        "as_of": str(as_of.date()),
        "last_order_date": str(orders["date"].max().date()),
        "params": {"new_days": cfg.NEW_DAYS, "regular_orders": cfg.REGULAR_ORDERS,
                   "at_risk_days": cfg.AT_RISK_DAYS, "at_risk_min_orders": cfg.AT_RISK_MIN_ORDERS,
                   "alt_at_risk_days": cfg.ALT_AT_RISK_DAYS, "backtest_days": cfg.BACKTEST_DAYS},
        "data": {**info, "orders": int(len(orders)), "customers": int(len(rfm)),
                 "sales_rows": int(len(sales))},
        "overlaps": overlaps,
        "summary": json.loads(summary.to_json(orient="records", force_ascii=False)),
        "threshold_comparison": comparison,
        "pause_stats": gap_stats,
        "checks": checks,
    }
    with open(cfg.DATA_DIR / "segmentation_results.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
        f.write("\n")

    # --- вывод ---
    print(f"Дата наблюдения: {as_of.date()} (последний заказ: {orders['date'].max().date()})")
    print(f"Клиентов: {len(rfm)}, оплаченных заказов: {len(orders)}, строк: {info['paid_lines_used']}")
    print(f"Конфликтов customer_id в заказах: {info['orders_with_conflicts']}")
    print("\nСегменты:")
    print(summary.to_string(index=False))
    print("\nСравнение порогов зоны риска:")
    for r in comparison:
        mark = " <- выбран" if r["threshold"] == cfg.AT_RISK_DAYS else ""
        print(f"  {r['threshold']:3d} дн.: {r['customers']:5d} клиентов "
              f"({r['customers_share'] * 100:4.1f}%), доля обычных пауз длиннее порога "
              f"{r['normal_pauses_longer_share'] * 100:4.1f}%{mark}")
    print("\nПроверки:")
    for c in checks:
        print("  OK ", c["name"], "-", c["detail"])


if __name__ == "__main__":
    main()
