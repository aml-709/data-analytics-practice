"""Общие функции расчёта: используются и анализом, и дашбордом."""
import pandas as pd

from config import DATA_PATH

STATUSES = {"paid", "returned", "cancelled"}


def load_sales(path=DATA_PATH):
    """Читает CSV с компактными типами столбцов."""
    return pd.read_csv(
        path,
        parse_dates=["date"],
        dtype={
            "sale_id": "int32", "order_id": "int32", "customer_id": "int32",
            "product_id": "int16", "quantity": "int8", "price": "int32",
            "category": "category", "status": "category",
        },
    )


def validate(sales, n_rows=None):
    """Проверка инвариантов набора данных (бросает AssertionError при нарушении)."""
    if n_rows is not None:
        assert len(sales) == n_rows, f"ожидалось {n_rows} строк, найдено {len(sales)}"
    assert sales.sale_id.is_unique, "sale_id не уникален"
    assert not sales.isna().any().any(), "в данных есть пропуски"
    assert sales.groupby("order_id").customer_id.nunique().max() == 1, \
        "у заказа более одного клиента"
    assert sales.groupby("order_id").date.nunique().max() == 1, \
        "у заказа более одной даты"
    assert sales.groupby("product_id", observed=True).category.nunique().max() == 1, \
        "у товара более одной категории"
    assert sales.groupby("product_id").price.nunique().max() == 1, \
        "у товара более одной цены"
    assert sales.quantity.between(1, 5).all(), "количество вне диапазона 1-5"
    assert (sales.price > 0).all(), "цена должна быть положительной"
    assert set(sales.status.astype(str).unique()) <= STATUSES, "неизвестный статус"


def filter_sales(sales, start=None, end=None, categories=None):
    """Фильтр по периоду (включительно) и категориям."""
    mask = pd.Series(True, index=sales.index)
    if start is not None:
        mask &= sales["date"] >= pd.Timestamp(start)
    if end is not None:
        mask &= sales["date"] <= pd.Timestamp(end)
    if categories is not None:
        mask &= sales["category"].isin(categories)
    return sales.loc[mask]


def paid_with_revenue(sales):
    """Только оплаченные позиции + выручка. Возвраты и отмены исключаются."""
    paid = sales.loc[sales["status"].eq("paid")].copy()
    paid["revenue"] = paid["price"].astype("int64") * paid["quantity"].astype("int64")
    return paid


def order_revenue(paid):
    """Выручка по заказам (для среднего чека и распределения чеков)."""
    return paid.groupby("order_id")["revenue"].sum()


def summary(sales, paid):
    """Основные показатели. Средний чек считается по заказам, а не по строкам."""
    rows = len(sales)
    checks = order_revenue(paid)
    return {
        "rows": rows,
        "orders": int(sales["order_id"].nunique()),
        "customers": int(sales["customer_id"].nunique()),
        "paid_rows": len(paid),
        "paid_orders": len(checks),
        "returned_share": float(sales["status"].eq("returned").mean()) if rows else 0.0,
        "cancelled_share": float(sales["status"].eq("cancelled").mean()) if rows else 0.0,
        "revenue": int(paid["revenue"].sum()),
        "avg_check": float(checks.mean()) if len(checks) else 0.0,
    }


def revenue_over_time(paid, freq="MS"):
    """Выручка по периодам: 'MS' — по месяцам, 'D' — по дням."""
    columns = ["date", "revenue", "rows", "orders"]
    if paid.empty:
        return pd.DataFrame(columns=columns)
    grouped = paid.groupby(pd.Grouper(key="date", freq=freq)).agg(
        revenue=("revenue", "sum"),
        rows=("sale_id", "size"),
        orders=("order_id", "nunique"),
    )
    return grouped.reset_index()


def top_products(paid, n=10):
    """Топ товаров по выручке."""
    if paid.empty:
        return pd.DataFrame(columns=["product_id", "category", "revenue", "units"])
    top = (
        paid.groupby(["product_id", "category"], observed=True)
        .agg(revenue=("revenue", "sum"), units=("quantity", "sum"))
        .reset_index()
        .sort_values("revenue", ascending=False)
        .head(n)
    )
    top["category"] = top["category"].astype(str)
    return top.reset_index(drop=True)


def category_share(paid):
    """Выручка и доля по категориям."""
    if paid.empty:
        return pd.DataFrame(columns=["category", "revenue", "share"])
    cat = paid.groupby("category", observed=True)["revenue"].sum().reset_index()
    cat["category"] = cat["category"].astype(str)
    cat["share"] = cat["revenue"] / cat["revenue"].sum()
    return cat.sort_values("revenue", ascending=False).reset_index(drop=True)
