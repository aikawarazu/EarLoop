const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'hub', 'admin', 'app.js'), 'utf8');

class Element {
  constructor(classes = '') {
    this.children = [];
    this.parentNode = null;
    const tokens = classes.split(/\s+/).filter(Boolean);
    this.classList = { contains: (token) => tokens.includes(token) };
    this.dataClose = false;
    this.id = '';
    this.onclick = null;
  }

  append(child) {
    child.parentNode = this;
    this.children.push(child);
  }
}

function descendants(element) {
  return element.children.flatMap((child) => [child, ...descendants(child)]);
}

function click(element) {
  const route = [];
  for (let node = element; node; node = node.parentNode) route.push(node);
  for (const node of route) {
    if (node.onclick) node.onclick({ target: element });
  }
}

async function cancellationResult(pending) {
  let timer;
  const timeout = new Promise((resolve) => {
    timer = setTimeout(() => resolve({ timeout: true }), 100);
  });
  const result = await Promise.race([pending, timeout]);
  clearTimeout(timer);
  return result;
}

function harness() {
  const root = new Element();
  Object.defineProperty(root, 'innerHTML', {
    get() { return this.html || ''; },
    set(html) {
      this.html = html;
      this.children = [];
      if (!html) return;
      const mask = new Element('modal-mask');
      mask.dataClose = true;
      this.append(mask);
      for (const match of html.matchAll(/<button([^>]*)>/g)) {
        if (!match[1].includes('data-close="1"') && !match[1].includes('id="pipe-cancel"')) continue;
        const button = new Element(match[1].match(/class="([^"]*)"/)?.[1] || '');
        button.dataClose = match[1].includes('data-close="1"');
        button.id = match[1].match(/id="([^"]*)"/)?.[1] || '';
        mask.append(button);
      }
    },
  });
  const document = { querySelector: (selector) => selector === '#modal-root' ? root : null };
  const $ = (selector, scope) => (scope || document).querySelector(selector);
  const $$ = (selector, scope) => Array.prototype.slice.call((scope || document).querySelectorAll(selector));
  root.querySelectorAll = (selector) => selector === '[data-close]' ? descendants(root).filter((el) => el.dataClose) : [];
  root.querySelector = (selector) => {
    if (selector === '#pipe-cancel') return descendants(root).find((el) => el.id === 'pipe-cancel') || null;
    return null;
  };

  const context = vm.createContext({ document, $, $$, Promise });
  const showModalStart = source.indexOf('  function showModal(html) {');
  const showModalEnd = source.indexOf('  function newSeriesModal()', showModalStart);
  const showModal = vm.runInContext(source.slice(showModalStart, showModalEnd) + '\nshowModal;', context);

  const pipelineStart = source.indexOf('  async function pickPipelineOptions(');
  const promiseStart = source.indexOf('    return new Promise(function (resolve) {', pipelineStart);
  const closeStart = source.indexOf("      $('#pipe-go', root).onclick", promiseStart);
  const bindClose = vm.runInContext(
    '(function (root) {\n' + source.slice(promiseStart, closeStart) + '    });\n})',
    context,
  );

  return { root, showModal, bindClose };
}

function openPipeline(root, showModal, bindClose) {
  showModal('<div><button data-close="1">取消</button><button id="pipe-cancel">取消</button><input id="field"></div>');
  const mask = root.children[0];
  const input = new Element();
  mask.append(input);
  let resolved = false;
  const pending = bindClose(root).then((value) => {
    resolved = true;
    return value;
  });
  return { mask, input, pending, resolved: () => resolved };
}

test('pipeline controls keep the modal open and do not resolve cancellation', async () => {
  const { root, showModal, bindClose } = harness();
  const state = openPipeline(root, showModal, bindClose);

  click(state.input);
  await Promise.resolve();

  assert.equal(root.children.length, 1);
  assert.equal(state.resolved(), false);
});

test('pipeline backdrop click closes the modal and resolves cancellation', async () => {
  const { root, showModal, bindClose } = harness();
  const state = openPipeline(root, showModal, bindClose);

  click(state.mask);

  assert.deepEqual(await cancellationResult(state.pending), null);
  assert.equal(root.children.length, 0);
});

test('pipeline close buttons close the modal and resolve cancellation', async () => {
  for (const selector of ['[data-close]', '#pipe-cancel']) {
    const { root, showModal, bindClose } = harness();
    const state = openPipeline(root, showModal, bindClose);
    const button = selector === '[data-close]'
      ? state.mask.children.find((el) => el.dataClose)
      : state.mask.children.find((el) => el.id === 'pipe-cancel');

    assert.equal(typeof button.onclick, 'function');
    click(button);

    assert.equal(root.children.length, 0);
    assert.deepEqual(await cancellationResult(state.pending), null);
  }
});

function extractFunction(name) {
  const start = source.indexOf(`  function ${name}(`);
  assert.notEqual(-1, start, `missing function ${name}`);
  const end = source.indexOf('\n  function ', start + 1);
  return source.slice(start, end === -1 ? source.length : end);
}

test('job list preserves expanded details and skips unchanged polls', () => {
  const list = { dataset: {}, details: [], html: '' };
  Object.defineProperty(list, 'innerHTML', {
    get() { return this.html; },
    set(html) { this.html = html; },
  });
  const names = ['jobStatusLabel', 'jobStatusInfo', 'jobResultText', 'jobEventsHtml',
    'pipelineStageLabel', 'jobErrorsHtml', 'jobUnitsHtml', 'jobChip', 'jobMetaHtml',
    'jobCard', 'jobViewSignature', 'renderJobs'];
  const context = vm.createContext({
    esc: (v) => String(v == null ? '' : v),
    fmtEta: () => '', fmtDate: () => '', fmtDur: () => '',
    jobActive: () => false, PIPELINE_STAGES: [],
    $: (selector) => selector === '#jobs-list' ? list : null,
    $$: (selector) => selector === 'details' ? list.details : [],
  });
  const renderJobs = vm.runInContext(
    names.map(extractFunction).join('\n') + '\nrenderJobs;', context);
  const jobs = [{
    id: 'j1', op: 'pipeline', status: 'done', name: 'test',
    result: { ok: 0, failed: 1, errors: [
      { unitId: 'u1', title: 'A', stage: 'fix', stageLabel: '语义纠错', error: '拒绝写入' },
    ] },
  }];

  renderJobs(jobs, {});
  assert.ok(list.html.includes('data-detail-key="errors"'));
  assert.ok(list.html.includes('data-detail-key="units"'));

  list.details = [{
    open: true, dataset: { detailKey: 'errors' },
    closest: () => ({ dataset: { jobId: 'j1' } }),
  }];
  const changed = JSON.parse(JSON.stringify(jobs));
  changed[0].result.failed = 0;
  renderJobs(changed, {});
  assert.ok(list.html.includes('data-detail-key="errors" open'));

  const snapshot = list.html;
  renderJobs(changed, {});
  assert.equal(list.html, snapshot);

  const card = vm.runInContext('jobCard;', context);
  const running = card({
    id: 'j2', op: 'pipeline', status: 'running', name: 'run',
    percent: 42.3, done: 2, total: 5, cancelRequested: true,
    current: 'u001', detail: '语义纠错',
    events: [{ at: 12, pct: 42.3, stage: '纠错', chunk: '2/5', detail: '第 2 批' }],
  }, {});
  assert.ok(running.includes('badge cancelling'));
  assert.ok(running.includes('取消中'));
  assert.ok(running.includes('data-status="cancelling"'));
  assert.ok(running.includes('aria-valuenow="42"'));
  assert.ok(running.includes('class="spinner sm"'));
  assert.ok(running.includes('<em>42%</em>'));

  const stopped = card({
    id: 'j3', op: 'pipeline', status: 'interrupted', name: 'old',
    error: '服务重启导致任务中断', elapsedSec: 100,
  }, {});
  assert.ok(stopped.includes('badge interrupted'));
  assert.ok(stopped.includes('已中断'));
  assert.ok(stopped.includes('服务重启导致任务中断'));
});
