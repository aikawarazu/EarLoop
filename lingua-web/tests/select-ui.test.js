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

// Minimal DOM stand-in: key events reach a document listener so shortcut leakage is observable without a DOM framework.
function bootSelectUI(optionCount = 3) {
  const documentListeners = new Map();
  const documentKeys = [];

  function makeElement(tag) {
    const node = {
      tagName: tag.toUpperCase(),
      className: '',
      children: [],
      parentNode: null,
      style: {},
      attributes: {},
      listeners: {},
      scrollCalls: [],
      classList: {
        add(name) { node.className += (node.className ? ' ' : '') + name; },
        remove(name) {
          node.className = node.className.split(/\s+/).filter((item) => item !== name).join(' ');
        },
        toggle(name, force) {
          const names = new Set(node.className.split(/\s+/).filter(Boolean));
          const enabled = force === undefined ? !names.has(name) : !!force;
          if (enabled) names.add(name);
          else names.delete(name);
          node.className = Array.from(names).join(' ');
        },
      },
      appendChild(child) {
        if (child.parentNode) child.parentNode.removeChild(child);
        child.parentNode = node;
        node.children.push(child);
        return child;
      },
      insertBefore(child, before) {
        if (child.parentNode) child.parentNode.removeChild(child);
        child.parentNode = node;
        node.children.splice(node.children.indexOf(before), 0, child);
        return child;
      },
      removeChild(child) {
        node.children.splice(node.children.indexOf(child), 1);
        child.parentNode = null;
        return child;
      },
      setAttribute(name, value) { node.attributes[name] = String(value); },
      getAttribute(name) { return node.attributes[name] ?? null; },
      removeAttribute(name) { delete node.attributes[name]; },
      addEventListener(type, handler) {
        (node.listeners[type] ||= []).push(handler);
      },
      dispatchEvent(event) {
        event.target ||= node;
        (node.listeners[event.type] || []).forEach((handler) => handler(event));
        if (event.bubbles && !event.cancelBubble && node.parentNode) {
          node.parentNode.dispatchEvent(event);
        }
        return !event.defaultPrevented;
      },
      contains(target) {
        for (let current = target; current; current = current.parentNode) {
          if (current === node) return true;
        }
        return false;
      },
      focus() { node.focused = true; },
      getBoundingClientRect() { return { top: 100, bottom: 140, left: 0, right: 160 }; },
      scrollIntoView(options) { node.scrollCalls.push(options); },
    };
    Object.defineProperty(node, 'innerHTML', {
      set() { node.children.forEach((child) => { child.parentNode = null; }); node.children = []; },
    });
    return node;
  }

  const document = {
    createElement: makeElement,
    querySelectorAll() { return []; },
    addEventListener(type, handler) {
      const handlers = documentListeners.get(type) || [];
      handlers.push(handler);
      documentListeners.set(type, handlers);
    },
    dispatchEvent(event) {
      (documentListeners.get(event.type) || []).forEach((handler) => handler(event));
      return !event.defaultPrevented;
    },
  };
  document.addEventListener('keydown', (event) => documentKeys.push(event.key));

  const context = {
    console,
    document,
    innerHeight: 900,
    addEventListener() {},
    requestAnimationFrame(handler) { handler(); },
    Event: function Event(type, options = {}) {
      this.type = type;
      Object.assign(this, options);
      this.bubbles = !!options.bubbles;
      this.defaultPrevented = false;
      this.cancelBubble = false;
      this.preventDefault = () => { this.defaultPrevented = true; };
      this.stopPropagation = () => { this.cancelBubble = true; };
    },
    MutationObserver: function MutationObserver() { this.observe = function () {}; },
  };
  context.window = context;
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, '../js/select-ui.js'), 'utf8'),
    context,
  );

  const select = makeElement('select');
  select.options = Array.from({ length: optionCount }, (_, index) => ({
    value: `value-${index}`,
    textContent: `Option ${index}`,
    disabled: false,
  }));
  select.value = 'value-0';
  select.selectedIndex = 0;
  const container = makeElement('div');
  container.parentNode = document;
  container.appendChild(select);
  context.LSelect.sync(select);
  const wrapper = container.children[0];
  return {
    select,
    button: wrapper.children[1],
    menu: wrapper.children[2],
    documentKeys,
    keydown(key) {
      const event = new context.Event('keydown', { key, bubbles: true });
      this.button.dispatchEvent(event);
      return event;
    },
  };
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

test('choosing emits change only when the selected value differs', () => {
  const app = bootSelectUI();
  const changes = [];
  app.select.parentNode.addEventListener('change', (event) => changes.push(event));

  app.keydown('Enter');
  app.keydown('Enter');
  assert.equal(app.select.value, 'value-0');
  assert.deepEqual(changes, []);
  assert.equal(app.menu.hidden, true);
  assert.equal(app.button.focused, true);

  app.keydown('Enter');
  app.keydown('ArrowDown');
  app.keydown('Enter');
  assert.equal(app.select.value, 'value-1');
  assert.equal(changes.length, 1);
  assert.equal(changes[0].target, app.select);
  assert.equal(changes[0].bubbles, true);
  assert.equal(app.menu.hidden, true);
  assert.equal(app.button.focused, true);
});

test('handled combobox keys do not reach study shortcuts', () => {
  for (const key of ['ArrowDown', 'ArrowUp', 'Home', 'End', 'Enter', ' ', 'Escape']) {
    const app = bootSelectUI();
    const event = app.keydown(key);

    assert.equal(event.defaultPrevented, true, `${key} should prevent native handling`);
    assert.deepEqual(app.documentKeys, [], `${key} should not reach document shortcuts`);
  }
});

test('Space only operates the dropdown and Tab can close without stopping propagation', () => {
  const app = bootSelectUI();

  app.keydown(' ');
  assert.equal(app.menu.hidden, false);
  assert.equal(app.select.value, 'value-0');
  assert.deepEqual(app.documentKeys, []);

  const tab = app.keydown('Tab');
  assert.equal(app.menu.hidden, true);
  assert.equal(tab.defaultPrevented, false);
  assert.equal(tab.cancelBubble, false);
  assert.deepEqual(app.documentKeys, ['Tab']);
});

test('Home and End scroll the active option into the open menu', () => {
  const app = bootSelectUI(30);

  app.keydown('ArrowDown');
  app.menu.children.forEach((option) => { option.scrollCalls.length = 0; });
  app.keydown('End');
  assert.equal(app.button.getAttribute('aria-activedescendant'), app.menu.children[29].id);
  assert.deepEqual(JSON.parse(JSON.stringify(app.menu.children[29].scrollCalls)), [{ block: 'nearest' }]);
  assert.equal(app.menu.children[0].scrollCalls.length, 0);

  app.menu.children.forEach((option) => { option.scrollCalls.length = 0; });
  app.keydown('Home');
  assert.equal(app.button.getAttribute('aria-activedescendant'), app.menu.children[0].id);
  assert.deepEqual(JSON.parse(JSON.stringify(app.menu.children[0].scrollCalls)), [{ block: 'nearest' }]);
  assert.equal(app.menu.children[29].scrollCalls.length, 0);
});

test('open study more popup releases only its action bar clipping and mask', () => {
  const css = fs.readFileSync(path.join(__dirname, '../css/select-ui.css'), 'utf8');
  const rule = css.match(/#view-study \.sh-actions:has\(\.top-more\[open\]\)\s*\{([^}]*)\}/);

  assert.ok(rule, 'expected a scoped open-popup clipping override');
  assert.match(rule[1], /overflow:\s*visible\s*;/);
  assert.match(rule[1], /mask-image:\s*none\s*;/);
  assert.match(rule[1], /-webkit-mask-image:\s*none\s*;/);
});
