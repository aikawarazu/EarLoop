const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const root = path.join(__dirname, '..');

function declarationBlock(css, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const match = css.match(new RegExp(`${escaped}\\s*\\{([^}]*)\\}`));
  assert.ok(match, `expected style rule ${selector}`);
  return match[1];
}

function hexToken(block, token) {
  const match = block.match(new RegExp(`${token}:\\s*(#[0-9a-f]{6})\\b`, 'i'));
  assert.ok(match, `expected hex value for ${token}`);
  return match[1].toLowerCase();
}

function contrastRatio(foreground, background) {
  const luminance = (hex) => {
    const expanded = hex.length === 4 ? `#${hex.slice(1).split('').map((channel) => channel.repeat(2)).join('')}` : hex;
    const channels = expanded.slice(1).match(/.{2}/g).map((channel) => {
      const value = parseInt(channel, 16) / 255;
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
  };
  const first = luminance(foreground);
  const second = luminance(background);
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05);
}

test('index loads local unified styles and enhances exactly three selects', () => {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');

  assert.match(html, /css\/select-ui\.css/);
  assert.match(html, /css\/vel-unified\.css/);
  assert.match(html, /js\/select-ui\.js/);
  assert.doesNotMatch(html, /css\/refactor\.css/);
  assert.equal((html.match(/data-select-ui/g) || []).length, 3);
  assert.doesNotMatch(html, /id="pch-title"/);
});

test('shared vocabulary assets load before consumers and are cached by shell v15', () => {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
  const sw = fs.readFileSync(path.join(root, 'sw.js'), 'utf8');
  const select = html.indexOf('src="js/select-ui.js"');
  const vocab = html.indexOf('src="js/vocab-ui.js"');
  const core = html.indexOf('src="js/core.js"');

  assert.match(html, /<link rel="stylesheet" href="css\/vocab-ui\.css">/);
  assert.ok(select >= 0 && select < vocab && vocab < core, 'vocab UI must load after select-ui and before core');
  assert.match(sw, /var CACHE = 'lingua-shell-v17'/);
  assert.match(sw, /'\.\/js\/vocab-ui\.js'/);
  assert.match(sw, /'\.\/css\/vocab-ui\.css'/);
  assert.match(sw, /'\.\/js\/ingest\.js'/);
  assert.match(sw, /'\.\/css\/ingest\.css'/);
  assert.doesNotMatch(sw, /lingua-shell-v16/);
});

test('vocabulary styles use warm tokens, reset buttons and stay contained on mobile', () => {
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const reset = css.match(/\.vocab-ui-row,\s*\.vocab-ui-row button\s*\{([^}]*)\}/);
  const card = css.match(/\.vocab-detail\s*\{([^}]*)\}/);
  const narrow = css.match(/@media\s*\(max-width:\s*600px\)\s*\{([\s\S]*?)\n\}/);

  assert.ok(reset, 'expected a shared native-button reset');
  assert.match(reset[1], /appearance:\s*none/);
  assert.match(reset[1], /border:\s*0/);
  assert.match(reset[1], /background:\s*transparent/);
  assert.match(reset[1], /font:\s*inherit/);
  assert.ok(card, 'expected a complete vocabulary card');
  assert.match(card[1], /background:\s*var\(--panel\)/);
  assert.match(card[1], /border:\s*1px solid var\(--line\)/);
  assert.match(card[1], /box-shadow:\s*var\(--sh-sm\)/);
  assert.match(css, /\.vocab-ui-row:hover\s*\{[^}]*background:\s*var\(--a-soft\)/);
  assert.match(css, /\.vocab-ui-row:active\s*\{/);
  assert.match(css, /\.vocab-tabs\s*\{/);
  assert.match(css, /\.vw-pron\s*\{/);
  assert.match(css, /\.vw-meanings\s*\{/);
  assert.match(css, /\.vw-example,\s*\.vw-context\s*\{/);
  assert.match(css, /\.vw-actions\s*\{/);
  assert.ok(narrow, 'expected a narrow-screen containment breakpoint');
  assert.match(narrow[1], /max-width:\s*100%/);
  assert.match(narrow[1], /min-width:\s*0/);
  assert.match(narrow[1], /overflow-wrap:\s*anywhere/);
  for (const token of ['--bg', '--panel2', '--tx', '--tx2', '--tx3', '--a', '--a2', '--a-soft', '--a-line']) {
    assert.ok(css.includes(`var(${token})`), `expected warm token ${token}`);
  }
  assert.doesNotMatch(css, /https?:\/\//);
  assert.doesNotMatch(css, /\.seg-play|\.seg-card|\.cue-card/);
});

test('narrow screen vocabulary is a horizontal non-shrinking bottom overlay', () => {
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const narrow = css.match(/@media\s*\(max-width:\s*600px\)\s*\{([\s\S]*?)\n\}/);
  assert.ok(narrow, 'expected a narrow-screen vocabulary breakpoint');

  const rail = narrow[1].match(/#view-study #vocab-rail\s*\{([^}]*)\}/);
  const row = narrow[1].match(/#view-study #vocab-rail \.vocab-row\s*\{([^}]*)\}/);
  const compact = narrow[1].match(/#view-study #vocab-rail \.vocab-ui-row\s*\{([^}]*)\}/);
  const heading = narrow[1].match(/#view-study #vocab-rail \.vocab-ui-row \.vw-h\s*\{([^}]*)\}/);
  const title = narrow[1].match(/#view-study #vocab-rail \.vocab-ui-row \.vw-title\s*\{([^}]*)\}/);
  const phonetic = narrow[1].match(/#view-study #vocab-rail \.vocab-ui-row \.vw-ph\s*\{([^}]*)\}/);
  const meaning = narrow[1].match(/#view-study #vocab-rail \.vocab-ui-row \.vw-m\s*\{([^}]*)\}/);
  const hidden = narrow[1].match(/body\.no-vocab #view-study #vocab-rail,\s*#view-study #vocab-rail\[style\*="display: none"\]\s*\{([^}]*)\}/);
  assert.ok(rail && row && compact && heading && title && phonetic && meaning && hidden, 'expected scoped mobile rail, chip, compact-content, and visibility rules');

  assert.match(rail[1], /left:\s*12px/);
  assert.match(rail[1], /right:\s*12px/);
  assert.match(rail[1], /width:\s*auto/);
  assert.match(rail[1], /top:\s*auto/);
  assert.match(rail[1], /bottom:\s*8px/);
  assert.match(rail[1], /max-height:\s*(?:4[89]|5[0-6])px/);
  assert.match(rail[1], /transform:\s*none/);
  assert.match(rail[1], /display:\s*flex\s*!important/);
  assert.match(rail[1], /gap:\s*[6-8]px/);
  assert.match(rail[1], /overflow-x:\s*auto/);
  assert.match(rail[1], /overflow-y:\s*hidden/);
  assert.match(row[1], /flex:\s*0 0 auto/);
  assert.doesNotMatch(row[1], /max-width:\s*200px/);
  assert.doesNotMatch(row[1], /max-width:\s*none/);
  assert.match(row[1], /max-width:\s*calc\(100vw - 48px\)/);
  assert.match(row[1], /width:\s*max-content/);
  assert.match(row[1], /padding:\s*6px 8px/);
  assert.match(row[1], /margin-top:\s*0/);
  assert.match(compact[1], /display:\s*flex/);
  assert.doesNotMatch(compact[1], /max-width:\s*none/);
  assert.match(compact[1], /max-width:\s*100%/);
  assert.match(compact[1], /width:\s*auto/);
  assert.match(compact[1], /white-space:\s*nowrap/);
  assert.match(compact[1], /overflow-wrap:\s*normal/);
  assert.match(heading[1], /flex:\s*0 0 auto/);
  assert.match(heading[1], /flex-wrap:\s*nowrap/);
  assert.doesNotMatch(heading[1], /overflow:\s*hidden/);
  assert.match(heading[1], /overflow:\s*visible/);
  assert.match(title[1], /flex:\s*0 0 auto/);
  assert.doesNotMatch(title[1], /text-overflow:\s*ellipsis/);
  assert.match(title[1], /overflow:\s*visible/);
  assert.match(title[1], /text-overflow:\s*clip/);
  assert.match(phonetic[1], /display:\s*none/);
  assert.match(meaning[1], /min-width:\s*0/);
  assert.match(meaning[1], /overflow:\s*hidden/);
  assert.match(meaning[1], /text-overflow:\s*ellipsis/);
  assert.match(meaning[1], /white-space:\s*nowrap/);
  assert.match(hidden[1], /display:\s*none\s*!important/);
});

test('study entry points share warm contained popover, tab and single-card styling', () => {
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const row = declarationBlock(css, '#view-study .vocab-row');
  const adjacent = declarationBlock(css, '#view-study .vocab-row + .vocab-row');
  const hover = declarationBlock(css, '#view-study .vocab-row:hover');
  const focus = declarationBlock(css, '#view-study .vocab-row:focus-visible');
  const popover = declarationBlock(css, '.hl-pop');
  const actions = css.match(/\.hl-pop-act,\s*\.vw-action\s*\{([^}]*)\}/);
  const tabs = declarationBlock(css, '.vocab-tabs');
  const list = declarationBlock(css, '.vocab-list');
  const card = declarationBlock(css, '.vocab-card');
  const narrow = css.match(/@media\s*\(max-width:\s*600px\)\s*\{([\s\S]*?)\n\}/);
  const wordPopup = narrow && narrow[1].match(/#word-pop \.pop-card\s*\{([^}]*)\}/);

  assert.match(row, /border:\s*0/);
  assert.match(row, /background:\s*transparent/);
  assert.match(row, /display:\s*block/);
  assert.match(row, /width:\s*100%/);
  assert.match(row, /box-sizing:\s*border-box/);
  assert.match(adjacent, /margin-top:\s*8px/);
  assert.match(hover, /background:\s*var\(--a-soft\)/);
  assert.match(focus, /outline:\s*2px solid var\(--a2\)/);
  assert.match(popover, /width:\s*min\(420px,\s*calc\(100vw - 24px\)\)/);
  assert.match(popover, /max-height:\s*min\(66vh,\s*560px\)/);
  assert.match(popover, /overflow:\s*auto/);
  assert.match(popover, /background:\s*var\(--panel\)/);
  assert.ok(actions, 'popover and rich-card actions must share one style block');
  assert.match(actions[1], /border:\s*1px solid var\(--line\)/);
  assert.match(actions[1], /background:\s*var\(--panel2\)/);
  assert.match(tabs, /position:\s*sticky/);
  assert.match(tabs, /top:\s*0/);
  assert.match(tabs, /z-index:\s*1/);
  assert.match(list, /display:\s*flex/);
  assert.match(list, /gap:\s*10px/);
  assert.match(card, /background:\s*transparent/);
  assert.match(card, /border:\s*0/);
  assert.match(card, /box-shadow:\s*none/);
  assert.ok(wordPopup, 'expected a contained mobile word popup');
  assert.match(wordPopup[1], /max-width:\s*calc\(100vw - 24px\)/);
  assert.match(wordPopup[1], /overflow-x:\s*hidden/);
  assert.doesNotMatch(css, /\.word-pop\s*\{/);
  assert.doesNotMatch(css, /refactor\.css/);
});

test('modal overlay stacks above every study-page floating layer', () => {
  const css = fs.readFileSync(path.join(root, 'css/app.css'), 'utf8');
  const vocabCss = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const velCss = fs.readFileSync(path.join(root, 'css/vel-unified.css'), 'utf8');
  const z = (block) => Number((block.match(/z-index:\s*(\d+)/) || [])[1]);
  const pop = z(declarationBlock(css, '.pop,.modal'));
  const modal = z(declarationBlock(css, '#modal'));
  const layers = {
    hlPop: z(declarationBlock(css, '.hl-pop')),
    vocabRail: z(declarationBlock(vocabCss, '#view-study #vocab-rail')),
    railHint: z(declarationBlock(velCss, '#view-study .study-rail .rail-btn::after')),
    toast: z(declarationBlock(css, '.toast')),
  };
  assert.ok(modal > pop, `modal ${modal} must stack above the word popup .pop ${pop}`);
  assert.ok(modal > layers.hlPop, `modal ${modal} must stack above .hl-pop ${layers.hlPop}`);
  assert.ok(modal > layers.vocabRail, `modal ${modal} must stack above #vocab-rail ${layers.vocabRail}`);
  assert.ok(layers.toast > modal, `toast ${layers.toast} must stay above modal ${modal}`);
  assert.match(vocabCss, /#vocab-rail\.modal-muted[^}]*z-index:\s*1\s*!important/,
    'screen vocab must drop below the overlay while any modal is open');
});

test('actual word popup exposes modal dialog semantics with an accessible name', () => {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
  const popup = html.match(/<div id="word-pop"[^>]*>/);

  assert.ok(popup, 'expected the actual word popup');
  assert.match(popup[0], /role="dialog"/);
  assert.match(popup[0], /aria-modal="true"/);
  assert.match(popup[0], /aria-label="[^"]+"/);
});

test('actual word popup keeps its close control outside a viewport-bounded scroller', () => {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const narrow = css.match(/@media\s*\(max-width:\s*600px\)\s*\{([\s\S]*?)\n\}/);

  assert.match(html, /<div id="word-pop" class="pop"[^>]*>\s*<div class="pop-card">\s*<button id="word-pop-close" class="pop-x">×<\/button>\s*<div id="word-pop-body"><\/div>\s*<\/div>\s*<\/div>/);
  const card = declarationBlock(css, '#word-pop .pop-card');
  const close = declarationBlock(css, '#word-pop .pop-x');
  const body = declarationBlock(css, '#word-pop-body');
  assert.match(card, /max-height:\s*min\(\d+(?:vh|dvh),\s*\d+px\)/);
  assert.match(card, /display:\s*flex/);
  assert.match(card, /flex-direction:\s*column/);
  assert.match(card, /overflow:\s*hidden/);
  assert.match(close, /flex:\s*0 0 auto/);
  assert.match(close, /position:\s*static/);
  assert.match(body, /min-height:\s*0/);
  assert.match(body, /overflow-y:\s*auto/);
  assert.match(body, /overscroll-behavior:\s*contain/);
  assert.ok(narrow, 'expected a narrow-screen containment breakpoint');
  const narrowCard = narrow[1].match(/#word-pop \.pop-card\s*\{([^}]*)\}/);
  assert.ok(narrowCard, 'expected mobile constraints on the actual popup card');
  assert.match(narrowCard[1], /max-height:\s*min\(\d+(?:vh|dvh),\s*\d+px\)/);
});

test('hover popovers show full details and use a subtle footer close instead of a harsh top-left x', () => {
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const close = declarationBlock(css, '.hl-pop-close');
  const foot = declarationBlock(css, '.hl-pop-foot');

  assert.doesNotMatch(css, /\.hl-pop-preview\s+\.vw-meaning/);
  assert.doesNotMatch(css, /\.hl-pop-preview\s+\.vw-example/);
  assert.doesNotMatch(css, /\.hl-pop-back/, 'redundant back button style is removed');
  assert.match(close, /border:\s*0/);
  assert.match(close, /background:\s*transparent/);
  assert.match(close, /color:\s*var\(--tx3\)/);
  assert.match(foot, /display:\s*flex/);
  assert.match(foot, /justify-content:\s*space-between/);
});

test('primary vocabulary actions keep WCAG AA contrast in default and hover states', () => {
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const themeWarm = fs.readFileSync(path.join(root, 'css/theme-warm.css'), 'utf8');
  const study = fs.readFileSync(path.join(root, 'css/study.css'), 'utf8');
  const primary = css.match(/^\.vw-action\.primary\s*\{([^}]*)\}/m);
  const hover = css.match(/^\.vw-action\.primary:hover\s*\{([^}]*)\}/m);
  const midnightPrimary = css.match(/:root\[data-theme="midnight"\]\s+\.vw-action\.primary\s*\{([^}]*)\}/);
  const midnightHover = css.match(/:root\[data-theme="midnight"\]\s+\.vw-action\.primary:hover\s*\{([^}]*)\}/);

  assert.ok(primary && hover, 'expected default and hover styles for the primary action');
  assert.match(primary[1], /background:\s*var\(--a2\)/);
  assert.match(primary[1], /color:\s*#fff\s*;/i);
  assert.match(hover[1], /background:\s*var\(--a2\)/);
  assert.match(hover[1], /color:\s*#fff\s*;/i);

  const warm = declarationBlock(themeWarm, ':root:not([data-theme="paper"]):not([data-theme="midnight"])');
  const studyPaper = declarationBlock(study, ':root[data-theme="paper"]');
  const themePaper = declarationBlock(themeWarm, ':root[data-theme="paper"]');
  const midnight = declarationBlock(study, ':root[data-theme="midnight"]');
  const cases = [
    { name: 'warm', foreground: '#fff', background: hexToken(warm, '--a2'), expectedBackground: '#a85c10' },
    { name: 'study paper override', foreground: '#fff', background: hexToken(studyPaper, '--a2'), expectedBackground: '#b45309' },
    { name: 'theme paper', foreground: '#fff', background: hexToken(themePaper, '--a2'), expectedBackground: '#244b40' },
    {
      name: 'midnight',
      foreground: hexToken(midnight, '--bg'),
      background: hexToken(midnight, '--a2'),
      expectedForeground: '#06090f',
      expectedBackground: '#ffc857',
    },
  ];

  for (const scenario of cases) {
    if (scenario.expectedForeground) {
      assert.equal(scenario.foreground, scenario.expectedForeground);
    }
    assert.equal(scenario.background, scenario.expectedBackground);
    const ratio = contrastRatio(scenario.foreground, scenario.background);
    assert.ok(ratio >= 4.5, `${scenario.name} contrast ${ratio.toFixed(2)} must be at least 4.5`);
  }

  assert.ok(midnightPrimary && midnightHover, 'expected midnight overrides for default and hover primary actions');
  assert.match(midnightPrimary[1], /background:\s*var\(--a2\)/);
  assert.match(midnightPrimary[1], /color:\s*var\(--bg\)/);
  assert.match(midnightHover[1], /background:\s*var\(--a2\)/);
  assert.match(midnightHover[1], /color:\s*var\(--bg\)/);
});

test('dock styling uses shared theme tokens and no external resources', () => {
  const css = fs.readFileSync(path.join(root, 'css/source-dock.css'), 'utf8');
  const unified = fs.readFileSync(path.join(root, 'css/vel-unified.css'), 'utf8');

  assert.match(css, /--lp-page-bg:\s*var\(--bg\)/);
  assert.match(css, /--lp-panel-bg:\s*var\(--panel\)/);
  assert.match(css, /--lp-accent:\s*var\(--a\)/);
  assert.match(css, /#view-study \.learn-control-dock\s*\{[^}]*\bborder:\s*1px solid var\(--lp-border\);/);
  assert.match(css, /#view-study \.learn-control-dock\s*\{[^}]*\bborder-radius:\s*20px;/);
  assert.match(css, /#view-study \.learn-control-dock\s*\{[^}]*\bbox-shadow:\s*var\(--lp-shadow-sm\);/);
  assert.doesNotMatch(css + unified, /https?:\/\//);
});

test('source-faithful subtitles use one card layer with bottom metadata and unobtrusive contained actions', () => {
  const files = ['app.css', 'study.css', 'theme-warm.css', 'vel-unified.css', 'vocab-ui.css'];
  const loadedCss = files.map((file) => fs.readFileSync(path.join(root, 'css', file), 'utf8')).join('\n');
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const card = declarationBlock(css, '#view-study .seg-list .seg');
  const body = declarationBlock(css, '#view-study .seg-list .seg-body');
  const meta = declarationBlock(css, '#view-study .seg-list .seg-meta');
  const actions = declarationBlock(css, '#view-study .seg-list .seg-actions');
  const actionButton = declarationBlock(css, '#view-study .seg-list .seg-actions button');
  const chapter = declarationBlock(css, '#view-study .seg-list .seg-chapter');
  const narrow = css.match(/@media\s*\(max-width:\s*600px\)\s*\{([\s\S]*?)\n\}/);

  assert.doesNotMatch(loadedCss, /\.seg-side|\.seg-play|\.seg-t\b/);
  assert.doesNotMatch(loadedCss, /\.seg-paragraph/);
  assert.match(card, /display:\s*block/);
  assert.match(card, /width:\s*100%/);
  assert.match(card, /max-width:\s*100%/);
  assert.match(card, /min-width:\s*0/);
  assert.match(card, /flex:\s*0 0 auto/);
  assert.match(card, /background:\s*var\(--panel2\)/);
  assert.match(card, /border:\s*1px solid var\(--line\)/);
  assert.match(card, /transform:\s*none/);
  assert.match(body, /min-width:\s*0/);
  assert.match(body, /overflow-wrap:\s*anywhere/);
  assert.match(meta, /display:\s*flex/);
  assert.match(meta, /flex-wrap:\s*wrap/);
  assert.match(meta, /margin-top:\s*8px/);
  assert.match(actions, /opacity:\s*0/);
  assert.match(actions, /pointer-events:\s*none/);
  assert.match(css, /#view-study \.seg-list \.seg:hover \.seg-actions,\s*#view-study \.seg-list \.seg:focus-within \.seg-actions,\s*#view-study \.seg-list \.seg\.active \.seg-actions\s*\{[^}]*opacity:\s*1;[^}]*pointer-events:\s*auto/);
  assert.match(actionButton, /display:\s*inline-grid/);
  assert.match(actionButton, /width:\s*26px/);
  assert.match(actionButton, /height:\s*26px/);
  assert.match(actionButton, /padding:\s*0/);
  assert.match(actionButton, /background:\s*transparent/);
  assert.match(chapter, /display:\s*flex/);
  assert.match(chapter, /flex-direction:\s*column/);
  assert.match(chapter, /gap:\s*inherit/);
  assert.match(chapter, /margin-top:\s*18px/);
  assert.match(chapter, /border-top:\s*1px solid var\(--line\)/);
  assert.match(css, /\.seg-chapter-head\s*\{/);
  assert.doesNotMatch(css, /\.cue-paragraph/);
  assert.ok(narrow, 'expected narrow subtitle containment rules');
  assert.match(narrow[1], /#view-study \.seg-list \.seg\s*\{/);
  assert.match(narrow[1], /#view-study \.seg-list \.seg-body\s*\{/);
  assert.doesNotMatch(css, /https?:\/\//);
});

test('long phrase and grammar labels wrap inside subtitle cards', () => {
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const tags = declarationBlock(css, '#view-study .seg-list .seg-tags');
  const tag = declarationBlock(css, '#view-study .seg-list .seg-tag');

  assert.match(tags, /min-width:\s*0/);
  assert.match(tag, /max-width:\s*100%/);
  assert.match(tag, /white-space:\s*normal/);
  assert.match(tag, /overflow-wrap:\s*anywhere/);
});

test('narrow study topbar gives actions a full-width scrollable second row', () => {
  const css = fs.readFileSync(path.join(root, 'css/vel-unified.css'), 'utf8');
  const narrow = css.match(/@media\s*\(max-width:\s*860px\)\s*\{([\s\S]*?)\n\}/);
  assert.ok(narrow, 'expected an 860px study layout breakpoint');

  const topbar = narrow[1].match(/#view-study \.study-head\.study-topbar\s*\{([^}]*)\}/);
  const transcript = narrow[1].match(/#view-study \.seg-list\s*\{([^}]*)\}/);
  const actions = narrow[1].match(/#view-study \.study-topbar \.sh-actions\s*\{([^}]*)\}/);
  const scroller = narrow[1].match(/\.sh-actions:not\(:has\(\.top-more\[open\]\)\)\s*\{([^}]*)\}/);
  const popup = narrow[1].match(/\.top-more\[open\] \.top-more-panel\s*\{([^}]*)\}/);
  assert.ok(topbar && transcript && actions && scroller && popup, 'expected wrapped topbar, contained transcript, scroller, and open popup rules');

  assert.match(transcript[1], /min-height:\s*0/);
  assert.match(topbar[1], /height:\s*auto/);
  assert.match(topbar[1], /min-height:\s*\d+px/);
  assert.match(topbar[1], /flex-wrap:\s*wrap/);
  assert.match(actions[1], /flex:\s*0 0 100%/);
  assert.match(actions[1], /width:\s*100%/);
  assert.match(actions[1], /flex-wrap:\s*nowrap/);
  assert.match(scroller[1], /overflow-x:\s*auto/);
  assert.match(scroller[1], /scrollbar-width:\s*none/);
  assert.match(scroller[1], /-webkit-mask-image:\s*linear-gradient/);
  assert.match(scroller[1], /mask-image:\s*linear-gradient/);
  assert.match(popup[1], /position:\s*fixed/);
  assert.match(popup[1], /right:\s*12px/);
  assert.match(popup[1], /max-width:\s*calc\(100vw - 24px\)/);
});

test('tablet band keeps the stage near 16:9 and stops hiding dock controls', () => {
  const css = fs.readFileSync(path.join(root, 'css/vel-unified.css'), 'utf8');
  const dock = fs.readFileSync(path.join(root, 'css/source-dock.css'), 'utf8');
  const tablet = css.match(/@media\s*\(max-width:\s*1100px\)\s*\{([\s\S]*?)\n\}/);
  const narrow = css.match(/@media\s*\(max-width:\s*960px\)\s*\{([\s\S]*?)\n\}/);
  const phone = (css.match(/@media\s*\(max-width:\s*640px\)\s*\{([\s\S]*?)\n\}/g) || [])
    .map((block) => block.match(/@media\s*\(max-width:\s*640px\)\s*\{([\s\S]*?)\n\}/))
    .find((block) => block && /#view-study \.study-rail/.test(block[1]));
  const dockTablet = dock.match(/@media\s*\(max-width:1039px\)\s*\{([\s\S]*?)\n\}/);
  assert.ok(tablet && narrow && phone && dockTablet, 'expected 1039/960/640 and dock 1039 breakpoints');

  const stage = tablet[1].match(/#view-study \.col-player \.study-stage\s*\{([^}]*)\}/);
  const capped = narrow[1].match(/#view-study \.col-player \.study-stage\s*\{([^}]*)\}/);
  const rows = narrow[1].match(/#view-study \.study-split\s*\{([^}]*)\}/);
  const actions = phone[1].match(/#view-study \.study-topbar \.sh-actions,\s*#view-study \.study-topbar \.sh-actions:not\(:has\(\.top-more\[open\]\)\)\s*\{([^}]*)\}/);
  const groups = dockTablet[1].match(/\.learn-control-dock__group:not\(\.learn-control-dock__group--center\)\s*\{([^}]*)\}/);
  assert.ok(stage && capped && rows && actions && groups, 'expected stage, row, actions and dock group rules');

  assert.match(stage[1], /aspect-ratio:\s*16 \/ 9/);
  assert.match(capped[1], /aspect-ratio:\s*16 \/ 9/);
  assert.match(capped[1], /width:\s*min\(100%, calc\(32vh \* 16 \/ 9\)\)/);
  assert.match(rows[1], /grid-template-rows:\s*auto minmax\(0, 1fr\)/);
  assert.match(actions[1], /flex-wrap:\s*wrap/);
  assert.match(actions[1], /overflow:\s*visible/);
  assert.match(actions[1], /mask-image:\s*none/);
  assert.match(groups[1], /flex-wrap:\s*wrap/);
  assert.match(groups[1], /overflow:\s*visible/);
  assert.doesNotMatch(groups[1], /overflow-x:\s*auto/);
});

test('study accent text on soft backgrounds stays at 4.5:1', () => {
  const css = fs.readFileSync(path.join(root, 'css/theme-warm.css'), 'utf8');
  const scope = css.match(/#view-study\s*\{([^}]*)\}/);
  assert.ok(scope, 'expected the #view-study warm token scope');
  const accent = hexToken(scope[1], '--a2');
  const soft = hexToken(scope[1], '--a-soft');
  assert.ok(contrastRatio(accent, soft) >= 4.5,
    `--a2 ${accent} on --a-soft ${soft} must reach 4.5:1`);
});

test('screen vocabulary follows the source site translucent overlay with no heavy blur', () => {
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');
  const rail = declarationBlock(css, '#view-study #vocab-rail');
  const row = declarationBlock(css, '#view-study #vocab-rail .vocab-row');
  const hover = declarationBlock(css, '#view-study #vocab-rail .vocab-row:hover');
  const title = declarationBlock(css, '#view-study #vocab-rail .vw-title');
  const meaning = declarationBlock(css, '#view-study #vocab-rail .vw-m');

  assert.match(rail, /background:\s*#0000004d/);
  assert.doesNotMatch(rail, /backdrop-filter/);
  assert.match(rail, /border:\s*1px solid rgba\(255,\s*255,\s*255,\s*\.07\)/);
  assert.match(rail, /border-radius:\s*12px/);
  assert.match(rail, /box-shadow:\s*0 8px 20px rgba\(0,\s*0,\s*0,\s*\.1\)/);
  assert.match(row, /background:\s*#0f172a2e/);
  assert.match(row, /color:\s*#fff/);
  assert.match(hover, /background:\s*#0f172a47/);
  assert.match(title, /color:\s*#fff/);
  assert.match(title, /text-shadow:\s*0 1px 3px rgba\(0,\s*0,\s*0,\s*\.38\)/);
  assert.match(meaning, /color:\s*#e2e8f0b8/);
});

test('study chrome removes the redundant video meta block and the unexplained subtitle dashed line', () => {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
  const files = ['app.css', 'study.css', 'theme-warm.css', 'vel-unified.css', 'vocab-ui.css'];
  const loadedCss = files.map((file) => fs.readFileSync(path.join(root, 'css', file), 'utf8')).join('\n');

  assert.doesNotMatch(html, /player-card-head|pch-kind/);
  assert.match(html, /id="study-media-meta"/);
  assert.doesNotMatch(loadedCss, /\.seg-en\.gr-line/);
});

test('left rail is a quiet icon toolbar with tooltips instead of a cramped boxed card', () => {
  const css = fs.readFileSync(path.join(root, 'css/vel-unified.css'), 'utf8');
  const rail = declarationBlock(css, '#view-study .study-rail');
  const button = declarationBlock(css, '#view-study .study-rail .rail-btn');
  const label = css.match(/#view-study \.study-rail \.rail-btn > span:not\(\.rail-ic\)\s*\{([^}]*)\}/);
  const tooltip = css.match(/#view-study \.study-rail \.rail-btn::after\s*\{([^}]*)\}/);

  assert.match(rail, /background:\s*transparent/);
  assert.match(rail, /border:\s*0/);
  assert.match(rail, /box-shadow:\s*none/);
  assert.match(button, /width:\s*44px/);
  assert.match(button, /height:\s*44px/);
  assert.match(button, /border-radius:\s*14px/);
  assert.ok(label, 'expected rail text labels to be hidden in favor of icons');
  assert.match(label[1], /display:\s*none/);
  assert.ok(tooltip, 'expected rail tooltips from data-label');
  assert.match(tooltip[1], /content:\s*attr\(data-label\)/);
});

test('language points share one sidebar entry and use a compact card list without horizontal scrollbars', () => {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
  const css = fs.readFileSync(path.join(root, 'css/vocab-ui.css'), 'utf8');

  assert.deepEqual(html.match(/data-drawer="[^"]+"/g) || [], [
    'data-drawer="words"', 'data-drawer="notes"', 'data-drawer="vocab"', 'data-drawer="catalog"',
  ]);
  assert.match(html, /data-drawer="words"[^>]*data-label="语言点"/);
  assert.match(css, /#view-study \.study-drawer\[data-kind="words"\]:not\(\[hidden\]\)/);

  const rail = declarationBlock(css, '#view-study .study-rail');
  assert.match(rail, /flex-direction:\s*column/);
  assert.match(rail, /overflow:\s*visible/);

  const tabs = declarationBlock(css, '#view-study .study-drawer\[data-kind="words"\] \.vocab-tabs');
  assert.match(tabs, /display:\s*grid/);
  assert.match(tabs, /grid-template-columns:\s*repeat\(4,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(tabs, /overflow:\s*visible/);

  const row = declarationBlock(css, '#view-study .vocab-list-row');
  assert.match(row, /display:\s*flex/);
  assert.match(row, /border:\s*1px solid var\(--line\)/);

  const opener = declarationBlock(css, '#view-study .vocab-row-open');
  assert.match(opener, /appearance:\s*none/);
  assert.match(opener, /border:\s*0/);
  assert.match(opener, /background:\s*transparent/);
});
