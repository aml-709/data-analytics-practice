"""Настройки проекта «День 9». Seed берётся из дня 6."""
import importlib.util
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DAY06_DIR = BASE_DIR.parent / "day06"


def _load_day06_config():
    spec = importlib.util.spec_from_file_location("day06_config", DAY06_DIR / "config.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SEED = _load_day06_config().SEED          # seed дня 6

# ---- Данные ----
N_ROWS = 1_000_000
BATCH_SIZE = 50_000                        # размер пакета входит в условия воспроизводимости
ORDERS_RATIO = 0.65                        # заказов на строку (как в дне 6: 65 000 на 100 000)
CUSTOMERS_RATIO = 0.12

DATA_DIR = BASE_DIR / "data"               # CSV и база: в .gitignore
CSV_PATH = DATA_DIR / "sales_1m.csv"
DB_PATH = DATA_DIR / "shop_large.db"       # отдельная база, shop.db не трогаем
RESULTS_DIR = BASE_DIR / "results"
QUERIES_PATH = BASE_DIR / "queries.sql"
README_PATH = BASE_DIR / "README.md"

# ---- Параметры запросов ----
Q1_START = "2025-07-01"                    # запрос 1: date >= Q1_START
Q2_START = "2025-11-24"                    # запрос 2: СВОЙ 7-дневный период (включительно)
Q2_END = "2025-11-30"

# ---- Условия измерений ----
REPEATS = 5                                # измеряемых запусков
WARMUP = 1                                 # прогрев (в результаты не входит)
CACHE_SIZE_KIB = 65536                     # PRAGMA cache_size одинаков для всех измерений
INSERT_ROWS = 200_000                      # строк для замера стоимости вставки
INSERT_REPEATS = 3

assert (date.fromisoformat(Q2_END) - date.fromisoformat(Q2_START)).days == 6, \
    "период второго запроса должен быть ровно 7 дней"
