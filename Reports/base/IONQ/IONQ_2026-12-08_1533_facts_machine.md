# Досье (machine) — IONQ, срез 2026-12-08

IonQ, Inc. (CIK 0001824920). Сгенерировано `tools/dossier.py` (К6 ч. A). Детерминированно, модели не вызывались. Вердикта нет: решение за оператором.

## (а) Провенанс и basis-check GAAP / non-GAAP

| Строка | Значение | Откуда |
|---|---|---|
| Выручка | 130,016,000 USD | SEC 0001193125-26-071562, ФГ 2025-12-31, тег RevenueFromContractWithCustomerExcludingAssessedTax, подан 2026-02-25 |
| Операционная прибыль | -633,715,000 USD | SEC 0001193125-26-071562, ФГ 2025-12-31, тег OperatingIncomeLoss, подан 2026-02-25 |
| Чистая прибыль (NI) | -510,378,000 USD | SEC 0001193125-26-071562, ФГ 2025-12-31, тег NetIncomeLoss, подан 2026-02-25 |
| Операционный денежный поток (OCF) | -283,187,000 USD | SEC 0001193125-26-071562, ФГ 2025-12-31, тег NetCashProvidedByUsedInOperatingActivities, подан 2026-02-25 |
| Капзатраты (capex) | 16,417,000 USD | SEC 0001193125-26-071562, ФГ 2025-12-31, тег PaymentsToAcquirePropertyPlantAndEquipment, подан 2026-02-25 |
| Акции, разводнённые средневзвешенные за ФГ | 280,345,046 | SEC 0001193125-26-071562, ФГ 2025-12-31, тег WeightedAverageNumberOfDilutedSharesOutstanding, подан 2026-02-25 |
| SBC (справочно) | 312,032,000 USD | SEC 0001193125-26-071562, ФГ 2025-12-31, тег ShareBasedCompensation, подан 2026-02-25 |

FCF = OCF − capex (вычислено здесь): -299,604,000 USD [accn 0001193125-26-071562 и 0001193125-26-071562]

**Расхождение NI / операционная прибыль / FCF** (отношения; знаменатель <= 0 -> отказ, не 0):
- NI / операционная прибыль: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -633,715,000 USD <= 0
- FCF / NI: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -510,378,000 USD <= 0
- FCF / операционная прибыль: ОТКАЗ NONPOSITIVE_DENOMINATOR: знаменатель -633,715,000 USD <= 0
- Метки расхождения: нет (по правилам выше)

**Non-GAAP:** ОТКАЗ NON_GAAP_NOT_CHECKED: не проверено машиной: показатели, которые компания публикует вне GAAP (adjusted EBITDA, non-GAAP EPS), в XBRL us-gaap не лежат; публикует ли компания non-GAAP -- машина не знает

## (б) Факты этажа 1 (те же функции, что карточка, на as_of 2026-12-08)

| Поле | Значение | Единица | Основание (basis) | Провенанс |
|---|---|---|---|---|
| rev_cagr_3y | 1.268928825536873 | ratio | CAGR 3л ФГ 2022-12-31..2025-12-31 | 0000950170-25-027722; 0001193125-26-071562 |
| rev_cagr_5y | — | — | ОТКАЗ SHORT_HISTORY: короткая история: полю нужно 5 ФГ до 2025-12-31 (точка около 2020-12-31), а самый ранний годовой факт выручки в companyfacts — ФГ 2021-12-31 | — |
| rev_accel | 1.0643704520694852 | ratio | YoY(2025-12-31) - YoY(2024-12-31) = 2.0185 - 0.9541 | 0001193125-26-071562 |
| gm_latest | 0.40401181393059316 | ratio | gross margin (выручка - себестоимость) ФГ 2025-12-31 [себестоимость БЕЗ амортизации (D&A) — валовая маржа завышена на долю D&A в себестоимости] | 0001193125-26-071562 |
| gm_med5 | 0.5218118078610731 | ratio | медиана gross margin (выручка - себестоимость) за 5 ФГ до 2025-12-31 включительно [себестоимость БЕЗ амортизации (D&A) — валовая маржа завышена на долю D&A в себестоимости] | 0001193125-26-071562; 0000950170-25-027722; 0001193125-23-085558 |
| om_latest | -4.874130876199852 | ratio | operating margin ФГ 2025-12-31 | 0001193125-26-071562 |
| om_med5 | -7.156973051447237 | ratio | медиана operating margin за 5 ФГ до 2025-12-31 включительно | 0001193125-26-071562; 0000950170-25-027722; 0001193125-23-085558 |
| nm_latest | -3.9255014767413243 | ratio | net margin ФГ 2025-12-31 | 0001193125-26-071562 |
| nm_med5 | -7.15774430632429 | ratio | медиана net margin за 5 ФГ до 2025-12-31 включительно | 0001193125-26-071562; 0000950170-25-027722; 0001193125-23-085558 |
| ni_latest | -510378000 | USD | NetIncomeLoss ФГ 2025-12-31 | 0001193125-26-071562 |
| eps_latest | -1.8205351130049932 | USD/sh | вычислено: NI / средневзв. разводнённые акции, ФГ 2025-12-31 (НЕ отчётный EPS) | 0001193125-26-071562 |
| fcf_latest | -299604000 | USD | OCF - capex(PP&E) ФГ 2025-12-31 | 0001193125-26-071562 |
| fcf_to_ni | — | — | ОТКАЗ NOT_APPLICABLE: FCF/NI не определено: NI <= 0 (-510378000) | — |
| shares_chg_1y | 0.31599249709071797 | ratio | средневзв. разводнённые акции 2025-12-31 vs 2024-12-31 | 0001193125-26-071562 |
| shares_chg_3y | 0.4178343663249673 | ratio | средневзв. разводнённые акции 2025-12-31 vs 2022-12-31 | 0000950170-25-027722; 0001193125-26-071562 |
| net_debt_latest | — | — | ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется | — |
| net_debt_chg_3y | — | — | ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется | — |
| rs_voo_4w | -0.06943768249542348 | ratio | доходность тикера -0.1080 минус VOO -0.0386, adjClose 2026-11-10..2026-12-07 | Tiingo adjClose 2026-12-07 |
| rs_voo_13w | -0.17276181216031916 | ratio | доходность тикера -0.2288 минус VOO -0.0560, adjClose 2026-09-08..2026-12-07 | Tiingo adjClose 2026-12-07 |
| rs_qqq_4w | -0.06268140837678426 | ratio | доходность тикера -0.1080 минус QQQ -0.0453, adjClose 2026-11-10..2026-12-07 | Tiingo adjClose 2026-12-07 |
| rs_qqq_13w | -0.12642939063592784 | ratio | доходность тикера -0.2288 минус QQQ -0.1024, adjClose 2026-09-08..2026-12-07 | Tiingo adjClose 2026-12-07 |
| dd_52w | -0.5669487997779936 | ratio | close 2026-12-07 31.21 к max adjClose 72.07 (2026-05-29) | Tiingo adjClose 2026-12-07 |

**Чистый долг — сырые факты** (поле net_debt_latest)

- ОТКАЗ DEBT_TAG_ABSENT: нет ни одного тега долга (балансовые LongTermDebtNoncurrent,LongTermDebtAndCapitalLeaseObligations,LongTermNotesPayable,ConvertibleNotesPayableNoncurrent,SeniorLongTermNotes, LongTermDebtCurrent,DebtCurrent,LongTermDebtAndCapitalLeaseObligationsCurrent,ShortTermBorrowings,CommercialPaper; полные LongTermDebt,DebtAndCapitalLeaseObligations,DebtLongtermAndShorttermCombinedAmount): «долга нет» и «тег не заполнен» неотличимы, ноль не подставляется

## (в) Сторожа с уликами

**CASH_DECAY** (правила PREREG_2026-11-01_K4_NFLX_CASH_DECAY §4): **NOT_APPLICABLE** (правило NA_NI_NONPOSITIVE)
- Причина: ФГ 2025-12-31: NI = -510378000 <= 0, отношения бессмысленны
- Улика: нет (вердикт без улики: не RED/AMBER)

Диагностика FCF/NI по ФГ (из сторожа, как есть):
- {"capex_to_ocf": null, "end": "2025-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2024-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2023-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2022-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}
- {"capex_to_ocf": null, "end": "2021-12-31", "fcf_to_ni": null, "ocf_to_ni": null, "why": {"capex_to_ocf": "OCF <= 0", "fcf_to_ni": "NI <= 0", "ocf_to_ni": "NI <= 0"}}

**Флаги карточки этажа 1:**
- CYCLE_PEAK: **RAISED** — оп.маржа ФГ 2025-12-31 = -4.8741; max за 5 ФГ = -4.8741; медиана = -7.1570
- CASH_CONV_DIVERGENCE: **CLEAR** — NI 2025-12-31: -331647000 -> -510378000; FCF: -123675000 -> -299604000
- BUYBACK_EPS: **NOT_APPLICABLE** [NOT_APPLICABLE] — CAGR NI/EPS не определён: неположительная граница
- DEBT_FOR_BUYBACKS: **UNDETERMINED** [MISSING_INPUT] — MISSING_INPUT: net_debt_chg_3y отказано (DEBT_TAG_ABSENT)

## (г) Сценарная поверхность

Допущения (basis): цена — Tiingo close «как торговалась» 31.21 на 2026-12-07; акции — разводнённые средневзвешенные за ФГ 2025-12-31 из SEC (не на дату, не float); чистый долг — поле net_debt_latest этажа 1; горизонт 10 лет; число акций, чистый долг и дивиденды (нет) не меняются; множитель — параметр сетки, не прогноз.
Текущая капитализация: 8,749,568,886 USD; EV: ОТКАЗ (нет чистый долг); EV/S: ОТКАЗ.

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

**Таблица 2. То же: рост чистой прибыли в год × выходной P/E** (маржа неизменна; NI₀ = -510,378,000 USD)

| рост \ P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| 0% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 5% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 10% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 15% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 20% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |
| 25% | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI | ОТКАЗ:NONPOSITIVE_NI |

**Ориентир «что даёт пассив»** — доходность за N лет до 2026-12-08 по Tiingo adjClose (с учётом дивидендов и сплитов):

| | 1 год | 3 года (в год) | 5 лет (в год) |
|---|---|---|---|
| VOO | +6.7% за период; +6.7% в год [adjClose 2025-12-08..2026-12-07] | +62.8% за период; +17.6% в год [adjClose 2023-12-08..2026-12-07] | +64.7% за период; +10.5% в год [adjClose 2021-12-08..2026-12-07] |
| QQQ | +3.7% за период; +3.7% в год [adjClose 2025-12-08..2026-12-07] | +67.0% за период; +18.7% в год [adjClose 2023-12-08..2026-12-07] | +66.1% за период; +10.7% в год [adjClose 2021-12-08..2026-12-07] |

**Обратный DCF** (функция ivc старого конвейера, бисекция; порог 12%, 10 лет, fade на годах 6–10 к min(4%, g), разводнение 0, дивиденды 0): какой рост базы на акцию уже заложен в цену при выходном P/E:

| База \ выходной P/E | 10 | 15 | 20 | 25 | 30 |
|---|---|---|---|---|---|
| GAAP EPS (-1.8205 USD) | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE |
| FCF/акцию (-1.0687 USD) | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE | ОТКАЗ:NONPOSITIVE_BASE |

Причина первого отказа обратного DCF: база gaap_eps <= 0: обратный DCF не определён

## (д) ЧТО ДОЛЖНО БЫТЬ ПРАВДОЙ / ЧТО ОПРОВЕРГНЕТ

Генерируется формулами из чисел раздела (г); суждений нет. Порог 12% и горизонт 10 лет — параметры мандата.

**Что должно быть правдой:**
- ОТКАЗ DEBT_TAG_ABSENT: нет: чистый долг
- Денежная конвертация: ОТКАЗ MISSING_INPUT: FCF/NI не определено (нет OCF/capex или NI <= 0)

**Что опровергнет:**
- Порог роста выручки: ОТКАЗ DEBT_TAG_ABSENT: нет: чистый долг
- FCF/NI < 0.5 (порог CASH_DECAY). Сейчас: ОТКАЗ (не определено).

## (е) Время машины и хэш входа

- Время машины (от чтения SEC до готового отчёта): 1.5 с (предел гейта: 7200 с)
- Хэш входа (sha256 фактов SEC, цен бенчмарков и точки цены): `567df773786bd8c10194284d1055ef37c2eaa1019e4cfbad5ac103c35e153604`
- Источники: SEC EDGAR через адаптер К2 (edgartools==5.48.0), Tiingo; as_of 2026-12-08; цены строго <= as_of.
