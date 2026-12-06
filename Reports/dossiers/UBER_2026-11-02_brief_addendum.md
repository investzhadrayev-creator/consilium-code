## ДЛЯ ОПЕРАТОРА
- Что меняется: к опубликованному досье UBER добавляется неизменяемое приложение со строкой о пробелах в данных (по правилу §3 решения о полном досье). Само досье не тронуто.
- Тип: КОД (достаточно рекомендации архитектора).
- Риск, если слить с ошибкой: в приложении неверное число пробелов; проверяется командой ниже.

---
supplements: UBER_2026-11-02_brief.md
supplements_sha256: ff03b5b120f5d9298a6fe290935b5259d9ed5588d112a3089d800de85fca35ca
source: UBER_2026-11-02_machine.md
source_sha256: ed6d7cd8c2114850da24f5b60bcd87c6c571287246aaf1fb1abdbc7133e0c29d
decision: DECISION_2026-11-02_DOSSIER_COMPLETENESS §3
---

# Приложение к UBER_2026-11-02_brief.md — «Чего машина не знает»

0 отказов из 22 полей: классов нет (ни одно поле раздела (б) не помечено ОТКАЗ).

Основание: счёт по разделу (б) опубликованного `UBER_2026-11-02_machine.md` (v1), без перегенерации. Поля — строки таблицы «Поле» с префиксами rev_, gm_, om_, nm_, ni_, eps_, fcf_, shares_, net_debt_, rs_, dd_; отказ — строка с «ОТКАЗ». Строки вспомогательной таблицы (долг/cash по ролям) в M не входят. Класс NON_GAAP_NOT_CHECKED встречается в разделе (а), а не (б), поэтому в N не входит. Новых цен и чисел в приложении нет.

## Команда
```
python3 -I - <<'PY'
import re
t=open("Reports/dossiers/UBER_2026-11-02_machine.md",encoding="utf-8").read()
b=t.split("## (б)")[1].split("## (в)")[0]
rows=[l for l in b.splitlines() if re.match(r"^\| (rev_|gm_|om_|nm_|ni_|eps_|fcf_|shares_|net_debt_|rs_|dd_)",l)]
ref=[l for l in rows if "ОТКАЗ" in l]
print(len(ref),len(rows))
PY
sha256sum Reports/dossiers/UBER_2026-11-02_brief.md Reports/dossiers/UBER_2026-11-02_machine.md
```
Вывод при составлении: `0 22`.
