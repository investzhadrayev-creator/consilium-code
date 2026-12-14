## ДЛЯ ОПЕРАТОРА
- Что меняется: записывается версия кода и данные запуска исторической проверки правил оценки — ДО первого расчёта. Файл меняться не будет.
- Тип: ЗАКОН (закрепление из п. 3.1 порядка проверки) — достаточно проверить, что таблица компаний заполнена архитектором.
- Риск, если слить с ошибкой: проверка пойдёт по другому коду или другим данным, чем записано, и её придётся повторять (п. 3.7).

supersedes: mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN.md

Первое закрепление (коммит f53bcce207fd4cb68c87af78c172be3f72a6b054, слито 14.12.2026) не использовано: прогон по нему не запускался и расчётов на прошлых датах не было. Перед запуском архитектор посчитал, что прогону нужно около 65 обращений к источнику цен при пределе 50 в час; инструмент научен ждать сброса предела, код изменился, поэтому закрепление выпущено заново. Прежний файл остаётся в репозитории без изменений.

# PIN 2026-12-08 — закрепление кода исторической проверки правил оценки (п. 3.1 порядка)

Основание: `mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK.md`. Файл сформирован командой `python3 tools/valuation_history.py --make-pin`; поля таблицы компаний (CIK, тикер Tiingo, класс акций) заполнил архитектор — см. раздел «Таблица компаний». Инструмент не считает, пока хоть одно поле пусто.

Дополнение 1 принято: да (sha256 файла 425fcd567226c7e39e2cd70e2231cba563a2c7b0492315104f272169422540a1).

Дополнение 2 принято: да (sha256 файла d7ecc5556949ca56a2eaf3ed06a036ec02da06bf3e616f0581a4ead73c3b7ae8).

Дополнение 2 (проверка числа акций) внесено до закрепления кода и до первого расчёта на прошлых датах, по случаю FOUR от 09.12.2026 и по сверке кода на текущих данных от 10.12.2026 (случаи CELH, MP, SMR; уточнены правила для непрочитанных и неопределённых величин, пределы 1/3–3 и 0,90–1,10 не менялись). Все просмотренные случаи — разработочные, а не независимая проверка

## Таблица компаний (п. 3.1 порядка): компания — CIK — тикер Tiingo — класс акций

Заполнена архитектором 14.12.2026 по времени Астаны (13.12.2026 по UTC) по данным SEC, собранным исполнителем в PR #878 (выгрузки 10–11.12.2026): название и CIK — из сведений SEC о компании; класс акций и торговый символ — с обложки последнего годового отчёта (номер документа в строке). Тикер Tiingo — тикер из `config/watchlist.csv`; у всех 34 компаний он совпал с торговым символом на обложке либо с тикером, который показывает SEC. Сверка архитектора: у 29 компаний с отчётом 10-K номер документа в таблице совпал с номером документа, по которому посчитан действующий отчёт в `Reports/base/` (выпуск 10.12.2026); там, где номер документа начинается с CIK самой компании, CIK совпал.

Не по 10-K: у DLO, NBIS и NVO годовая форма — 20-F, класс акций прочитан с её обложки (правил оценки для такой отчётности нет, п. 0.9 закона). У CBRS и SPCX годовых форм у SEC нет вовсе — класс акций не прочитан, причина записана в поле; по списку подач SEC их бумаги зарегистрированы на бирже в 2026 году (форма 8-A12B: CBRS — 11.05.2026, SPCX — 10.06.2026), то есть позже обеих дат проверки. Поле «класс акций» инструмент в расчёте не использует: оно только записывается, цена берётся по тикеру Tiingo. У CBRS и SPCX в этом поле стоит текст причины, и проверку «поле не пусто» он проходит — это сделано намеренно: неизвестный класс назван, а не подставлен.

| Компания | Название (SEC) | CIK | Тикер Tiingo | Класс акций и источник |
|---|---|---|---|---|
| ADBE | ADOBE INC. | 796343 | ADBE | «Common Stock, $0.0001 par value per share», символ ADBE; 10-K 0000796343-26-000003, подан 2026-01-15 |
| AMZN | AMAZON COM INC | 1018724 | AMZN | «Common Stock, par value $.01 per share», символ AMZN; 10-K 0001018724-26-000004, подан 2026-02-06 |
| ASTS | AST SpaceMobile, Inc. | 1780312 | ASTS | «Class A common stock, par value $0.0001 per share», символ ASTS; 10-K 0001780312-26-000006, подан 2026-03-02 |
| AVGO | Broadcom Inc. | 1730168 | AVGO | «Common Stock, $0.001 par value», символ AVGO; 10-K 0001730168-25-000121, подан 2025-12-18 |
| CBRS | Cerebras Systems Inc. | 2021728 | CBRS | не прочитано: годовых форм 10-K/20-F/40-F в списке подач SEC нет. Последние формы: 10-Q 0001628280-26-073494 (2026-11-12), 8-K 0001628280-26-073366 (2026-11-12), 424B4 0001628280-26-035214 (2026-05-14), S-1 0001628280-26-025762 (2026-04-17), 8-A12B 0001628280-26-033418 (2026-05-11). SEC показывает тикер CBRS (Nasdaq) |
| CELH | Celsius Holdings, Inc. | 1341766 | CELH | «Common Stock, $0.001 par value per share», символ CELH; 10-K 0001341766-26-000024, подан 2026-03-02 |
| DLO | dLocal Ltd | 1846832 | DLO | «Class A common shares, par value US$0.002 per share», символ DLO, Nasdaq Global Select Market; 20-F (не 10-K) 0002070979-26-000113, подан 2026-03-18, обложка (файл dlo-20251231.htm, выгрузка 2026-12-11). На обложке 294 931 956 акций «Class A and Class B» суммой на 31.12.2025 |
| FOUR | Shift4 Payments, Inc. | 1794669 | FOUR | «Class A Common Stock, $0.0001 par value per share», символ FOUR; 10-K 0001794669-26-000010, подан 2026-02-27 |
| GOOG | Alphabet Inc. | 1652044 | GOOG | «Class C Capital Stock, $0.001 par value», символ GOOG; 10-K 0001652044-26-000018, подан 2026-02-05 |
| IONQ | IonQ, Inc. | 1824920 | IONQ | «Common Stock, $0.0001 par value per share», символ IONQ; 10-K 0001193125-26-071562, подан 2026-02-25 |
| ISRG | INTUITIVE SURGICAL INC | 1035267 | ISRG | «Common Stock, par value $0.001 per share», символ ISRG; 10-K 0001035267-26-000010, подан 2026-02-03 |
| LLY | ELI LILLY & Co | 59478 | LLY | «Common Stock (no par value)», символ LLY; 10-K 0000059478-26-000013, подан 2026-02-12 |
| MA | Mastercard Inc | 1141391 | MA | «Class A Common Stock, par value $0.0001 per share», символ MA; 10-K 0001141391-26-000013, подан 2026-02-11 |
| MELI | MERCADOLIBRE INC | 1099590 | MELI | «Common Stock, $0.001 par value per share», символ MELI; 10-K 0001099590-26-000006, подан 2026-02-25 |
| META | Meta Platforms, Inc. | 1326801 | META | «Class A Common Stock, $0.000006 par value», символ META; 10-K 0001628280-26-003942, подан 2026-01-29 |
| MP | MP Materials Corp. / DE | 1801368 | MP | «Common Stock, par value of $0.0001 per share», символ MP; 10-K 0001801368-26-000008, подан 2026-02-26 |
| MSFT | MICROSOFT CORP | 789019 | MSFT | «Common stock, $0.00000625 par value per share», символ MSFT (у трёх бумаг на обложке один символ MSFT: акция — первая, остальные — облигации); 10-K 0001193125-26-323660, подан 2026-07-29 |
| NBIS | Nebius Group N.V. | 1513845 | NBIS | «Class A Ordinary Shares», символ NBIS, Nasdaq Global Select Market; 20-F (не 10-K) 0001104659-26-052948, подан 2026-04-30, обложка (файл nbis-20251231x20f.htm, выгрузка 2026-12-11). Классы на обложке: Class A 219 465 088, Class B 33 551 883 (Class B не торгуется по обложке) |
| NFLX | NETFLIX INC | 1065280 | NFLX | «Common stock, par value $0.001 per share», символ NFLX; 10-K 0001065280-26-000034, подан 2026-01-23 |
| NVDA | NVIDIA CORP | 1045810 | NVDA | «Common Stock, $0.001 par value per share», символ NVDA; 10-K 0001045810-26-000021, подан 2026-02-25 |
| NVO | NOVO NORDISK A S | 353278 | NVO | «American Depositary Receipts, each representing one B Share», символ NVO, NYSE; под ним «B shares, nominal value DKK 0.10 each» (без символа, NYSE «not for trading, but only in connection with the registration of ADR»); 20-F (не 10-K) 0000353278-26-000012, подан 2026-02-04, обложка (файл nvo-20251231.htm, выгрузка 2026-12-11). Классы: A 1 074 872 000, B 3 390 128 000. Тикер NVO = ADR на B-акцию |
| OKLO | Oklo Inc. | 1849056 | OKLO | «Class A common stock, par value $0.0001 per share», символ OKLO; 10-K 0001628280-26-018698, подан 2026-03-17 |
| ORCL | ORACLE CORP | 1341439 | ORCL | «Common Stock, par value $0.01 per share», символ ORCL (депозитарные акции привилегированных — ORCL PRD; пара «название — символ» определена по названию, порядок элементов на обложке у этих двух не совпадает); 10-K 0001193125-26-277521, подан 2026-06-22 |
| OSCR | Oscar Health, Inc. | 1568651 | OSCR | «Class A Common Stock, $0.00001 par value per share», символ OSCR; 10-K 0001568651-26-000011, подан 2026-02-13 |
| PLTR | Palantir Technologies Inc. | 1321655 | PLTR | «Class A Common Stock, par value $0.001 per share», символ PLTR; 10-K 0001321655-26-000011, подан 2026-02-17 |
| RDDT | Reddit, Inc. | 1713445 | RDDT | «Class A common stock, par value $0.0001 per share», символ RDDT; 10-K 0001713445-26-000022, подан 2026-02-06 |
| RKLB | Rocket Lab Corp | 1819994 | RKLB | «Common Stock, par value $0.0001 per share», символ RKLB; 10-K 0001819994-26-000013, подан 2026-02-26 |
| SHOP | SHOPIFY INC. | 1594805 | SHOP | «Class A Subordinate Voting Shares», символ SHOP; 10-K 0001594805-26-000007, подан 2026-02-11 |
| SMR | NUSCALE POWER Corp | 1822966 | SMR | «Class A common stock, $0.0001 par value per share», символ SMR; 10-K 0001822966-26-000018, подан 2026-02-26 |
| SNPS | SYNOPSYS INC | 883241 | SNPS | «Common Stock (par value of $0.01 per share)», символ SNPS; 10-K 0000883241-25-000028, подан 2025-12-22 |
| SOFI | SoFi Technologies, Inc. | 1818874 | SOFI | «Common stock, $0.0001 par value per share», символ SOFI; 10-K 0001818874-26-000013, подан 2026-02-17 |
| SPCX | SPACE EXPLORATION TECHNOLOGIES CORP | 1181412 | SPCX | не прочитано: годовых форм 10-K/20-F/40-F в списке подач SEC нет. Последние формы: 8-K 0001628280-26-077534 (2026-12-07), 10-Q 0001628280-26-066880 (2026-10-22), 424B4 0001628280-26-042639 (2026-06-12), S-1 0001628280-26-036936 (2026-05-20), 8-A12B 0001628280-26-042109 (2026-06-10). SEC показывает тикер SPCX (Nasdaq) |
| SPGI | S&P Global Inc. | 64040 | SPGI | «Common Stock — $1 par value», символ SPGI; 10-K 0000064040-26-000013, подан 2026-02-11 |
| UBER | Uber Technologies, Inc | 1543151 | UBER | «Common Stock, par value $0.00001 per share», символ UBER; 10-K 0001543151-26-000015, подан 2026-02-13 |

## Что запускалось до закрепления (п. 3.2 порядка)

- Расчётов на 31.12.2021, 30.12.2022 и на документах до 31.12.2018 по компаниям списка не выполнялось.
- Через запуск `valuation_history.yml`: три пробы на компаниях вне списка KO и JNJ (09.12.2026, 10.12.2026, 13.12.2026 — даты по UTC) и одна печать заготовки первого файла закрепления (13.12.2026). Пробы исполнителя при разработке инструмента — тоже на компаниях вне списка, перечислены в описаниях PR #706 и #763.
- После проб менялись инструмент проверки и вид его отчёта (PR #763, #878 — раздел «Проверки числа акций по клеткам» и защита от документов, поданных не раньше дня расчёта). После первого закрепления в инструменте изменено одно: при отказе источника цен по часовому пределу он один раз ждёт начала следующего часа и повторяет тот же запрос (PR #904), и изменено имя файла закрепления. Расчёт клеток, групп, доходностей и вывода не менялся. Правила оценки менялись только законами: дополнение 1 от 08.12.2026 и дополнение 2 от 10.12.2026 — оба по сегодняшним данным, не по прошлым датам; их состояние записано выше и в машинной части.
- Первое закрепление (`mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN.md`, слито оператором 14.12.2026 в PR #900) не использовано: прогон по нему не запускался. Его первая подача (PR #890, закреплённый коммит fbba4c38f2aa70c026c73f7d95b6929957d7b263) отозвана архитектором до слияния: три теста инструмента проверяли, что файла закрепления в репозитории нет, и после слияния стали бы красными. Исправлены только тесты (PR #893; `tools/valuation_history.py` и модули расчёта не менялись), после чего заготовка сформирована заново — отсюда новый хеш коммита. Таблица компаний и остальное содержимое не менялись. Вторая подача (PR #897) заменена третьей (PR #900) по замечаниям аудита: названы часовой пояс даты заполнения и назначение поля «класс акций». Таблица компаний в этом файле — та же, что в первом закреплении.
- Результаты проб на KO и JNJ архитектор видел (обе компании на обе даты — «не покупать»). Это компании вне списка; на правила и пороги эти результаты не влияли.

## Граничные тесты п. 4.6 (строгая оценка 130,00, строгая цена покупки 100,00)

| тест | ожидалось | получено | почему |
|---|---|---|---|
| price_equals_buy_price | Покупать | Покупать | цена 100,00 равна строгой цене покупки 100,00 (130,00 / 1,3): «покупать» -- цена НЕ ВЫШЕ цены покупки (п. 2.9 закона), рост положителен |
| price_above_buy_price_by_a_cent | Ждать | Ждать | цена выше цены покупки на цент и не выше оценки: «ждать» |
| price_equals_valuation | Ждать | Ждать | цена равна строгой оценке: не выше оценки -- «ждать», а не «не покупать» (п. 2.9 закона: «не покупать» только при цене ВЫШЕ оценки) |
| price_above_valuation_by_a_cent | Не покупать | Не покупать | цена выше строгой оценки: «не покупать» |
| growth_equals_zero | Покупать | Покупать | рост равен нулю -- он НЕ отрицателен (п. 2.9: «покупать» невозможно только при отрицательном росте): «покупать» |
| growth_negative | Ждать | Ждать | рост отрицателен, цена не выше цены покупки: «покупать» невозможно, ответ «ждать» (п. 2.9 закона) |
| strict_valuation_undefined | не определено | не определено | строгая оценка не определена: «не определено» с причиной, не «не покупать» (п. 4.6) |
| growth_undefined | не определено | не определено | рост не определён: «не определено: рост не определён» (п. 4.6) |

## Машинная часть (читает замок)

```json
{
 "addendum1_accepted": true,
 "addendum1_sha256": "425fcd567226c7e39e2cd70e2231cba563a2c7b0492315104f272169422540a1",
 "addendum2_accepted": true,
 "addendum2_sha256": "d7ecc5556949ca56a2eaf3ed06a036ec02da06bf3e616f0581a4ead73c3b7ae8",
 "boundary_tests": [
  {
   "expected": "BUY",
   "got": "BUY",
   "id": "price_equals_buy_price"
  },
  {
   "expected": "WAIT",
   "got": "WAIT",
   "id": "price_above_buy_price_by_a_cent"
  },
  {
   "expected": "WAIT",
   "got": "WAIT",
   "id": "price_equals_valuation"
  },
  {
   "expected": "DONT_BUY",
   "got": "DONT_BUY",
   "id": "price_above_valuation_by_a_cent"
  },
  {
   "expected": "BUY",
   "got": "BUY",
   "id": "growth_equals_zero"
  },
  {
   "expected": "WAIT",
   "got": "WAIT",
   "id": "growth_negative"
  },
  {
   "expected": "UNDEFINED",
   "got": "UNDEFINED",
   "id": "strict_valuation_undefined"
  },
  {
   "expected": "UNDEFINED",
   "got": "UNDEFINED",
   "id": "growth_undefined"
  }
 ],
 "commit": "5f446fb7e70ad6c81174b9fc241f875d03fafb22",
 "companies": [
  {
   "cik": "796343",
   "share_class": "Common Stock, $0.0001 par value per share",
   "ticker": "ADBE",
   "tiingo": "ADBE"
  },
  {
   "cik": "1018724",
   "share_class": "Common Stock, par value $.01 per share",
   "ticker": "AMZN",
   "tiingo": "AMZN"
  },
  {
   "cik": "1780312",
   "share_class": "Class A common stock, par value $0.0001 per share",
   "ticker": "ASTS",
   "tiingo": "ASTS"
  },
  {
   "cik": "1730168",
   "share_class": "Common Stock, $0.001 par value",
   "ticker": "AVGO",
   "tiingo": "AVGO"
  },
  {
   "cik": "2021728",
   "share_class": "не прочитано: годовых форм 10-K/20-F/40-F в списке подач SEC нет",
   "ticker": "CBRS",
   "tiingo": "CBRS"
  },
  {
   "cik": "1341766",
   "share_class": "Common Stock, $0.001 par value per share",
   "ticker": "CELH",
   "tiingo": "CELH"
  },
  {
   "cik": "1846832",
   "share_class": "Class A common shares, par value US$0.002 per share",
   "ticker": "DLO",
   "tiingo": "DLO"
  },
  {
   "cik": "1794669",
   "share_class": "Class A Common Stock, $0.0001 par value per share",
   "ticker": "FOUR",
   "tiingo": "FOUR"
  },
  {
   "cik": "1652044",
   "share_class": "Class C Capital Stock, $0.001 par value",
   "ticker": "GOOG",
   "tiingo": "GOOG"
  },
  {
   "cik": "1824920",
   "share_class": "Common Stock, $0.0001 par value per share",
   "ticker": "IONQ",
   "tiingo": "IONQ"
  },
  {
   "cik": "1035267",
   "share_class": "Common Stock, par value $0.001 per share",
   "ticker": "ISRG",
   "tiingo": "ISRG"
  },
  {
   "cik": "59478",
   "share_class": "Common Stock (no par value)",
   "ticker": "LLY",
   "tiingo": "LLY"
  },
  {
   "cik": "1141391",
   "share_class": "Class A Common Stock, par value $0.0001 per share",
   "ticker": "MA",
   "tiingo": "MA"
  },
  {
   "cik": "1099590",
   "share_class": "Common Stock, $0.001 par value per share",
   "ticker": "MELI",
   "tiingo": "MELI"
  },
  {
   "cik": "1326801",
   "share_class": "Class A Common Stock, $0.000006 par value",
   "ticker": "META",
   "tiingo": "META"
  },
  {
   "cik": "1801368",
   "share_class": "Common Stock, par value of $0.0001 per share",
   "ticker": "MP",
   "tiingo": "MP"
  },
  {
   "cik": "789019",
   "share_class": "Common stock, $0.00000625 par value per share",
   "ticker": "MSFT",
   "tiingo": "MSFT"
  },
  {
   "cik": "1513845",
   "share_class": "Class A Ordinary Shares",
   "ticker": "NBIS",
   "tiingo": "NBIS"
  },
  {
   "cik": "1065280",
   "share_class": "Common stock, par value $0.001 per share",
   "ticker": "NFLX",
   "tiingo": "NFLX"
  },
  {
   "cik": "1045810",
   "share_class": "Common Stock, $0.001 par value per share",
   "ticker": "NVDA",
   "tiingo": "NVDA"
  },
  {
   "cik": "353278",
   "share_class": "American Depositary Receipts, each representing one B Share",
   "ticker": "NVO",
   "tiingo": "NVO"
  },
  {
   "cik": "1849056",
   "share_class": "Class A common stock, par value $0.0001 per share",
   "ticker": "OKLO",
   "tiingo": "OKLO"
  },
  {
   "cik": "1341439",
   "share_class": "Common Stock, par value $0.01 per share",
   "ticker": "ORCL",
   "tiingo": "ORCL"
  },
  {
   "cik": "1568651",
   "share_class": "Class A Common Stock, $0.00001 par value per share",
   "ticker": "OSCR",
   "tiingo": "OSCR"
  },
  {
   "cik": "1321655",
   "share_class": "Class A Common Stock, par value $0.001 per share",
   "ticker": "PLTR",
   "tiingo": "PLTR"
  },
  {
   "cik": "1713445",
   "share_class": "Class A common stock, par value $0.0001 per share",
   "ticker": "RDDT",
   "tiingo": "RDDT"
  },
  {
   "cik": "1819994",
   "share_class": "Common Stock, par value $0.0001 per share",
   "ticker": "RKLB",
   "tiingo": "RKLB"
  },
  {
   "cik": "1594805",
   "share_class": "Class A Subordinate Voting Shares",
   "ticker": "SHOP",
   "tiingo": "SHOP"
  },
  {
   "cik": "1822966",
   "share_class": "Class A common stock, $0.0001 par value per share",
   "ticker": "SMR",
   "tiingo": "SMR"
  },
  {
   "cik": "883241",
   "share_class": "Common Stock (par value of $0.01 per share)",
   "ticker": "SNPS",
   "tiingo": "SNPS"
  },
  {
   "cik": "1818874",
   "share_class": "Common stock, $0.0001 par value per share",
   "ticker": "SOFI",
   "tiingo": "SOFI"
  },
  {
   "cik": "1181412",
   "share_class": "не прочитано: годовых форм 10-K/20-F/40-F в списке подач SEC нет",
   "ticker": "SPCX",
   "tiingo": "SPCX"
  },
  {
   "cik": "64040",
   "share_class": "Common Stock — $1 par value",
   "ticker": "SPGI",
   "tiingo": "SPGI"
  },
  {
   "cik": "1543151",
   "share_class": "Common Stock, par value $0.00001 per share",
   "ticker": "UBER",
   "tiingo": "UBER"
  }
 ],
 "law_sha256": "be42ef621ac532d13ea0fa611cbf9df2cd34066dbe1bfa8790f1d51adb375a14",
 "params": {
  "annual_form": "10-K",
  "benchmark": "VOO",
  "calendar_days": {
   "2021-12-31": 1795,
   "2022-12-30": 1431
  },
  "dates": [
   "2021-12-31",
   "2022-12-30"
  ],
  "days_in_year": 365,
  "end": "2026-11-30",
  "filing_rule": "filed < D (строго)",
  "outcome_periods": 5,
  "outcome_window": [
   "2019-01-01",
   "2023-12-31"
  ],
  "panel_date": "2018-12-31",
  "price_field": "close (нескорректированное закрытие дня D)",
  "return_field": "adjClose",
  "table_version": "2026-12-09/1",
  "thresholds": {
   "fail_diff_pp": "-5.00",
   "fail_share": "k > n/2",
   "margin_keep_pp": "-5.00",
   "min_papers": 3,
   "min_reports_panel": 3
  },
  "tickers": [
   "ADBE",
   "AMZN",
   "ASTS",
   "AVGO",
   "CBRS",
   "CELH",
   "DLO",
   "FOUR",
   "GOOG",
   "IONQ",
   "ISRG",
   "LLY",
   "MA",
   "MELI",
   "META",
   "MP",
   "MSFT",
   "NBIS",
   "NFLX",
   "NVDA",
   "NVO",
   "OKLO",
   "ORCL",
   "OSCR",
   "PLTR",
   "RDDT",
   "RKLB",
   "SHOP",
   "SMR",
   "SNPS",
   "SOFI",
   "SPCX",
   "SPGI",
   "UBER"
  ],
  "tiingo_start": "2009-01-01",
  "tool_version": "2026-12-08/1"
 },
 "prereg_sha256": "78853787972e7ed4b30eb2d790a62d5ced37aabde769779f23a5e1b4b6ffa091",
 "table_sha256": "eb9d1e81c4d562045f8b325087a35887157938a718b278388045d435ae9a72d7",
 "table_version": "2026-12-09/1"
}
```
