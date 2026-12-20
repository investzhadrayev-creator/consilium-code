# REPORT 2026-12-19 — workflow снимков ожиданий аналитиков (issue #1248)

GitHub App бота не имеет права `workflows`: push файла в `.github/workflows/` отклонён
(`refusing to allow a GitHub App to create or update workflow ... without workflows permission`).
Поэтому точный файл лежит здесь (так же, как в REPORT_2026-10-19_SCHEDULE_WORKFLOWS.md); тесты
читают ЭТОТ блок. Оператору: создать файл `.github/workflows/estimates_snapshot.yml` с содержимым
блока ниже (дословно) — это единственное ручное действие. Предусловия: закрытое хранилище
`investzhadrayev-creator/consilium-data` создано (ветка `main` существует, без правил), секрет `DATA_REPO_TOKEN`
этого хранилища задан (fine-grained, только `consilium-data`, Contents: Read and write). До этого сторож пропусков показывает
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
  contents: read   # только checkout кода; в ЭТО хранилище workflow больше ничего не пишет (данные уходят в закрытое consilium-data токеном DATA_REPO_TOKEN)
concurrency: { group: estimates-snapshot, cancel-in-progress: false }
jobs:
  snapshot:
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - name: Защита от опоздавшего слота и повтора; дата снимка (AS_OF) считается в schedule_guard.py; «день уже опубликован» = MANIFEST.json в закрытом хранилище
        env:
          DATA_REPO_TOKEN: ${{ secrets.DATA_REPO_TOKEN }}   # только чтение через API; пустой/недоступный -> шаг красный, дальше не идём
        run: python3 tools/schedule_guard.py check estimates-snapshot
      - name: Снимки Alpha Vantage (ключ только здесь; пустой секрет -> отказ без сети)
        if: env.ALREADY_PUBLISHED != '1' && env.LATE_SLOT != '1'
        env:
          ALPHAVANTAGE_KEY: ${{ secrets.ALPHAVANTAGE_KEY }}
        run: python3 tools/estimates_snapshot.py --as-of "$AS_OF" --out-dir Reports/estimates_snapshots
      - name: Проверка «ключа и токена нет в файлах» и публикация в закрытое хранилище consilium-data (клон -> коммит -> push в main закрытого хранилища)
        if: env.ALREADY_PUBLISHED != '1' && env.LATE_SLOT != '1'
        env:
          ALPHAVANTAGE_KEY: ${{ secrets.ALPHAVANTAGE_KEY }}   # нужен ТОЛЬКО чтобы убедиться, что его значения нет в файлах
          DATA_REPO_TOKEN: ${{ secrets.DATA_REPO_TOKEN }}     # запись в consilium-data; значения тоже не должно быть в файлах
        run: python3 tools/estimates_publish.py --as-of "$AS_OF" --out-dir Reports/estimates_snapshots
```

### Почему `permissions` теперь только `contents: read`

Рабочий каталог этого хранилища workflow больше не пишет: снимки уходят в закрытое `consilium-data` токеном
`DATA_REPO_TOKEN` (он вне `GITHUB_TOKEN` и от `permissions` не зависит). `contents: write`, `pull-requests: write`,
`issues: write` были нужны только `autocommit` (ветка `auto/*`, PR, слияние, при провале — issue); путь убран.
`actions: read` нужен был `gh run list` сторожа в режиме `watch`; шаг `check` его не вызывает. `contents: read` остаётся
ради `actions/checkout` (код инструментов).

### Где нужен `DATA_REPO_TOKEN`

- шаг сторожа `check` (чтение через API: есть ли `estimates_snapshots/<дата>/MANIFEST.json`); токена нет или доступа нет
  -> шаг красный, запросов к поставщику нет;
- шаг публикации (клон + push); пустой -> отказ до всякой сети, ничего не публикуется;
- шаг запроса к поставщику (`estimates_snapshot.py`) токен НЕ получает; ключ Alpha Vantage не получает ни сторож.
- Режим `watch` (`schedule_watchdog.yml`, `audit_facts`/ежедневный аудит через `watch_section`) токена не получает, пока
  существующие workflow не изменены: после установки файла строка `estimates-snapshot` там будет `UNKNOWN`
  («DATA_REPO_TOKEN не задан») — не «пропуск» и не «опубликовано». Чтобы сторож видел закрытое хранилище, в `env`
  шага `watch` нужно добавить `DATA_REPO_TOKEN: ${{ secrets.DATA_REPO_TOKEN }}` (отдельное решение оператора/архитектора).
