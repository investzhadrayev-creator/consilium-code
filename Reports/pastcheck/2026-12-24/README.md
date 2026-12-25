# Проверка на прошлом 24.12.2026: «цена упала, а показатели держатся»

Завершённый эксперимент. Итог — **ПЛОХО**, сообщения не включаются. Расписаний нет, в живые отчёты не подключено.
Условия утверждены оператором до расчёта доходности (`tools/pastcheck/APPROVED.txt`); независимый пересчёт — `tools/pastcheck/RECOUNT_OK.txt`.

## Как повторить (из корня хранилища, нужен numpy)
```
O=Reports/pastcheck/2026-12-24
python3 -I tools/pastcheck/count3.py  --out $O     # сообщения -> messages3.json, V3.json, G3.json
python3 -I tools/pastcheck/power4.py  --out $O     # набор для сравнения -> EV.json
python3 -I tools/pastcheck/final.py   --out $O     # итоговые таблицы (нужны APPROVED.txt и RECOUNT_OK.txt)
python3 -I tools/pastcheck/recount.py --out $O     # независимый пересчёт -> messages_final.json, universe_final.json
python3 -I tools/pastcheck/recount_returns.py --out $O --real
```
`--out` обязателен (без него отказ). `guidance_flags.json` — ВХОД (отметки по прогнозам компаний из карточки #1308), не расчёт.
`messages.json` — байт-в-байт копия `messages3.json` (имя `messages3.json` читает final.py). Повтор дал те же байты V3/G3/EV/messages3/returns_final.

## Что получено (вывод программ, полный текст — RESULT.txt)
- 177 первых и 197 повторных сообщений; в выводе 157 первых (79 компаний, без семи известных).
- Обогнали фонд 64 из 157 (40,8 %); к типичной компании −0,7 п.; потеряли 30 %+ 31 из 157 (19,7 %); исход ПЛОХО.
- Независимый пересчёт: 178 и 199; без ENOV 2021-12-01 — 177 и 197, 157 первых без семи (совпадает).

## Расхождение, о котором надо знать
В независимом пересчёте набор для сравнения 113 компаний, в основной программе 112; поэтому «к набору» там −0,6, а в основной −0,7.
Сообщения совпадают; объяснение разницы в наборе не исследовалось, числа не подгонялись.

## Версии данных
`DATA_SHA256.txt` — sha256 каждого прочитанного файла (цены `prices_long/*.csv`, `quarterly_long_v2/*_2026-12-19.json`,
`releases_long/*_2026-12-19.json`, `release_dates/*_2026-12-24.json`, `peers/run7/PEERS_2026-12-18_v3.json`, `config/peers_override.csv`).
sha256 самого DATA_SHA256.txt: 14a4a29dab3ec3907a22eccbed6f0abe311b94c6298fb5d31f7330438c93c572. Данные main на коммите 6369c8f.

## Программы (sha256)
См. `sha256sum tools/pastcheck/*`. Логика не менялась; только пути (корень от файла, `--out`) и проверка пропусков по пути рядом с программами.
