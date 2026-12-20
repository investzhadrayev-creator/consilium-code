# REPORT 2026-12-19 — workflow снимков ожиданий аналитиков (issue #1248)

GitHub App бота не имеет права `workflows`: push файла в `.github/workflows/` отклонён
(`refusing to allow a GitHub App to create or update workflow ... without workflows permission`).
Поэтому точный файл лежит здесь (так же, как в REPORT_2026-10-19_SCHEDULE_WORKFLOWS.md); тесты
читают ЭТОТ блок. Оператору: создать файл `.github/workflows/estimates_snapshot.yml` с содержимым
блока ниже (дословно) — это единственное ручное действие (другие workflow менять не нужно). До этого сторож пропусков показывает
estimates-snapshot как NOT_REQUIRED («workflow ещё не установлен»), а не как UNKNOWN.

### `.github/workflows/estimates_snapshot.yml` (новый)

```yaml
name: estimates-snapshot
on:
  schedule:
    - cron: '23 23 * * *'   # основной слот, 23:23 UTC: после закрытия рынка США, накануне утренних отчётов
    - cron: '53 0 * * *'    # резерв (~1,5 ч): GitHub пропускает запуски под нагрузкой; это резерв ПРЕДЫДУЩЕГО дня снимка
  workflow_dispatch:
permissions:
  contents: read      # только checkout; в ЭТО хранилище ничего не пишется (снимки уходят в закрытый consilium-data токеном DATA_REPO_TOKEN)
concurrency: { group: estimates-snapshot, cancel-in-progress: false }
jobs:
  snapshot:
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - name: Защита от опоздавшего слота и повтора; дата снимка (AS_OF) считается в schedule_guard.py; «день опубликован» — по consilium-data
        env:
          DATA_REPO_TOKEN: ${{ secrets.DATA_REPO_TOKEN }}   # только чтение через API: есть ли estimates_snapshots/<дата>/MANIFEST.json
        run: python3 tools/schedule_guard.py check estimates-snapshot
      - name: Снимки Alpha Vantage (ключ только здесь; пустой секрет -> отказ без сети)
        if: env.ALREADY_PUBLISHED != '1' && env.LATE_SLOT != '1'
        env:
          ALPHAVANTAGE_KEY: ${{ secrets.ALPHAVANTAGE_KEY }}
        run: python3 tools/estimates_snapshot.py --as-of "$AS_OF" --out-dir Reports/estimates_snapshots
      - name: Проверка «ключа и токена нет в файлах» и публикация в закрытый consilium-data (коммит прямо в его main, без PR)
        if: env.ALREADY_PUBLISHED != '1' && env.LATE_SLOT != '1'
        env:
          DATA_REPO_TOKEN: ${{ secrets.DATA_REPO_TOKEN }}
          ALPHAVANTAGE_KEY: ${{ secrets.ALPHAVANTAGE_KEY }}   # нужен ТОЛЬКО чтобы убедиться, что его значения нет в файлах
        run: python3 tools/estimates_publish.py --as-of "$AS_OF" --out-dir Reports/estimates_snapshots
```

### Права и секреты (обоснование)

- `permissions: contents: read`. Запись в это хранилище больше не нужна: снимки не коммитятся и не открывают PR здесь
  (`Reports/estimates_snapshots/` в `.gitignore`), `pull-requests`/`issues` — тоже. `actions: read` не нужен: шаг `check` этой задачи `gh run list` не вызывает. Запись в `consilium-data` идёт токеном
  `DATA_REPO_TOKEN` (fine-grained, только `consilium-data`, Contents: Read and write), а не правами Actions.
- `DATA_REPO_TOKEN` — ровно в двух шагах: сторож (чтение через API) и проверка+публикация. `ALPHAVANTAGE_KEY` — как раньше, в двух шагах.
- В журнал запуска не печатаются значения ожиданий: только URL запроса (ключ — `REDACTED`), число тикеров, отказы и причины.
  Артефакты Actions не загружаются.

### Другие workflow, где работает сторож пропусков — менять НЕ нужно

`schedule_guard.py watch` (в `daily_report.yml`, `daily_audit.yml`, `schedule_watchdog.yml` через `watch_section`) решает
«день снимка сделан» по GitHub Actions API ЭТОГО хранилища: есть ли успешный запуск `estimates_snapshot.yml` за день снимка
(токен `github.token`, который у этих задач уже есть; `DATA_REPO_TOKEN` сторожу не нужен). Нет успешного запуска -> `MISSING`;
API недоступен -> `UNKNOWN` с причиной. Существующие расписания (связанные с Telegram) не трогаем. Проверка по `consilium-data`
(`MANIFEST.json`) остаётся только в шаге `check` самой задачи снимков (там токен есть) — защита от повтора.
