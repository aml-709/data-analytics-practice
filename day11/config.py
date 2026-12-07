"""Настройки конвейера «День 11». Секретов здесь нет; seed берётся из дня 6."""
import importlib.util
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parent
DAYS = {n: ROOT / f"day{n:02d}" for n in (6, 7, 8, 9, 10)}


def load_module(path, name):
    """Загружает чужой config.py по пути (у каждого дня свой config)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_seed():
    """Единственный источник seed: day06/config.py (как требует задание дня 6)."""
    return load_module(DAYS[6] / "config.py", "day06_config").SEED


SEED_PLACEHOLDER = 42       # значение-заглушка из стартового кода

# ---- Выходные файлы конвейера ----
OUTPUT_DIR = BASE_DIR / "output"
STAGING_DIR = OUTPUT_DIR / ".staging"                # временная папка очистки (в .gitignore)
SUMMARY_PATH = OUTPUT_DIR / "summary.json"           # режим daily
BENCH_SUMMARY_PATH = OUTPUT_DIR / "summary_benchmark.json"   # режим benchmark
REPRO_PATH = OUTPUT_DIR / "reproducibility.json"     # результат двух одинаковых запусков
LOG_PATH = OUTPUT_DIR / "run_log.jsonl"              # журнал этапов (без персональных данных)

# ---- Ожидания по данным ----
DAILY_ROWS = 100_000          # размер набора дня 6
BENCH_ROWS = 1_000_000        # размер набора дня 9
STAGE_TIMEOUT_S = 1800        # лимит одного этапа, секунды

# ---- Индивидуальное условие ----
# Метрика: доля выручки, которую приносят самые доходные клиенты (концентрация выручки).
TOP_CLIENTS_SHARE = 0.10      # «самые доходные» = верхние 10% клиентов по выручке
# Автоматическое правило: контроль доли карантина. Выше MAX конвейер останавливается,
# выше WARN пишется предупреждение. Порог можно задать и ключом --quarantine-max.
QUARANTINE_WARN_SHARE = 0.05
QUARANTINE_MAX_SHARE = 0.10

# ---- Защита от случайной публикации больших файлов ----
LARGE_FILE_MB = 20            # файл больше этого размера должен быть в .gitignore

# ---- Пути артефактов этапов ----
RAW_PATH = DAYS[6] / "data" / "sales_100k.csv"
CORRUPTED_PATH = DAYS[7] / "data" / "sales_corrupted.csv"
MANIFEST_PATH = DAYS[7] / "data" / "corruption_manifest.json"
CLEAN_DIR = DAYS[7] / "data" / "clean"
RECON_JSON = DAYS[7] / "reports" / "revenue_reconciliation.json"
SEGMENTS_JSON = DAYS[8] / "data" / "segmentation_results.json"
SEGMENTS_CSV = DAYS[8] / "data" / "customer_segments.csv"
FORECAST_JSON = DAYS[10] / "data" / "forecast_results.json"
FORECAST_CSV = DAYS[10] / "data" / "test_forecasts.csv"
BENCH_DIR = DAYS[9] / "results"
