"""Собирает README.md из результатов (числа всегда актуальны).

Запуск: python build_readme.py   (после generate_million, load_million и benchmark)
"""
import json

import config as cfg

R = cfg.RESULTS_DIR
gen = json.loads((R / "generation_report.json").read_text(encoding="utf-8"))
load = json.loads((R / "load_report.json").read_text(encoding="utf-8"))
bench = json.loads((R / "benchmark_report.json").read_text(encoding="utf-8"))
queries_text = cfg.QUERIES_PATH.read_text(encoding="utf-8")

env, st, sel = bench["environment"], bench["stages"], bench["selectivity"]
ins = bench["insert_overhead"]


def n(v):
    return f"{v:,.0f}".replace(",", " ")


def fs(v, d=4):
    return f"{v:.{d}f}".replace(".", ",")


def mb(b):
    return f"{b / 1e6:.1f}".replace(".", ",")


def pct(v, d=1):
    return f"{v * 100:.{d}f}".replace(".", ",") + "%"


def q(stage, qn):
    return st[stage]["queries"][qn]


def ratio(qn, stage="index"):
    return q("before", qn)["median"] / q(stage, qn)["median"]


def overlap(qn, stage="index"):
    b, a = q("before", qn), q(stage, qn)
    return a["max"] >= b["min"] and b["max"] >= a["min"]


def verdict(qn, stage="index"):
    r = ratio(qn, stage)
    if r >= 1.2:
        return f"ускорил запрос в {fs(r, 1)} раза"
    if r <= 1 / 1.2:
        return f"**замедлил** запрос в {fs(1 / r, 1)} раза"
    return "практически не изменил время"


# ---------- таблицы ----------
STAGE_TITLES = {"before": "без индекса", "index": "с индексом idx_sales_status_date",
                "covering_extra": "доп.: покрывающий индекс idx_sales_covering"}
time_rows = []
for qn in ("q1", "q2"):
    for stage, info in st.items():
        d = info["queries"][qn]
        times = " / ".join(fs(t, 3) for t in d["times"])
        time_rows.append(f"| {qn.upper()} | {STAGE_TITLES[stage]} | {times} | **{fs(d['median'])}** "
                         f"| ×{fs(ratio(qn, stage), 2)} |")
time_table = "\n".join(time_rows)

plan_blocks = []
for qn in ("q1", "q2"):
    plan_blocks.append(f"**{qn.upper()}**")
    for stage, info in st.items():
        plan_blocks.append(f"{STAGE_TITLES[stage]}:\n```\n" + "\n".join(info["queries"][qn]["plan"]) + "\n```")
plans = "\n\n".join(plan_blocks)

size_rows = "\n".join(
    f"| {STAGE_TITLES[s]} | {mb(i['sizes']['file_bytes'])} | "
    f"{'-' if i['create_index_seconds'] is None else fs(i['create_index_seconds'], 2)} |"
    for s, i in st.items())
index_growth = st["index"]["sizes"]["file_bytes"] - st["before"]["sizes"]["file_bytes"]

# ---------- анализ ----------
def analysis(qn, title):
    s = sel[qn]
    r = ratio(qn)
    plan = " ".join(q("index", qn)["plan"])
    parts = [f"**{title}.** Фильтр отбирает {n(s['matched_rows'])} строк ({pct(s['share'])} таблицы). "
             f"Обязательный индекс {verdict(qn)}: медиана {fs(q('before', qn)['median'], 3)} с → "
             f"{fs(q('index', qn)['median'], 3)} с (×{fs(r, 2)})."]
    uses_index = "idx_sales_status_date" in plan
    if uses_index and r < 1:
        parts.append("План использует индекс, но это не значит, что запрос стал быстрее: "
                     "EXPLAIN QUERY PLAN показывает выбранный способ выполнения, а не его время.")
    if s["share"] > 0.2:
        parts.append(
            "Причина в низкой селективности: условию подходит большая доля строк, а индекс (status, date) "
            "не содержит столбцов category, price и quantity. Для каждой найденной записи SQLite должен "
            "перейти в таблицу за этими значениями, то есть выполнить около "
            f"{n(s['matched_rows'])} переходов, и это дороже одного последовательного прохода по таблице.")
    elif s["share"] < 0.1:
        parts.append(
            "Причина в высокой селективности: индекс позволяет прочитать только нужный диапазон дат "
            "для статуса paid, а не всю таблицу, поэтому переходов в таблицу мало.")
    if overlap(qn):
        parts.append("Диапазоны отдельных замеров до и после пересекаются, поэтому вывод о разнице "
                     "нужно считать ненадёжным.")
    cov = ratio(qn, "covering_extra")
    parts.append(f"Дополнительно: покрывающий индекс дал ×{fs(cov, 2)}, потому что запрос целиком "
                 "выполняется по индексу без обращения к таблице (в плане COVERING INDEX).")
    return " ".join(parts)


tradeoff = (
    f"Индекс ускоряет чтение, если условие избирательно и (в идеале) все нужные столбцы лежат в самом индексе. "
    f"За это платят записью и местом: вставка {n(ins['rows'])} строк заняла {fs(ins['no_index']['median'], 2)} с без индекса и "
    f"{fs(ins['with_index']['median'], 2)} с с индексом (×{fs(ins['slowdown'], 2)}), потому что каждая вставка обновляет и таблицу, "
    f"и дерево индекса; файл базы с индексом больше в ×{fs(ins['size_growth'], 2)} раза "
    f"(на миллионе строк индекс добавил {mb(index_growth)} МБ, создание заняло "
    f"{fs(st['index']['create_index_seconds'], 2)} с). Так же дороже UPDATE и DELETE по индексируемым столбцам. "
    f"Поэтому индексы создают под реальные частые запросы, а не «на всякий случай», и после создания "
    f"обязательно проверяют результат и время на тех запросах, ради которых он нужен."
)

checks = bench["correctness"]
load_checks = "\n".join(f"- {k}: {'да' if v else 'НЕТ'}" for k, v in load["checks"].items())
status_counts = ", ".join(f"{k}: {n(v)}" for k, v in gen["status_counts"].items())

readme = f"""# День 9. Миллион записей и оптимизация SQL

Синтетический набор из 1 000 000 строк загружается пакетами в отдельную базу SQLite, затем два запроса сравниваются до и после создания индекса. Все данные **вымышленные**.

**Seed (из дня 6): {cfg.SEED:04d}** · **Свой 7-дневный период для запроса 2: {cfg.Q2_START} .. {cfg.Q2_END}** (включительно)

## Команды
Выполняются из папки `day09` одной последовательностью:
```
python -m pip install -r requirements.txt
python generate_million.py     # data/sales_1m.csv (1 000 000 строк, пакеты по {n(cfg.BATCH_SIZE)})
python load_million.py         # data/shop_large.db, контроль итогов CSV и SQL
python benchmark.py            # измерения, планы, проверка результатов -> results/
python test_day9.py            # тесты на небольших данных
python build_readme.py         # обновляет этот README
```
Миллионный CSV и база лежат в `data/` и перечислены в `.gitignore`: они восстанавливаются командами выше. Файл `shop.db` первых дней не затрагивается (загрузчик отказывается писать в файл с таким именем).

## Файлы
| Файл | Назначение |
|------|------------|
| `generate_million.py` | генератор: пакеты по {n(cfg.BATCH_SIZE)} строк, один `np.random.default_rng(seed)`, заголовок один раз |
| `load_million.py` | пакетная загрузка в `data/shop_large.db`, COUNT после каждого пакета, итоговые проверки |
| `queries.sql` | запросы, `CREATE INDEX` и вспомогательные команды |
| `benchmark.py` | измерения (5 запусков), планы, проверка корректности, замер вставки |
| `results/benchmark_runs.csv` | все 5 измерений каждого запроса на каждой стадии |
| `results/benchmark_summary.csv` | медианы, минимум, максимум, ускорение |
| `results/query_plans.txt` | планы EXPLAIN QUERY PLAN |
| `results/*.json` | отчёты генерации, загрузки и измерений |
| `test_day9.py` | тесты (8 штук) |

## Данные
- Строк: {n(gen['rows'])} в {gen['batches']} пакетах; размер CSV {mb(gen['csv_size_bytes'])} МБ; заголовок в файле встречается {gen['header_lines_in_file']} раз.
- `sale_id` уникален и лежит в диапазоне 1..{n(gen['n_rows'])}: {'да' if gen['sale_id_unique_1_to_n'] else 'НЕТ'} (дубликатов {gen['duplicate_sale_ids']}, вне диапазона {gen['sale_id_out_of_range']}).
- Даты: {gen['date_min']} .. {gen['date_max']}; пропусков {gen['nulls']}; статусы: {status_counts}.
- Воспроизводимость: при одинаковых seed, числе строк и размере пакета файл одинаковый (sha256 `{gen['csv_sha256'][:16]}…`); это проверяется в тестах.
- Память: данные не хранятся целиком, каждый пакет записывается и освобождается; в памяти остаются только массивы заказов.

## Загрузка в SQLite
Загружено {n(load['rows_loaded'])} строк за {fs(load['load_seconds'], 2)} с пакетами по {n(cfg.BATCH_SIZE)} ({load['batches']} пакетов), размер базы {mb(load['db_size_bytes'])} МБ. После каждого пакета сравнивается `COUNT(*)` с числом прочитанных строк.

| Показатель | CSV | SQL |
|------------|-----|-----|
| Строк | {n(load['csv']['rows'])} | {n(load['sql']['count'])} |
| Выручка оплаченных (цена × количество), тенге | {n(load['csv']['paid_revenue'])} | {n(load['sql']['paid_revenue'])} |
| Период дат | {load['csv']['date_min']} .. {load['csv']['date_max']} | {load['sql']['date_min']} .. {load['sql']['date_max']} |

{load_checks}

## Условия измерений
| Параметр | Значение |
|----------|----------|
| Python / SQLite | {env['python']} / {env['sqlite']} |
| Платформа | {env['platform']}, процессоров: {env['cpu_count']} |
| Страница / кэш SQLite | {env['page_size']} байт / {n(env['cache_size_kib'])} КиБ (`PRAGMA cache_size`), режим журнала {env['journal_mode']} |
| Прогревочных / измеряемых запусков | {env['warmup_runs']} (не учитывается) / {env['measured_runs']} |
| База | одна и та же `shop_large.db`; между стадиями индекс удаляется, в конце `DROP INDEX` + `VACUUM` |

Время считается от `execute()` до `fetchall()`. Итог по каждому запросу: медиана пяти запусков. Абсолютные времена зависят от компьютера и нагрузки, поэтому сравниваются отношения на одной машине.

## Запросы
Запрос 1 (низкая селективность) и запрос 2 (высокая селективность, свой 7-дневный период):
```sql
{bench['queries_sql']['q1']}

{bench['queries_sql']['q2']}
```
Селективность: запрос 1 отбирает {n(sel['q1']['matched_rows'])} строк ({pct(sel['q1']['share'])}), запрос 2: {n(sel['q2']['matched_rows'])} строк ({pct(sel['q2']['share'])}).

Индекс по заданию: `CREATE INDEX idx_sales_status_date ON sales_large(status, date);`

## Результаты
Времена пяти запусков (секунды), медиана и ускорение относительно «без индекса» (×{fs(1, 2)} = без изменений, меньше 1 = медленнее):

| Запрос | Стадия | 5 измерений, с | Медиана, с | Ускорение |
|--------|--------|----------------|------------|-----------|
{time_table}

### Планы EXPLAIN QUERY PLAN
{plans}

### Размер базы и создание индекса
| Стадия | Размер файла, МБ | CREATE INDEX, с |
|--------|------------------|-----------------|
{size_rows}

## Корректность
- Результаты каждого запроса одинаковы на всех стадиях (до индекса, с индексом, с покрывающим индексом): {'да' if checks['results_equal_across_stages'] else 'НЕТ'}.
- Результаты SQL до индекса совпадают с независимым расчётом по CSV: Q1 {'да' if checks['sql_before_equals_csv']['q1'] else 'НЕТ'}, Q2 {'да' if checks['sql_before_equals_csv']['q2'] else 'НЕТ'}.
- Скорость сравнивается только после этих проверок: `benchmark.py` завершается ошибкой, если результаты отличаются.

## Анализ результата
{analysis('q1', 'Запрос 1')}

{analysis('q2', 'Запрос 2')}

## Компромисс индекса: чтение и вставка
{tradeoff}

## Для сдачи
Медианы времени (секунды), без индекса → с индексом idx_sales_status_date: запрос 1: {fs(q('before', 'q1')['median'], 3)} → {fs(q('index', 'q1')['median'], 3)} (×{fs(ratio('q1'), 2)}); запрос 2: {fs(q('before', 'q2')['median'], 3)} → {fs(q('index', 'q2')['median'], 3)} (×{fs(ratio('q2'), 2)}). Seed {cfg.SEED:04d}, период запроса 2: {cfg.Q2_START} .. {cfg.Q2_END}.
"""
cfg.README_PATH.write_text(readme, encoding="utf-8")
print(readme.split("## Для сдачи")[1].strip())
print("\nREADME.md обновлён.")
