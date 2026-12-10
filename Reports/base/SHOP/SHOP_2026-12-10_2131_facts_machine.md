# Досье (machine) — SHOP, срез 2026-12-10

Shopify Inc. (CIK 0001594805). Сгенерировано `tools/dossier.py` (К6 ч. A). Детерминированно, модели не вызывались. Вердикта нет: решение за оператором.

## (а) Провенанс и basis-check GAAP / non-GAAP

| Строка | Значение | Откуда |
|---|---|---|
| Выручка | 11,556,000,000 USD | SEC 0001594805-26-000007, ФГ 2025-12-31, тег Revenues, подан 2026-02-11 |
| Операционная прибыль | 1,468,000,000 USD | SEC 0001594805-26-000007, ФГ 2025-12-31, тег OperatingIncomeLoss, подан 2026-02-11 |
| Чистая прибыль (NI) | 1,231,000,000 USD | SEC 0001594805-26-000007, ФГ 2025-12-31, тег NetIncomeLoss, подан 2026-02-11 |
| Операционный денежный поток (OCF) | 2,033,000,000 USD | SEC 0001594805-26-000007, ФГ 2025-12-31, тег NetCashProvidedByUsedInOperatingActivities, подан 2026-02-11 |
| Капзатраты (capex) | 26,000,000 USD | SEC 0001594805-26-000007, ФГ 2025-12-31, тег PaymentsToAcquirePropertyPlantAndEquipment, подан 2026-02-11 |
| Акции, разводнённые средневзвешенные за ФГ | 1,304,953,255 | SEC 0001594805-26-000007, ФГ 2025-12-31, тег WeightedAverageNumberOfDilutedSharesOutstanding, подан 2026-02-11 |
| SBC (справочно) | 449,000,000 USD | SEC 0001594805-26-000007, ФГ 2025-12-31, тег AllocatedShareBasedCompensationExpense, подан 2026-02-11 |

FCF = OCF − capex (вычислено здесь): 2,007,000,000 USD [accn 0001594805-26-000007 и 0001594805-26-000007]

**Расхождение NI / операционная прибыль / FCF** (отношения; знаменатель <= 0 -> отказ, не 0):
- NI / операционная прибыль: 0.839
- FCF / NI: 1.630
- FCF / операционная прибыль: 1.367
- Метки расхождения: нет (по правилам выше)

**Non-GAAP:** ОТКАЗ NON_GAAP_NOT_CHECKED: не проверено машиной: показатели, которые компания публикует вне GAAP (adjusted EBITDA, non-GAAP EPS), в XBRL us-gaap не лежат; публикует ли компания non-GAAP -- машина не знает

## (б) Факты этажа 1 (те же функции, что карточка, на as_of 2026-12-10)

| Поле | Значение | Единица | Основание (basis) | Провенанс |
|---|---|---|---|---|
| rev_cagr_3y | 0.27313122172024773 | ratio | CAGR 3л ФГ 2022-12-31..2025-12-31 | 0001594805-25-000012; 0001594805-26-000007 |
| rev_cagr_5y | — | — | ОТКАЗ SHORT_HISTORY: короткая история: полю нужно 5 ФГ до 2025-12-31 (точка около 2020-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31 | — |
| rev_accel | 0.0435609830793966 | ratio | YoY(2025-12-31) - YoY(2024-12-31) = 0.3014 - 0.2578 | 0001594805-26-000007 |
| gm_latest | 0.48070266528210454 | ratio | gross margin ФГ 2025-12-31 | 0001594805-26-000007 |
| gm_med5 | — | — | ОТКАЗ SHORT_HISTORY: короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31 | — |
| om_latest | 0.12703357563170647 | ratio | operating margin ФГ 2025-12-31 | 0001594805-26-000007 |
| om_med5 | — | — | ОТКАЗ SHORT_HISTORY: короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31 | — |
| nm_latest | 0.10652474904811353 | ratio | net margin ФГ 2025-12-31 | 0001594805-26-000007 |
| nm_med5 | — | — | ОТКАЗ SHORT_HISTORY: короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31 | — |
| ni_latest | 1231000000 | USD | NetIncomeLoss ФГ 2025-12-31 | 0001594805-26-000007 |
| eps_latest | 0.9433288091227452 | USD/sh | вычислено: NI / средневзв. разводнённые акции, ФГ 2025-12-31 (НЕ отчётный EPS) | 0001594805-26-000007 |
| fcf_latest | 2007000000 | USD | OCF - capex(PP&E) ФГ 2025-12-31 | 0001594805-26-000007 |
| fcf_to_ni | 1.6303818034118602 | ratio | FCF/NI ФГ 2025-12-31 | 0001594805-26-000007 |
| shares_chg_1y | 0.0026456001512951133 | ratio | средневзв. разводнённые акции 2025-12-31 vs 2024-12-31 | 0001594805-26-000007 |
| shares_chg_3y | 0.030550480044252648 | ratio | средневзв. разводнённые акции 2025-12-31 vs 2022-12-31 | 0001594805-25-000012; 0001594805-26-000007 |
| net_debt_latest | — | — | ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется | — |
| net_debt_chg_3y | — | — | ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется | — |
| rs_voo_4w | 0.09272280197277039 | ratio | доходность тикера 0.0497 минус VOO -0.0430, adjClose 2026-11-12..2026-12-09 | Tiingo adjClose 2026-12-09 |
| rs_voo_13w | 0.25846635700006293 | ratio | доходность тикера 0.2171 минус VOO -0.0414, adjClose 2026-09-10..2026-12-09 | Tiingo adjClose 2026-12-09 |
| rs_qqq_4w | 0.09983819497159319 | ratio | доходность тикера 0.0497 минус QQQ -0.0501, adjClose 2026-11-12..2026-12-09 | Tiingo adjClose 2026-12-09 |
| rs_qqq_13w | 0.29373480999300605 | ratio | доходность тикера 0.2171 минус QQQ -0.0767, adjClose 2026-09-10..2026-12-09 | Tiingo adjClose 2026-12-09 |
| dd_52w | -0.14027452293270837 | ratio | close 2026-12-09 154.08 к max adjClose 179.22 (2026-10-12) | Tiingo adjClose 2026-12-09 |

**Чистый долг — сырые факты** (поле net_debt_latest)

- ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется

## (в) Сторожа с уликами

**CASH_DECAY** (правила PREREG_2026-11-01_K4_NFLX_CASH_DECAY §4): **НЕ_ОПРЕДЕЛЁН**
- Причина: FCF/NI(ФГ0) = 1.63 >= 0.5, но медиана трёх предыдущих ФГ не вычислима (ФГ-3: NI <= 0): OK и AMBER неразличимы
- Улика: нет (вердикт без улики: не RED/AMBER)

Диагностика FCF/NI по ФГ (из сторожа, как есть):
- {"capex_to_ocf": 0.01278898180029513, "end": "2025-12-31", "fcf_to_ni": 1.6303818034118602, "ocf_to_ni": 1.6515028432168968, "why": {}}
- {"capex_to_ocf": 0.011757425742574257, "end": "2024-12-31", "fcf_to_ni": 0.7909856364536899, "ocf_to_ni": 0.8003962357602774, "why": {}}
- {"capex_to_ocf": 0.0413135593220339, "end": "2023-12-31", "fcf_to_ni": 6.856060606060606, "ocf_to_ni": 7.151515151515151, "why": {}}
- {"capex_to_ocf": null, "end": "2022-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": null, "fcf_to_ni": null, "ocf_to_ni": null, "why": {"all": "нет фактов за этот ФГ"}}

**Флаги карточки этажа 1:**
- CYCLE_PEAK: **UNDETERMINED** [SHORT_HISTORY] — SHORT_HISTORY: om_med5 — короткая история: полю нужно 4 ФГ до 2025-12-31 (точка около 2021-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2022-12-31
- CASH_CONV_DIVERGENCE: **CLEAR** — NI 2025-12-31: 2019000000 -> 1231000000; FCF: 1597000000 -> 2007000000
- BUYBACK_EPS: **NOT_APPLICABLE** [NOT_APPLICABLE] — CAGR NI/EPS не определён: неположительная граница
- DEBT_FOR_BUYBACKS: **UNDETERMINED** [MISSING_INPUT] — MISSING_INPUT: net_debt_chg_3y отказано (DEBT_TAG_ABSENT)

## (г) Сценарная поверхность

Допущения (basis): цена — Tiingo close «как торговалась» 154.08 на 2026-12-09; акции — разводнённые средневзвешенные за ФГ 2025-12-31 из SEC (не на дату, не float); чистый долг — поле net_debt_latest этажа 1; горизонт 10 лет; число акций, чистый долг и дивиденды (нет) не меняются; множитель — параметр сетки, не прогноз.
Текущая капитализация: 201,067,197,530 USD; EV: ОТКАЗ (нет чистый долг); EV/S: ОТКАЗ.

**Таблица 1. Подразумеваемая годовая доходность за 10 лет: рост выручки в год × выходной EV/S** (EV_T = EV/S × Выручка₀ × (1+g)^10; цена_T = (EV_T − чистый долг) / акции)

| рост \ EV/S | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| 0% | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT |
| 5% | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT |
| 10% | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT |
| 15% | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT |
| 20% | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT |
| 25% | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT | ОТКАЗ:DEBT_TAG_ABSENT |

Путь по капитализации (P/S): не включён -- отказ чистого долга класса DEBT_TAG_ABSENT, не NOT_REPORTED: путь по капитализации не включается.

**Таблица 2. То же: рост чистой прибыли в год × выходной P/E** (маржа неизменна; NI₀ = 1,231,000,000 USD)

| рост \ P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| 0% | -24.4% | -21.2% | -18.9% | -17.1% | -15.6% |
| 5% | -20.6% | -17.3% | -14.9% | -13.0% | -11.4% |
| 10% | -16.8% | -13.4% | -10.8% | -8.8% | -7.1% |
| 15% | -13.0% | -9.4% | -6.8% | -4.7% | -2.9% |
| 20% | -9.2% | -5.5% | -2.7% | -0.5% | +1.3% |
| 25% | -5.5% | -1.6% | +1.3% | +3.6% | +5.5% |

**Ориентир «что даёт пассив»** — доходность за N лет до 2026-12-10 по Tiingo adjClose (с учётом дивидендов и сплитов):

| | 1 год | 3 года (в год) | 5 лет (в год) |
|---|---|---|---|
| VOO | +6.6% за период; +6.6% в год [adjClose 2025-12-10..2026-12-09] | +63.0% за период; +17.7% в год [adjClose 2023-12-11..2026-12-09] | +65.0% за период; +10.5% в год [adjClose 2021-12-10..2026-12-09] |
| QQQ | +4.6% за период; +4.6% в год [adjClose 2025-12-10..2026-12-09] | +68.1% за период; +18.9% в год [adjClose 2023-12-11..2026-12-09] | +69.2% за период; +11.1% в год [adjClose 2021-12-10..2026-12-09] |

**Обратный DCF** (функция ivc старого конвейера, бисекция; порог 12%, 10 лет, fade на годах 6–10 к min(4%, g), разводнение 0, дивиденды 0): какой рост базы на акцию уже заложен в цену при выходном P/E:

| База \ выходной P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| GAAP EPS (0.9433 USD) | 70.0% | 60.9% | 54.7% | 50.0% | 46.3% |
| FCF/акцию (1.5380 USD) | 59.0% | 50.5% | 44.6% | 40.2% | 36.8% |

## (д) ЧТО ДОЛЖНО БЫТЬ ПРАВДОЙ / ЧТО ОПРОВЕРГНЕТ

Генерируется формулами из чисел раздела (г); суждений нет. Порог 12% и горизонт 10 лет — параметры мандата.

**Что должно быть правдой:**
- ОТКАЗ DEBT_TAG_ABSENT: нет: чистый долг
- Прибыль должна превращаться в деньги: FCF/NI за ФГ 2025-12-31 = 1.63 (порог CASH_DECAY 0.5).

**Что опровергнет:**
- Порог роста выручки: ОТКАЗ DEBT_TAG_ABSENT: нет: чистый долг
- FCF/NI < 0.5 (порог CASH_DECAY). Сейчас: 1.63.

## (е) Время машины и хэш входа

- Время машины (от чтения SEC до готового отчёта): 2.1 с (предел гейта: 7200 с)
- Хэш входа (sha256 фактов SEC, цен бенчмарков и точки цены): `5f9a660eb6f5f45f79045bf9c29602ca73badb2fce5ecedd8bab0415cff1bb76`
- Источники: SEC EDGAR через адаптер К2 (edgartools==5.48.0), Tiingo; as_of 2026-12-10; цены строго <= as_of.
