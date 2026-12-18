const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const root = path.join(__dirname, '..');
const read = (file) => fs.readFileSync(path.join(root, file), 'utf8');

const CSS = ['css/app.css', 'css/study.css', 'css/theme-warm.css', 'css/select-ui.css',
  'css/vel-unified.css', 'css/source-dock.css', 'css/vocab-ui.css', 'css/ingest.css'];
const PALETTE = ['--bg', '--panel', '--panel2', '--panel3', '--line', '--line2', '--tx', '--tx2',
  '--tx3', '--a', '--a2', '--a-soft', '--a-line', '--ok', '--ok-soft', '--warn', '--warn-soft',
  '--info', '--track', '--track-soft', '--sh', '--sh-sm', '--chip-word', '--chip-phrase', '--chip-grammar'];

function declaredTokens(block) {
  return (block.match(/--[a-z0-9-]+\s*:/gi) || []).map((hit) => hit.replace(/\s*:$/, '').toLowerCase());
}

test('theme palette lives in exactly one file: css/theme-warm.css', () => {
  const offenders = [];
  for (const file of CSS) {
    if (file === 'css/theme-warm.css' || file === 'css/app.css') continue;
    const css = read(file);
    for (const token of PALETTE) {
      if (new RegExp(`${token}\\s*:|${token}\\s*:`).test(css)) offenders.push(`${file} ${token}`);
    }
  }
  assert.deepEqual(offenders, [], 'warm/paper 的颜色变量只能写在 theme-warm.css');

  // app.css 只保留「主题脚本生效前的兜底」：它不允许再按主题分档
  assert.doesNotMatch(read('css/app.css'), /\[data-theme=/);
});

test('only the two reachable themes exist and legacy values normalize to warm', () => {
  const modes = read('js/modes.js');
  const core = read('js/core.js');
  const html = read('index.html');

  assert.match(html, /<html lang="zh-CN" data-theme="warm">/);
  assert.match(core, /theme:\s*'warm'/);
  assert.match(modes, /var THEMES = \['warm', 'paper'\]/);
  assert.match(modes, /slate: 'warm'/);
  assert.match(modes, /document\.documentElement\.setAttribute\('data-theme', S\(\)\.theme\)/);
  for (const file of CSS.concat(['js/app.js', 'js/modes.js', 'index.html'])) {
    assert.doesNotMatch(read(file), /data-theme="midnight"/, `${file} still styles the unreachable midnight theme`);
    assert.doesNotMatch(read(file), /data-theme="slate"/, `${file} still uses the old slate theme name`);
  }
});

test('both theme blocks define the same token set', () => {
  const css = read('css/theme-warm.css');
  const warm = css.match(/:root,\s*:root\[data-theme="warm"\]\s*\{([\s\S]*?)\n\}/);
  const paper = css.match(/:root\[data-theme="paper"\]\s*\{([\s\S]*?)\n\}/);

  assert.ok(warm && paper, 'expected one warm block and one paper block');
  const warmTokens = new Set(declaredTokens(warm[1]));
  const paperTokens = new Set(declaredTokens(paper[1]));
  const missingInPaper = [...warmTokens].filter((token) => !paperTokens.has(token));
  const missingInWarm = [...paperTokens].filter((token) => !warmTokens.has(token));
  assert.deepEqual(missingInPaper, [], 'paper 漏了 warm 里已有的变量');
  assert.deepEqual(missingInWarm, [], 'warm 漏了 paper 里已有的变量');
});

test('every css variable that is read is also declared somewhere', () => {
  const all = CSS.map((file) => read(file)).join('\n');
  const declared = new Set(declaredTokens(all));
  const used = new Set((all.match(/var\(\s*(--[a-z0-9-]+)/gi) || [])
    .map((hit) => hit.replace(/var\(\s*/i, '').toLowerCase()));
  const undefinedTokens = [...used].filter((token) => !declared.has(token) && !token.startsWith('--sub-'));
  assert.deepEqual(undefinedTokens, [], '这些变量被 var() 引用但没有声明：' + undefinedTokens.join(', '));
});
