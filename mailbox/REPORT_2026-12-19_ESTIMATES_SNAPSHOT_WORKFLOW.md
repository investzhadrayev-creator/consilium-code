# REPORT 2026-12-19 — workflow снимков ожиданий аналитиков (issue #1248)

GitHub App бота не имеет права `workflows`: push файла в `.github/workflows/` отклонён
(`refusing to allow a GitHub App to create or update workflow ... without workflows permission`).
Поэтому точный файл лежит здесь (так же, как в REPORT_2026-10-19_SCHEDULE_WORKFLOWS.md); тесты
читают ЭТОТ блок. Оператору: создать файл `.github/workflows/estimates_snapshot.yml` с содержимым
блока ниже (дословно) — это единственное ручное действие. До этого сторож пропусков показывает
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
  contents: write
  pull-requests: write
  issues: write
  actions: read
concurrency: { group: estimates-snapshot, cancel-in-progress: false }
jobs:
  snapshot:
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - name: Защита от опоздавшего слота и повтора; дата снимка (AS_OF) считается в schedule_guard.py
        env:
          GH_TOKEN: ${{ github.token }}
        run: python3 tools/schedule_guard.py check estimates-snapshot
      - name: Снимки Alpha Vantage (ключ только здесь; пустой секрет -> отказ без сети)
        if: env.ALREADY_PUBLISHED != '1' && env.LATE_SLOT != '1'
        env:
          ALPHAVANTAGE_KEY: ${{ secrets.ALPHAVANTAGE_KEY }}
        run: python3 tools/estimates_snapshot.py --as-of "$AS_OF" --out-dir Reports/estimates_snapshots
      - name: Проверка «ключа нет в файлах» и публикация (служебный PR + слияние ботом, как у daily-report)
        if: env.ALREADY_PUBLISHED != '1' && env.LATE_SLOT != '1'
        env:
          GH_TOKEN: ${{ github.token }}
          ALPHAVANTAGE_KEY: ${{ secrets.ALPHAVANTAGE_KEY }}   # нужен ТОЛЬКО чтобы убедиться, что его значения нет в файлах
        run: python3 tools/estimates_publish.py --as-of "$AS_OF" --out-dir Reports/estimates_snapshots
```
