"""Собирает README.md из результатов очистки и сверки (числа всегда актуальны).

Запуск: python build_readme.py
"""
import json

from config import CLEAN_DIR, MANIFEST_PATH, README_PATH, REPORTS_DIR, SEED


def n(value):
    return f"{value:,}".replace(",", " ")


def pct(value, digits=2):
    return f"{value * 100:.{digits}f}".replace(".", ",") + "%"


manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
report = json.loads((CLEAN_DIR / "cleaning_report.json").read_text(encoding="utf-8"))
recon = json.loads((REPORTS_DIR / "revenue_reconciliation.json").read_text(encoding="utf-8"))
o = report["outcomes"]

reason_rows = "\n".join(
    f"| `{k}` | {v} |" for k, v in report["quarantine_by_primary_reason"].items())
corr = report["corrections_applied_to_clean_rows"]
loss_rows = "\n".join(
    f"| {k} | {v['rows']} | {n(v['lost_revenue'])} |" for k, v in recon["lost_by_reason"].items())
type_rows = "\n".join(
    f"| `{k}` | {v['count']} | {'принимается после исправления' if v['outcome'] == 'clean' else 'карантин' if v['outcome'] == 'quarantine' else 'дубль'} |"
    for k, v in manifest["types"].items())

summary = (f"Из {n(report['input_rows'])} входных строк принято {n(o['clean'])}, "
           f"в карантин отклонено {n(o['quarantine'])} ({pct(report['quarantine_share'])}), "
           f"{n(o['duplicates'])} строк признано дублями по sale_id. "
           f"Выручка по очищенному набору {n(recon['clean_paid_revenue'])} тенге против "
           f"{n(recon['original_paid_revenue'])} в исходных данных; расхождение "
           f"{n(recon['difference'])} тенге полностью объясняется строками карантина.")

readme = f"""# День 7. Автоматическая очистка повреждённых данных

Конвейер принимает повреждённый CSV на основе данных дня 6, сохраняет сырьё, выпускает очищенный набор, карантин, список дублей и журнал каждого исправления. Все данные **вымышленные**.

**Seed (из дня 6): {SEED:04d}**

## Команды
Выполняются из папки `day07` (перед этим в `day06` должен быть создан `data/sales_100k.csv`: `python generate_sales.py`):
```
python -m pip install -r requirements.txt
python corrupt_sales.py        # создаёт data/sales_corrupted.csv (исходник дня 6 не меняется)
python clean_sales.py          # очистка: data/clean/*
python reconcile_revenue.py    # сверка выручки: reports/*
python test_clean_sales.py     # тесты
python build_readme.py         # обновляет этот README
python -m streamlit run dashboard.py
```

## Файлы
| Файл | Назначение |
|------|------------|
| `corrupt_sales.py` | вносит {pct(manifest['affected_share'], 1)} ошибок с фиксированным seed |
| `clean_sales.py` | очистка, карантин, дубли, журнал |
| `reconcile_revenue.py` | сверка выручки до порчи и после очистки |
| `test_clean_sales.py` | тесты (12 штук) |
| `dashboard.py` | доля отклонённых строк, причины, выручка до и после |
| `data/sales_corrupted.csv` | повреждённый вход |
| `data/clean/sales.csv` | принятые строки |
| `data/clean/quarantine.csv` | отклонённые строки с причинами |
| `data/clean/duplicates.csv` | удалённые дубли |
| `data/clean/cleaning_report.json` | журнал очистки (образец отчёта) |
| `reports/revenue_reconciliation.md` | сверка выручки |

## Результат
{summary}

| Исход | Строк | Доля |
|-------|-------|------|
| Входных строк | {n(report['input_rows'])} | 100% |
| Принято (clean) | {n(o['clean'])} | {pct(report['clean_share'])} |
| Дубли | {n(o['duplicates'])} | {pct(report['duplicates_share'])} |
| Карантин | {n(o['quarantine'])} | {pct(report['quarantine_share'])} |

Баланс: {n(report['input_rows'])} = {n(o['clean'])} + {n(o['duplicates'])} + {n(o['quarantine'])}. Каждая входная строка получает ровно один исход.

## Правила очистки
Принципы: сырой файл не перезаписывается; значения не заполняются наугад (недостоверное идёт в карантин, а не в ноль и не в среднее); дубли определяются только по стабильному `sale_id` (остаётся первая принятая строка); результат детерминирован, повторная обработка даёт тот же выход, а очистка уже очищенного файла ничего не меняет.

| Что встретилось | Правило | Исход |
|-----------------|---------|-------|
| Заголовки с пробелами и другим регистром | `strip` и нижний регистр | исправляется |
| Пробелы по краям значений, регистр статуса (`PAID`, ` paid `) | `strip`, нижний регистр | исправляется |
| Категория с пробелами или в другом регистре (`дом`) | приводится к каноническому названию из списка | исправляется |
| Цена с запятой `12345,00` | запятая считается десятичным разделителем только в формате `число,1-2 цифры` | исправляется |
| Дата `15.03.2025` | формат ДД.ММ.ГГГГ распознаётся явно и приводится к ГГГГ-ММ-ДД | исправляется |
| Пустое обязательное поле | значение не заполняется; причина `missing_<поле>` | карантин |
| Невозможная или нераспознанная дата (`31.02.2025`, `вчера`) | `invalid_date` | карантин |
| Отрицательная цена | `negative_price` | карантин |
| Количество 0 или отрицательное | `non_positive_quantity` | карантин |
| Нечисловое или дробное количество (`три`, `2.5`) | `invalid_quantity` | карантин |
| Неизвестный статус (`refunded`, `оплачено`) | допустимы только `paid`, `returned`, `cancelled`; `unknown_status` | карантин |
| Цена с неоднозначным разделителем (`1,234`) | `invalid_price`: непонятно, это 1,234 или 1234 | карантин |
| Повтор `sale_id` среди валидных строк | остаётся первая, остальные в `duplicates.csv`; отмечается, отличается ли содержимое | дубль |
| **Собственный тип:** цена в 1000 раз больше обычной (ошибка единиц измерения) | цена товара сверяется с эталоном каталога: самая частая цена товара среди строк без других проблем (не менее {5} строк и не менее 50% совпадений); при расхождении `price_differs_from_catalog` | карантин |

Если у строки несколько проблем, в карантине указывается основная причина (по порядку проверок) и полный список в столбце `all_reasons`, причины не смешиваются в одну метку. Исправимые ошибки не приводят к потере строки и учитываются в журнале.

### Внесённые повреждения
Генератор `corrupt_sales.py` (seed {SEED:04d}) повредил {n(manifest['affected_rows'])} строк ({pct(manifest['affected_share'], 1)} от исходных), типы повреждений не пересекаются по строкам:

| Тип | Строк | Ожидаемый исход |
|-----|-------|-----------------|
{type_rows}

Тесты сверяют результат очистки с этим «ответом»: все внесённые ошибки найдены, лишних отклонений нет.

### Причины карантина
| Причина | Строк |
|---------|-------|
{reason_rows}

Исправления в принятых строках: статус {n(corr['status_normalized'])}, категория {n(corr['category_normalized'])}, цена с запятой {n(corr['price_comma_converted'])}, формат даты {n(corr['date_dotted_converted'])}, заголовки {corr['header_normalized']}.

## Сверка выручки
| Показатель | Тенге |
|------------|-------|
| Исходная выручка (день 6, до внесения ошибок) | {n(recon['original_paid_revenue'])} |
| По очищенному набору | {n(recon['clean_paid_revenue'])} |
| Расхождение | {n(recon['difference'])} ({str(recon['difference_percent']).replace('.', ',')}%) |
| Необъяснённый остаток | {n(recon['unexplained'])} |

Потери по причинам (оплаченная выручка строк, отправленных в карантин):

| Причина | Строк | Потеря выручки, тенге |
|---------|-------|-----------------------|
{loss_rows}

Очищенная сумма **не является «истинной» выручкой**: это сумма принятых строк. Строки карантина могли быть настоящими оплаченными продажами, но их значения недостоверны, а восстанавливать их наугад нельзя. Дубли выручку не уменьшают: без их удаления сумма была бы завышена на {n(recon['duplicates_paid_revenue_not_double_counted'])} тенге. Сверка возможна только в учебном примере, где известен исходный чистый файл. В реальной работе нужно показывать, сколько выручки осталось в карантине.

## Для сдачи
{summary}
"""
README_PATH.write_text(readme, encoding="utf-8")
print(readme.split("## Для сдачи")[1].strip())
print("\nREADME.md обновлён.")
