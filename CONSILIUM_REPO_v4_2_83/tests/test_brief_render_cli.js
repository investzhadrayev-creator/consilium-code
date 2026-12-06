// Consumer-тесты tools/brief_render.js (issue #544): сборка записки запускаемым скриптом, без n8n.
// Без сети и без ИИ. Код узла `Assemble Brief` берётся из workflow — здесь он не дублируется.
const fs = require('fs'), path = require('path'), os = require('os');
const { spawnSync } = require('child_process');
const REPO = path.join(__dirname, '..', '..');
const CLI = path.join(REPO, 'tools', 'brief_render.js');
const FX = path.join(__dirname, 'fixtures');
const NOW = '2026-08-04T12:00:00Z';   // день прогона ORCL; часы узла фиксируются, иначе окно катализаторов плывёт

let passed = 0, failed = 0;
const pending = [];
function assert(c, m) { if (!c) throw new Error(m || 'assertion failed'); }
function check(name, fn) {
  try { fn(); passed++; console.log('  ok   ' + name); }
  catch (e) { failed++; console.log('  FAIL ' + name + '\n       ' + e.message); }
}

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'brief_cli_'));
const RESULT = JSON.parse(fs.readFileSync(path.join(FX, 'ORCL_20260805_RESULT_v2.json'), 'utf8'))[0];
// Личность эмитента (тикер/название) берётся из шапки фикстуры записки; CIK и остальные узлы в
// репозитории не хранятся и во вход НЕ подставляются — разделы, которым они нужны, пропускаются.
const BUNDLE = { 'Run Code': RESULT,
  'Eligibility': { ticker: 'ORCL', _edgar: { entity_name: 'Oracle Corporation' } } };
function run(bundle, extra, name) {
  const inp = path.join(TMP, (name || 'b') + '.json'), out = path.join(TMP, (name || 'b') + '.md');
  if (fs.existsSync(out)) fs.unlinkSync(out);
  fs.writeFileSync(inp, JSON.stringify(bundle));
  const p = spawnSync('node', [CLI, '--input', inp, '--out', out].concat(extra || ['--now', NOW]),
    { encoding: 'utf8' });
  return { code: p.status, err: p.stderr, out, md: fs.existsSync(out) ? fs.readFileSync(out, 'utf8') : null };
}

check('ORCL 05.08: the render is byte-identical to the pinned render', () => {
  const r = run(BUNDLE);
  assert(r.code === 0, 'exit ' + r.code + ': ' + r.err);
  const gold = fs.readFileSync(path.join(FX, 'ORCL_20260805_v2_brief_cli_v4_2_83.md'), 'utf8');
  assert(r.md === gold, 'render drifted from the pinned file');
});

check('the render is stable: two runs on one input give one text', () => {
  assert(run(BUNDLE, null, 'a').md === run(BUNDLE, null, 'b').md, 'two runs differ');
});

check('the render is from the workflow node code, not from a copy', () => {
  const src = fs.readFileSync(CLI, 'utf8');
  assert(!/## Что это за бизнес/.test(src), 'a heading of the brief is copied into the script');
  assert(/Assemble Brief/.test(src), 'the script does not name the node it executes');
});

check('a missing Eligibility is a named failure: exit 1, node named, no file', () => {
  const b = Object.assign({}, BUNDLE); delete b['Eligibility'];
  const r = run(b);
  assert(r.code === 1, 'exit ' + r.code);
  assert(/Eligibility/.test(r.err), 'node not named: ' + r.err);
  assert(r.md === null, 'a file was written for a failed assembly');
});

check('a missing or empty Run Code is NOT an empty success (the node itself would print "Нет")', () => {
  for (const bad of [undefined, {}, null]) {
    const b = Object.assign({}, BUNDLE);
    if (bad === undefined) delete b['Run Code']; else b['Run Code'] = bad;
    const r = run(b);
    assert(r.code === 1, 'exit ' + r.code + ' for Run Code=' + JSON.stringify(bad));
    assert(/Run Code/.test(r.err), 'node not named: ' + r.err);
    assert(r.md === null, 'a file was written without data');
  }
});

check('absent optional nodes: honest omission, nothing invented', () => {
  const r = run(BUNDLE);
  assert(r.code === 0, r.err);
  assert(/Описание бизнеса в этом прогоне не получено/.test(r.md), 'business section not an omission');
  assert(/Действующая ступень не определена/.test(r.md), 'rung not reported as undefined');
  assert(!/действует сейчас/.test(r.md), 'an active rung was invented without Parse DI');
  assert(!/Не участвовали/.test(r.md), 'a council composition was invented without Collect Usage');
  assert(/CIK —/.test(r.md), 'a CIK was invented');
});

check('a present optional node reaches the text (the omission above is about the input)', () => {
  const b = Object.assign({}, BUNDLE, {
    'Extract Memo': { business_profile: 'Контрольное описание бизнеса для проверки.' },
    'Parse DI': { required_mos_rung_pct: 20, rung_signals: [] } });
  const r = run(b);
  assert(r.code === 0, r.err);
  assert(/Контрольное описание бизнеса/.test(r.md), 'Extract Memo did not arrive');
  assert(/действует сейчас/.test(r.md), 'Parse DI did not arrive');
});

check('an unknown argument is an error (exit 2), nothing is written', () => {
  const r = run(BUNDLE, ['--now', NOW, '--bogus', 'x']);
  assert(r.code === 2, 'exit ' + r.code);
  assert(/--bogus/.test(r.err), 'argument not named');
  assert(r.md === null, 'a file was written');
});

check('missing --input / --out / value is exit 2', () => {
  for (const args of [[], ['--input', 'x'], ['--out', 'y'], ['--input']]) {
    const p = spawnSync('node', [CLI].concat(args), { encoding: 'utf8' });
    assert(p.status === 2, JSON.stringify(args) + ' -> exit ' + p.status);
  }
});

check('an unreadable or non-object input is exit 1, no file', () => {
  const out = path.join(TMP, 'u.md');
  let p = spawnSync('node', [CLI, '--input', path.join(TMP, 'nope.json'), '--out', out], { encoding: 'utf8' });
  assert(p.status === 1 && !fs.existsSync(out), 'missing input file: exit ' + p.status);
  const arr = path.join(TMP, 'arr.json'); fs.writeFileSync(arr, '[]');
  p = spawnSync('node', [CLI, '--input', arr, '--out', out], { encoding: 'utf8' });
  assert(p.status === 1 && !fs.existsSync(out), 'array input: exit ' + p.status);
});

check('a node result without brief_ok / with an empty text is not "assembled"', () => {
  const { render } = require(CLI);
  const bad = ['return [{ json: { brief_ok: false, brief_md: "x" } }];',
               'return [{ json: { brief_ok: true, brief_md: "  " } }];',
               'return [];'];
  for (const code of bad) {
    let threw = false;
    render(code, BUNDLE).then(() => {}, () => { threw = true; });
    // render is async: settle synchronously via a flag checked after the microtask queue drains
    pending.push(() => assert(threw, 'accepted a non-assembled result: ' + code));
  }
});

fs.rmSync(TMP, { recursive: true, force: true });
setImmediate(() => {
  for (const f of pending) {
    try { f(); passed++; console.log('  ok   (async) non-assembled result refused'); }
    catch (e) { failed++; console.log('  FAIL (async) ' + e.message); }
  }
  console.log('\n' + passed + ' passed, ' + failed + ' failed');
  process.exit(failed ? 1 : 0);
});
