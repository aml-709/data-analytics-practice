"""Общие настройки проекта «День 7». Seed берётся из дня 6."""
import importlib.util
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DAY06_DIR = BASE_DIR.parent / "day06"


def _load_day06_config():
    spec = importlib.util.spec_from_file_location("day06_config", DAY06_DIR / "config.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SEED = _load_day06_config().SEED   # индивидуальный seed дня 6

ORIGINAL_PATH = DAY06_DIR / "data" / "sales_100k.csv"        # сырьё дня 6 (не изменяется)
CORRUPTED_PATH = BASE_DIR / "data" / "sales_corrupted.csv"   # вход конвейера очистки
MANIFEST_PATH = BASE_DIR / "data" / "corruption_manifest.json"
CLEAN_DIR = BASE_DIR / "data" / "clean"
REPORTS_DIR = BASE_DIR / "reports"
README_PATH = BASE_DIR / "README.md"

# Ссылка на отчёт для дашборда (замените, если репозиторий называется иначе)
REPORT_URL = ("https://github.com/aml-709/data-analytics-practice/blob/main/"
              "day07/data/clean/cleaning_report.json")

COLUMNS = ["sale_id", "order_id", "customer_id", "date", "product_id",
           "category", "quantity", "price", "status"]
ALLOWED_STATUSES = ("paid", "returned", "cancelled")
ALLOWED_CATEGORIES = ("Электроника", "Книги", "Дом", "Спорт")
