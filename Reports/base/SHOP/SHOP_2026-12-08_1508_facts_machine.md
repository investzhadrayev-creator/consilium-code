# Досье (machine) — SHOP, срез 2026-12-08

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

## (б) Факты этажа 1 (те же функции, что карточка, на as_of 2026-12-08)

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
| rs_voo_4w | 0.0413897184911759 | ratio | доходность тикера 0.0028 минус VOO -0.0386, adjClose 2026-11-10..2026-12-07 | Tiingo adjClose 2026-12-07 |
| rs_voo_13w | 0.15239566356257672 | ratio | доходность тикера 0.0963 минус VOO -0.0560, adjClose 2026-09-08..2026-12-07 | Tiingo adjClose 2026-12-07 |
| rs_qqq_4w | 0.048145992609815114 | ratio | доходность тикера 0.0028 минус QQQ -0.0453, adjClose 2026-11-10..2026-12-07 | Tiingo adjClose 2026-12-07 |
| rs_qqq_13w | 0.19872808508696804 | ratio | доходность тикера 0.0963 минус QQQ -0.1024, adjClose 2026-09-08..2026-12-07 | Tiingo adjClose 2026-12-07 |
| dd_52w | -0.1796674478294833 | ratio | close 2026-12-07 147.02 к max adjClose 179.22 (2026-10-12) | Tiingo adjClose 2026-12-07 |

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

Допущения (basis): цена — Tiingo close «как торговалась» 147.02 на 2026-12-07; акции — разводнённые средневзвешенные за ФГ 2025-12-31 из SEC (не на дату, не float); чистый долг — поле net_debt_latest этажа 1; горизонт 10 лет; число акций, чистый долг и дивиденды (нет) не меняются; множитель — параметр сетки, не прогноз.
Текущая капитализация: 191,854,227,550 USD; EV: ОТКАЗ (нет чистый долг); EV/S: ОТКАЗ.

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
| 0% | -24.0% | -20.9% | -18.6% | -16.7% | -15.2% |
| 5% | -20.2% | -16.9% | -14.5% | -12.6% | -11.0% |
| 10% | -16.4% | -13.0% | -10.4% | -8.4% | -6.7% |
| 15% | -12.6% | -9.0% | -6.3% | -4.2% | -2.5% |
| 20% | -8.8% | -5.0% | -2.3% | -0.1% | +1.8% |
| 25% | -5.0% | -1.1% | +1.8% | +4.1% | +6.0% |

**Ориентир «что даёт пассив»** — доходность за N лет до 2026-12-08 по Tiingo adjClose (с учётом дивидендов и сплитов):

| | 1 год | 3 года (в год) | 5 лет (в год) |
|---|---|---|---|
| VOO | +6.7% за период; +6.7% в год [adjClose 2025-12-08..2026-12-07] | +62.8% за период; +17.6% в год [adjClose 2023-12-08..2026-12-07] | +64.7% за период; +10.5% в год [adjClose 2021-12-08..2026-12-07] |
| QQQ | +3.7% за период; +3.7% в год [adjClose 2025-12-08..2026-12-07] | +67.0% за период; +18.7% в год [adjClose 2023-12-08..2026-12-07] | +66.1% за период; +10.7% в год [adjClose 2021-12-08..2026-12-07] |

**Обратный DCF** (функция ivc старого конвейера, бисекция; порог 12%, 10 лет, fade на годах 6–10 к min(4%, g), разводнение 0, дивиденды 0): какой рост базы на акцию уже заложен в цену при выходном P/E:

| База \ выходной P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| GAAP EPS (0.9433 USD) | 68.9% | 59.8% | 53.7% | 49.0% | 45.4% |
| FCF/акцию (1.5380 USD) | 58.0% | 49.5% | 43.7% | 39.3% | 35.9% |

## (д) ЧТО ДОЛЖНО БЫТЬ ПРАВДОЙ / ЧТО ОПРОВЕРГНЕТ

Генерируется формулами из чисел раздела (г); суждений нет. Порог 12% и горизонт 10 лет — параметры мандата.

**Что должно быть правдой:**
- ОТКАЗ DEBT_TAG_ABSENT: нет: чистый долг
- Прибыль должна превращаться в деньги: FCF/NI за ФГ 2025-12-31 = 1.63 (порог CASH_DECAY 0.5).

**Что опровергнет:**
- Порог роста выручки: ОТКАЗ DEBT_TAG_ABSENT: нет: чистый долг
- FCF/NI < 0.5 (порог CASH_DECAY). Сейчас: 1.63.

## (е) Время машины и хэш входа

- Время машины (от чтения SEC до готового отчёта): 1.5 с (предел гейта: 7200 с)
- Хэш входа (sha256 фактов SEC, цен бенчмарков и точки цены): `dd47e5eba2a8e0243772070e50a120a623fd93d7a26fa31344515a38af6f67f6`
- Источники: SEC EDGAR через адаптер К2 (edgartools==5.48.0), Tiingo; as_of 2026-12-08; цены строго <= as_of.
