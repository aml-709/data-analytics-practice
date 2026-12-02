"""Проверки дня 6: воспроизводимость, инварианты, корректность показателей.

Запуск: python check_day6.py
"""
import hashlib

import numpy as np
import pandas as pd

from config import DATA_PATH, SEED
from generate_sales import build_sales, to_csv_bytes
from sales_metrics import (filter_sales, load_sales, order_revenue,
                           paid_with_revenue, revenue_over_time, summary,
                           top_products, validate)


def ok(message):
    print("OK  ", message)


# 1. Воспроизводимость: два запуска с одним seed дают одинаковые байты
first = to_csv_bytes(build_sales(SEED))
second = to_csv_bytes(build_sales(SEED))
assert hashlib.sha256(first).digest() == hashlib.sha256(second).digest()
ok("повторная генерация с тем же seed даёт идентичные 100 000 строк")

other = to_csv_bytes(build_sales(SEED + 1))
assert first != other
ok("другой seed даёт другой набор")

# 2. Файл на диске соответствует генератору
assert DATA_PATH.read_bytes() == first, "data/sales_100k.csv не соответствует seed в config.py"
ok("data/sales_100k.csv соответствует seed из config.py")

# 3. Инварианты
sales = load_sales()
validate(sales, n_rows=100_000)
ok("100 000 строк, sale_id уникален, нет пропусков")
ok("один customer_id и одна дата на order_id; у товара одна категория и цена")

# 4. Отменённые и возвращённые продажи исключены из выручки
paid = paid_with_revenue(sales)
assert paid["status"].eq("paid").all()
manual = int((sales.query("status == 'paid'").price.astype("int64")
              * sales.query("status == 'paid'").quantity.astype("int64")).sum())
assert int(paid.revenue.sum()) == manual
bad = sales.loc[sales.status != "paid"]
assert len(paid) + len(bad) == len(sales) and len(bad) > 0
ok("в выручку входят только paid; возвраты и отмены исключены")

# 5. Сумма месячных выручек равна общей
by_month = revenue_over_time(paid, "MS")
assert by_month.revenue.sum() == paid.revenue.sum()
assert by_month["orders"].sum() == paid.order_id.nunique()
ok("сумма месячных выручек равна общей выручке")

# 6. Средний чек считается по заказам, а не по строкам
s = summary(sales, paid)
assert abs(s["avg_check"] - order_revenue(paid).mean()) < 1e-9
assert s["avg_check"] > paid.revenue.mean()
assert s["orders"] < s["rows"]
ok("средний чек считается по заказам (он больше средней выручки строки)")

# 7. Фильтры и пустая выборка
q1 = filter_sales(sales, "2025-01-01", "2025-03-31", ["Книги"])
assert len(q1) > 0 and q1.category.eq("Книги").all()
assert q1.date.between("2025-01-01", "2025-03-31").all()
empty = filter_sales(sales, "2025-01-01", "2025-03-31", [])
assert empty.empty
e_paid = paid_with_revenue(empty)
e_sum = summary(empty, e_paid)
assert e_sum["rows"] == 0 and e_sum["revenue"] == 0 and e_sum["avg_check"] == 0
assert revenue_over_time(e_paid).empty and top_products(e_paid).empty
ok("пустая выборка обрабатывается без ошибок")

print("\nВсе проверки пройдены.")
