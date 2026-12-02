"""Общие настройки проекта «День 6»."""
from pathlib import Path

# ВАЖНО: замените на последние четыре цифры своего студенческого номера
# (или на четыре цифры, выданные преподавателем).
# Значение 42 взято из стартового кода урока и служит только заглушкой.
SEED = 42

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "data" / "sales_100k.csv"
CHARTS_DIR = BASE_DIR / "charts"
README_PATH = BASE_DIR / "README.md"
