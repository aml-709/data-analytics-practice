"""Генератор вымышленного набора из 100 000 строк продаж.

Запуск: python generate_sales.py
Результат: data/sales_100k.csv (при одинаковом seed файл всегда одинаковый).
"""
import hashlib

import numpy as np
import pandas as pd

from config import DATA_PATH, SEED

N_ROWS = 100_000          # строк (позиций заказов)
N_ORDERS = 65_000         # заказов
N_CUSTOMERS = 12_000      # клиентов
PRODUCTS_PER_CATEGORY = 50
CATEGORIES = ["Электроника", "Книги", "Дом", "Спорт"]

# Диапазоны цен каталога по категориям, тенге
PRICE_RANGES = {
    "Электроника": (5_000, 60_000),
    "Книги": (500, 5_000),
    "Дом": (1_000, 30_000),
    "Спорт": (1_000, 25_000),
}

# Сезонность: относительный спрос по месяцам (пик в ноябре и декабре)
MONTH_WEIGHTS = np.array([1.00, 0.95, 1.00, 1.00, 1.05, 1.00,
                          0.95, 1.00, 1.10, 1.15, 1.30, 1.50])


def build_sales(seed):
    """Строит DataFrame с продажами. Один и тот же seed даёт одинаковый результат."""
    rng = np.random.default_rng(seed)

    # --- Каталог: 200 товаров, у каждого одна категория и одна цена ---
    n_products = len(CATEGORIES) * PRODUCTS_PER_CATEGORY
    catalog_category = np.repeat(CATEGORIES, PRODUCTS_PER_CATEGORY)
    low = np.repeat([PRICE_RANGES[c][0] for c in CATEGORIES], PRODUCTS_PER_CATEGORY)
    high = np.repeat([PRICE_RANGES[c][1] for c in CATEGORIES], PRODUCTS_PER_CATEGORY)
    catalog_price = rng.integers(low, high, endpoint=True)

    # Популярность товаров: небольшое число товаров продаётся заметно чаще
    weights = np.empty(n_products)
    weights[rng.permutation(n_products)] = 1 / np.arange(1, n_products + 1) ** 0.7
    weights /= weights.sum()

    # --- Заказы: у каждого заказа ровно один клиент и одна дата ---
    order_customer = rng.integers(1, N_CUSTOMERS + 1, N_ORDERS)
    all_days = pd.date_range("2025-01-01", periods=365)
    day_weights = MONTH_WEIGHTS[all_days.month.to_numpy() - 1]
    order_day = rng.choice(365, N_ORDERS, p=day_weights / day_weights.sum())

    # --- Строки: у каждого заказа минимум одна позиция, остальные добавляются случайно ---
    extra = rng.integers(1, N_ORDERS + 1, N_ROWS - N_ORDERS)
    row_order = np.concatenate([np.arange(1, N_ORDERS + 1), extra])
    product_idx = rng.choice(n_products, N_ROWS, p=weights)

    df = pd.DataFrame({
        "order_id": row_order,
        "customer_id": order_customer[row_order - 1],
        "date": pd.Timestamp("2025-01-01") + pd.to_timedelta(order_day[row_order - 1], unit="D"),
        "product_id": product_idx + 1,
        "category": catalog_category[product_idx],
        "quantity": rng.integers(1, 6, N_ROWS),
        "price": catalog_price[product_idx],
        "status": rng.choice(["paid", "returned", "cancelled"], N_ROWS, p=[0.90, 0.06, 0.04]),
    })
    df = df.sort_values(["date", "order_id"], kind="stable").reset_index(drop=True)
    df.insert(0, "sale_id", np.arange(1, N_ROWS + 1))
    return df


def to_csv_bytes(df):
    return df.to_csv(index=False, date_format="%Y-%m-%d").encode("utf-8")


def main():
    if SEED == 42:
        print("Внимание: используется seed 42 из стартового кода. "
              "Укажите свой seed в config.py.")
    df = build_sales(SEED)
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = to_csv_bytes(df)
    DATA_PATH.write_bytes(data)
    print("seed:", SEED)
    print("форма:", df.shape, "пропуски:", df.isna().sum().to_dict())
    print("уникальных заказов:", df.order_id.nunique(), "клиентов:", df.customer_id.nunique())
    print("sha256:", hashlib.sha256(data).hexdigest()[:16], "файл:", DATA_PATH)


if __name__ == "__main__":
    main()
