"""Настройки проекта «День 8». Seed наследуется от дня 6."""
import importlib.util
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DAY06_DIR = BASE_DIR.parent / "day06"


def _load_day06_config():
    spec = importlib.util.spec_from_file_location("day06_config", DAY06_DIR / "config.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SEED = _load_day06_config().SEED

CLEAN_SALES_PATH = BASE_DIR.parent / "day07" / "data" / "clean" / "sales.csv"
DATA_DIR = BASE_DIR / "data"
CHARTS_DIR = BASE_DIR / "charts"
README_PATH = BASE_DIR / "README.md"

# ---- Правила сегментов ----
NEW_DAYS = 30            # «новые»: первая покупка не более 30 дней назад
REGULAR_ORDERS = 3       # «постоянные»: от 3 оплаченных заказов
AT_RISK_MIN_ORDERS = 2   # «в зоне риска»: ранее минимум 2 заказа
AT_RISK_DAYS = 90        # ИНДИВИДУАЛЬНЫЙ ПОРОГ зоны риска (допустимо 60-120 дней)
ALT_AT_RISK_DAYS = 60    # второй вариант для сравнения (тоже 60-120)

BACKTEST_DAYS = 184      # проверка порога «задним числом»: прогноз на последние ~6 месяцев

assert 60 <= AT_RISK_DAYS <= 120, "порог зоны риска должен быть от 60 до 120 дней"
assert 60 <= ALT_AT_RISK_DAYS <= 120 and ALT_AT_RISK_DAYS != AT_RISK_DAYS
