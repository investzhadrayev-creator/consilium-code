#!/usr/bin/env node
'use strict';
// Сборка «записки инвестору» запускаемым скриптом, без n8n (issue #544, шаг 1).
//
//   node tools/brief_render.js --input <bundle.json> --out <записка.md> [--now <ISO-время>]
//
// Код сборки здесь НЕ скопирован: во время запуска читается `jsCode` узла `Assemble Brief` из
// новейшего CONSILIUM_REPO_v4_2_*/workflow/consilium_spine_v*.json и выполняется с подстановкой
// `$('Имя узла')` из входного файла (так же делает tests/test_brief_render.js). Один источник кода.
//
// bundle.json — объект «имя узла -> json этого узла»: то, что узел читает как
// `$('Имя').first().json`. Узла нет во входе -> `$('Имя')` бросает ошибку, как в n8n для узла,
// которого нет в графе. Что дальше — решает САМ код узла: где он обёрнут в try/catch, раздел
// честно пропускается с названием пропуска; где не обёрнут (сейчас `Eligibility`) — сборка падает
// и скрипт называет отсутствующий узел. Ничего не подставляется по умолчанию.
// ИСКЛЮЧЕНИЕ (REQUIRED_NODES): без `Run Code` код узла НЕ падает, а печатает вердикт «Нет» с
// прочерками — поэтому скрипт отказывает сам, по имени узла (см. PR #544).
//
// Код возврата: 0 — записка собрана и записана; 1 — не собрана (причина названа в stderr);
// 2 — неверный вызов (неизвестный/пропущенный аргумент).
//
// `--now` фиксирует часы, которые код узла читает (`Date.now()`): дата в шапке и окно катализаторов
// зависят от них. Без `--now` — реальное время, и результат на другой день будет другим.
const fs = require('fs');
const path = require('path');

const REQUIRED_NODES = ['Run Code', 'Eligibility'];

class UsageError extends Error {}
class BriefError extends Error {}

function newestWorkflow(repoRoot) {
  const trees = fs.readdirSync(repoRoot)
    .map(d => /^CONSILIUM_REPO_v4_2_(\d+)$/.exec(d))
    .filter(Boolean)
    .sort((a, b) => Number(a[1]) - Number(b[1]));          // числовая, не лексикографическая
  if (!trees.length) throw new BriefError('нет каталога CONSILIUM_REPO_v4_2_* в ' + repoRoot);
  const dir = path.join(repoRoot, trees[trees.length - 1][0], 'workflow');
  const wfs = fs.readdirSync(dir).filter(f => /^consilium_spine_v.*\.json$/.test(f));
  if (!wfs.length) throw new BriefError('нет consilium_spine_*.json в ' + dir);
  const vkey = f => (/_v([\d_]+)\.json$/.exec(f) || [0, '0'])[1].split('_').map(Number);
  wfs.sort((a, b) => {
    const x = vkey(a), y = vkey(b);
    for (let i = 0; i < Math.max(x.length, y.length); i++) {
      const d = (x[i] || 0) - (y[i] || 0);
      if (d) return d;
    }
    return 0;
  });
  return path.join(dir, wfs[wfs.length - 1]);
}

function loadAssembleBriefCode(wfPath) {
  const nodes = JSON.parse(fs.readFileSync(wfPath, 'utf8')).nodes || [];
  const node = nodes.find(n => n.name === 'Assemble Brief');
  const code = node && node.parameters && node.parameters.jsCode;
  if (typeof code !== 'string' || !code.trim()) {
    throw new BriefError('в ' + wfPath + ' нет узла "Assemble Brief" с jsCode');
  }
  return code;
}

// Выполняет код узла. Возвращает {md, item}. Бросает BriefError, если записка не собрана.
async function render(code, bundle, opts) {
  opts = opts || {};
  if (bundle === null || typeof bundle !== 'object' || Array.isArray(bundle)) {
    throw new BriefError('вход должен быть объектом "имя узла -> json"');
  }
  // Узлы, без которых записка — не записка. Код узла прячет `Run Code` в try/catch -> {} и тогда
  // сам печатает вердикт «Нет — цена выше нашей оценки» с прочерками вместо чисел: пропуск данных,
  // одетый в ответ. Изменить workflow эта задача не вправе, поэтому отказ — здесь, по имени узла.
  for (const name of REQUIRED_NODES) {
    const v = Object.prototype.hasOwnProperty.call(bundle, name) ? bundle[name] : undefined;
    const empty = v === undefined || v === null || v === ''
      || (typeof v === 'object' && Object.keys(v).length === 0);
    if (empty) throw new BriefError('обязательный узел "' + name + '" отсутствует или пуст во входе');
  }
  const $ = (name) => {
    if (!Object.prototype.hasOwnProperty.call(bundle, name)) {
      throw new Error('узел "' + name + '" отсутствует во входе');
    }
    const json = bundle[name];
    return { first: () => ({ json }) };
  };
  const RealDate = Date;
  if (opts.now != null) {
    const t = RealDate.parse(opts.now);
    if (!isFinite(t)) throw new UsageError('--now: не время: ' + opts.now);
    global.Date = class FrozenDate extends RealDate {
      constructor(...a) { if (a.length === 0) super(t); else super(...a); }
      static now() { return t; }
    };
  }
  let out;
  try {
    const fn = new Function('$', 'return (async () => { ' + code + '\n})();');
    out = await fn($);
  } catch (e) {
    throw new BriefError('узел Assemble Brief упал: ' + (e && e.message || e));
  } finally {
    global.Date = RealDate;
  }
  const item = Array.isArray(out) ? out[0] : null;
  const json = item && item.json;
  if (!json || json.brief_ok !== true || typeof json.brief_md !== 'string' || !json.brief_md.trim()) {
    throw new BriefError('узел не вернул собранную записку (brief_ok !== true или brief_md пуст)');
  }
  return { md: json.brief_md, item };
}

function parseArgs(argv) {
  const known = new Set(['--input', '--out', '--now']);
  const a = {};
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (!known.has(k)) throw new UsageError('неизвестный аргумент: ' + k);
    if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) throw new UsageError('у ' + k + ' нет значения');
    a[k.slice(2)] = argv[++i];
  }
  if (!a.input) throw new UsageError('нужен --input <bundle.json>');
  if (!a.out) throw new UsageError('нужен --out <записка.md>');
  return a;
}

async function main(argv) {
  let args;
  try { args = parseArgs(argv); } catch (e) {
    if (!(e instanceof UsageError)) throw e;
    console.error('brief_render: ' + e.message);
    console.error('запуск: node tools/brief_render.js --input <bundle.json> --out <записка.md> [--now <ISO>]');
    return 2;
  }
  try {
    let bundle;
    try { bundle = JSON.parse(fs.readFileSync(args.input, 'utf8')); } catch (e) {
      throw new BriefError('вход не прочитан как JSON (' + args.input + '): ' + e.message);
    }
    const wf = newestWorkflow(path.join(__dirname, '..'));
    const { md } = await render(loadAssembleBriefCode(wf), bundle, { now: args.now });
    fs.writeFileSync(args.out, md, 'utf8');
    console.log('brief_render: записка собрана -> ' + args.out + ' (' + md.length + ' симв.; код узла: '
      + path.relative(path.join(__dirname, '..'), wf) + ')');
    return 0;
  } catch (e) {
    if (e instanceof UsageError) { console.error('brief_render: ' + e.message); return 2; }
    if (!(e instanceof BriefError)) throw e;
    console.error('brief_render: ЗАПИСКА НЕ СОБРАНА: ' + e.message);
    return 1;
  }
}

if (require.main === module) {
  main(process.argv.slice(2)).then(c => { process.exitCode = c; },
    e => { console.error('brief_render: внутренняя ошибка: ' + (e && e.stack || e)); process.exitCode = 1; });
}
module.exports = { render, parseArgs, newestWorkflow, loadAssembleBriefCode, main };
