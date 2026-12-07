"""Проверки входов и выходов этапов. Функции только читают файлы и ничего не меняют."""
import hashlib
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

import pandas as pd

import config as cfg


class StageFailure(Exception):
    """Этап остановил конвейер: хранит имя этапа и понятную причину."""

    def __init__(self, stage, reason):
        super().__init__(f"{stage}: {reason}")
        self.stage, self.reason = stage, reason


class Checker:
    """Накапливает проверки этапа; raise_if_failed() останавливает конвейер."""

    def __init__(self, stage):
        self.stage, self.items = stage, []

    def add(self, name, ok, detail=""):
        self.items.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        return bool(ok)

    def raise_if_failed(self):
        bad = [c for c in self.items if not c["ok"]]
        if bad:
            raise StageFailure(self.stage, "; ".join(
                f"{c['name']} ({c['detail']})" if c["detail"] else c["name"] for c in bad))


# ------------------------------------------------------------------ утилиты
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json_atomic(path, obj):
    """Пишет JSON во временный файл рядом и заменяет им целевой: при сбое
    остаётся прежний файл, а не наполовину записанный."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def rel(path):
    """Путь относительно корня репозитория с прямыми слэшами (для summary.json)."""
    try:
        return Path(path).resolve().relative_to(cfg.ROOT).as_posix()
    except ValueError:
        return Path(path).as_posix()


def finite_positive(x):
    return isinstance(x, (int, float)) and math.isfinite(x) and x > 0


# ------------------------------------------------------------------ файлы
def check_fresh(ck, paths, since):
    """Файл есть, не пустой и записан во время этого запуска (не остался от прошлого)."""
    for p in paths:
        p = Path(p)
        if not p.exists():
            ck.add(f"файл создан: {p.name}", False, "файла нет")
        elif p.stat().st_size == 0:
            ck.add(f"файл создан: {p.name}", False, "файл пустой")
        elif p.stat().st_mtime < since - 2:
            ck.add(f"файл обновлён: {p.name}", False, "устаревший: этап его не перезаписал")
        else:
            ck.add(f"файл обновлён: {p.name}", True)


def check_raw_sales(ck, path, expected_rows):
    df = pd.read_csv(path)
    ck.add("число строк", len(df) == expected_rows, f"{len(df)} вместо {expected_rows}")
    ck.add("sale_id уникален", df["sale_id"].is_unique, f"{int(df['sale_id'].duplicated().sum())} повторов")
    ck.add("sale_id без пропусков", df["sale_id"].notna().all())
    ck.add("sale_id = 1..N без пропусков в нумерации", set(df["sale_id"]) == set(range(1, len(df) + 1)))
    return len(df)


# ------------------------------------------------------------------ очистка
def quarantine_rule(report, warn=None, limit=None):
    """Индивидуальное правило: доля карантина. ok / warn / stop."""
    warn = cfg.QUARANTINE_WARN_SHARE if warn is None else warn
    limit = cfg.QUARANTINE_MAX_SHARE if limit is None else limit
    n = report["input_rows"]
    value = report["outcomes"]["quarantine"] / n if n else 0.0
    status = "stop" if value > limit else "warn" if value > warn else "ok"
    return {"name": "Доля карантина", "value": round(value, 6), "warn_threshold": warn,
            "max_threshold": limit, "status": status,
            "description": f"карантин ≤ {limit:.0%} входных строк (предупреждение от {warn:.0%}); "
                           "выше порога конвейер останавливается и не подменяет принятые данные"}


def check_clean_outputs(ck, out_dir, report):
    out_dir = Path(out_dir)
    rules = cfg.load_module(cfg.DAYS[7] / "config.py", "day07_config")
    clean = pd.read_csv(out_dir / "sales.csv")
    quarantine = pd.read_csv(out_dir / "quarantine.csv")
    duplicates = pd.read_csv(out_dir / "duplicates.csv")
    o = report["outcomes"]
    ck.add("столбцы принятых строк", list(clean.columns) == list(rules.COLUMNS), str(list(clean.columns)))
    ck.add("строк принято = отчёту", len(clean) == o["clean"], f"{len(clean)} и {o['clean']}")
    ck.add("строк в карантине = отчёту", len(quarantine) == o["quarantine"], f"{len(quarantine)} и {o['quarantine']}")
    ck.add("дублей = отчёту", len(duplicates) == o["duplicates"], f"{len(duplicates)} и {o['duplicates']}")
    total = len(clean) + len(quarantine) + len(duplicates)
    ck.add("баланс: вход = принято + дубли + карантин", total == report["input_rows"],
           f"{total} и {report['input_rows']}")
    ck.add("sale_id уникален в принятых", clean["sale_id"].is_unique,
           f"{int(clean['sale_id'].duplicated().sum())} повторов")
    ck.add("нет пропусков в принятых", not clean.isna().any().any())
    ck.add("цена не отрицательна", (clean["price"] >= 0).all())
    ck.add("количество положительно", (clean["quantity"] > 0).all())
    ck.add("статусы из списка", clean["status"].isin(rules.ALLOWED_STATUSES).all())
    ck.add("категории из списка", clean["category"].isin(rules.ALLOWED_CATEGORIES).all())
    q_ids = set(quarantine["sale_id"].dropna().astype("int64"))
    ck.add("карантин не пересекается с принятыми", not (q_ids & set(clean["sale_id"])))
    return {"clean_rows": len(clean), "paid_revenue": paid_revenue(clean)}


def paid_revenue(df):
    paid = df[df["status"] == "paid"]
    return int((paid["price"].astype("int64") * paid["quantity"].astype("int64")).sum())


def check_reconciliation(ck, recon, clean_paid):
    ck.add("расхождение выручки объяснено карантином", recon["unexplained"] == 0,
           f"необъяснённо {recon['unexplained']}")
    ck.add("принятые строки совпадают с исходными", recon["clean_rows_with_values_different_from_original"] == 0
           and recon["clean_rows_not_found_in_original"] == 0)
    ck.add("выручка сверки = выручке принятых строк", recon["clean_paid_revenue"] == clean_paid,
           f"{recon['clean_paid_revenue']} и {clean_paid}")


# ------------------------------------------------------------------ сегменты и прогноз
def check_segments(ck, results, segments_csv, clean_paid, seed):
    seg = pd.read_csv(segments_csv)
    d = results["data"]
    ck.add("seed этапа = seed конвейера", results["seed"] == seed, f"{results['seed']} и {seed}")
    ck.add("клиент в одном сегменте", seg["customer_id"].is_unique)
    ck.add("клиентов = отчёту", len(seg) == d["customers"], f"{len(seg)} и {d['customers']}")
    table = [r for r in results["summary"] if r["segment"] != "Итого"]   # строка «Итого» не сегмент
    ck.add("сумма клиентов по сегментам", sum(r["customers"] for r in table) == d["customers"])
    ck.add("сегменты полные (нет пустых)", seg["segment"].notna().all())
    ck.add("выручка в сегментах = принятой выручке",
           sum(r["revenue"] for r in table) + d["paid_revenue_excluded"] == clean_paid,
           f"{sum(r['revenue'] for r in table)} и {clean_paid}")
    ck.add("доли клиентов = 100%", abs(sum(r["customers_share_pct"] for r in table) - 100) < 0.05)
    ck.add("доли выручки = 100%", abs(sum(r["revenue_share_pct"] for r in table) - 100) < 0.05)
    ck.add("внутренние проверки этапа", all(c["ok"] for c in results["checks"]),
           f"{sum(not c['ok'] for c in results['checks'])} не пройдено")


def check_forecast(ck, results, seed):
    ck.add("seed этапа = seed конвейера", results["seed"] == seed)
    tr, te = results["split"]["train"], results["split"]["test"]
    ck.add("тест позже обучения", te[0] > tr[1], f"{te[0]} и {tr[1]}")
    ck.add("в тесте 30 дней", te[2] == 30)
    for model, m in results["test_metrics"].items():
        ck.add(f"MAE {model} конечна и положительна", finite_positive(m["mae"]))
    nd = pd.Timestamp(results["data"]["period_end"]) + pd.Timedelta(days=1)
    ck.add("прогноз на день после периода", results["next_day"]["target_date"] == str(nd.date()))


def revenue_concentration(segments_csv, share=None):
    """Индивидуальная метрика: доля выручки, которую дают верхние share клиентов."""
    share = cfg.TOP_CLIENTS_SHARE if share is None else share
    m = pd.read_csv(segments_csv)["monetary"].sort_values(ascending=False).to_numpy()
    k = max(1, int(round(len(m) * share)))
    total = m.sum()
    return {"name": "Концентрация выручки", "top_share_of_clients": share, "top_clients": k,
            "value": round(float(m[:k].sum() / total), 6) if total else 0.0,
            "definition": f"доля выручки, которую приносят {share:.0%} самых доходных клиентов"}


# ------------------------------------------------------------------ SQL-эксперимент
def check_benchmark(ck, gen, load, bench, rows):
    ck.add("сгенерировано строк", gen["rows"] == rows, f"{gen['rows']} и {rows}")
    ck.add("sale_id уникален (CSV)", gen["sale_id_unique_1_to_n"] and gen["duplicate_sale_ids"] == 0)
    ck.add("загрузка: все проверки", all(load["checks"].values()),
           ", ".join(k for k, v in load["checks"].items() if not v))
    ck.add("в базе нет дублей", load["sql"]["distinct_sale_id"] == load["sql"]["count"] == rows)
    ck.add("результаты запросов = CSV", all(bench["correctness"]["sql_before_equals_csv"].values()))
    ck.add("результаты одинаковы на всех стадиях", bench["correctness"]["results_equal_across_stages"])


# ------------------------------------------------------------------ защита от больших файлов
def large_unignored_files(root=None, limit_mb=None):
    """Файлы крупнее порога, которые git не игнорирует. (None, причина), если git недоступен."""
    root = Path(root or cfg.ROOT)
    limit = (cfg.LARGE_FILE_MB if limit_mb is None else limit_mb) * 1024 * 1024
    try:
        inside = subprocess.run(["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
                                capture_output=True, text=True)
    except OSError:
        return None, "git не найден"
    if inside.returncode:
        return None, "папка не является репозиторием git"
    big = []
    for p in root.rglob("*"):
        if ".git" in p.parts or ".venv" in p.parts or "venv" in p.parts or not p.is_file():
            continue
        if p.stat().st_size > limit:
            ignored = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", str(p)]).returncode == 0
            if not ignored:
                big.append(f"{p.relative_to(root).as_posix()} ({p.stat().st_size / 1e6:.0f} МБ)")
    return big, ""
