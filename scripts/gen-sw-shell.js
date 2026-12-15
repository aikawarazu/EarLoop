#!/usr/bin/env node
'use strict';
/* gen-sw-shell.js — 生成并校验 lingua-web/sw.js 的 SHELL 清单与缓存名。

   为什么要有它：SHELL 原来是手写清单，v0.2.3 漏了 js/plan.js 与 js/plan-ui.js，
   于是断网首屏缺这两个文件，计划面板打不开。这里改成从 index.html（含
   manifest 图标）推导清单，缓存名用清单内容的哈希，代码一改缓存名就变，
   不再依赖手工递增 v17 → v18。

   不引入打包器、不产生运行期依赖：只在维护时跑一次，把结果写回 sw.js 的
   生成块；`--check` 用于测试与发布前校验。

   用法：
     node scripts/gen-sw-shell.js            # 重写 sw.js 里的生成块
     node scripts/gen-sw-shell.js --check    # 只校验，不同步返回退出码 1
     node scripts/gen-sw-shell.js --print    # 打印将要写入的块
*/
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..');
const WEB = path.join(ROOT, 'lingua-web');
const HTML_PATH = path.join(WEB, 'index.html');
const MANIFEST_PATH = path.join(WEB, 'manifest.webmanifest');
const SW_PATH = path.join(WEB, 'sw.js');

const BEGIN = '/* sw-shell:begin · 由 scripts/gen-sw-shell.js 生成，勿手改 */';
const END = '/* sw-shell:end */';

/* 首屏永远要有的两条（导航回退 ./index.html） */
const HEAD = ['./', './index.html'];

/* index.html / manifest 里出现的本地相对资源 → 统一成 './xxx' 形式 */
function normalizeRef(ref) {
  const value = String(ref || '').trim();
  if (!value) return '';
  if (/^[a-z][a-z0-9+.-]*:/i.test(value)) return '';   // http: https: data: blob:
  if (value.startsWith('//')) return '';
  if (value.startsWith('/')) return '';                 // 绝对路径不归 SW 管
  if (value.startsWith('#')) return '';
  return './' + value.replace(/^\.\//, '');
}

function manifestIcons() {
  try {
    const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf8'));
    return (manifest.icons || []).map((icon) => icon && icon.src).filter(Boolean);
  } catch (err) {
    return [];
  }
}

/* 从 index.html 解析实际会加载的本地 js/css/图标/清单，返回写入 sw.js 的顺序 */
function collectShell(html) {
  const text = html == null ? fs.readFileSync(HTML_PATH, 'utf8') : String(html);
  const refs = [];

  for (const match of text.matchAll(/<link\b[^>]*>/gi)) {
    const tag = match[0];
    if (!/\brel\s*=\s*["'](?:stylesheet|manifest|icon|apple-touch-icon|mask-icon)["']/i.test(tag)) continue;
    const href = /\bhref\s*=\s*["']([^"']+)["']/i.exec(tag);
    if (href) refs.push(href[1]);
  }
  for (const match of text.matchAll(/<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["'][^>]*>/gi)) {
    refs.push(match[1]);
  }
  for (const src of manifestIcons()) refs.push(src);

  const extra = refs.map(normalizeRef).filter(Boolean);
  const seen = new Set(HEAD);
  const shell = HEAD.slice();
  for (const ref of extra) {
    if (seen.has(ref)) continue;
    seen.add(ref);
    shell.push(ref);
  }
  return shell;
}

/* index.html 实际引用的本地 js/css（不含图标与 manifest），用于「有没有漏」的断言 */
function referencedAssets(html) {
  const text = html == null ? fs.readFileSync(HTML_PATH, 'utf8') : String(html);
  const out = [];
  for (const match of text.matchAll(/<link\b[^>]*>/gi)) {
    const tag = match[0];
    if (!/\brel\s*=\s*["']stylesheet["']/i.test(tag)) continue;
    const href = /\bhref\s*=\s*["']([^"']+)["']/i.exec(tag);
    const ref = href && normalizeRef(href[1]);
    if (ref) out.push(ref);
  }
  for (const match of text.matchAll(/<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["'][^>]*>/gi)) {
    const ref = normalizeRef(match[1]);
    if (ref) out.push(ref);
  }
  return out;
}

function shellPath(entry) {
  if (entry === './') return path.join(WEB, 'index.html');
  return path.join(WEB, entry.replace(/^\.\//, ''));
}

/* 缓存名 = 清单 + 每个文件字节的哈希，改任何一行前端代码都会换缓存名 */
function hashShell(shell) {
  const hash = crypto.createHash('sha1');
  for (const entry of shell) {
    hash.update(entry).update('\0');
    let data;
    try {
      data = fs.readFileSync(shellPath(entry));
    } catch (err) {
      data = Buffer.from('#missing:' + entry);
    }
    hash.update(data).update('\0');
  }
  return hash.digest('hex').slice(0, 8);
}

function cacheName(shell) {
  return 'lingua-shell-' + hashShell(shell);
}

/* 按行宽折行，让 sw.js 里仍然是一份能直接读的清单 */
function formatList(entries, indent) {
  const lines = [];
  let line = indent;
  entries.forEach((entry, index) => {
    const piece = "'" + entry + "'" + (index === entries.length - 1 ? '' : ',');
    if (line.length + piece.length > 96 && line.trim()) {
      lines.push(line.replace(/\s+$/, ''));
      line = indent + piece + ' ';
    } else {
      line += piece + ' ';
    }
  });
  if (line.trim()) lines.push(line.replace(/\s+$/, ''));
  return lines.join('\n');
}

function renderBlock(shell, name) {
  return [
    BEGIN,
    'var CACHE = ' + "'" + name + "';",
    'var SHELL = [',
    formatList(shell, '  '),
    '];',
    END,
  ].join('\n');
}

function currentBlock(swText) {
  const start = swText.indexOf(BEGIN);
  const end = swText.indexOf(END);
  if (start < 0 || end < 0 || end < start) return '';
  return swText.slice(start, end + END.length);
}

function missingFiles(shell) {
  return shell.filter((entry) => !fs.existsSync(shellPath(entry)));
}

function build(html) {
  const shell = collectShell(html);
  const name = cacheName(shell);
  return {
    shell,
    name,
    block: renderBlock(shell, name),
    missing: missingFiles(shell),
    assets: referencedAssets(html),
  };
}

function check() {
  const swText = fs.readFileSync(SW_PATH, 'utf8');
  const result = build();
  const block = currentBlock(swText);
  const problems = [];
  if (!block) problems.push('sw.js 里找不到 sw-shell:begin / sw-shell:end 生成块');
  else if (block !== result.block) problems.push('sw.js 的 SHELL 与 index.html 不一致');
  if (result.missing.length) problems.push('SHELL 里的文件不存在：' + result.missing.join(', '));
  const absent = result.assets.filter((asset) => result.shell.indexOf(asset) < 0);
  if (absent.length) problems.push('index.html 引用了未进 SHELL 的资源：' + absent.join(', '));
  if (/lingua-shell-v\d+/.test(swText)) problems.push('缓存名还在手工递增（lingua-shell-vN）');
  return { ok: problems.length === 0, problems, result, block };
}

function write() {
  const result = build();
  const swText = fs.readFileSync(SW_PATH, 'utf8');
  const block = currentBlock(swText);
  if (!block) throw new Error('sw.js 里找不到 sw-shell:begin / sw-shell:end 生成块');
  if (result.missing.length) throw new Error('SHELL 里的文件不存在：' + result.missing.join(', '));
  const next = swText.slice(0, swText.indexOf(BEGIN)) + result.block + swText.slice(swText.indexOf(END) + END.length);
  const changed = next !== swText;
  if (changed) fs.writeFileSync(SW_PATH, next);
  return { changed, result };
}

function main(argv) {
  const args = argv || process.argv.slice(2);
  if (args.includes('--print')) {
    process.stdout.write(build().block + '\n');
    return 0;
  }
  if (args.includes('--check')) {
    const out = check();
    if (out.ok) {
      process.stdout.write('[sw-shell] OK · ' + out.result.shell.length + ' 条 · ' + out.result.name + '\n');
      return 0;
    }
    process.stderr.write('[sw-shell] 校验失败：\n  ' + out.problems.join('\n  ') + '\n');
    process.stderr.write('  修复：node scripts/gen-sw-shell.js\n');
    return 1;
  }
  const out = write();
  process.stdout.write('[sw-shell] ' + (out.changed ? '已更新' : '无需改动') + ' · '
    + out.result.shell.length + ' 条 · ' + out.result.name + '\n');
  return 0;
}

module.exports = {
  BEGIN, END, HEAD, WEB, SW_PATH, HTML_PATH,
  normalizeRef, collectShell, referencedAssets, hashShell, cacheName,
  renderBlock, currentBlock, missingFiles, build, check, write,
};

if (require.main === module) {
  try {
    process.exitCode = main();
  } catch (err) {
    process.stderr.write('[sw-shell] ' + (err && err.message ? err.message : String(err)) + '\n');
    process.exitCode = 1;
  }
}
