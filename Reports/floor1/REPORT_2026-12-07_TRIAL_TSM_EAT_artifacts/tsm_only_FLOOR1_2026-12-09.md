# FLOOR1 — карточка этажа 1, 2026-12-09

Сгенерировано `tools/floor1_card.py` (К1, #44/#90). as_of SEC = 2026-12-09; SEC через адаптер К2 (edgartools==5.48.0); цены — Tiingo adjClose.
Имён: 1. Бенчмарки RS: VOO, QQQ (VOO НЕДОСТУПЕН; QQQ НЕДОСТУПЕН).
Подстановок нет: пустая ячейка = именованный отказ (причина в колонке `__reason` CSV и в списке ниже).

**Покрытие (А), сырое: 0/26 = 0.00%** — заполнено / все поля всех имён.
**Покрытие (Б), применимое: 0/0 = н/д (знаменатель 0)** — заполнено / применимые поля имён в scope (scope = имя не OUT_OF_SCOPE_FORM; применимое = не NOT_APPLICABLE; пробел по нашей вине остаётся в знаменателе).
**Порог гейта (Б) ≥ 95 %: н/д (знаменатель 0)** (точное сравнение дроби 0/0).
**Покрытие (Б) без новых классов: 0/0 = н/д (знаменатель 0)** — то же, но ячейки NOT_REPORTED (0) и SHORT_HISTORY (0) остаются в знаменателе как пробелы; показывается рядом с (Б) каждую неделю, чтобы влияние решения о классах было видно.
Цель ≥95% ИЛИ named limitation; пробелов (GAP) 5 — все названы ниже. Не пробел и не «заполнено»: NOT_APPLICABLE — 0 ячеек, OUT_OF_SCOPE_FORM — 1 имён (26 ячеек); новые классы K1.3 (вне знаменателя Б): NOT_REPORTED — 0 ячеек, SHORT_HISTORY — 0 ячеек.

| тикер | ФГ | rev_cagr_3y | rev_cagr_5y | rev_accel | om_latest | om_med5 | fcf_to_ni | shares_chg_3y | net_debt_latest | rs_voo_13w | rs_qqq_13w | dd_52w | флаги | покрытие |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| TSM [вне scope] | — | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[TIINGO_UNAVAILABLE] | —[TIINGO_UNAVAILABLE] | —[TIINGO_UNAVAILABLE] | — | 0/26 |

## Флаги с уликой


## DEBT_TAG_INCONSISTENT — тег LongTermDebt расходится с суммой балансовых частей более чем на 10 %

- нет

† деньги включают ограниченные — чистый долг может быть занижен: нет таких имён

## Named limitations (5)

- TSM / rs_voo_4w, rs_voo_13w, rs_qqq_4w, rs_qqq_13w, dd_52w — `TIINGO_UNAVAILABLE`: Tiingo TSM: HTTP Error 429: Too Many Requests

## NOT_APPLICABLE — показатель не определён математически (0)

- нет

## OUT_OF_SCOPE_FORM — эмитент без годового 10-K (21)

- TSM / rev_cagr_3y, rev_cagr_5y, rev_accel, gm_latest, gm_med5, om_latest, om_med5, nm_latest, nm_med5, ni_latest, eps_latest, fcf_latest, fcf_to_ni, shares_chg_1y, shares_chg_3y, net_debt_latest, net_debt_chg_3y: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- TSM / CYCLE_PEAK, CASH_CONV_DIVERGENCE, BUYBACK_EPS, DEBT_FOR_BUYBACKS: OUT_OF_SCOPE_FORM: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K

## NOT_REPORTED — не представлено компанией (ни одного факта по тегам цепочки за последний ФГ и 3 предшествующих; вне знаменателя Б) (0)

- нет

## SHORT_HISTORY — короткая история (окно поля длиннее истории; вне знаменателя Б) (0)

- нет

## Базисы и провенанс

Каждое число в CSV сопровождается колонкой `prov_accessions` (accession SEC ФГ-фактов) и для цен — датой Tiingo в basis. Определения полей — в докстринге `tools/floor1_card.py`. FCF = OCF − capex(PP&E); EPS вычислен как NI/разводнённые акции; чистый долг = (LongTermDebtNoncurrent + текущая часть из той же подачи) − Cash&Equivalents (DECISION_2026-11-04 v2, с as_of 2026-11-14; раньше — прежняя цепочка); при отсутствии балансовых частей — «полный» тег с пометкой в basis; пороги флагов не заданы — только сравнения (правила — предложение исполнителя).
