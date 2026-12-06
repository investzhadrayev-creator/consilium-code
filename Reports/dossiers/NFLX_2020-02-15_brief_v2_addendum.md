## ДЛЯ ОПЕРАТОРА
- Что меняется: добавляется приложение, исправляющее ссылку в досье NFLX v2: оно указывает на старый технический файл, а должно — на `_machine_v2.md`. Само досье не тронуто.
- Тип: КОД (достаточно рекомендации архитектора).
- Риск, если слить с ошибкой: читатель по-прежнему может открыть старый файл; цифр это не меняет.

---
supplements: NFLX_2020-02-15_brief_v2.md
supplements_sha256: f5eb87592e0e1827bd0c026eae97449b2ad492c39543b3fa3696bacd0a407f28
source_correct: NFLX_2020-02-15_machine_v2.md
source_correct_sha256: f763ac9829299466e3b06cf44dfe0d3ad6c0174bb52e801ef6d24d2a6e05b974
source_wrongly_referenced: NFLX_2020-02-15_machine.md
source_wrongly_referenced_sha256: 12a7b982d7f4e3ad4c417f1d3651c6372febfb850d728159de4cae32d1c8f7f7
---

# Исправление ссылки в NFLX_2020-02-15_brief_v2.md

В `NFLX_2020-02-15_brief_v2.md` (строка 41) сказано: «Подробности и accession — в `NFLX_2020-02-15_machine.md`». Верно: `NFLX_2020-02-15_machine_v2.md`. Других изменений нет; новых чисел нет.

## Команда
```
grep -n "machine" Reports/dossiers/NFLX_2020-02-15_brief_v2.md
sha256sum Reports/dossiers/NFLX_2020-02-15_brief_v2.md Reports/dossiers/NFLX_2020-02-15_machine_v2.md Reports/dossiers/NFLX_2020-02-15_machine.md
```
