# REPORT 2026-12-07 — Инвентаризация: что нужно, чтобы снова выпускать «записку инвестору»

Задача: Issue #532. Только отчёт, код не менялся. Основание: `mailbox/DECISION_2026-12-06_PRODUCT_REQUIREMENTS.md` (§3, §4.4, §6.2).
Дерево: `CONSILIUM_REPO_v4_2_83`, коммит main `ce03acf`. Ограничение (решение архитектора в Issue #532): образцы из `Reports/` не читал.

## Для оператора (простым языком)

- **Что есть.** Старый конвейер целиком лежит в репозитории: 54 узла в файле `workflow/consilium_spine_v4_2_83.json`, расчётный сервис на Python (Flask, 13 адресов) и узел, который собирает записку. Сборка записки — обычный код без ИИ; её проверяют 72 теста, я прогнал их сегодня, все прошли.
- **Чего не хватает.** Нет подтверждения, что конвейер сейчас где-то запущен (n8n, Railway, база Postgres) — из репозитория это не видно. В секретах GitHub нет ключей Anthropic API, Perplexity, Alpha Vantage, Finnhub и FINRA (проверял по именам в workflow-файлах).
- **Дыры в самой записке.** Раздел «Настроение рынка и новости» никто не наполняет: в коде нет ни одного места, которое создаёт эти данные. Раздел «Что это за бизнес» и оценки качества берутся у ИИ.
- **Путь А — поднять старое как есть** (n8n + Railway). Меньше переписывать, но нужны два платных сервиса и рабочие ключи.
- **Путь Б — перенести в GitHub Actions без n8n.** Расчёты на Python и сборка записки на JS переносятся почти как есть. Надо переписать связку этапов и вызовы ИИ и добавить секреты.
- **Что советую.** Сначала проверить путь А одним пробным прогоном, если он ещё жив: это дешевле всего и покажет, что сломано. Если он не жив — путь Б, начиная с записки без ИИ-частей и с честными пропусками там, где данных нет. Это моё мнение по прочитанному коду; живой прогон я не делал.
- **Цена одного отчёта.** По прошлому прогону ORCL: $1.3926 за полный отчёт (источник в разделе 6). Для пути Б цену не знаю.
- **Расхождение, о котором нужно знать.** Потолок выходного множителя в коде сейчас **30**, а в `SYSTEM_PARAMETERS_RU.md` написано 25 (раздел 4).
- **Закон оператора vs код.** Закон требует «20 % для рисковых бумаг» и сравнение с VOO. В расчётном коде я этого не нашёл (раздел 4, пункт Д9).

---

## 1. Этапы конвейера

Источник: `workflow/consilium_spine_v4_2_83.json`, поля `nodes`, `connections`, `credentials`. Модели записаны так, как стоят в файле; существуют ли эти идентификаторы у провайдеров сейчас, я не проверял. «Ключи» — только имена. В JSON нет ни одного `$env.*` (проверил поиском): ключи данных лежат у микросервиса, в n8n — только привязки по имени.

Порядок по `connections`: ввод → Gather Data → Reprice Route → (Growth Enrich → Form4 → Eligibility → Prompts Growth → 3 вызова Perplexity → Merge → Verify → Route Gate) → ветка роста: Stage 2a → Extract Python → Run Code → Render Tables → Stage 2b → Extract Memo → Number Audit → Build Radar → Stage 4 → Parse Verdict → Gate → Mode Gate → (full: Stage 5 → Extract Audit → Stage 6 → Extract Arbiter → Parse DI | gated: Gated Verdict) → Collect Usage → Cost Ledger → Assemble Report + Assemble Brief.

| Этап (узел) | Что делает | Код / ИИ | Провайдер / модель | Ключи и секреты (имена) |
|---|---|---|---|---|
| Telegram Trigger | принимает сообщение с тикером | код n8n | Telegram | credential `Telegram` (id в файле `REPLACE`) |
| Gather Data | разбор ввода (`TICKER`, `TICKER full`, reprice), запросы к микросервису `/edgar_facts`, `/macro_prices`, прямые обращения к `data.sec.gov`/`www.sec.gov` | код | — | адрес сервиса: литерал `YOUR_PYTHON_SERVICE_URL` в коде узла (Gather Data, 1-я строка) |
| Reprice Route / Fetch Dossier / Reprice Prep / Run Reprice / Render Reprice / Send Reprice | пересчёт старой оценки на новую цену без ИИ | код + Postgres | Postgres, микросервис `/reprice` | Postgres-узлы **без привязки к credential** (в JSON `credentials` пусто); `Telegram` |
| Growth Enrich | `/enrich_yf`, `/market_facts`, `/macro_prices` | код | Yahoo, Alpha Vantage, Finnhub, Tiingo, FINRA — через микросервис | ключи у микросервиса (раздел 2) |
| Form4 Insider | сделки инсайдеров из Form 4 (`/edgar_form4`) | код | SEC EDGAR | `SEC_USER_AGENT` (у микросервиса) |
| Eligibility | решает: ветка роста или Core-V (по `eps0`/FCF) | код | — | — |
| Prompts Growth | хранит тексты промптов (константы) | код | — | — |
| Stage 1 FP legal / compete / news | три поиска фактов: суд и M&A; конкуренты и тон; новости за 6 мес и квартал | **ИИ** | Perplexity `sonar-pro` | credential `Perplexity API` |
| Merge FACT_PACK Calls → Verify FACT_PACK Entity | склейка и проверка, что пакет про ту же компанию | код | — | — |
| Route Gate | развилка рост / Core-V | код | — | — |
| Stage 2a Claude | пишет JSON-спецификацию допущений (не код) | **ИИ** | Anthropic `claude-sonnet-5`, 32000 токенов | credential `Anthropic API` |
| Extract Python → Run Code | `/analyze`: вся оценка (IV, implied CAGR, лестница, GPS, вердикт-потолок) | **код** (микросервис) | Railway | адрес сервиса |
| Render Tables | таблицы машинного отчёта | код | — | — |
| Stage 2b Claude | машинный меморандум; из него берётся `business_profile` | **ИИ** | Anthropic `claude-sonnet-5` | `Anthropic API` |
| Extract Memo, Number Audit, Build Radar | разбор меморандума, сверка чисел, радар | код | — | — |
| Stage 4 Gemini | вердикт-гейт по правилам | **ИИ** | Google `gemini-3.1-pro-preview` | credential `Gemini API` (Query Auth) |
| Parse Verdict, Gate, Mode Gate | разбор, проверка, режим gated/full | код | — | — |
| Send Rework | отправка «на доработку» | код | Telegram | `Telegram` |
| Stage 5 Auditor (только `full`) | состязательный аудит | **ИИ** | OpenAI `gpt-5.6-sol`, reasoning medium | `OpenAI API` |
| Stage 6 Arbiter (только `full`) | арбитр | **ИИ** | Anthropic `claude-opus-4-8`, 64000 токенов | `Anthropic API` |
| Extract Audit / Extract Arbiter / Parse DI | разбор; DI и ступень считаются в коде | код | — | — |
| Gated Verdict (режим по умолчанию) | выдаёт детерминированный `verdict_cap`, `di = null` | код | — | — |
| Collect Usage → Cost Ledger | учёт токенов и оценка стоимости (`/cost`) | код | микросервис | адрес сервиса |
| Assemble Report | машинный отчёт | код | — | — |
| **Assemble Brief** | **записка инвестору** (русский, `.md`, отправка файлом) | **код** (68 089 символов) | — | — |
| Send Report / Send Brief / Send Core-V | отправка в Telegram | код | Telegram | `Telegram` |
| Cost Ledger → Postgres, Dossier → Postgres | запись в таблицы `consilium_cost_ledger`, `ticker_dossier` | код | Postgres | нет привязки в JSON |
| Core-V: Run Scenario Tree, Narrative, Auditor, Arbiter, Assemble Core-V | ветка для компаний без прибыли | код + **ИИ** | микросервис `/scenario_tree`; Gemini; OpenAI; Anthropic | те же credentials |
| Stage 3 Grok / Extract Grok | в `connections` нет ни входа в Stage 3 Grok, ни выхода из Extract Grok; в `Collect Usage` узел внесён в `NOT_ON_PATH` | ИИ (отключён по схеме) | xAI `grok-4.5` | credential `xAI API` не используется |

Наблюдения:
- Записка собирается **кодом** (`Assemble Brief`); ИИ в ней — только как поставщик входов (`business_profile` из Stage 2b, пакет фактов из Perplexity, спецификация Stage 2a, оценки качества).
- `Collect Usage` объявляет `NOT_ON_PATH = new Set(['Stage 3 Grok', 'Core-V Narrative', 'Core-V Auditor', 'Core-V Arbiter'])` (внутри кода узла). Узлы Core-V при этом в графе подключены; это набор для учёта стоимости ветки роста, не доказательство, что Core-V мёртв.
- `CLAUDE.md` дерева (Deploy, п.4) говорит, что code-узлы читают `$env.*`. В файле v4_2_83 таких обращений нет — документ и файл расходятся.
- Адрес микросервиса в файле — литерал-заглушка `YOUR_PYTHON_SERVICE_URL` (HTTP-узлы и Gather Data/Growth Enrich); его надо подставить при импорте.

## 2. Микросервис

Файлы: `CONSILIUM_REPO_v4_2_83/microservice/` (`app.py` 1818 строк, `requirements.txt`: flask 3.0.3, gunicorn 22.0.0, yfinance 0.2.63, curl_cffi 0.7.4, pandas 2.2.3, edgartools 5.48.0).

**Адреса (`app.py`):** `/health` :192, `/enrich_yf` :198, `/scenario_tree` :209, `/edgar_facts` :221, `/edgar_raw_tags` :1365, `/edgar_form4` :1384, `/market_facts` :1396, `/cost` :1409, `/macro_prices` :1433, `/price_on_date` :1443, `/triggers` :1568, `/reprice` :1773, `/analyze` :1804. (`/analyze` — `analyze()` с :258+; CLAUDE.md дерева говорит «9 routes» — в коде 13 `@app.route`.)

**Расчёты:** оценка `analyze()` + `ivc_lib.py` (IV, лестница, обратный DCF, двухногая GAAP/FCF), сценарии `scenario_f.py` (Core-V), `edgar_facts.py` (XBRL, санити-гейты, сплиты), `edgar_form4.py`, `edgar_adapter.py` (К2, edgartools), `market_facts.py` (консенсус, пиры, FINRA, кворум 5 %), `pricing.py` (стоимость; таблица цен `_AS_OF = "2026-07-17"`, `pricing.py:35`, то есть на 2026-12-06 ей 142 дня).

**Внешние источники и ключи.** Имена переменных читает код микросервиса: `SEC_USER_AGENT` (`edgar_facts.py:49`), `FRED_KEY` (`macro_prices.py:61`), `TIINGO_TOKEN` (`macro_prices.py:86,106,137,162`), `ALPHAVANTAGE_KEY`, `FINNHUB_KEY`, `FINRA_CLIENT_ID`, `FINRA_CLIENT_SECRET` (`market_facts.py:206-210`), `PORT` (`app.py:1817`). Наличие в секретах GitHub Actions — по именам `secrets.*` из `.github/workflows/*.yml`; **есть ли в секрете значение, я не вижу и не проверял**.

| Источник | Что даёт | Имя в коде микросервиса | Имя в GitHub Actions | Статус |
|---|---|---|---|---|
| SEC EDGAR | отчётность, Form 4 | `SEC_USER_AGENT` | `SEC_USER_AGENT` (`claude.yml:55`, `panel_weekly.yml:42`) | **имя есть** |
| Tiingo | цены, история PE | `TIINGO_TOKEN` | `TIINGO_TOKEN` (`claude.yml:54`, `panel_weekly.yml:25,41`) | **имя есть** |
| FRED | безрисковая ставка | `FRED_KEY` | `FRED_API_KEY` (`panel_weekly.yml:26`) | **имена разные** — нужен перенос под имя, которое читает код |
| FINRA | short interest | `FINRA_CLIENT_ID`, `FINRA_CLIENT_SECRET` | — | **нет** |
| Finnhub | тренды рекомендаций | `FINNHUB_KEY` | — | **нет** |
| Alpha Vantage | консенсус, forward P/E | `ALPHAVANTAGE_KEY` | — | **нет** |
| Yahoo (yfinance) | пиры, PEG, цели | ключа нет | — | зависит от IP; `CLAUDE.md` дерева: на облачных адресах «nulls out without warning». Я его с GitHub-раннера не пробовал. |
| Anthropic | Stage 2a/2b/6 | credential `Anthropic API` в n8n | в Actions только `CLAUDE_CODE_OAUTH_TOKEN` (`claude.yml:57`, `claude-audit.yml`) — токен для Claude Code, не ключ API по имени | **ключа API нет** (годится ли токен для вызова API — не знаю) |
| OpenAI | Stage 5 | credential `OpenAI API` | `OPENAI_API_KEY` (`daily_audit.yml:31` и др.); модель — repo Variable `OPENAI_MODEL` (`tools/llm_clients.py:33+`) | **имя есть** |
| Google Gemini | Stage 4 | credential `Gemini API` | `GEMINI_API_KEY` (5 вхождений) | **имя есть** |
| Perplexity | пакет фактов | credential `Perplexity API` | — | **нет** |
| xAI | Stage 3 (отключён) | credential `xAI API` | — | **нет**, и не нужен |
| Telegram / Gmail | доставка | credential `Telegram` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `OPERATOR_EMAIL` | **имена есть** |

Прецедент для пути Б: `tools/floor1_card.py:93-113` уже подключает `edgar_facts` и `edgar_adapter` из новейшего дерева, а `panel_weekly.yml` ставит `edgartools` и гоняет это в Actions.

## 3. Разделы записки

Источник порядка и данных: узел `Assemble Brief` (номера строк — внутри кода узла, как после распаковки JSON; в самом `.json` код узла — одна строка).

| # | Раздел записки | Строка узла | Откуда берётся | Можно без ИИ? |
|---|---|---|---|---|
| 1 | Что это за бизнес | 149 | `Extract Memo.business_profile` — суждение модели (Stage 2b) | **Нет.** Без модели узел печатает «описание не получено» (честный пропуск) |
| 2 | Покупать? (Да/Нет, балл качества, годовая доходность, нужные 12 %) | 165 | расчёт: цена против IV; GPS-итог (часть блоков — суждение модели); «12%» зашито текстом в узле (строка 178) | **Частично.** Цифры — расчёт; GPS качественные блоки — ИИ |
| 3 | Инвестиционный тезис | 206 | собирается кодом из `reverse_dcf` и `market_context` | Да, если расчёт есть |
| 4 | Строка про сопоставимые множители | ~260 | `peer_multiple` (EPS из EDGAR × цена Tiingo) | Да |
| 5 | Что думает улица | 295 | `street_view` (Alpha Vantage / Finnhub / Yahoo) | Да, но **нужны ключи AV/Finnhub**, иначе пропуск |
| 6 | Компания в цифрах, 3 года | 333 | `three_year_table`: EDGAR + одна цена Tiingo | **Да** |
| 7 | Сопоставимые компании | 364 | `peer_multiple.rows`: EDGAR EPS × Tiingo | Да (список пиров — `PEER_MAP`/Yahoo) |
| 8 | Сколько компания стоит? | 389 | расчёт IV, центральная оценка | Да |
| 9 | По какой цене мы бы купили? | 420 | лестница 10/20/30 из `ivc_lib`; ступень из `Parse DI` | Да в `full` и `gated`; в `gated` ступени нет (`di=null`) — узел это пишет |
| 10 | Настроение рынка и новости за 6 месяцев | 445 | `res.news_highlights`, `res.sentiment_direction` | **Не наполняется.** Поиск по репозиторию: эти поля читает только `Assemble Brief` и тесты; `tests/test_two_lens.py:388-389` сам называет их `NOT PRODUCED`. Раздел всегда печатает честное «не получено» |
| 11 | Катализаторы с датами | 484 | пакет Perplexity, разделы 5 и 12, после проверки сущности | **Нет** (новости/события) |
| 12 | Что хорошо, что плохо | 591 | блоки GPS; доказательства — из машинного меморандума (английский) | Частично: баллы — суждение модели |
| 13 | Почему мы считаем именно так | 700 | константа `WHY_BRIEF` (текст правил с датами) | Да |
| 14 | Что может изменить ответ? (за/против) | 718 | `bull_bear`: допущения сценариев — из спецификации Stage 2a, деньги считает код | Частично |
| 15 | За чем следить | 775 | `reverse_dcf` и ступень | Да |
| 16 | Оговорки к выпуску | 798 | флаги расчёта и `Collect Usage.council` | Да |
| 17 | Приложение: расчёт по шагам, точка 5-го года, баллы, словарь, источники | 907–1038 | расчёт и константы | Да |

Из закона (§3.5): «конкуренты» отдельным разделом в записке я не нашёл — есть таблица сопоставимых по множителям (п.7), текст про конкурентов остаётся в пакете Perplexity. Детальный список «чего нет» — раздел 7.

Проверка: `node tests/test_brief_render.js` → `OK — 72 passed, 0 failed` (вывод инструмента). Тест собирает узел как `new Function('$', …)` со стабом `$('Имя узла')` (`tests/test_brief_render.js:150-172`) — то есть запись можно рендерить вне n8n.

## 4. Правила расчёта — как в коде сейчас

Узлы n8n: «строка» — номер внутри кода узла. Файлы Python: номер строки файла (ветка main, `ce03acf`).

| Правило | Что в коде | Где |
|---|---|---|
| Требуемая доходность (hurdle) | `0.12`, **но** берётся из спецификации ИИ, если она её задала: `_hurdle = _f(A.get("hurdle"), 0.12)`. Дисконт = hurdle (`"discount_rate": _hurdle`) | `microservice/app.py:283`, `:305` |
| Ступени запаса (лестница цен) | `[0.10, 0.20, 0.30]`, цена ступени = IV/(1+t) | `app.py:330`; `ivc_lib.py:65-68` |
| Какая ступень действует по умолчанию | **20 %**; поднимается до **30 %**, если есть направленный сигнал (смена вердикта, устойчивый BLOCKING, спор по знаку CAGR, пересчёт GPS ниже на >15). 10 % нигде не выбирается. В `gated` ступени нет (`di=null`); узел записки тогда делит на `1.2` как запасное значение для строки входа | узел `Parse DI`, строки 42-54, 89 (`required_mos_rung_pct = rung_signals.length ? 30 : 20`); `Gated Verdict`; `Assemble Brief`, строка 745 |
| Потолок выходного множителя | **30.0** (`PE_CAP = 30.0` и повтор в `analyze`): `min(медиана PE 5л, медиана 10л, 30)` | `app.py:258`, `:414`, `:422` |
| Множитель по умолчанию без истории | **18.0**, если ни в одном окне нет ≥3 точек; флаг `[PE ANCHOR: DEFAULT — insufficient history]` | `app.py:415`, `:430-432` |
| Отдельная константа без якоря (для верхних/нижних сценариев) | `NO_ANCHOR_PE = 20.0`; при наличии якорей — `1.2 × max(якоря)` | `app.py:350`, `:1310` |
| Затухание роста | годы 1–5 — рост g; годы 6–10 — линейно к терминальному: `g + (tg−g)*(y−5)/(Y−5)`; `fade: True` всегда; если g>0.25 — принудительное затухание | `ivc_lib.py:43`, `:36`; `app.py:324` |
| Терминальный рост | 0.04, но не выше базового g: `min(0.04, base_g)` | `app.py:328`, `:480`; `ivc_lib.py:19` |
| База роста | `min(CAGR выручки 3г, CAGR выручки 5л)`; без ряда выручки — рост из спецификации ИИ с флагом `base_growth_unanchored_no_revenue_series` | `app.py:451-452`, `:462-463` |
| Потолок темпа | `GROWTH_CAP = 0.20` | `app.py:449` |
| Выбор «ноги» GAAP/FCF | выбирается нога с меньшим implied CAGR (`ic_g <= ic_f` → GAAP, иначе FCF); при равенстве — GAAP. `GAP_IV_HARD_PCT = 100.0`: при разрыве IV >100 % нога FCF помечена ненадёжной | `app.py:672`, `:679-680` |
| Пороги вердикта | implied CAGR по более слабой ноге: `<12.0` → AVOID, `<16.0` → WATCH+, иначе BUY; при непроверенном размывании акций потолок опускается до AVOID | `app.py:900-910`, далее блок `_dilution_unverified` |
| Правило REPRICE | отказ, если спецификации >30 дней (`REPRICE_MAX_SPEC_AGE_DAYS = 30`), если после даты спецификации вышел 10-K/10-Q/8-K, или нет свежей цены; пересчёт: `icagr_new = (1+icagr_old)*(price_old/price_new)^(1/Y) − 1`; hurdle берётся из сохранённого `inputs.hurdle` (по умолчанию 0.12) | `app.py:1603` (30 дней), `:1604` (формы), `:1746-1755` (новый филинг), `:1607-1616` (формула), `:1640` (hurdle) |

**Расхождения (код / записки / SYSTEM_PARAMETERS_RU.md / закон):**

- Д1. **Потолок множителя.** Код: 30 (`app.py:258`, мандат 03.08.2026, комментарий `app.py:406`). Записка: «абсолютный предел 30» (`Assemble Brief`, строка 21). `docs/SYSTEM_PARAMETERS_RU.md` строки 35 и 58: «потолок 25», «25 → +39 %». Строка 399 `app.py` тоже ещё говорит «Ceiling 25». Значит, **в коде реально 30**, документ и часть комментариев устарели. Про машинный отчёт ORCL (там 25, по словам архитектора) ничего сказать не могу — не читал.
- Д2. **Остаточные «25» в служебных строках `app.py`:** `:1182` — подпись центральной оценки «NO 25 ceiling»; `:422` — комментарий «min(5y, 10y, 25)». Подпись `future_pe_basis` у базовой ноги формируется из `PE_CAP` (`:427`) и печатает 30.
- Д3. **Выбор ступени.** `SYSTEM_PARAMETERS_RU.md:38`: «ступень выбирается классом DI». Код (`Parse DI`, строки 44-54, 89): ступень = 20, или 30 при направленных сигналах; класс DI (`consensus/divergence/CONTESTED`) на ступень не влияет, это «флаг качества, не блокировщик». Документ устарел.
- Д4. **Формула DI.** Документ (строка 39): «Предложено: …», «ждёт №18». В коде формула уже действует: `3·flip + 1·BLOCKING + 0.5·MAJOR + 2·GPS + 1·sign`, классы `<3 / 3–6 / ≥6` (`Parse DI`, строки 36-42).
- Д5. **Режим gated.** Документ: «gated ~$0.43». В коде gated — режим по умолчанию (`Gather Data`, строка 12: `run_mode`), там нет Stage 5/6 и нет ступени. Записка в gated печатает отсутствие ступени.
- Д6. **Hurdle в записке.** Текст «нужно минимум **12%**» зашит строкой (`Assemble Brief`, строка 178), а не читается из `inputs.hurdle`. Если ИИ-спецификация зададит другой hurdle, расчёт и записка разойдутся.
- Д7. **Заголовок «Покупать?».** Узел печатает «Да — цена ниже нашей оценки» / «Нет — цена выше…» (строки 167-168) по сравнению цены с IV, а не по вердикту BUY/WATCH+/AVOID. Закон §3.1 просит «покупать / ждать / не покупать».
- Д8. **Число адресов микросервиса.** `CLAUDE.md` дерева: «9 routes»; в `app.py` 13 `@app.route` (раздел 2).
- Д9. **Закон против кода.** Закон §3.2: «12 % (20 % для рисковых бумаг); сравнение с VOO». В `microservice/*.py` и в узлах workflow строки `VOO` нет (поиск); отдельной ставки 20 % для рисковых бумаг в `app.py` не нашёл (поиск по `risky`/`рисков` пуст). Что есть: общий hurdle 0.12.
- Д10. **Ступени 10/20/30.** Закон §3.1 и документ совпадают с кодом по набору ступеней; расхождение только в правиле выбора (Д3).

## 5. Известные дефекты прогона ORCL 05.08

Не установлено: образцы из Reports/ не читал (рабочие границы); дефекты прогона ORCL 05.08 разбирает архитектор.

## 6. Два пути

### Путь А — запустить конвейер как есть (n8n + Railway)

**Что должно быть живо (по файлам):**
1. Сервис Railway `growth-enrich` со сборкой `v4.2.83` (маркер `__build__` во всех `microservice/*.py`), с переменными среды из раздела 2 (`SEC_USER_AGENT` обязателен: без него строка с `SEC_USER_AGENT NOT SET`, `CLAUDE.md` дерева, Deploy п.6).
2. n8n с импортом `consilium_spine_v4_2_83.json` + `consilium_error_handler.json`.
3. Credentials по точным именам: `Telegram`, `Anthropic API`, `OpenAI API`, `Gemini API`, `Perplexity API` (`xAI API` — только если нужен Grok; он отключён).
4. Подставить адрес сервиса вместо `YOUR_PYTHON_SERVICE_URL` (в Gather Data, Growth Enrich и HTTP-узлах).
5. Postgres с таблицами `ticker_dossier`, `consilium_cost_ledger` и привязка credential к трём Postgres-узлам. Схема таблиц в проверенных мной файлах не найдена — не знаю, где она.
6. Ключи данных на Railway: `TIINGO_TOKEN`, `FRED_KEY`, `ALPHAVANTAGE_KEY`, `FINNHUB_KEY`, `FINRA_CLIENT_ID`, `FINRA_CLIENT_SECRET`, `SEC_USER_AGENT`. Недостающий ключ отключает только свой источник — поле станет `[UNVERIFIED]` (`CLAUDE.md` дерева, Deploy п.5).

**Шаги и объём:**
1. Выяснить, живы ли Railway и n8n сейчас (`GET /health` у сервиса возвращает `build`) — из репозитория не видно.
2. Проверить, что ключи на месте, а модели из раздела 1 принимаются провайдерами (идентификаторы я не проверял).
3. Проверить, что `PYTHON_SERVICE_URL` и credentials привязаны, и что Postgres отвечает.
4. Один пробный прогон `ORCL` (gated), затем при необходимости `ORCL full`; сравнить с фикстурой `tests/fixtures/ORCL_20260805_zapiska.md` по структуре разделов.
5. Задокументировать, что пропало (новости — раздел 3, п.10).

**Стоимость одного отчёта (только по источникам):**
- `mailbox/REPORT_2026-08-05_06_CONSILIUM.md:24` — прогон ORCL на v4.2.82: **$1.3926, пометка PARTIAL**.
- `mailbox/MANDATE_2026-08-05_07_CONSILIUM.md:121` и `..._09_..:93`, `..._10_..:80`: «`ORCL full ×1` (~$1.4)».
- `docs/SYSTEM_PARAMETERS_RU.md:45`: gated ~$0.43, full ~$1.4; комментарий в `Gather Data` (строка 9) называет те же ~$0.43.
- Оценка пересчитывается по таблице цен от 2026-07-17 (`pricing.py:35`), дата показывается в самом отчёте. Расход PARTIAL = часть вызовов не измерена.
- Стоимость хостинга n8n/Railway/Postgres: не знаю, потому что в файлах её нет.

### Путь Б — выпуск записки в GitHub Actions, без n8n

**Переносится как есть:**
- `microservice/*.py` (расчёты, EDGAR, Tiingo) — как библиотека, по образцу `tools/floor1_card.py:93-113`; Flask для этого не нужен: `analyze(data, spec)` вызывается как функция (`app.py:258`).
- `Assemble Brief` (JS) — отдельным файлом через `node`, со стабом `$`, как в `tests/test_brief_render.js:150-172`; 72 теста уже есть.
- `edgartools==5.48.0` ставится так же, как в `panel_weekly.yml`.

**Надо переписать:**
- Оркестрацию: порядок узлов (раздел 1) → скрипт или job-шаги; передача данных между узлами сейчас идёт через `$('Имя узла').first().json`.
- Сборку входов, которые в n8n делают code-узлы: `Gather Data` (258 строк), `Growth Enrich`, `Eligibility`, `Extract Python`, `Render Tables`, `Extract Memo`, `Parse DI`, `Collect Usage`.
- Вызовы ИИ: Stage 1 (Perplexity), 2a/2b/6 (Anthropic), 4 (Gemini), 5 (OpenAI) — на данный момент в `tools/llm_clients.py` есть клиенты только OpenAI и Gemini (`:33`, `:64`).
- Хранилище досье и ledger (Postgres) — заменить файлами в репозитории или отказаться; решать архитектору.
- Доставку: Telegram через `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` (есть).
- Источник новостей для раздела 10: не создан ни в одном пути.

**Секреты, которые надо добавить (имена):** ключ Anthropic API (имя выберет архитектор; `CLAUDE_CODE_OAUTH_TOKEN` — другой вид токена), `PERPLEXITY_API_KEY` (имя условное), `ALPHAVANTAGE_KEY`, `FINNHUB_KEY`, `FINRA_CLIENT_ID`, `FINRA_CLIENT_SECRET`; `FRED_API_KEY` → пробросить как `FRED_KEY` в окружение. Уже есть по именам: `SEC_USER_AGENT`, `TIINGO_TOKEN`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `TELEGRAM_*`, `GMAIL_*`.

**Шаги и объём:**
1. Вынести `Assemble Brief` и его стаб в запускаемый скрипт; проверить на фикстуре `tests/fixtures/ORCL_20260805_RESULT_v2.json` (RESULT уже есть), без ИИ и без сети.
2. Выпуск «записки без ИИ-частей»: шаги 3–8 раздела 3 из RESULT, собранного кодом (EDGAR + Tiingo); разделы 1, 10, 11 — честные пропуски.
3. Подключить `analyze()` как функцию; спецификацию (сейчас её пишет Stage 2a) либо подавать вручную, либо добавить вызов Anthropic.
4. Добавить Perplexity-пакет фактов (разделы 11–12 записки) и `business_profile`.
5. Добавить секреты и вызовы AV/Finnhub/FINRA, если нужен раздел «улица» и короткие позиции.
6. Решить, нужны ли Stage 4–6 (аудит, арбитр); они определяют ступень 30 %.
7. Тесты для новых мест (consumer-tests по правилу 7 проекта).

**Стоимость одного отчёта на пути Б:** не знаю, потому что нет прогона и нет источника; верхняя граница по смыслу — цифры выше ($1.3926 за полный прогон старым путём), если набор моделей тот же.

## 7. Чего не удалось установить

1. **Дефекты прогона ORCL 05.08** — образцы не читал; раздел 5 пустой по решению архитектора.
2. **Жив ли сейчас n8n / Railway / Postgres**, какая сборка там крутится — из репозитория не видно.
3. **Есть ли значения в секретах GitHub** — вижу только имена в workflow-файлах.
4. **Принимают ли провайдеры модели** `claude-sonnet-5`, `claude-opus-4-8`, `gemini-3.1-pro-preview`, `gpt-5.6-sol`, `sonar-pro`, `grok-4.5` — идентификаторы взяты из файла, вызовов не делал.
5. **Схема Postgres** (`ticker_dossier`, `consilium_cost_ledger`) — в проверенных файлах не нашёл `CREATE TABLE`.
6. **Работает ли yfinance с GitHub-раннера** — не пробовал; репозиторий предупреждает о проблеме на облачных адресах.
7. **Годится ли `CLAUDE_CODE_OAUTH_TOKEN` для прямых вызовов API** — не знаю.
8. **Откуда берётся `peers` для списка сопоставимых** (карта тикеров против Yahoo) — не прослеживал до конца.
9. **Стоимость на пути Б и стоимость хостинга** — нет источника.
10. **Правило «20 % для рисковых бумаг» и сравнение с VOO** — в расчётном коде не нашёл; где их собираются реализовать, не знаю.
11. **Содержимое `docs/HANDOFF*`, `Reports/`, старых версий** — не читал по правилам. Стоимость gated ~$0.43 подтверждена только текстами `docs/SYSTEM_PARAMETERS_RU.md:45` и комментарием в `Gather Data` (строка 9), не логом прогона.
12. **Номера строк в узлах n8n** — внутри распакованного `jsCode` (в `.json` это одна строка), поэтому для проверки нужно извлечь код узла: `python3 -c` по `nodes[].parameters.jsCode`.
13. **`full`-прогон полностью (Stage 5/6, Parse DI)** — читал код, живым прогоном не проверял.
