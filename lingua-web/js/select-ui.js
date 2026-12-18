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
    var activeOption = null;
    Array.from(state.menu.children).forEach(function (option, optionIndex) {
      var active = optionIndex === index;
      option.classList.toggle('is-active', active);
      if (active) {
        activeId = option.id;
        activeOption = option;
      }
    });
    state.button.setAttribute('aria-activedescendant', activeId);
    if (activeOption && !state.menu.hidden && typeof activeOption.scrollIntoView === 'function') {
      activeOption.scrollIntoView({ block: 'nearest' });
    }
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
    var previousValue = state.select.value;
    state.select.value = item.value;
    if (state.select.value !== previousValue) {
      state.select.dispatchEvent(new Event('change', { bubbles: true }));
    }
    close(state);
    state.button.focus();
  }

  function sync(select) {
    var state = states.get(select);
    if (!state) return;
    state.items = optionItems(select);
    var index = selectedIndex(state);
    var item = state.items[index];
    state.value.textContent = item ? item.label : '请选择';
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

    var value = makeElement('span', 'select-ui__value');
    var chevron = makeElement('span', 'select-ui__chevron', '⌄');
    chevron.setAttribute('aria-hidden', 'true');

    var menu = makeElement('div', 'select-ui__menu');
    menu.id = button.id + '-listbox';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;

    wrapper.appendChild(button);
    button.appendChild(value);
    button.appendChild(chevron);
    wrapper.appendChild(menu);

    var state = {
      select: select,
      wrapper: wrapper,
      button: button,
      value: value,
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
        event.stopPropagation();
        if (state.menu.hidden) open(state);
        var next = state.activeIndex;
        for (var i = 0; i < state.items.length; i++) {
          next = moveActive(next, key, state.items.length);
          if (next >= 0 && !state.items[next].disabled) break;
        }
        setActive(state, next);
      } else if (key === 'Home' || key === 'End') {
        event.preventDefault();
        event.stopPropagation();
        if (state.menu.hidden) open(state);
        var edge = key === 'Home' ? firstEnabled(state, 1) : firstEnabled(state, -1);
        setActive(state, edge);
      } else if (key === 'Enter' || key === ' ') {
        event.preventDefault();
        event.stopPropagation();
        if (state.menu.hidden) open(state);
        else choose(state, state.activeIndex);
      } else if (key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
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
