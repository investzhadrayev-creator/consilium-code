# FLOOR1 — карточка этажа 1, 2026-12-09

Сгенерировано `tools/floor1_card.py` (К1, #44/#90). as_of SEC = 2026-12-09; SEC через адаптер К2 (edgartools==5.48.0); цены — Tiingo adjClose.
Имён: 35. Бенчмарки RS: VOO, QQQ (VOO до 2026-12-08; QQQ до 2026-12-08).
Подстановок нет: пустая ячейка = именованный отказ (причина в колонке `__reason` CSV и в списке ниже).

**Покрытие (А), сырое: 714/910 = 78.46%** — заполнено / все поля всех имён.
**Покрытие (Б), применимое: 691/721 = 95.83%** — заполнено / применимые поля имён в scope (scope = имя не OUT_OF_SCOPE_FORM; применимое = не NOT_APPLICABLE; пробел по нашей вине остаётся в знаменателе).
**Порог гейта (Б) ≥ 95 %: достигнут** (точное сравнение дроби 691/721).
**Покрытие (Б) без новых классов: 691/761 = 90.80%** — то же, но ячейки NOT_REPORTED (29) и SHORT_HISTORY (11) остаются в знаменателе как пробелы; показывается рядом с (Б) каждую неделю, чтобы влияние решения о классах было видно.
Цель ≥95% ИЛИ named limitation; пробелов (GAP) 30 — все названы ниже. Не пробел и не «заполнено»: NOT_APPLICABLE — 19 ячеек, OUT_OF_SCOPE_FORM — 5 имён (130 ячеек); новые классы K1.3 (вне знаменателя Б): NOT_REPORTED — 29 ячеек, SHORT_HISTORY — 11 ячеек.

| тикер | ФГ | rev_cagr_3y | rev_cagr_5y | rev_accel | om_latest | om_med5 | fcf_to_ni | shares_chg_3y | net_debt_latest | rs_voo_13w | rs_qqq_13w | dd_52w | флаги | покрытие |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ADBE | 2025-11-28 | +10.5% | +13.1% | -0.3% | +36.6% | +34.6% | +138.2% | -9.3% | 0.78B | -8.7% | -4.2% | -38.3% | BUYBACK_EPS,DEBT_FOR_BUYBACKS | 26/26 |
| AMZN | 2025-12-31 | +11.7% | +13.2% | +1.4% | +11.2% | +6.4% | +9.9% | +6.3% | -18.41B | +7.5% | +12.0% | -8.7% | CYCLE_PEAK,CASH_CONV_DIVERGENCE | 25/26 |
| ASTS | 2025-12-31 | +72.5% | +64.1% | —[INSUFFICIENT_HISTORY] | —[NOT_REPORTED] | —[NOT_REPORTED] | —[NOT_APPLICABLE] | —[INSUFFICIENT_HISTORY] | -0.12B | -51.7% | -47.3% | -79.6% | — | 15/26 |
| AVGO | 2025-11-02 | +24.4% | +21.7% | -20.1% | +39.9% | +39.9% | +116.4% | +14.7% | 48.96B | -9.5% | -5.0% | -35.0% | — | 26/26 |
| CBRS [вне scope] | — | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | -46.2% | -41.8% | —[SHORT_HISTORY] | — | 4/26 |
| CELH | 2025-12-31 | +56.7% | +80.7% | +82.7% | +5.6% | +5.6% | +299.4% | +12.3% | 0.28B | +31.7% | +36.2% | -38.1% | — | 23/26 |
| DLO [вне scope] | — | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | -11.7% | -7.3% | -22.4% | — | 5/26 |
| FOUR | 2025-12-31 | +28.0% | +40.4% | -4.4% | +8.4% | +4.8% | +524.4% | -65.5% | 3.58B | +5.6% | +10.1% | -39.8% | CYCLE_PEAK,BUYBACK_EPS,DEBT_FOR_BUYBACKS | 26/26 |
| GOOG | 2025-12-31 | +12.5% | +17.2% | +1.2% | +32.0% | +30.6% | +55.4% | -7.1% | 17.84B | -9.9% | -5.4% | -29.7% | BUYBACK_EPS,DEBT_FOR_BUYBACKS | 25/26 |
| IONQ | 2025-12-31 | +126.9% | —[SHORT_HISTORY] | +106.4% | -487.4% | -715.7% | —[NOT_APPLICABLE] | +41.8% | —[DEBT_TAG_ABSENT] | -13.8% | -9.4% | -56.9% | CYCLE_PEAK | 20/26 |
| ISRG | 2025-12-31 | +17.4% | +18.2% | +3.3% | +29.3% | +28.1% | +87.2% | +0.2% | —[NOT_REPORTED] | +24.5% | +29.0% | -28.6% | — | 23/26 |
| LLY | 2025-12-31 | +31.7% | +21.6% | +12.7% | —[NOT_REPORTED] | —[NOT_REPORTED] | +43.5% | -0.6% | 35.23B | +31.6% | +36.0% | -1.3% | BUYBACK_EPS,DEBT_FOR_BUYBACKS | 23/26 |
| MA | 2025-12-31 | +13.8% | +16.5% | +4.2% | +57.6% | +55.3% | +114.6% | -6.7% | 8.43B | +24.3% | +28.8% | +0.0% | CYCLE_PEAK,BUYBACK_EPS,DEBT_FOR_BUYBACKS | 24/26 |
| MELI | 2025-12-31 | +39.8% | +38.6% | -10.0% | +15.7% | +15.7% | +539.5% | -1.2% | 5.52B | -16.4% | -12.0% | -35.5% | BUYBACK_EPS,DEBT_FOR_BUYBACKS | 26/26 |
| META | 2025-12-31 | +19.9% | +18.5% | +0.2% | +41.4% | +39.6% | +76.3% | -4.7% | 22.87B | +5.9% | +10.3% | -15.0% | BUYBACK_EPS,DEBT_FOR_BUYBACKS | 26/26 |
| MP | 2025-12-31 | -24.8% | +10.8% | +29.7% | -66.6% | -7.0% | —[NOT_APPLICABLE] | -12.1% | -0.17B | -28.1% | -23.7% | -49.8% | — | 23/26 |
| MSFT | 2026-06-30 | +16.1% | +14.6% | +2.9% | +46.8% | +44.6% | +50.1% | -0.3% | 19.36B | +1.9% | +6.4% | -14.0% | CYCLE_PEAK,CASH_CONV_DIVERGENCE,BUYBACK_EPS,DEBT_FOR_BUYBACKS | 26/26 |
| NBIS [вне scope] | — | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | -56.8% | -52.3% | -67.7% | — | 5/26 |
| NFLX | 2025-12-31 | +12.6% | +12.6% | +0.2% | +29.5% | +20.9% | +86.2% | -3.7% | 5.43B | -17.0% | -12.6% | -44.8% | CYCLE_PEAK,BUYBACK_EPS | 26/26 |
| NVDA | 2026-01-25 | +100.0% | +66.9% | -48.7% | +60.4% | +54.1% | +80.5% | -2.2% | -2.14B | -37.0% | -32.6% | -45.6% | BUYBACK_EPS | 26/26 |
| NVO [вне scope] | — | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | -3.8% | +0.6% | -33.3% | — | 5/26 |
| OKLO | — | —[MISSING_INPUT] | —[MISSING_INPUT] | —[MISSING_INPUT] | —[MISSING_INPUT] | —[MISSING_INPUT] | —[NOT_APPLICABLE] | —[INSUFFICIENT_HISTORY] | —[DEBT_TAG_ABSENT] | -50.4% | -46.0% | -81.9% | — | 10/26 |
| ORCL | 2026-05-31 | +10.5% | +10.7% | +9.0% | +30.6% | +29.0% | -138.6% | +5.4% | 98.25B | -34.9% | -30.5% | -60.6% | CASH_CONV_DIVERGENCE | 24/26 |
| OSCR | 2025-12-31 | +43.5% | +90.8% | -29.0% | -3.4% | -4.0% | —[NOT_APPLICABLE] | +23.5% | -2.34B | -16.2% | -11.7% | -28.6% | — | 22/26 |
| PLTR | 2025-12-31 | +32.9% | +32.6% | +27.4% | +31.6% | +5.4% | +129.3% | +24.3% | —[NOT_REPORTED] | +13.5% | +18.0% | -11.8% | CYCLE_PEAK | 22/26 |
| RDDT | 2025-12-31 | +48.9% | —[SHORT_HISTORY] | +7.7% | +20.1% | —[SHORT_HISTORY] | +129.2% | +253.0% | —[NOT_REPORTED] | -29.2% | -24.8% | -62.7% | — | 17/26 |
| RKLB | 2025-12-31 | +41.8% | +76.5% | -40.4% | -38.0% | -64.1% | —[NOT_APPLICABLE] | +13.8% | -0.83B | -4.7% | -0.2% | -62.0% | CYCLE_PEAK | 24/26 |
| SHOP | 2025-12-31 | +27.3% | —[SHORT_HISTORY] | +4.4% | +12.7% | —[SHORT_HISTORY] | +163.0% | +3.1% | —[DEBT_TAG_ABSENT] | +23.7% | +28.2% | -15.8% | — | 17/26 |
| SMR | 2025-12-31 | +38.7% | +120.8% | -77.4% | -21.91 | -19.48 | —[NOT_APPLICABLE] | +222.5% | —[NOT_REPORTED] | -65.5% | -61.0% | -84.8% | — | 21/26 |
| SNPS | 2025-10-31 | +15.2% | +13.9% | -0.1% | +13.0% | +22.1% | +101.3% | +5.9% | 10.60B | +11.5% | +16.0% | -21.5% | — | 26/26 |
| SOFI | 2025-12-31 | +18.0% | +43.1% | +3.7% | —[NOT_REPORTED] | —[NOT_REPORTED] | -827.9% | +38.9% | -3.11B | -19.8% | -15.3% | -55.3% | — | 22/26 |
| SPCX [вне scope] | — | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | —[OUT_OF_SCOPE_FORM] | -3.7% | +0.8% | —[SHORT_HISTORY] | — | 4/26 |
| SPGI | 2025-12-31 | +11.1% | +15.6% | -5.8% | +42.2% | +42.2% | +122.0% | -4.2% | 11.34B | +19.4% | +23.8% | -7.1% | CASH_CONV_DIVERGENCE,BUYBACK_EPS,DEBT_FOR_BUYBACKS | 26/26 |
| UBER | 2025-12-31 | +17.7% | +36.1% | +0.3% | +10.7% | +3.0% | +97.1% | +7.3% | 3.42B | -7.5% | -3.0% | -28.8% | CYCLE_PEAK | 25/26 |
| EAT | 2026-06-24 | +12.0% | +11.7% | -14.1% | +10.7% | +5.2% | +114.5% | -0.4% | 0.33B | +4.2% | +8.6% | -15.7% | CYCLE_PEAK,BUYBACK_EPS | 26/26 |

## Флаги с уликой

- **ADBE** BUYBACK_EPS: акции 3л -0.0932; CAGR3 NI 0.1445, CAGR3 EPS(вычисл.) 0.1825
- **ADBE** DEBT_FOR_BUYBACKS: акции 3л -0.0932; изменение чистого долга за 3 ФГ +1386000000 USD
- **AMZN** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = 0.1116; max за 5 ФГ = 0.1116; медиана = 0.0641
- **AMZN** CASH_CONV_DIVERGENCE: NI 2025-12-31: 59248000000 -> 77670000000; FCF: 32878000000 -> 7695000000
- **FOUR** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = 0.0840; max за 5 ФГ = 0.0840; медиана = 0.0475
- **FOUR** BUYBACK_EPS: акции 3л -0.6549; CAGR3 NI 0.1658, CAGR3 EPS(вычисл.) 0.6621
- **FOUR** DEBT_FOR_BUYBACKS: акции 3л -0.6549; изменение чистого долга за 3 ФГ +2542600000 USD
- **GOOG** BUYBACK_EPS: акции 3л -0.0706; CAGR3 NI 0.3014, CAGR3 EPS(вычисл.) 0.3335
- **GOOG** DEBT_FOR_BUYBACKS: акции 3л -0.0706; изменение чистого долга за 3 ФГ +25013000000 USD
- **IONQ** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = -4.8741; max за 5 ФГ = -4.8741; медиана = -7.1570
- **LLY** BUYBACK_EPS: акции 3л -0.0059; CAGR3 NI 0.4896, CAGR3 EPS(вычисл.) 0.4925
- **LLY** DEBT_FOR_BUYBACKS: акции 3л -0.0059; изменение чистого долга за 3 ФГ +21063400000 USD
- **MA** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = 0.5763; max за 5 ФГ = 0.5763; медиана = 0.5532
- **MA** BUYBACK_EPS: акции 3л -0.0669; CAGR3 NI 0.1466, CAGR3 EPS(вычисл.) 0.1734
- **MA** DEBT_FOR_BUYBACKS: акции 3л -0.0669; изменение чистого долга за 3 ФГ +1419000000 USD
- **MELI** BUYBACK_EPS: акции 3л -0.0124; CAGR3 NI 0.6061, CAGR3 EPS(вычисл.) 0.6128
- **MELI** DEBT_FOR_BUYBACKS: акции 3л -0.0124; изменение чистого долга за 3 ФГ +2675000000 USD
- **META** BUYBACK_EPS: акции 3л -0.0474; CAGR3 NI 0.3761, CAGR3 EPS(вычисл.) 0.3986
- **META** DEBT_FOR_BUYBACKS: акции 3л -0.0474; изменение чистого долга за 3 ФГ +27629000000 USD
- **MSFT** CYCLE_PEAK: оп.маржа ФГ 2026-06-30 = 0.4678; max за 5 ФГ = 0.4678; медиана = 0.4464
- **MSFT** CASH_CONV_DIVERGENCE: NI 2026-06-30: 101832000000 -> 133749000000; FCF: 71611000000 -> 66987000000
- **MSFT** BUYBACK_EPS: акции 3л -0.0025; CAGR3 NI 0.2272, CAGR3 EPS(вычисл.) 0.2283
- **MSFT** DEBT_FOR_BUYBACKS: акции 3л -0.0025; изменение чистого долга за 3 ФГ +6826000000 USD
- **NFLX** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = 0.2949; max за 5 ФГ = 0.2949; медиана = 0.2086
- **NFLX** BUYBACK_EPS: акции 3л -0.0375; CAGR3 NI 0.3471, CAGR3 EPS(вычисл.) 0.3644
- **NVDA** BUYBACK_EPS: акции 3л -0.0222; CAGR3 NI 2.0180, CAGR3 EPS(вычисл.) 2.0406
- **ORCL** CASH_CONV_DIVERGENCE: NI 2026-05-31: 12443000000 -> 17087000000; FCF: -394000000 -> -23686000000
- **PLTR** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = 0.3159; max за 5 ФГ = 0.3159; медиана = 0.0539
- **RKLB** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = -0.3803; max за 5 ФГ = -0.3803; медиана = -0.6408
- **SPGI** CASH_CONV_DIVERGENCE: NI 2025-12-31: 3852000000 -> 4471000000; FCF: 5565000000 -> 5456000000
- **SPGI** BUYBACK_EPS: акции 3л -0.0421; CAGR3 NI 0.1124, CAGR3 EPS(вычисл.) 0.1285
- **SPGI** DEBT_FOR_BUYBACKS: акции 3л -0.0421; изменение чистого долга за 3 ФГ +1673000000 USD
- **UBER** CYCLE_PEAK: оп.маржа ФГ 2025-12-31 = 0.1070; max за 5 ФГ = 0.1070; медиана = 0.0298
- **EAT** CYCLE_PEAK: оп.маржа ФГ 2026-06-24 = 0.1067; max за 5 ФГ = 0.1067; медиана = 0.0520
- **EAT** BUYBACK_EPS: акции 3л -0.0044; CAGR3 NI 0.6806, CAGR3 EPS(вычисл.) 0.6831

## DEBT_TAG_INCONSISTENT — тег LongTermDebt расходится с суммой балансовых частей более чем на 10 %

- RKLB ФГ 2025-12-31: LongTermDebt = 152,395,000, сумма частей = 1,716,000 (accession 0001819994-26-000013); в расчёте — части

† деньги включают ограниченные — чистый долг может быть занижен: нет таких имён

## Named limitations (30)

- ASTS / rev_accel — `INSUFFICIENT_HISTORY`: revenue: нужны три подряд идущих ФГ до 2025-12-31
- ASTS / gm_latest, gm_med5 — `STALE_SERIES`: числитель gross margin (выручка - себестоимость): последняя точка 2022-12-31, ФГ карточки 2025-12-31 (тег перестали заполнять или поменяли)
- ASTS / nm_med5 — `INSUFFICIENT_HISTORY`: net margin: нет 5 ФГ подряд до 2025-12-31
- ASTS / shares_chg_3y — `INSUFFICIENT_HISTORY`: shares_diluted: нет точки за 3 ФГ до 2025-12-31
- ASTS / BUYBACK_EPS, DEBT_FOR_BUYBACKS — `UNDETERMINED`: MISSING_INPUT: shares_chg_3y отказано (INSUFFICIENT_HISTORY)
- CELH / net_debt_chg_3y — `INSUFFICIENT_HISTORY`: net debt: нет точки за 3 ФГ до 2025-12-31
- CELH / DEBT_FOR_BUYBACKS — `UNDETERMINED`: MISSING_INPUT: net_debt_chg_3y отказано (INSUFFICIENT_HISTORY)
- GOOG / gm_med5 — `INSUFFICIENT_HISTORY`: gross margin (выручка - себестоимость): нет 5 ФГ подряд до 2025-12-31
- IONQ / net_debt_latest, net_debt_chg_3y — `DEBT_TAG_ABSENT`: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется
- IONQ / DEBT_FOR_BUYBACKS — `UNDETERMINED`: MISSING_INPUT: net_debt_chg_3y отказано (DEBT_TAG_ABSENT)
- MP / gm_med5 — `INSUFFICIENT_HISTORY`: gross margin (выручка - себестоимость): нет 5 ФГ подряд до 2025-12-31
- OKLO / rev_cagr_3y, rev_cagr_5y, rev_accel — `MISSING_INPUT`: revenue: нет годового ряда в SEC-данных
- OKLO / om_latest, om_med5 — `MISSING_INPUT`: operating margin: нет совпадающих по датам рядов числителя и выручки
- OKLO / nm_latest, nm_med5 — `MISSING_INPUT`: net margin: нет совпадающих по датам рядов числителя и выручки
- OKLO / shares_chg_3y — `INSUFFICIENT_HISTORY`: shares_diluted: нет точки за 3 ФГ до 2025-12-31
- OKLO / net_debt_latest, net_debt_chg_3y — `DEBT_TAG_ABSENT`: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется
- OKLO / CYCLE_PEAK — `UNDETERMINED`: INSUFFICIENT_HISTORY: операционная маржа: нет 5 ФГ подряд
- OKLO / BUYBACK_EPS, DEBT_FOR_BUYBACKS — `UNDETERMINED`: MISSING_INPUT: shares_chg_3y отказано (INSUFFICIENT_HISTORY)
- SHOP / net_debt_latest, net_debt_chg_3y — `DEBT_TAG_ABSENT`: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется
- SHOP / DEBT_FOR_BUYBACKS — `UNDETERMINED`: MISSING_INPUT: net_debt_chg_3y отказано (DEBT_TAG_ABSENT)

## NOT_APPLICABLE — показатель не определён математически (19)

- AMZN / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- ASTS / fcf_to_ni: FCF/NI не определено: NI <= 0 (-341940000)
- CELH / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- IONQ / fcf_to_ni: FCF/NI не определено: NI <= 0 (-510378000)
- IONQ / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- MP / fcf_to_ni: FCF/NI не определено: NI <= 0 (-85874000)
- MP / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- OKLO / fcf_to_ni: FCF/NI не определено: NI <= 0 (-105663000)
- OSCR / fcf_to_ni: FCF/NI не определено: NI <= 0 (-443151000)
- OSCR / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- PLTR / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- RDDT / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- RKLB / fcf_to_ni: FCF/NI не определено: NI <= 0 (-198209000)
- RKLB / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- SHOP / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- SMR / fcf_to_ni: FCF/NI не определено: NI <= 0 (-355794000)
- SMR / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- SOFI / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница
- UBER / BUYBACK_EPS: CAGR NI/EPS не определён: неположительная граница

## OUT_OF_SCOPE_FORM — эмитент без годового 10-K (105)

- CBRS / rev_cagr_3y, rev_cagr_5y, rev_accel, gm_latest, gm_med5, om_latest, om_med5, nm_latest, nm_med5, ni_latest, eps_latest, fcf_latest, fcf_to_ni, shares_chg_1y, shares_chg_3y, net_debt_latest, net_debt_chg_3y: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: 10-Q) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- CBRS / CYCLE_PEAK, CASH_CONV_DIVERGENCE, BUYBACK_EPS, DEBT_FOR_BUYBACKS: OUT_OF_SCOPE_FORM: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: 10-Q) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- DLO / rev_cagr_3y, rev_cagr_5y, rev_accel, gm_latest, gm_med5, om_latest, om_med5, nm_latest, nm_med5, ni_latest, eps_latest, fcf_latest, fcf_to_ni, shares_chg_1y, shares_chg_3y, net_debt_latest, net_debt_chg_3y: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- DLO / CYCLE_PEAK, CASH_CONV_DIVERGENCE, BUYBACK_EPS, DEBT_FOR_BUYBACKS: OUT_OF_SCOPE_FORM: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- NBIS / rev_cagr_3y, rev_cagr_5y, rev_accel, gm_latest, gm_med5, om_latest, om_med5, nm_latest, nm_med5, ni_latest, eps_latest, fcf_latest, fcf_to_ni, shares_chg_1y, shares_chg_3y, net_debt_latest, net_debt_chg_3y: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- NBIS / CYCLE_PEAK, CASH_CONV_DIVERGENCE, BUYBACK_EPS, DEBT_FOR_BUYBACKS: OUT_OF_SCOPE_FORM: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- NVO / rev_cagr_3y, rev_cagr_5y, rev_accel, gm_latest, gm_med5, om_latest, om_med5, nm_latest, nm_med5, ni_latest, eps_latest, fcf_latest, fcf_to_ni, shares_chg_1y, shares_chg_3y, net_debt_latest, net_debt_chg_3y: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- NVO / CYCLE_PEAK, CASH_CONV_DIVERGENCE, BUYBACK_EPS, DEBT_FOR_BUYBACKS: OUT_OF_SCOPE_FORM: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: нет) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- SPCX / rev_cagr_3y, rev_cagr_5y, rev_accel, gm_latest, gm_med5, om_latest, om_med5, nm_latest, nm_med5, ni_latest, eps_latest, fcf_latest, fcf_to_ni, shares_chg_1y, shares_chg_3y, net_debt_latest, net_debt_chg_3y: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: 10-Q) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K
- SPCX / CYCLE_PEAK, CASH_CONV_DIVERGENCE, BUYBACK_EPS, DEBT_FOR_BUYBACKS: OUT_OF_SCOPE_FORM: в списке подач адаптера нет годовой формы 10-K с filing_date <= 2026-12-09 (формы в списке: 10-Q) -- эмитент без годового 10-K (20-F/40-F, IFRS или ещё нет первого 10-K); адаптер читает только 10-K

## NOT_REPORTED — не представлено компанией (ни одного факта по тегам цепочки за последний ФГ и 3 предшествующих; вне знаменателя Б) (29)

- ASTS / om_latest, om_med5: не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- ASTS / CYCLE_PEAK: NOT_REPORTED: om_latest — не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих); om_med5 — не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- ISRG / net_debt_latest, net_debt_chg_3y: не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- ISRG / DEBT_FOR_BUYBACKS: NOT_REPORTED: net_debt_chg_3y — не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- LLY / om_latest, om_med5: не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- LLY / CYCLE_PEAK: NOT_REPORTED: om_latest — не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих); om_med5 — не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- MA / gm_latest, gm_med5: не представлено компанией: валовая прибыль/себестоимость, проверены теги GrossProfit, CostOfRevenue, CostOfGoodsAndServicesSold, CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- OKLO / gm_latest, gm_med5: не представлено компанией: валовая прибыль/себестоимость, проверены теги GrossProfit, CostOfRevenue, CostOfGoodsAndServicesSold, CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- ORCL / gm_latest, gm_med5: не представлено компанией: валовая прибыль/себестоимость, проверены теги GrossProfit, CostOfRevenue, CostOfGoodsAndServicesSold, CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization; в companyfacts нет ни одного факта с end >= 2023-05-10 (последний ФГ карточки 2026-05-31 и 3 предшествующих)
- OSCR / gm_latest, gm_med5: не представлено компанией: валовая прибыль/себестоимость, проверены теги GrossProfit, CostOfRevenue, CostOfGoodsAndServicesSold, CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- PLTR / net_debt_latest, net_debt_chg_3y: не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- PLTR / DEBT_FOR_BUYBACKS: NOT_REPORTED: net_debt_chg_3y — не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- RDDT / net_debt_latest, net_debt_chg_3y: не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- RDDT / DEBT_FOR_BUYBACKS: NOT_REPORTED: net_debt_chg_3y — не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- SMR / net_debt_latest, net_debt_chg_3y: не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- SMR / DEBT_FOR_BUYBACKS: NOT_REPORTED: net_debt_chg_3y — не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- SOFI / om_latest, om_med5: не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)
- SOFI / CYCLE_PEAK: NOT_REPORTED: om_latest — не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих); om_med5 — не представлено компанией: операционная прибыль, проверены теги OperatingIncomeLoss; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)

## SHORT_HISTORY — короткая история (окно поля длиннее истории; вне знаменателя Б) (13)

- CBRS / dd_52w: короткая история: ряд цен Tiingo начинается 2026-05-14, окну 52 недель нужен close с 2025-12-10
- IONQ / rev_cagr_5y: короткая история: полю нужно 5 ФГ до 2025-12-31 (точка около 2020-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2021-12-31
- RDDT / rev_cagr_5y: короткая история: полю нужно 5 ФГ до 2025-12-31 (точка около 2020-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31
- RDDT / gm_med5, om_med5, nm_med5: короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31
- RDDT / CYCLE_PEAK: SHORT_HISTORY: om_med5 — короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31
- SHOP / rev_cagr_5y: короткая история: полю нужно 5 ФГ до 2025-12-31 (точка около 2020-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31
- SHOP / gm_med5, om_med5, nm_med5: короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31
- SHOP / CYCLE_PEAK: SHORT_HISTORY: om_med5 — короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31
- SPCX / dd_52w: короткая история: ряд цен Tiingo начинается 2026-06-12, окну 52 недель нужен close с 2025-12-10

## Базисы и провенанс

Каждое число в CSV сопровождается колонкой `prov_accessions` (accession SEC ФГ-фактов) и для цен — датой Tiingo в basis. Определения полей — в докстринге `tools/floor1_card.py`. FCF = OCF − capex(PP&E); EPS вычислен как NI/разводнённые акции; чистый долг = (LongTermDebtNoncurrent + текущая часть из той же подачи) − Cash&Equivalents (DECISION_2026-11-04 v2, с as_of 2026-11-14; раньше — прежняя цепочка); при отсутствии балансовых частей — «полный» тег с пометкой в basis; пороги флагов не заданы — только сравнения (правила — предложение исполнителя).
