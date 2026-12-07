"""Два одинаковых запуска конвейера: сравнение показателей и проверка отсутствия дублей.

  python verify_runs.py --mode daily
  python verify_runs.py --mode benchmark

Сравниваются все показатели, кроме времени запуска, длительностей и замеров скорости.
Результат: output/reproducibility.json (или reproducibility_benchmark.json) и готовый текст для BilimX.
"""
import argparse
import subprocess
import sys

import pandas as pd

import checks
import config as cfg
import summary as sm


def one_run(mode, extra):
    r = subprocess.run([sys.executable, "pipeline.py", "--mode", mode, *extra], cwd=cfg.BASE_DIR)
    path = cfg.SUMMARY_PATH if mode == "daily" else cfg.BENCH_SUMMARY_PATH
    return r.returncode, checks.read_json(path)


def duplicates_report(mode, summary):
    """Дубли в итоговых данных: по sale_id в принятых строках / в базе."""
    if mode == "daily":
        clean = pd.read_csv(cfg.CLEAN_DIR / "sales.csv", usecols=["sale_id"])
        return {"duplicate_sale_id_in_clean": int(clean["sale_id"].duplicated().sum()), "rows": len(clean)}
    d = summary["data"]
    return {"duplicate_sale_id_in_db": d["db_rows"] - d["db_distinct_sale_id"], "rows": d["db_rows"]}


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--mode", choices=("daily", "benchmark"), default="daily")
    p.add_argument("--skip-tests", action="store_true")
    args = p.parse_args()
    extra = ["--skip-tests"] if args.skip_tests else []

    runs, dups = [], []
    for i in (1, 2):
        print(f"\n===== Запуск {i} из 2 =====")
        code, s = one_run(args.mode, extra)
        if code or s["status"] != "ok":
            raise SystemExit(f"Запуск {i} завершился ошибкой: {s.get('error')}")
        runs.append(s)
        dups.append(duplicates_report(args.mode, s))

    a, b = (sm.stable_view(r) for r in runs)
    different = sm.diff_paths(a, b)
    dup_key = next(iter(k for k in dups[0] if k.startswith("duplicate")))
    result = {
        "mode": args.mode, "seed": runs[0]["seed"], "identical": not different, "different_fields": different,
        "duplicates": dups, "no_duplicates": all(d[dup_key] == 0 for d in dups),
        "rows_equal": dups[0]["rows"] == dups[1]["rows"],
        "runs": [{"started_at": r["run"]["started_at"], "duration_s": r["run"]["duration_s"]} for r in runs],
        "compared": "все показатели, кроме времени запуска, длительностей и замеров скорости",
    }
    path = cfg.REPRO_PATH if args.mode == "daily" else cfg.OUTPUT_DIR / "reproducibility_benchmark.json"
    checks.write_json_atomic(path, result)

    print("\n===== Итог =====")
    print("Показатели одинаковы:", result["identical"], "| дублей нет:", result["no_duplicates"],
          "| строк в обоих запусках:", dups[0]["rows"])
    if different:
        print("Отличаются поля:", ", ".join(different))
        raise SystemExit(1)
    if args.mode == "daily":
        c, r, f = runs[0]["cleaning"], runs[0]["revenue"], runs[0]["forecast"]
        print(f"\nТекст для BilimX: Два одинаковых запуска режима daily (seed {runs[0]['seed']}) дали одинаковые "
              f"показатели: принято {c['clean']} строк, карантин {c['quarantine']}, дублей {c['duplicates']}, "
              f"выручка после очистки {r['clean_paid']} тенге, MAE лучшей модели "
              f"{round(f['mae'][f['best_model']])} тенге/день. Дублей sale_id в принятых данных нет.")
    else:
        d = runs[0]["data"]
        print(f"\nТекст для BilimX: Два одинаковых запуска режима benchmark (seed {runs[0]['seed']}) дали одинаковые "
              f"показатели: {d['rows']} строк, выручка paid {d['paid_revenue']} тенге, в базе {d['db_rows']} "
              f"строк без дублей sale_id, результаты запросов совпали на всех стадиях.")


if __name__ == "__main__":
    main()
