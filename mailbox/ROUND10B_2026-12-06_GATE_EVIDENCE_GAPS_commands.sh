#!/usr/bin/env bash
# ROUND10B 2026-12-06 — команды, которыми собран mailbox/ROUND10B_2026-12-06_GATE_EVIDENCE_GAPS.md (задача #505).
# Запись выполненных команд для повторения. Целиком одним скриптом НЕ запускался: пункты выполнялись по очереди.
# Нужны: gh (авторизован), python3, git; для пункта 3 — venv с edgartools==5.48.0 и env SEC_USER_AGENT, TIINGO_TOKEN.
# Идентификаторы run/PR — из задачи #505. Запуск из корня репозитория.
set -u
OUT=${OUT:-/tmp/r10b}; mkdir -p "$OUT"
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)

echo "### П.1 goldens на HEAD"
git rev-parse HEAD
gh run view 47647267895 --json status,conclusion,headSha,headBranch,event,createdAt,updatedAt
gh run view 47647267895 --json jobs -q '.jobs[].steps[]|[.number,.name,.conclusion]|@tsv'
gh run view 47647267895 --log > "$OUT/suite_log.txt"
grep "TestGoldens" "$OUT/suite_log.txt" | sed 's/^suite\tПолный сьют\t//'
grep -n "Ran [0-9]* tests" -A3 "$OUT/suite_log.txt"
grep "catalogue:" "$OUT/suite_log.txt"

echo "### П.2а правила validate_artifacts"
cat -n tools/validate_artifacts.py
echo "### П.2б ячейки карточек"
python3 -I mailbox/ROUND10B_2026-12-06_cards_check.py
python3 -I - <<'PY'
import csv
for d in ["2026-11-14","2026-11-21","2026-11-28","2026-12-05"]:
    r=[x for x in csv.DictReader(open(f"Reports/floor1/FLOOR1_{d}.csv",encoding="utf-8")) if x["ticker"]=="_TOTAL"][0]
    print(d,{k:r[k] for k in ("cells_filled","cells_gap","cells_not_applicable","cells_out_of_scope","cells_not_reported","cells_short_history","coverage_A_raw","coverage_B_applicable","coverage_B_without_new_classes")})
PY

echo "### П.3 полнота досье"
cat mailbox/DECISION_2026-11-02_DOSSIER_COMPLETENESS.md
python3 -I mailbox/ROUND10B_2026-12-06_dossier_checklist.py
git log --format='%h %H %ad %an %s' --date=iso-strict -- Reports/dossiers/RDDT_2026-11-02_machine.md Reports/dossiers/RDDT_2026-11-02_brief.md mailbox/DECISION_2026-11-02_DOSSIER_COMPLETENESS.md
gh api repos/$REPO/pulls/388 --jq '{number,created_at,merged_at,merged_by:.merged_by.login,merge_commit_sha}'
gh api repos/$REPO/pulls/388/files --jq '.[].filename'
git show c3951e6 -- tools/dossier.py | grep -c "Таблица 1а\|капитализации"
# перегенерация UBER в каталог ВНЕ репозитория (Reports/dossiers не трогается)
python3 -m venv "$OUT/venv" && "$OUT/venv/bin/pip" install -q edgartools==5.48.0
"$OUT/venv/bin/python" tools/dossier.py UBER --as-of 2026-11-02 --out-dir "$OUT/uber"
diff Reports/dossiers/UBER_2026-11-02_brief.md "$OUT/uber/UBER_2026-11-02_brief.md"
diff Reports/dossiers/UBER_2026-11-02_machine.md "$OUT/uber/UBER_2026-11-02_machine.md"
python3 -c "import datetime;print(datetime.date(2026,11,2).strftime('%A'))"

echo "### П.4 экзамен NFLX"
sed -n 1,20p Reports/exam/NFLX_FY2019_2026-11-01.md
sed -n 14,18p mailbox/PREREG_2026-11-01_K4_NFLX_CASH_DECAY.md; sed -n 25,41p mailbox/PREREG_2026-11-01_K4_NFLX_CASH_DECAY.md
for p in mailbox/PREREG_2026-11-01_K4_NFLX_CASH_DECAY.md tools/guards tools/exam_nflx.py Reports/exam/NFLX_FY2019_2026-11-01.md Reports/exam/CASH_DECAY_CONTROLS_2026-11-01.md; do
  echo "## $p"; git log --format='%h %ad %an | %s' --date=iso-strict -- $p; done
git log --all --oneline -i --grep="калибр\|calibrat"

echo "### П.5 сбой моста 21.11"
for r in 44955785508 44956186324; do
  gh run view $r --json status,conclusion,event,workflowName,headSha,createdAt,updatedAt,displayTitle
  gh run view $r --log > "$OUT/log_$r.txt"
  sed -n '/Run python3 tools\/mail_bridge.py/,/Post job cleanup/p' "$OUT/log_$r.txt" | cut -c19-400
done
grep -n "2026-11-1[89]\|2026-11-2" journal/architect_commands.log | cut -c1-200
gh api "repos/$REPO/issues?labels=architect&state=all&since=2026-11-14T00:00:00Z&per_page=50" --jq '.[]|[.number,.created_at,.user.login,.title[0:90]]|@tsv'

echo "### П.6 ручные вмешательства"
cat > "$OUT/item6.py" <<'PY'
import json,subprocess,sys
def gh(*a):
    r=subprocess.run(["gh","api","--paginate",*a],capture_output=True,text=True); 
    if r.returncode: print("ERR",a,r.stderr[:200],file=sys.stderr); return []
    out=r.stdout.strip()
    # --paginate concatenates JSON arrays
    return json.loads("["+out.replace("]\n[",",").strip("[]")+"]") if out.startswith("[") and "]\n[" in out else json.loads(out)
S,E="2026-11-14T00:00:00Z","2026-12-06T23:59:59Z"
repo=subprocess.run(["gh","repo","view","--json","nameWithOwner","-q",".nameWithOwner"],capture_output=True,text=True).stdout.strip()
runs=[]
for p in range(1,8):
    d=gh(f"repos/{repo}/actions/runs?event=workflow_dispatch&created=2026-11-14..2026-12-06&per_page=100&page={p}")
    rs=d.get("workflow_runs",[]) if isinstance(d,dict) else []
    runs+=rs
    if len(rs)<100: break
print("workflow_dispatch запусков:",len(runs))
for r in sorted(runs,key=lambda x:x["created_at"]):
    print("RUN",r["id"],r["created_at"],r["name"],r["actor"]["login"],"trig:",r.get("triggering_actor",{}).get("login"),r["conclusion"],r["head_sha"][:8])
PY
python3 "$OUT/item6.py"
cat > "$OUT/prs.py" <<'PY'
import json,subprocess,collections
repo=subprocess.run(["gh","repo","view","--json","nameWithOwner","-q",".nameWithOwner"],capture_output=True,text=True).stdout.strip()
prs=[]
for p in range(1,30):
    r=subprocess.run(["gh","api",f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100&page={p}"],capture_output=True,text=True)
    d=json.loads(r.stdout); 
    if not d: break
    prs+=d
m=[x for x in prs if x.get("merged_at") and "2026-11-14"<=x["merged_at"][:10]<="2026-12-06"]
print("слито PR 14.11–06.12:",len(m))
by=collections.Counter()
for x in m:
    mb=None
    r=subprocess.run(["gh","api",f"repos/{repo}/pulls/{x['number']}","--jq",".merged_by.login"],capture_output=True,text=True); mb=r.stdout.strip()
    by[mb]+=1
    x["mb"]=mb
print(dict(by))
for x in sorted(m,key=lambda x:x["merged_at"]):
    if x["mb"] not in ("github-actions[bot]","claude[bot]"):
        print(x["number"],x["merged_at"],x["mb"],"author:",x["user"]["login"],"|",x["title"][:90],"|",[l["name"] for l in x["labels"]])
json.dump([{k:x[k] for k in("number","merged_at","mb","title")}|{"author":x["user"]["login"]} for x in m],open("/tmp/r10b/prs.json","w"))
PY
python3 "$OUT/prs.py"
for n in 426 441 443 503; do gh api repos/$REPO/pulls/$n --jq '.body' | grep -v '^hint\|^  - ' | head -8; done

echo "### П.7 журнал решений"
sed -n 49,60p mailbox/DECISION_2026-10-11_ROUND7_REBOOT.md
sed -n 66,72p mailbox/ROUND7_2026-10-10_REBOOT_AUTOMATION.md
ls mailbox/DECISION_*; wc -l external_audit_package/DECISION_LOG.md; grep -n "^## " external_audit_package/DECISION_LOG.md
git log -1 --format='%h %ad' --date=short -- external_audit_package/DECISION_LOG.md
ls journal journal/audits

echo "### П.8 месячный аудит"
grep -n "^VERDICT\|^## \|^\*\*Итог" journal/audits/MONTHLY_ARCHITECT_AUDIT_2026-12.md | cut -c1-200
grep -n "^## \|^[0-9]*\. " mailbox/RESPONSE_2026-12-02_MONTHLY_AUDIT_2026-12.md | cut -c1-200

echo "### П.9 Q9"
sed -n 110,123p mailbox/ROUND10_2026-12-06_GATE_CHECK_REVIEW_CHATGPT_API.md
sed -n 64,75p mailbox/ROUND10_2026-12-06_GATE_CHECK_REVIEW_GEMINI_API.md
