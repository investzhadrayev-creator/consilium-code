# Досье (machine) — SMR, срез 2026-12-10

NUSCALE POWER CORPORATION (CIK 0001822966). Сгенерировано `tools/dossier.py` (К6 ч. A). Детерминированно, модели не вызывались. Вердикта нет: решение за оператором.

## (а) Провенанс и basis-check GAAP / non-GAAP

| Строка | Значение | Откуда |
|---|---|---|
| Выручка | 31,479,000 USD | SEC 0001822966-26-000018, ФГ 2025-12-31, тег RevenueFromContractWithCustomerExcludingAssessedTax, подан 2026-02-26 |
| Операционная прибыль | -689,571,000 USD | SEC 0001822966-26-000018, ФГ 2025-12-31, тег OperatingIncomeLoss, подан 2026-02-26 |
| Чистая прибыль (NI) | -355,794,000 USD | SEC 0001822966-26-000018, ФГ 2025-12-31, тег NetIncomeLoss, подан 2026-02-26 |
| Операционный денежный поток (OCF) | -459,610,000 USD | SEC 0001822966-26-000018, ФГ 2025-12-31, тег NetCashProvidedByUsedInOperatingActivities, подан 2026-02-26 |
| Капзатраты (capex) | 508,000 USD | SEC 0001822966-26-000018, ФГ 2025-12-31, тег PaymentsToAcquirePropertyPlantAndEquipment, подан 2026-02-26 |
| Акции, разводнённые средневзвешенные за ФГ | 163,731,673 | SEC 0001822966-26-000018, ФГ 2025-12-31, тег WeightedAverageNumberOfDilutedSharesOutstanding, подан 2026-02-26 |
| SBC (справочно) | 19,160,000 USD | SEC 0001822966-26-000018, ФГ 2025-12-31, тег ShareBasedCompensation, подан 2026-02-26 |

FCF = OCF − capex (вычислено здесь): -460,118,000 USD [accn 0001822966-26-000018 и 0001822966-26-000018]

**Расхождение NI / операционная прибыль / FCF** (отношения; знаменатель <= 0 -> отказ, не 0):
- NI / операционная прибыль: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -689,571,000 USD <= 0
- FCF / NI: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -355,794,000 USD <= 0
- FCF / операционная прибыль: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -689,571,000 USD <= 0
- Метки расхождения: нет (по правилам выше)

**Non-GAAP:** ОТКАЗ NON_GAAP_NOT_CHECKED: не проверено машиной: показатели, которые компания публикует вне GAAP (adjusted EBITDA, non-GAAP EPS), в XBRL us-gaap не лежат; публикует ли компания non-GAAP -- машина не знает

## (б) Факты этажа 1 (те же функции, что карточка, на as_of 2026-12-10)

| Поле | Значение | Единица | Основание (basis) | Провенанс |
|---|---|---|---|---|
| rev_cagr_3y | 0.3867470230686205 | ratio | CAGR 3л ФГ 2022-12-31..2025-12-31 | 0001822966-25-000024; 0001822966-26-000018 |
| rev_cagr_5y | 1.2078722216747821 | ratio | CAGR 5л ФГ 2020-12-31..2025-12-31 | 0001822966-23-000059; 0001822966-26-000018 |
| rev_accel | -0.7743180873718463 | ratio | YoY(2025-12-31) - YoY(2024-12-31) = -0.1502 - 0.6241 | 0001822966-26-000018 |
| gm_latest | 0.3631309762063598 | ratio | gross margin ФГ 2025-12-31 | 0001822966-26-000018 |
| gm_med5 | 0.3801253812267028 | ratio | медиана gross margin за 5 ФГ до 2025-12-31 включительно | 0001822966-26-000018; 0001822966-25-000024; 0001822966-24-000039 |
| om_latest | -21.90574668826837 | ratio | operating margin ФГ 2025-12-31 | 0001822966-26-000018 |
| om_med5 | -19.484496780752288 | ratio | медиана operating margin за 5 ФГ до 2025-12-31 включительно | 0001822966-26-000018; 0001822966-25-000024; 0001822966-24-000039 |
| nm_latest | -11.302582674163729 | ratio | net margin ФГ 2025-12-31 | 0001822966-26-000018 |
| nm_med5 | -3.6880280739640976 | ratio | медиана net margin за 5 ФГ до 2025-12-31 включительно | 0001822966-26-000018; 0001822966-25-000024; 0001822966-24-000039 |
| ni_latest | -355794000 | USD | NetIncomeLoss ФГ 2025-12-31 | 0001822966-26-000018 |
| eps_latest | -2.1730309932153444 | USD/sh | вычислено: NI / средневзв. разводнённые акции, ФГ 2025-12-31 (НЕ отчётный EPS) | 0001822966-26-000018 |
| fcf_latest | -460118000 | USD | OCF - capex(PP&E) ФГ 2025-12-31 | 0001822966-26-000018 |
| fcf_to_ni | — | — | ОТКАЗ NOT_APPLICABLE: FCF/NI не определено: NI <= 0 (-355794000) | — |
| shares_chg_1y | 0.7558380455471296 | ratio | средневзв. разводнённые акции 2025-12-31 vs 2024-12-31 | 0001822966-26-000018 |
| shares_chg_3y | 2.2253600219873024 | ratio | средневзв. разводнённые акции 2025-12-31 vs 2022-12-31 | 0001822966-25-000024; 0001822966-26-000018 |
| net_debt_latest | — | — | ОТКАЗ NOT_REPORTED: не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих) | — |
| net_debt_chg_3y | — | — | ОТКАЗ NOT_REPORTED: не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих) | — |
| rs_voo_4w | -0.32008203367196075 | ratio | доходность тикера -0.3631 минус VOO -0.0430, adjClose 2026-11-12..2026-12-09 | Tiingo adjClose 2026-12-09 |
| rs_voo_13w | -0.6579096520237082 | ratio | доходность тикера -0.6993 минус VOO -0.0414, adjClose 2026-09-10..2026-12-09 | Tiingo adjClose 2026-12-09 |
| rs_qqq_4w | -0.31296664067313795 | ratio | доходность тикера -0.3631 минус QQQ -0.0501, adjClose 2026-11-12..2026-12-09 | Tiingo adjClose 2026-12-09 |
| rs_qqq_13w | -0.6226411990307651 | ratio | доходность тикера -0.6993 минус QQQ -0.0767, adjClose 2026-09-10..2026-12-09 | Tiingo adjClose 2026-12-09 |
| dd_52w | -0.855325164938737 | ratio | close 2026-12-09 3.07 к max adjClose 21.22 (2025-12-11) | Tiingo adjClose 2026-12-09 |

**Чистый долг — сырые факты** (поле net_debt_latest)

- ОТКАЗ NOT_REPORTED: не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)

## (в) Сторожа с уликами

**CASH_DECAY** (правила PREREG_2026-11-01_K4_NFLX_CASH_DECAY §4): **NOT_APPLICABLE** (правило NA_NI_NONPOSITIVE)
- Причина: ФГ 2025-12-31: NI = -355794000 <= 0, отношения бессмысленны
- Улика: нет (вердикт без улики: не RED/AMBER)

Диагностика FCF/NI по ФГ (из сторожа, как есть):
- {"capex_to_ocf": null, "end": "2025-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2024-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2023-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2022-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2021-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}

**Флаги карточки этажа 1:**
- CYCLE_PEAK: **CLEAR** — оп.маржа ФГ 2025-12-31 = -21.9057; max за 5 ФГ = -3.7448; медиана = -19.4845
- CASH_CONV_DIVERGENCE: **CLEAR** — NI 2025-12-31: -136623000 -> -355794000; FCF: -108710000 -> -460118000
- BUYBACK_EPS: **NOT_APPLICABLE** [NOT_APPLICABLE] — CAGR NI/EPS не определён: неположительная граница
- DEBT_FOR_BUYBACKS: **UNDETERMINED** [NOT_REPORTED] — NOT_REPORTED: net_debt_chg_3y — не представлено компанией: долг, проверены теги LongTermDebt, DebtAndCapitalLeaseObligations, DebtLongtermAndShorttermCombinedAmount, LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations, LongTermNotesPayable, LongTermDebtCurrent, DebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent, NotesPayableCurrent, ShortTermBorrowings, ConvertibleDebt*; в companyfacts нет ни одного факта с end >= 2022-12-10 (последний ФГ карточки 2025-12-31 и 3 предшествующих)

## (г) Сценарная поверхность

Допущения (basis): цена — Tiingo close «как торговалась» 3.07 на 2026-12-09; акции — разводнённые средневзвешенные за ФГ 2025-12-31 из SEC (не на дату, не float); чистый долг — поле net_debt_latest этажа 1; горизонт 10 лет; число акций, чистый долг и дивиденды (нет) не меняются; множитель — параметр сетки, не прогноз.
Текущая капитализация: 502,656,236 USD; EV: ОТКАЗ (нет чистый долг); EV/S: ОТКАЗ.

**Таблица 1. Подразумеваемая годовая доходность за 10 лет: рост выручки в год × выходной EV/S** (EV_T = EV/S × Выручка₀ × (1+g)^10; цена_T = (EV_T − чистый долг) / акции)

| рост \ EV/S | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| 0% | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED |
| 5% | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED |
| 10% | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED |
| 15% | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED |
| 20% | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED |
| 25% | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED | ОТКАЗ:NOT_REPORTED |

**Таблица 1а. Путь по капитализации (P/S вместо EV/S): долг не представлен в отчётности; оценка по капитализации, не по стоимости компании.** Чистый долг в расчёте не участвует. Деньги на конец ФГ 2025-12-31: 836,417,000 USD (SEC 0001822966-26-000018, тег CashAndCashEquivalentsAtCarryingValue) -- справочно, как условие включения пути. Текущий P/S = капитализация / выручка = 15.97.
(цена_T = P/S × Выручка₀ × (1+g)^10 / акции; число акций неизменно)

| рост \ P/S | 2 | 4 | 6 | 8 | 10 |
|---|---|---|---|---|---|
| 0% | -18.8% | -12.9% | -9.3% | -6.7% | -4.6% |
| 5% | -14.7% | -8.6% | -4.8% | -2.0% | +0.2% |
| 10% | -10.6% | -4.2% | -0.3% | +2.7% | +5.0% |
| 15% | -6.6% | +0.1% | +4.3% | +7.3% | +9.7% |
| 20% | -2.5% | +4.5% | +8.8% | +12.0% | +14.5% |
| 25% | +1.6% | +8.8% | +13.3% | +16.7% | +19.3% |

**Таблица 2. То же: рост чистой прибыли в год × выходной P/E** (маржа неизменна; NI₀ = -355,794,000 USD)

| рост \ P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| 0% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 5% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 10% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 15% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 20% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 25% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |

**Ориентир «что даёт пассив»** — доходность за N лет до 2026-12-10 по Tiingo adjClose (с учётом дивидендов и сплитов):

| | 1 год | 3 года (в год) | 5 лет (в год) |
|---|---|---|---|
| VOO | +6.6% за период; +6.6% в год [adjClose 2025-12-10..2026-12-09] | +63.0% за период; +17.7% в год [adjClose 2023-12-11..2026-12-09] | +65.0% за период; +10.5% в год [adjClose 2021-12-10..2026-12-09] |
| QQQ | +4.6% за период; +4.6% в год [adjClose 2025-12-10..2026-12-09] | +68.1% за период; +18.9% в год [adjClose 2023-12-11..2026-12-09] | +69.2% за период; +11.1% в год [adjClose 2021-12-10..2026-12-09] |

**Обратный DCF** (функция ivc старого конвейера, бисекция; порог 12%, 10 лет, fade на годах 6–10 к min(4%, g), разводнение 0, дивиденды 0): какой рост базы на акцию уже заложен в цену при выходном P/E:

| База \ выходной P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| GAAP EPS (-2.1730 USD) | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE |
| FCF/акцию (-2.8102 USD) | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE |

Причина первого отказа обратного DCF: база gaap_eps <= 0: обратный DCF не определён

## (д) ЧТО ДОЛЖНО БЫТЬ ПРАВДОЙ / ЧТО ОПРОВЕРГНЕТ

Генерируется формулами из чисел раздела (г); суждений нет. Порог 12% и горизонт 10 лет — параметры мандата.

**Что должно быть правдой:**
- ОТКАЗ NOT_REPORTED: нет: чистый долг
- Путь по капитализации (долг не представлен в отчётности; оценка по капитализации, не по стоимости компании): при неизменном P/S = 15.97 капитал даёт 12% годовых 10 лет, только если выручка растёт **12.0% в год** (при неизменном P/S и числе акций это тождественно порогу: рост капитализации = рост выручки).
- Путь по капитализации: при выходном P/S, равном половине от нынешнего (7.98): нужен рост выручки 20.0% в год.
- Путь по капитализации: при выходном P/S, равном 1,5-кратному от нынешнего (23.95): нужен рост выручки 7.5% в год.
- Денежная конвертация: ОТКАЗ MISSING_INPUT: FCF/NI не определено (нет OCF/capex или NI <= 0)

**Что опровергнет:**
- Рост выручки ниже **7.0%** (= 12.0% − 5 п.п.; порог по капитализации, не по стоимости компании) два ФГ подряд. Сейчас, последние два ФГ: 2024-12-31: +62.4%; 2025-12-31: -15.0%.
- FCF/NI < 0.5 (порог CASH_DECAY). Сейчас: ОТКАЗ (не определено).

## (е) Время машины и хэш входа

- Время машины (от чтения SEC до готового отчёта): 2.1 с (предел гейта: 7200 с)
- Хэш входа (sha256 фактов SEC, цен бенчмарков и точки цены): `87d2dfb338acb71ddf11374b75d17650756d4da2bb7e981321988d762e98ca0f`
- Источники: SEC EDGAR через адаптер К2 (edgartools==5.48.0), Tiingo; as_of 2026-12-10; цены строго <= as_of.
