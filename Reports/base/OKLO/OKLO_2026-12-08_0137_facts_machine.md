# Досье (machine) — OKLO, срез 2026-12-07

Oklo Inc. (CIK 0001849056). Сгенерировано `tools/dossier.py` (К6 ч. A). Детерминированно, модели не вызывались. Вердикта нет: решение за оператором.

## (а) Провенанс и basis-check GAAP / non-GAAP

| Строка | Значение | Откуда |
|---|---|---|
| Выручка | — | ОТКАЗ NOT_IN_SOURCE: адаптер К2 не вернул ряд revenue |
| Операционная прибыль | -139,294,000 USD | SEC 0001628280-26-018698, ФГ 2025-12-31, тег OperatingIncomeLoss, подан 2026-03-17 |
| Чистая прибыль (NI) | -105,663,000 USD | SEC 0001628280-26-018698, ФГ 2025-12-31, тег NetIncomeLoss, подан 2026-03-17 |
| Операционный денежный поток (OCF) | -82,174,000 USD | SEC 0001628280-26-018698, ФГ 2025-12-31, тег NetCashProvidedByUsedInOperatingActivities, подан 2026-03-17 |
| Капзатраты (capex) | 33,205,000 USD | SEC 0001628280-26-018698, ФГ 2025-12-31, тег PaymentsToAcquirePropertyPlantAndEquipment, подан 2026-03-17 |
| Акции, разводнённые средневзвешенные за ФГ | 146,351,775 | SEC 0001628280-26-018698, ФГ 2025-12-31, тег WeightedAverageNumberOfDilutedSharesOutstanding, подан 2026-03-17 |
| SBC (справочно) | 41,795,000 USD | SEC 0001628280-26-018698, ФГ 2025-12-31, тег ShareBasedCompensation, подан 2026-03-17 |

FCF = OCF − capex (вычислено здесь): -115,379,000 USD [accn 0001628280-26-018698 и 0001628280-26-018698]

**Расхождение NI / операционная прибыль / FCF** (отношения; знаменатель <= 0 -> отказ, не 0):
- NI / операционная прибыль: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -139,294,000 USD <= 0
- FCF / NI: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -105,663,000 USD <= 0
- FCF / операционная прибыль: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -139,294,000 USD <= 0
- Метки расхождения: нет (по правилам выше)

**Non-GAAP:** ОТКАЗ NON_GAAP_NOT_CHECKED: не проверено машиной: показатели, которые компания публикует вне GAAP (adjusted EBITDA, non-GAAP EPS), в XBRL us-gaap не лежат; публикует ли компания non-GAAP -- машина не знает

## (б) Факты этажа 1 (те же функции, что карточка, на as_of 2026-12-07)

| Поле | Значение | Единица | Основание (basis) | Провенанс |
|---|---|---|---|---|
| rev_cagr_3y | — | — | ОТКАЗ MISSING_INPUT: revenue: нет годового ряда в SEC-данных | — |
| rev_cagr_5y | — | — | ОТКАЗ MISSING_INPUT: revenue: нет годового ряда в SEC-данных | — |
| rev_accel | — | — | ОТКАЗ MISSING_INPUT: revenue: нет годового ряда в SEC-данных | — |
| gm_latest | — | — | ОТКАЗ NOT_REPORTED: не представлено компанией: валовая прибыль/себестоимость, проверены теги GrossProfit, CostOfRevenue, CostOfGoodsAndServicesSold, CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих) | — |
| gm_med5 | — | — | ОТКАЗ NOT_REPORTED: не представлено компанией: валовая прибыль/себестоимость, проверены теги GrossProfit, CostOfRevenue, CostOfGoodsAndServicesSold, CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих) | — |
| om_latest | — | — | ОТКАЗ MISSING_INPUT: operating margin: нет совпадающих по датам рядов числителя и выручки | — |
| om_med5 | — | — | ОТКАЗ MISSING_INPUT: operating margin: нет совпадающих по датам рядов числителя и выручки | — |
| nm_latest | — | — | ОТКАЗ MISSING_INPUT: net margin: нет совпадающих по датам рядов числителя и выручки | — |
| nm_med5 | — | — | ОТКАЗ MISSING_INPUT: net margin: нет совпадающих по датам рядов числителя и выручки | — |
| ni_latest | -105663000 | USD | NetIncomeLoss ФГ 2025-12-31 | 0001628280-26-018698 |
| eps_latest | -0.7219796275104965 | USD/sh | вычислено: NI / средневзв. разводнённые акции, ФГ 2025-12-31 (НЕ отчётный EPS) | 0001628280-26-018698 |
| fcf_latest | -115379000 | USD | OCF - capex(PP&E) ФГ 2025-12-31 | 0001628280-26-018698 |
| fcf_to_ni | — | — | ОТКАЗ NOT_APPLICABLE: FCF/NI не определено: NI <= 0 (-105663000) | — |
| shares_chg_1y | 0.4796456957295112 | ratio | средневзв. разводнённые акции 2025-12-31 vs 2024-12-31 | 0001628280-26-018698 |
| shares_chg_3y | — | — | ОТКАЗ INSUFFICIENT_HISTORY: shares_diluted: нет точки за 3 ФГ до 2025-12-31 | — |
| net_debt_latest | — | — | ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется | — |
| net_debt_chg_3y | — | — | ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется | — |
| rs_voo_4w | -0.23126483471208514 | ratio | доходность тикера -0.2638 минус VOO -0.0325, adjClose 2026-11-09..2026-12-04 | Tiingo adjClose 2026-12-04 |
| rs_voo_13w | -0.46907532669300256 | ratio | доходность тикера -0.5212 минус VOO -0.0521, adjClose 2026-09-04..2026-12-04 | Tiingo adjClose 2026-12-04 |
| rs_qqq_4w | -0.22707383240993584 | ratio | доходность тикера -0.2638 минус QQQ -0.0367, adjClose 2026-11-09..2026-12-04 | Tiingo adjClose 2026-12-04 |
| rs_qqq_13w | -0.43234182225710105 | ratio | доходность тикера -0.5212 минус QQQ -0.0889, adjClose 2026-09-04..2026-12-04 | Tiingo adjClose 2026-12-04 |
| dd_52w | -0.8123634982432817 | ratio | close 2026-12-04 19.76 к max adjClose 105.31 (2026-01-09) | Tiingo adjClose 2026-12-04 |

**Чистый долг — сырые факты** (поле net_debt_latest)

- ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется

## (в) Сторожа с уликами

**CASH_DECAY** (правила PREREG_2026-11-01_K4_NFLX_CASH_DECAY §4): **NOT_APPLICABLE** (правило NA_NI_NONPOSITIVE)
- Причина: ФГ 2025-12-31: NI = -105663000 <= 0, отношения бессмысленны
- Улика: нет (вердикт без улики: не RED/AMBER)

Диагностика FCF/NI по ФГ (из сторожа, как есть):
- {"capex_to_ocf": null, "end": "2025-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2024-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2023-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2022-12-31", "fcf_to_ni": null, "ocf_to_ni": -0.2431856680345512, "why": {"capex_to_ocf": "нет capex", "fcf_to_ni": "нет capex"}}
- {"capex_to_ocf": null, "end": "2021-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "нет capex", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}

**Флаги карточки этажа 1:**
- CYCLE_PEAK: **UNDETERMINED** [INSUFFICIENT_HISTORY] — INSUFFICIENT_HISTORY: операционная маржа: нет 5 ФГ подряд
- CASH_CONV_DIVERGENCE: **CLEAR** — NI 2025-12-31: -73616000 -> -105663000; FCF: -38742000 -> -115379000
- BUYBACK_EPS: **UNDETERMINED** [MISSING_INPUT] — MISSING_INPUT: shares_chg_3y отказано (INSUFFICIENT_HISTORY)
- DEBT_FOR_BUYBACKS: **UNDETERMINED** [MISSING_INPUT] — MISSING_INPUT: shares_chg_3y отказано (INSUFFICIENT_HISTORY)

## (г) Сценарная поверхность

Допущения (basis): цена — Tiingo close «как торговалась» 19.76 на 2026-12-04; акции — разводнённые средневзвешенные за ФГ 2025-12-31 из SEC (не на дату, не float); чистый долг — поле net_debt_latest этажа 1; горизонт 10 лет; число акций, чистый долг и дивиденды (нет) не меняются; множитель — параметр сетки, не прогноз.
Текущая капитализация: 2,891,911,074 USD; EV: ОТКАЗ (нет чистый долг, выручка); EV/S: ОТКАЗ.

**Таблица 1. Подразумеваемая годовая доходность за 10 лет: рост выручки в год × выходной EV/S** (EV_T = EV/S × Выручка₀ × (1+g)^10; цена_T = (EV_T − чистый долг) / акции)

| рост \ EV/S | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| 0% | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT |
| 5% | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT |
| 10% | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT |
| 15% | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT |
| 20% | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT |
| 25% | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT | ОТКАЗ:MISSING_INPUT |

Путь по капитализации (P/S): не включён -- отказ чистого долга класса DEBT_TAG_ABSENT, не NOT_REPORTED: путь по капитализации не включается.

**Таблица 2. То же: рост чистой прибыли в год × выходной P/E** (маржа неизменна; NI₀ = -105,663,000 USD)

| рост \ P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| 0% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 5% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 10% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 15% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 20% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 25% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |

**Ориентир «что даёт пассив»** — доходность за N лет до 2026-12-07 по Tiingo adjClose (с учётом дивидендов и сплитов):

| | 1 год | 3 года (в год) | 5 лет (в год) |
|---|---|---|---|
| VOO | +7.4% за период; +7.4% в год [adjClose 2025-12-05..2026-12-04] | +64.4% за период; +18.0% в год [adjClose 2023-12-08..2026-12-04] | +66.8% за период; +10.8% в год [adjClose 2021-12-07..2026-12-04] |
| QQQ | +5.1% за период; +5.1% в год [adjClose 2025-12-05..2026-12-04] | +69.7% за период; +19.3% в год [adjClose 2023-12-08..2026-12-04] | +69.5% за период; +11.1% в год [adjClose 2021-12-07..2026-12-04] |

**Обратный DCF** (функция ivc старого конвейера, бисекция; порог 12%, 10 лет, fade на годах 6–10 к min(4%, g), разводнение 0, дивиденды 0): какой рост базы на акцию уже заложен в цену при выходном P/E:

| База \ выходной P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| GAAP EPS (-0.7220 USD) | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE |
| FCF/акцию (-0.7884 USD) | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE |

Причина первого отказа обратного DCF: база gaap_eps <= 0: обратный DCF не определён

## (д) ЧТО ДОЛЖНО БЫТЬ ПРАВДОЙ / ЧТО ОПРОВЕРГНЕТ

Генерируется формулами из чисел раздела (г); суждений нет. Порог 12% и горизонт 10 лет — параметры мандата.

**Что должно быть правдой:**
- ОТКАЗ MISSING_INPUT: нет: чистый долг, выручка
- Денежная конвертация: ОТКАЗ MISSING_INPUT: FCF/NI не определено (нет OCF/capex или NI <= 0)

**Что опровергнет:**
- Порог роста выручки: ОТКАЗ MISSING_INPUT: нет: чистый долг, выручка
- FCF/NI < 0.5 (порог CASH_DECAY). Сейчас: ОТКАЗ (не определено).

## (е) Время машины и хэш входа

- Время машины (от чтения SEC до готового отчёта): 1.6 с (предел гейта: 7200 с)
- Хэш входа (sha256 фактов SEC, цен бенчмарков и точки цены): `bd57439e88527d12221f0a5c895382bbbf544a70069136245f85079c5dc477f8`
- Источники: SEC EDGAR через адаптер К2 (edgartools==5.48.0), Tiingo; as_of 2026-12-07; цены строго <= as_of.
