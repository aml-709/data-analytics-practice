-- Запросы дня 9. Блоки разделены строками "-- name: <имя>";
-- benchmark.py читает этот файл, параметры :имя подставляются из config.py.

-- name: q1
-- Запрос 1 (низкая селективность): оплаченные продажи со второго полугодия, выручка по категориям.
SELECT category, SUM(price * quantity) AS revenue
FROM sales_large
WHERE status = 'paid' AND date >= :q1_start
GROUP BY category
ORDER BY revenue DESC;

-- name: q2
-- Запрос 2 (высокая селективность): оплаченные продажи за свой 7-дневный период.
SELECT category, SUM(price * quantity) AS revenue
FROM sales_large
WHERE status = 'paid' AND date BETWEEN :q2_start AND :q2_end
GROUP BY category
ORDER BY revenue DESC;

-- name: create_index
-- Обязательный составной индекс по заданию.
CREATE INDEX idx_sales_status_date ON sales_large(status, date);

-- name: drop_index
DROP INDEX IF EXISTS idx_sales_status_date;

-- name: create_covering_index
-- ДОПОЛНИТЕЛЬНО: покрывающий индекс, содержит все столбцы, нужные запросам.
CREATE INDEX idx_sales_covering ON sales_large(status, date, category, price, quantity);

-- name: drop_covering_index
DROP INDEX IF EXISTS idx_sales_covering;

-- name: count_q1
SELECT COUNT(*) FROM sales_large WHERE status = 'paid' AND date >= :q1_start;

-- name: count_q2
SELECT COUNT(*) FROM sales_large WHERE status = 'paid' AND date BETWEEN :q2_start AND :q2_end;
