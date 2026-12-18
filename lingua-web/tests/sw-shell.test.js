const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const root = path.join(__dirname, '..');
const gen = require(path.join(root, '..', 'scripts', 'gen-sw-shell.js'));

const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const sw = fs.readFileSync(path.join(root, 'sw.js'), 'utf8');

test('every local js/css loaded by index.html is precached in SHELL', () => {
  const shell = gen.collectShell(html);
  const assets = gen.referencedAssets(html);

  assert.ok(assets.length >= 20, `expected index.html to load the full front-end, got ${assets.length}`);
  for (const asset of assets) {
    assert.ok(shell.includes(asset), `${asset} is loaded by index.html but missing from SHELL`);
  }
  // v0.2.3 的真实漏项：计划面板的两个文件
  for (const name of ['./js/plan.js', './js/plan-ui.js']) {
    assert.ok(shell.includes(name), `${name} must be precached so the plan panel works offline`);
    assert.match(html, new RegExp(`src="${name.replace('./', '')}"`));
  }
});

test('SHELL only lists files that exist on disk', () => {
  const shell = gen.collectShell(html);
  assert.deepEqual(gen.missingFiles(shell), [], 'SHELL must not reference missing files');
  assert.ok(shell.includes('./manifest.webmanifest'), 'the web app manifest belongs to the shell');
  const icons = (JSON.parse(fs.readFileSync(path.join(root, 'manifest.webmanifest'), 'utf8')).icons || [])
    .map((icon) => icon.src);
  for (const icon of icons) {
    assert.ok(shell.includes('./' + icon), `manifest icon ${icon} must be precached`);
  }
});

test('sw.js shell block is generated, so a new asset cannot be forgotten by hand', () => {
  const result = gen.check();
  assert.deepEqual(result.problems, [], result.problems.join('; '));
  assert.ok(result.ok);
  const block = gen.currentBlock(sw);
  assert.equal(block, gen.renderBlock(gen.collectShell(html), gen.cacheName(gen.collectShell(html))));
});

test('cache name is a content hash instead of a hand-bumped version', () => {
  const shell = gen.collectShell(html);
  const name = gen.cacheName(shell);

  assert.match(name, /^lingua-shell-[0-9a-f]{8}$/);
  assert.doesNotMatch(sw, /lingua-shell-v\d+/);
  assert.ok(sw.includes(`var CACHE = '${name}'`));
  // 清单变化必须换缓存名，否则老缓存会一直喂旧文件
  const changed = gen.cacheName(shell.filter((entry) => entry !== './js/plan.js'));
  assert.notEqual(changed, name);
});

test('shell cache leaves the sync API and media library alone', () => {
  assert.match(sw, /url\.pathname\.indexOf\('\/api\/'\) === 0/);
  assert.match(sw, /url\.pathname\.indexOf\('\/library\/'\) === 0/);
  assert.doesNotMatch(sw, /'\.\/api\//);
  assert.doesNotMatch(sw, /https?:\/\//);
});
