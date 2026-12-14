# VEL Style Unification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Unify the homepage, unit list, and study page into a high-fidelity VEL-style interface with shared local tokens, compact lists, a custom dropdown, and no duplicated media title.

**Architecture:** Keep the existing vanilla HTML/CSS/JS application and business logic. Add one small custom-select enhancement that uses the existing `<select>` elements as the data source, then load one final local stylesheet that aligns all pages to the existing warm VEL token set. Remove the later white SaaS override so the source-style study layout is no longer contradicted.

**Tech Stack:** Vanilla JavaScript, CSS custom properties, Node built-in test runner, existing Python static server.

---

## File Structure

- `lingua-web/index.html`: load the new local select stylesheet/script, remove the conflicting SaaS stylesheet, mark the three selects for enhancement, remove the duplicate player title node.
- `lingua-web/js/select-ui.js`: accessible custom dropdown enhancement, keyboard interaction, dynamic option synchronization.
- `lingua-web/css/select-ui.css`: warm-themed dropdown trigger, popup, option states, viewport-aware placement.
- `lingua-web/js/app.js`: synchronize the custom dropdown after dynamic option/value changes; stop writing the removed player title.
- `lingua-web/css/source-dock.css`: map dock tokens to the shared warm theme instead of hard-coded white/SaaS colors.
- `lingua-web/css/vel-unified.css`: final shared styling for the top bar, homepage, unit list, study page, and local-only resource guarantees.
- `lingua-web/tests/select-ui.test.js`: option mapping and keyboard index tests.
- `lingua-web/tests/style-unification.test.js`: static regression checks for local assets, custom selects, removed override, and removed duplicate title.

## Session Constraints

- Do not access VEL or add external fonts, images, scripts, or network requests.
- Do not create Git commits unless the user explicitly asks.
- Preserve playback, sync, caching, routing, drawer, and practice-mode behavior.

---

### Task 1: Add Failing Regression Tests

**Files:**
- Create: `lingua-web/tests/select-ui.test.js`
- Create: `lingua-web/tests/style-unification.test.js`

- [ ] **Step 1: Write the custom-select model tests**

```js
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function loadSelectUI() {
  const context = {
    console,
    document: {
      querySelectorAll() { return []; },
      addEventListener() {},
    },
    addEventListener() {},
    Event: function Event(type, options) {
      this.type = type;
      this.bubbles = !!(options && options.bubbles);
    },
    MutationObserver: function MutationObserver() {
      this.observe = function () {};
    },
  };
  context.window = context;
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, '../js/select-ui.js'), 'utf8'),
    context,
  );
  return context.LSelect;
}

test('custom select maps native options without losing value or disabled state', () => {
  const LSelect = loadSelectUI();
  const select = {
    options: [
      { value: 'cbe', textContent: 'Coffee Break English', disabled: false },
      { value: 'sample', textContent: 'Sample', disabled: true },
    ],
  };

  assert.deepEqual(JSON.parse(JSON.stringify(LSelect.optionItems(select))), [
    { index: 0, value: 'cbe', label: 'Coffee Break English', disabled: false },
    { index: 1, value: 'sample', label: 'Sample', disabled: true },
  ]);
});

test('custom select keyboard model wraps arrows and supports home/end', () => {
  const LSelect = loadSelectUI();

  assert.equal(LSelect.moveActive(-1, 'ArrowDown', 3), 0);
  assert.equal(LSelect.moveActive(2, 'ArrowDown', 3), 0);
  assert.equal(LSelect.moveActive(0, 'ArrowUp', 3), 2);
  assert.equal(LSelect.moveActive(1, 'Home', 3), 0);
  assert.equal(LSelect.moveActive(1, 'End', 3), 2);
  assert.equal(LSelect.moveActive(1, 'Enter', 3), 1);
  assert.equal(LSelect.moveActive(-1, 'ArrowDown', 0), -1);
});
```

- [ ] **Step 2: Write the style and markup regression tests**

```js
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const root = path.join(__dirname, '..');

test('index loads local unified styles and enhances exactly three selects', () => {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');

  assert.match(html, /css\/select-ui\.css/);
  assert.match(html, /css\/vel-unified\.css/);
  assert.match(html, /js\/select-ui\.js/);
  assert.doesNotMatch(html, /css\/refactor\.css/);
  assert.equal((html.match(/data-select-ui/g) || []).length, 3);
  assert.doesNotMatch(html, /id="pch-title"/);
});

test('dock styling uses shared theme tokens and no external resources', () => {
  const css = fs.readFileSync(path.join(root, 'css/source-dock.css'), 'utf8');
  const unified = fs.readFileSync(path.join(root, 'css/vel-unified.css'), 'utf8');

  assert.match(css, /--lp-page-bg:\s*var\(--bg\)/);
  assert.match(css, /--lp-panel-bg:\s*var\(--panel\)/);
  assert.match(css, /--lp-accent:\s*var\(--a\)/);
  assert.doesNotMatch(css + unified, /https?:\/\//);
});
```

- [ ] **Step 3: Run the new tests and verify they fail**

Run: `node --test lingua-web/tests/select-ui.test.js lingua-web/tests/style-unification.test.js`

Expected: FAIL because `js/select-ui.js`, `css/select-ui.css`, and `css/vel-unified.css` do not exist, and `index.html` still loads `refactor.css` and contains `pch-title`.

---

### Task 2: Implement the Custom Dropdown

**Files:**
- Create: `lingua-web/js/select-ui.js`
- Create: `lingua-web/css/select-ui.css`
- Modify: `lingua-web/index.html`
- Modify: `lingua-web/js/app.js`

- [ ] **Step 1: Create the custom-select component**

```js
(function () {
  'use strict';

  var states = new WeakMap();
  var openState = null;
  var idSeed = 0;

  function optionItems(select) {
    return Array.from(select.options || []).map(function (option, index) {
      return {
        index: index,
        value: option.value,
        label: option.textContent || option.label || '',
        disabled: !!option.disabled,
      };
    });
  }

  function moveActive(index, key, count) {
    if (!count) return -1;
    if (key === 'ArrowDown') return index < 0 ? 0 : (index + 1) % count;
    if (key === 'ArrowUp') return index < 0 ? count - 1 : (index - 1 + count) % count;
    if (key === 'Home') return 0;
    if (key === 'End') return count - 1;
    return index;
  }

  function makeElement(tag, className, text) {
    var element = document.createElement(tag);
    element.className = className;
    if (text != null) element.textContent = text;
    return element;
  }

  function selectedIndex(state) {
    var index = state.items.findIndex(function (item) {
      return item.value === state.select.value;
    });
    return index >= 0 ? index : state.select.selectedIndex;
  }

  function firstEnabled(state, step) {
    var count = state.items.length;
    if (!count) return -1;
    var start = step > 0 ? 0 : count - 1;
    for (var i = 0; i < count; i++) {
      var index = (start + step * i + count) % count;
      if (!state.items[index].disabled) return index;
    }
    return -1;
  }

  function setActive(state, index) {
    state.activeIndex = index;
    var activeId = 'false';
    Array.from(state.menu.children).forEach(function (option, optionIndex) {
      var active = optionIndex === index;
      option.classList.toggle('is-active', active);
      if (active) activeId = option.id;
    });
    state.button.setAttribute('aria-activedescendant', activeId);
  }

  function positionMenu(state) {
    var rect = state.button.getBoundingClientRect();
    var below = window.innerHeight - rect.bottom;
    var above = rect.top;
    state.menu.classList.toggle(
      'select-ui__menu--up',
      below < 260 && above > below,
    );
  }

  function close(state) {
    if (!state) return;
    state.menu.hidden = true;
    state.button.setAttribute('aria-expanded', 'false');
    state.button.removeAttribute('aria-activedescendant');
    state.wrapper.classList.remove('is-open');
    if (openState === state) openState = null;
  }

  function open(state) {
    if (state.button.disabled) return;
    if (openState && openState !== state) close(openState);
    openState = state;
    state.menu.hidden = false;
    state.button.setAttribute('aria-expanded', 'true');
    state.wrapper.classList.add('is-open');
    var index = selectedIndex(state);
    if (index < 0 || state.items[index].disabled) index = firstEnabled(state, 1);
    setActive(state, index);
    window.requestAnimationFrame(function () { positionMenu(state); });
  }

  function choose(state, index) {
    var item = state.items[index];
    if (!item || item.disabled) return;
    state.select.value = item.value;
    state.select.dispatchEvent(new Event('change', { bubbles: true }));
    close(state);
    state.button.focus();
  }

  function sync(select) {
    var state = states.get(select);
    if (!state) return;
    state.items = optionItems(select);
    var index = selectedIndex(state);
    var item = state.items[index];
    state.button.textContent = item ? item.label : '请选择';
    state.button.disabled = !!select.disabled;
    state.wrapper.hidden = !!select.hidden || select.style.display === 'none';
    state.menu.innerHTML = '';
    state.items.forEach(function (option) {
      var row = makeElement('div', 'select-ui__option', option.label);
      row.id = state.button.id + '-option-' + option.index;
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', option.index === index ? 'true' : 'false');
      row.classList.toggle('is-selected', option.index === index);
      row.classList.toggle('is-disabled', option.disabled);
      if (option.disabled) row.setAttribute('aria-disabled', 'true');
      state.menu.appendChild(row);
    });
    state.activeIndex = index;
  }

  function enhance(select) {
    if (states.has(select)) return states.get(select);

    var wrapper = makeElement('div', 'select-ui');
    select.parentNode.insertBefore(wrapper, select);
    wrapper.appendChild(select);
    select.classList.add('select-ui__native');
    select.tabIndex = -1;
    select.setAttribute('aria-hidden', 'true');

    var button = makeElement('button', 'select-ui__trigger');
    button.type = 'button';
    button.id = 'select-ui-' + (++idSeed);
    button.setAttribute('role', 'combobox');
    button.setAttribute('aria-haspopup', 'listbox');
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-controls', button.id + '-listbox');
    if (select.getAttribute('aria-label')) button.setAttribute('aria-label', select.getAttribute('aria-label'));
    else if (select.title) button.setAttribute('aria-label', select.title);

    var chevron = makeElement('span', 'select-ui__chevron', '⌄');
    chevron.setAttribute('aria-hidden', 'true');

    var menu = makeElement('div', 'select-ui__menu');
    menu.id = button.id + '-listbox';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;

    wrapper.appendChild(button);
    button.appendChild(chevron);
    wrapper.appendChild(menu);

    var state = {
      select: select,
      wrapper: wrapper,
      button: button,
      menu: menu,
      items: [],
      activeIndex: -1,
    };
    states.set(select, state);

    button.addEventListener('click', function () {
      if (state.menu.hidden) open(state);
      else close(state);
    });

    button.addEventListener('keydown', function (event) {
      var key = event.key;
      if (key === 'ArrowDown' || key === 'ArrowUp') {
        event.preventDefault();
        if (state.menu.hidden) open(state);
        var step = key === 'ArrowDown' ? 1 : -1;
        var next = state.activeIndex;
        for (var i = 0; i < state.items.length; i++) {
          next = moveActive(next, key, state.items.length);
          if (next >= 0 && !state.items[next].disabled) break;
        }
        setActive(state, next);
      } else if (key === 'Home' || key === 'End') {
        event.preventDefault();
        if (state.menu.hidden) open(state);
        var edge = key === 'Home' ? firstEnabled(state, 1) : firstEnabled(state, -1);
        setActive(state, edge);
      } else if (key === 'Enter' || key === ' ') {
        event.preventDefault();
        if (state.menu.hidden) open(state);
        else choose(state, state.activeIndex);
      } else if (key === 'Escape') {
        event.preventDefault();
        close(state);
      } else if (key === 'Tab') {
        close(state);
      }
    });

    menu.addEventListener('click', function (event) {
      var row = event.target.closest('[role="option"]');
      if (!row) return;
      choose(state, Number(row.id.replace(button.id + '-option-', '')));
    });

    select.addEventListener('change', function () { sync(select); });

    var observer = new MutationObserver(function () { sync(select); });
    observer.observe(select, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['disabled', 'style', 'hidden'],
    });

    sync(select);
    return state;
  }

  function init(root) {
    var scope = root || document;
    scope.querySelectorAll('select[data-select-ui]').forEach(function (select) {
      enhance(select);
    });
  }

  document.addEventListener('click', function (event) {
    if (openState && !openState.wrapper.contains(event.target)) close(openState);
  });

  window.addEventListener('resize', function () {
    if (openState) positionMenu(openState);
  });

  window.LSelect = {
    init: init,
    sync: function (select) {
      if (!select) return;
      if (!states.has(select)) enhance(select);
      else sync(select);
    },
    syncAll: init,
    optionItems: optionItems,
    moveActive: moveActive,
  };

  init();
})();
```

- [ ] **Step 2: Create the dropdown stylesheet**

```css
.select-ui {
  position: relative;
  display: inline-flex;
  min-width: 0;
  max-width: 100%;
  vertical-align: middle;
  font-family: inherit;
}

.select-ui[hidden] { display: none !important; }

.select-ui__native {
  position: absolute !important;
  inset: 0;
  width: 100% !important;
  height: 100% !important;
  margin: 0 !important;
  padding: 0 !important;
  border: 0 !important;
  opacity: 0 !important;
  pointer-events: none !important;
  display: block !important;
}

.select-ui__trigger {
  appearance: none;
  width: 100%;
  min-height: 40px;
  padding: 8px 38px 8px 14px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--panel);
  color: var(--tx);
  box-shadow: var(--sh-sm);
  font: inherit;
  font-size: 13px;
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
  transition: border-color .18s ease, background .18s ease, box-shadow .18s ease;
}

.select-ui__trigger:hover {
  border-color: var(--a-line);
  background: var(--a-soft);
}

.select-ui__trigger:focus-visible {
  outline: 3px solid var(--a-soft);
  border-color: var(--a);
}

.select-ui__trigger:disabled {
  opacity: .45;
  cursor: not-allowed;
}

.select-ui__chevron {
  position: absolute;
  right: 15px;
  top: 50%;
  transform: translateY(-55%);
  color: var(--a2);
  font-size: 15px;
  line-height: 1;
  pointer-events: none;
  transition: transform .18s ease;
}

.select-ui.is-open .select-ui__chevron { transform: translateY(-45%) rotate(180deg); }

.select-ui__menu {
  position: absolute;
  left: 0;
  right: 0;
  top: calc(100% + 6px);
  z-index: 80;
  max-height: 248px;
  overflow-y: auto;
  padding: 6px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--panel);
  box-shadow: 0 16px 42px rgba(92, 64, 32, .18);
}

.select-ui__menu--up {
  top: auto;
  bottom: calc(100% + 6px);
}

.top-more-panel .select-ui { width: 100%; }

.select-ui__menu[hidden] { display: none !important; }

.select-ui__option {
  position: relative;
  padding: 9px 32px 9px 11px;
  border-radius: 11px;
  color: var(--tx2);
  font-size: 13px;
  line-height: 1.4;
  cursor: pointer;
}

.select-ui__option:hover,
.select-ui__option.is-active {
  background: var(--a-soft);
  color: var(--a2);
}

.select-ui__option.is-selected {
  color: var(--a2);
  font-weight: 650;
}

.select-ui__option.is-selected::after {
  content: '✓';
  position: absolute;
  right: 11px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--a2);
}

.select-ui__option.is-disabled {
  opacity: .4;
  cursor: not-allowed;
}

@media (max-width: 640px) {
  .select-ui__trigger { min-height: 38px; font-size: 12.5px; }
  .select-ui__menu { max-height: 220px; }
}
```

- [ ] **Step 3: Wire the component into the page**

In `lingua-web/index.html`:

1. Add after `css/theme-warm.css`:

```html
<link rel="stylesheet" href="css/select-ui.css">
```

2. Replace the `refactor.css` link with:

```html
<link rel="stylesheet" href="css/vel-unified.css">
```

3. Add `data-select-ui` to these three elements:

```html
<select id="units-course-sel" class="sel" data-select-ui aria-label="切换课程" title="切换课程"></select>
<select id="sub-sel" class="sel" data-select-ui aria-label="字幕轨"></select>
<select id="track-sel" class="sel" data-select-ui aria-label="媒体轨"></select>
```

4. Replace the player header contents with:

```html
<div class="player-card-head">
  <div class="pch-id"><span id="pch-kind" class="pch-kind">视频</span></div>
  <div id="pch-meta" class="pch-meta"></div>
</div>
```

5. Add before `js/core.js`:

```html
<script src="js/select-ui.js"></script>
```

- [ ] **Step 4: Synchronize dynamic selects in `app.js`**

After `updateCourseSwitcher()` sets `sel.innerHTML`, `sel.value`, and `sel.disabled`, add:

```js
if (window.LSelect) window.LSelect.sync(sel);
```

After `openUnit()` sets `#track-sel.innerHTML` and visibility, add:

```js
if (window.LSelect) window.LSelect.sync($('#track-sel'));
```

After `onMediaChange()` sets `#track-sel.value`, add:

```js
if (window.LSelect) window.LSelect.sync($('#track-sel'));
```

At the end of `renderSubSelect()`, after visibility is set, add:

```js
if (window.LSelect) window.LSelect.sync(sel);
```

In `renderStageMeta()`, remove the `titleEl` lookup and assignment:

```js
var kindEl = $('#pch-kind'), metaEl = $('#pch-meta');
if (kindEl) kindEl.textContent = isVideo ? '视频' : '音频';
```

- [ ] **Step 5: Run the custom-select tests**

Run: `node --test lingua-web/tests/select-ui.test.js`

Expected: PASS.

---

### Task 3: Unify the VEL Visual System

**Files:**
- Modify: `lingua-web/css/source-dock.css`
- Create: `lingua-web/css/vel-unified.css`

- [ ] **Step 1: Map dock tokens to the shared warm theme**

Replace the hard-coded `#view-study` token block at the top of `source-dock.css` with:

```css
#view-study {
  --lp-page-bg: var(--bg);
  --lp-panel-bg: var(--panel);
  --lp-panel-bg-soft: var(--panel);
  --lp-panel-bg-solid: var(--panel);
  --lp-panel-bg-soft-solid: var(--panel);
  --lp-text: var(--tx);
  --lp-text-secondary: var(--tx2);
  --lp-text-muted: var(--tx3);
  --lp-accent: var(--a);
  --lp-accent-strong: var(--a2);
  --lp-accent-soft: var(--a-soft);
  --lp-accent-contrast: #fff;
  --lp-border: var(--line);
  --lp-progress-track: var(--line2);
  --lp-progress-fill: var(--a);
  --lp-progress-ab-range: color-mix(in srgb, var(--warn) 16%, transparent);
  --lp-progress-ab-played: var(--warn);
  --lp-progress-ab-marker: var(--warn);
  --lp-shadow-sm: var(--sh-sm);
  --lp-success: var(--ok);
  --lp-warning: var(--a);
  --lp-danger: var(--warn);
  --lp-font-body: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif;
}
```

- [ ] **Step 2: Create the final shared stylesheet**

```css
/* Final local VEL alignment. Loaded after the base and study styles. */
body {
  background: var(--bg);
  color: var(--tx);
}

.topbar {
  height: 64px;
  padding: 0 22px;
  background: color-mix(in srgb, var(--bg) 88%, transparent);
  border-bottom-color: var(--line);
  box-shadow: 0 2px 14px rgba(92, 64, 32, .04);
}

.brand {
  font-size: 17px;
  letter-spacing: .01em;
}

.brand small {
  color: var(--tx3);
}

.top-nav {
  min-height: 34px;
  border-radius: 999px;
  padding-inline: 13px;
}

main {
  max-width: 1120px;
  padding: 28px 20px 120px;
}

.hero-min {
  padding: 18px 4px 24px;
  margin-bottom: 22px;
}

.hero-min h1 {
  font-size: clamp(23px, 2.4vw, 30px);
  line-height: 1.35;
  letter-spacing: -.02em;
}

.hero-min p {
  max-width: 760px;
  color: var(--tx2);
  font-size: 14px;
}

.tags span {
  border-radius: 999px;
  box-shadow: none;
}

.import-bar {
  align-items: center;
  margin-bottom: 24px;
}

.import-bar .btn {
  min-height: 40px;
  border-radius: 999px;
  padding-inline: 18px;
}

.sec-title {
  margin: 22px 4px 10px;
  color: var(--tx);
  font-size: 13px;
  letter-spacing: .02em;
}

.course-list {
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
}

.course-card {
  min-height: 78px;
  padding: 14px 16px;
  border-radius: 18px;
  box-shadow: var(--sh-sm);
}

.course-card:hover {
  transform: none;
  box-shadow: var(--sh);
}

.cc-title {
  font-size: 15px;
}

.cc-sub {
  color: var(--tx3);
}

.cc-actions {
  flex-direction: row;
  align-items: center;
  gap: 7px;
}

.cc-actions .btn {
  border-radius: 999px;
}

.badge {
  border-radius: 999px;
}

.sync-strip {
  border-radius: 16px;
}

.note-foot {
  color: var(--tx3);
}

.page-title {
  padding-inline: 4px;
}

.page-sub {
  padding-inline: 4px;
}

.units-toolbar {
  padding: 4px;
  margin-bottom: 14px;
}

.units-toolbar .select-ui {
  min-width: min(360px, 100%);
}

.unit-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  border: 0;
  border-radius: 0;
  overflow: visible;
}

.unit-row {
  margin: 0;
  padding: 13px 16px;
  border: 1px solid var(--line);
  border-radius: 16px;
  box-shadow: var(--sh-sm);
}

.unit-row:hover {
  transform: none;
  box-shadow: var(--sh);
}

.ur-no {
  width: 34px;
  height: 34px;
  display: inline-grid;
  place-items: center;
  border-radius: 50%;
  background: var(--panel2);
  color: var(--a2);
}

.ur-btn {
  border-radius: 50%;
}

#view-study {
  background: var(--bg);
  color: var(--tx);
}

#view-study .study-rail {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 20px;
  box-shadow: var(--sh-sm);
}

#view-study .rail-btn {
  color: var(--tx3);
}

#view-study .rail-btn.on,
#view-study .rail-btn:hover {
  color: var(--a2);
  background: var(--a-soft);
}

#view-study .player-card,
#view-study .col-transcript {
  background: var(--panel);
  border-color: var(--line);
  box-shadow: var(--sh);
}

#view-study .player-card-head {
  flex-basis: 32px;
  min-height: 32px;
}

#view-study .pch-id {
  flex: 0 0 auto;
}

#view-study .pch-meta {
  color: var(--tx3);
}

#view-study .cue-card {
  background: var(--panel2);
  border-color: var(--line);
}

#view-study .seg-list .seg {
  background: var(--panel2);
  border-color: var(--line);
}

#view-study .seg-list .seg:hover {
  background: #fffcf6;
  border-color: var(--a-line);
}

#view-study .seg-list .seg.active {
  background: var(--a-soft);
  border-color: var(--a);
}

#view-study .learn-control-dock {
  border-color: var(--line);
  background: color-mix(in srgb, var(--panel) 94%, var(--bg));
}

#view-study .study-drawer {
  background: var(--panel);
  border-color: var(--line);
}

#view-study #vocab-rail {
  position: absolute;
  top: 50%;
  right: clamp(10px, 3.2%, 28px);
  z-index: 40;
  width: min(244px, 36%);
  max-height: 72%;
  overflow: auto;
  transform: translateY(-50%);
  background: rgba(255, 250, 243, .94);
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow: var(--sh);
}

#view-study .vocab-row {
  color: var(--tx);
  border-radius: 10px;
}

#view-study .vocab-row:hover {
  background: var(--a-soft);
}

#view-study .vw-w,
#view-study .vw-h b { color: var(--a2); }
#view-study .vw-m,
#view-study .vw-n { color: var(--tx2); }

@media (max-width: 640px) {
  .topbar { height: 58px; padding-inline: 14px; }
  main { padding: 20px 12px 110px; }
  .course-card { align-items: flex-start; flex-wrap: wrap; }
  .cc-actions { width: 100%; justify-content: flex-end; }
  .units-toolbar .select-ui { min-width: 100%; }
  .unit-row { gap: 10px; padding: 12px; }
  .ur-meta { display: none; }
}
```

- [ ] **Step 3: Run the style regression tests**

Run: `node --test lingua-web/tests/style-unification.test.js`

Expected: PASS.

---

### Task 4: Full Automated and Browser Verification

**Files:**
- Test: `lingua-web/tests/*.test.js`
- Verify: `lingua-web/index.html`
- Verify: `http://langsync.local:31366/web`
- Verify: `http://langsync.local:31366/web/#/study/cbe/u001`

- [ ] **Step 1: Check JavaScript syntax**

Run:

```bash
node --check lingua-web/js/select-ui.js
node --check lingua-web/js/app.js
```

Expected: both commands exit 0 with no output.

- [ ] **Step 2: Run the complete frontend test suite**

Run: `node --test lingua-web/tests/*.test.js`

Expected: all tests pass.

- [ ] **Step 3: Verify the homepage in the browser**

Open `http://langsync.local:31366/web` and check:

- Warm cream background and compact course rows are visible.
- The course dropdown opens a styled popup, not a native browser menu.
- Hover, selected, keyboard focus, outside-click, and Esc states work.
- No horizontal overflow at 1440×900 or 390×844.

- [ ] **Step 4: Verify the unit list**

From the homepage open a course and check:

- Course switching uses the same custom dropdown.
- Unit rows use consistent rounded cards, number badges, hover and current states.
- Favorite, playlist, cache, and open actions still work.

- [ ] **Step 5: Verify the study page**

Open `http://langsync.local:31366/web/#/study/cbe/u001` and check:

- The media name appears only in the top title; the player header shows only type and playback metadata.
- Subtitle and media-track selectors use the custom dropdown when more than one option exists.
- The page uses the warm VEL palette rather than the white SaaS override.
- Subtitles scroll independently and the page itself does not scroll.
- Play/pause, previous/next, speed, subtitle mode, drawer, and practice modes still work.

- [ ] **Step 6: Verify local-only resources**

In the browser network panel, filter for new requests and confirm no VEL or other external resource is requested by the changed pages.

Expected: only existing local assets and existing application API requests appear.
