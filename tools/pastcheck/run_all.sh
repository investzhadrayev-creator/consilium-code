#!/usr/bin/env bash
# Повтор проверки на прошлом одной командой:  bash tools/pastcheck/run_all.sh <каталог-выхода>
# В каталоге выхода заранее должен лежать guidance_flags.json (вход, не расчёт): Reports/pastcheck/2026-12-24/guidance_flags.json
set -euo pipefail
H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; OUT="${1:?ОТКАЗ: не задан каталог выхода}"; mkdir -p "$OUT"
[ -f "$OUT/guidance_flags.json" ] || { echo "ОТКАЗ: нет $OUT/guidance_flags.json (скопируйте из Reports/pastcheck/2026-12-24/)"; exit 2; }
py() { python3 -I "$@"; }
py "$H/count3.py" --out "$OUT" > "$OUT/count3.log"
py "$H/power4.py" --out "$OUT" > "$OUT/power4.log"
py "$H/verdict.py" --out "$OUT" > "$OUT/verdict.log"
py "$H/final.py" --out "$OUT" > "$OUT/RESULT.txt"
mkdir -p "$OUT/recount"
py "$H/recount.py" --out "$OUT/recount" > "$OUT/recount/recount.log"
py "$H/recount_returns.py" --selftest --out "$OUT/recount" > "$OUT/recount/selftest.log"
py "$H/recount_returns.py" --real --out "$OUT/recount" > "$OUT/recount/returns.log"
# список сообщений: первые и повторные до 2025-12-16, без доходности
py - "$OUT" <<'P'
import json,sys
o=sys.argv[1]; m=json.load(open(o+'/messages3.json'))
l=sorted(({'t':t,'d':x['d'],'kind':x['kind'],'pe':x['pe']} for t,v in m.items() for x in v if x['d']<='2025-12-16'),key=lambda r:(r['d'],r['t']))
json.dump(l,open(o+'/messages.json','w'),ensure_ascii=False,indent=0); print('messages.json:',len(l))
P
