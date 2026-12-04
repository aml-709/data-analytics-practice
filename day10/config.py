"""Настройки проекта «День 10». Seed наследуется от дня 6."""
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

TEST_DAYS = 30           # тест: последние 30 дней
VALIDATION_DAYS = 30     # валидация для выбора окна: 30 дней перед тестом (внутри обучения)
BASELINE_LAG = 7         # базовая модель: «как 7 дней назад»
WINDOWS = (7, 14)        # индивидуальное условие: сравнение окон скользящего среднего

assert 7 in WINDOWS and 14 in WINDOWS
