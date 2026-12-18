const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function loadVocabUI() {
  const context = {};
  context.window = context;
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, '../js/vocab-ui.js'), 'utf8'),
    context,
  );
  return context.LVocabUI;
}

function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

test('normalizes a rich word while preserving its source item and context', () => {
  const LVocabUI = loadVocabUI();
  const item = {
    word: 'crazy',
    phonetic: '/ˈkreɪzi/',
    pronunciations: [{ accent: 'us', ipa: '/ˈkreɪzi/' }],
    meanings: [{
      pos: 'adj.',
      definition_en: 'extremely unusual',
      meaning: '疯狂的',
      examples: [{ en: 'That is crazy.', zh: '太疯狂了。' }],
    }],
    note: 'informal',
    seg: 4,
  };
  const entry = LVocabUI.normalizeEntry(
    { kind: 'words', item },
    { en: 'That is crazy.', zh: '太疯狂了。' },
  );

  assert.equal(entry.kind, 'words');
  assert.equal(entry.title, 'crazy');
  assert.equal(entry.category, '词汇');
  assert.equal(entry.item, item);
  assert.notEqual(entry.snapshot, item);
  assert.equal(entry.snapshot.meanings, item.meanings);
  assert.deepEqual(plain(entry.pronunciations), [{ accent: 'us', ipa: '/ˈkreɪzi/' }]);
  assert.deepEqual(plain(entry.meanings), [{
    pos: 'adj.', definitionEn: 'extremely unusual', meaning: '疯狂的',
    examples: [{ en: 'That is crazy.', zh: '太疯狂了。' }],
  }]);
  assert.equal(entry.phonetic, '/ˈkreɪzi/');
  assert.equal(entry.note, 'informal');
  assert.equal(entry.seg, 4);
  assert.deepEqual(plain(entry.context), { en: 'That is crazy.', zh: '太疯狂了。' });
});

test('filters invalid pronunciations and safely degrades legacy fields', () => {
  const LVocabUI = loadVocabUI();
  const item = {
    word: 'legacy', phonetic: '/ˈleɡəsi/', pos: 'n.',
    meanings: 'not an array', meaning: '遗产', usage: 'a legacy note', seg: 2,
    pronunciations: [
      { accent: 'us', ipa: '/ˈleɡəsi/' },
      { accent: 'us', ipa: '/ˈleɡəsi/' },
      { accent: 'uk', ipa: '' },
      { accent: 'au', ipa: '/ˈleɡəsi/' },
      null,
    ],
    examples: null,
  };
  const entry = LVocabUI.normalizeEntry({ item }, null);

  assert.equal(entry.title, 'legacy');
  assert.equal(entry.item, item);
  assert.equal(entry.phonetic, '/ˈleɡəsi/');
  assert.deepEqual(plain(entry.pronunciations), [{ accent: 'us', ipa: '/ˈleɡəsi/' }]);
  assert.deepEqual(plain(entry.meanings), [{ pos: 'n.', definitionEn: '', meaning: '遗产', examples: [] }]);
  assert.equal(entry.note, 'a legacy note');
  assert.equal(entry.seg, 2);
  assert.equal(entry.context, null);
  assert.deepEqual(plain(entry.examples), []);
  assert.deepEqual(plain(LVocabUI.normalizeEntry(null).meanings), []);
  assert.equal(LVocabUI.normalizeEntry({ item: { phrase: 'look up' }, kind: 'phrases' }).category, '表达');
  assert.equal(LVocabUI.normalizeEntry({ item: { title: 'Conditionals' }, kind: 'grammar' }).category, '其他');
});

test('trims pronunciations and keeps only the first valid IPA for each accent', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    item: {
      word: 'accented',
      pronunciations: [
        { accent: 'us', ipa: '  /ˈæk.sent/  ' },
        { accent: 'us', ipa: '/ˈæk.sənt/' },
        { accent: 'us', ipa: '  /ˈæk.sent/ ' },
        { accent: 'uk', ipa: ' /ˈæk.sent/ ' },
        { accent: 'uk', ipa: '/ˈæk.sənt/' },
        { accent: 'au', ipa: '/ˈæk.sent/' },
        { accent: 'us', ipa: '   ' },
        { accent: 'uk', ipa: 42 },
        'invalid',
      ],
    },
  });

  assert.deepEqual(plain(entry.pronunciations), [
    { accent: 'us', ipa: '/ˈæk.sent/' },
    { accent: 'uk', ipa: '/ˈæk.sent/' },
  ]);
});

test('normalizes all supported example formats and limits each list to three', () => {
  const LVocabUI = loadVocabUI();
  const examples = [
    'A plain sentence.',
    { en: 'A bilingual sentence.', zh: '双语例句。' },
    { source: 'A source sentence.', target: '源句译文。' },
    { en: 'A fourth sentence.', zh: '第四条。' },
    null,
  ];
  const entry = LVocabUI.normalizeEntry({
    kind: 'phrases',
    item: {
      phrase: 'give up', structure: 'give + noun + up', examples,
      meanings: [{ pos: 'phr.', meaning: '放弃', examples }],
    },
  });

  assert.deepEqual(plain(entry.examples), [
    { en: 'A plain sentence.', zh: '' },
    { en: 'A bilingual sentence.', zh: '双语例句。' },
    { en: 'A source sentence.', zh: '源句译文。' },
  ]);
  assert.equal(entry.meanings[0].examples.length, 3);
  assert.equal(entry.structure, 'give + noun + up');
});

test('normalizes example source and target aliases in priority order', () => {
  const LVocabUI = loadVocabUI();
  const examples = [
    { example_source: 'An alias source.', example_target: '别名译文。' },
    {
      en: 'A preferred source.', source: 'Ignored source.', example_source: 'Ignored alias.',
      zh: '优先译文。', target: 'Ignored target.', example_target: 'Ignored alias target.',
    },
    { source: 'A source fallback.', example_source: 'Ignored.', target: '源字段回退。', example_target: 'Ignored.' },
  ];
  const entry = LVocabUI.normalizeEntry({
    item: { word: 'alias', examples, meanings: [{ meaning: '别名', examples }] },
  });
  const expected = [
    { en: 'An alias source.', zh: '别名译文。' },
    { en: 'A preferred source.', zh: '优先译文。' },
    { en: 'A source fallback.', zh: '源字段回退。' },
  ];

  assert.deepEqual(plain(entry.examples), expected);
  assert.deepEqual(plain(entry.meanings[0].examples), expected);
});

test('counts only array-backed vocabulary groups with safe empty defaults', () => {
  const { counts } = loadVocabUI();

  assert.deepEqual(plain(counts({ words: [{}], phrases: [{}, {}], grammar: [{}] })),
    { all: 4, words: 1, phrases: 2, other: 1 });
  assert.deepEqual(plain(counts({ words: 'invalid', phrases: null, other: [{}] })),
    { all: 0, words: 0, phrases: 0, other: 0 });
  assert.deepEqual(plain(counts(null)), { all: 0, words: 0, phrases: 0, other: 0 });
});

test('renders a lightweight hover preview with first summary content and speak/add actions', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    kind: 'words', index: 4,
    item: {
      word: 'preview', phonetic: '/fallback/',
      pronunciations: [
        { accent: 'us', ipa: '/ˈpriːvjuː/' },
        { accent: 'uk', ipa: '/ˈprɛvjuː/' },
      ],
      meanings: [
        { pos: 'n.', meaning: '预览', examples: [{ en: 'A first preview.', zh: '第一个预览。' }] },
        { pos: 'v.', meaning: '预看', examples: [{ en: 'A second preview.', zh: '第二个预览。' }] },
      ],
      note: 'A private note.',
      examples: [{ en: 'A top-level example.', zh: '顶层例句。' }],
    },
  }, { en: 'A preview context.', zh: '预览语境。' });
  const html = LVocabUI.renderPreview(entry);

  assert.match(html, /^<article class="vocab-detail vocab-preview /);
  assert.match(html, /data-vocab-kind="words"/);
  assert.match(html, /data-vocab-index="4"/);
  assert.match(html, /class="vw-category">词汇<\/span>/);
  assert.doesNotMatch(html, /class="vw-pos-list"/);
  assert.match(html, /class="vw-title">preview<\/h2>/);
  assert.equal((html.match(/class="vw-pron"/g) || []).length, 1);
  assert.match(html, /class="vw-ipa">\/ˈpriːvjuː\/<\/span>/);
  assert.doesNotMatch(html, /\/ˈprɛvjuː\//);
  assert.match(html, /class="vw-definition-zh">预览<\/div>/);
  assert.doesNotMatch(html, /预看/);
  assert.equal((html.match(/class="vw-example"/g) || []).length, 1);
  assert.doesNotMatch(html, /第二个预览|顶层例句/);
  assert.match(html, /data-vocab-action="speak"/);
  assert.match(html, /data-vocab-action="add"/);
  assert.doesNotMatch(html, /data-vocab-action="copy"/);
  assert.doesNotMatch(html, /class="vw-(?:note|structure|context)"/);
  const direct = LVocabUI.renderPreview({
    title: 'direct', phonetic: '/fallback/',
    pronunciations: [null, { accent: 'us', ipa: ' ' }, { accent: 'uk', ipa: '/fɜːst/' }, { accent: 'us', ipa: '/ˈfɜːst/' }],
  });
  assert.match(direct, /class="vw-ipa">\/fɜːst\/<\/span>/);
  assert.doesNotMatch(direct, /\/fallback\/|\/ˈfɜːst\//);
  assert.equal(LVocabUI.renderPreview(LVocabUI.normalizeEntry({ item: { word: '   ' } })), '');
});

test('renders a compact vocabulary row with a native phrasing-only opener and sibling actions', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    kind: 'phrases', index: 5,
    item: {
      phrase: 'take off', phonetic: '/fallback/',
      pronunciations: [
        { accent: 'us', ipa: '/teɪk ɒf/' },
        { accent: 'uk', ipa: '/teɪk ɔːf/' },
      ],
      meanings: [
        { pos: 'phr.', meaning: '起飞' },
        { pos: 'phr.', meaning: '脱下' },
      ],
      note: 'A row note.',
      examples: ['The plane will take off.'],
    },
  });
  const html = LVocabUI.renderRow(entry);

  assert.match(html, /^<div class="vocab-list-row /);
  assert.match(html, /data-vocab-kind="phrases"/);
  assert.match(html, /data-vocab-index="5"/);
  assert.match(html, /class="vw-title">take off<\/b>/);
  assert.match(html, /class="vw-ph">\/teɪk ɒf\/<\/span>/);
  assert.doesNotMatch(html, /\/teɪk ɔːf\/|\/fallback\//);
  assert.match(html, /class="vw-m"><i class="vw-pos">phr\.<\/i>起飞<\/span>/);
  assert.doesNotMatch(html, /脱下/);

  const opener = html.match(/<button type="button" class="vocab-row-open">[\s\S]*?<\/button>/);
  const actions = html.match(/<span class="vw-row-actions">[\s\S]*?<\/span>/);
  assert.ok(opener, 'the title, IPA and meaning have a native opener');
  assert.ok(actions, 'Speak/Add are in a separate span after the opener closes');
  assert.ok(html.indexOf('</button>') < html.indexOf(actions[0]), 'actions are outside the opener');
  assert.match(opener[0], /class="vw-title">take off<\/b>/);
  assert.match(opener[0], /class="vw-ph">\/teɪk ɒf\/<\/span>/);
  assert.match(opener[0], /class="vw-m"><i class="vw-pos">phr\.<\/i>起飞<\/span>/);
  const openerContent = opener[0].slice(opener[0].indexOf('>') + 1, opener[0].lastIndexOf('</button>'));
  assert.doesNotMatch(openerContent, /<div\b|<button\b|<a\b|<input\b|data-vocab-action|data-speak/);
  for (const [, tag] of openerContent.matchAll(/<(\w+)\b/g)) {
    assert.ok(['span', 'b', 'i'].includes(tag), `opener contains phrasing content: ${tag}`);
  }
  assert.equal((html.match(/<button\b/g) || []).length, 3);
  assert.match(actions[0], /<button type="button" class="vw-row-action" data-vocab-action="speak"[^>]*data-speak="take off"/);
  assert.match(actions[0], /<button type="button" class="vw-row-action" data-vocab-action="add"[^>]*data-vocab-title="take off"/);
  assert.doesNotMatch(html, /vocab-detail|vw-category|vw-note|vw-example|查看详情|data-vocab-action="copy"/);

  const legacy = LVocabUI.renderRow(LVocabUI.normalizeEntry({
    item: { word: 'legacy', phonetic: '/ˈleɡəsi/', pos: 'n.', meaning: '遗产' },
  }));
  assert.match(legacy, /class="vw-ph">\/ˈleɡəsi\/<\/span>/);
  assert.match(legacy, /class="vw-m"><i class="vw-pos">n\.<\/i>遗产<\/span>/);
  assert.equal(LVocabUI.renderRow(LVocabUI.normalizeEntry({ item: {} })), '');
});

test('renders simple screen vocabulary without category badges or nested controls', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    kind: 'words', index: 3,
    item: {
      word: 'crazy', phonetic: '/fallback/',
      pronunciations: [
        { accent: 'us', ipa: '/ˈkreɪzi/' },
        { accent: 'uk', ipa: '/ˈkreɪziː/' },
      ],
      meanings: [
        { pos: 'adj.', meaning: '疯狂的', definition_en: 'extremely unusual' },
        { pos: 'n.', meaning: '狂热者' },
      ],
      note: 'A screen note.',
      examples: ['That is crazy.'],
    },
  });
  const html = LVocabUI.renderScreen(entry);

  assert.match(html, /^<span class="screen-vocab-row /);
  assert.match(html, /<\/span>$/);
  assert.match(html, /class="vw-title">crazy<\/b>/);
  assert.match(html, /class="vw-ph">\/ˈkreɪzi\/<\/span>/);
  assert.doesNotMatch(html, /\/ˈkreɪziː\/|\/fallback\//);
  assert.match(html, /class="vw-m"><i class="vw-pos">adj\.<\/i>疯狂的<\/span>/);
  assert.doesNotMatch(html, /狂热者|A screen note|That is crazy/);
  assert.doesNotMatch(html, /vocab-detail|class="(?:[^"]*\s)?vocab-row(?:\s[^"]*)?"|vw-category|<button\b|\stype=|<div\b/);
  for (const [, tag] of html.matchAll(/<(\w+)\b/g)) {
    assert.ok(['span', 'b', 'i'].includes(tag), `screen row contains phrasing content: ${tag}`);
  }
  assert.equal(LVocabUI.renderScreen(LVocabUI.normalizeEntry({ item: { word: '   ' } })), '');
});

test('keeps delegated screen-row metadata on a real button without nested controls', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({ kind: 'words', index: 3, item: { word: 'crazy' } });
  const html = '<button class="vocab-row" data-w="crazy" data-kind="words">' +
    LVocabUI.renderScreen(entry) + '</button>';
  const target = html.indexOf('<b class="vw-title">');
  const ancestors = html.slice(0, target).match(/<(?:button|div|span)\b[^>]*>/g) || [];
  const closest = ancestors.reverse().find((tag) => /class="(?:[^"]*\s)?vocab-row(?:\s[^"]*)?"/.test(tag));
  const dataset = Object.fromEntries(
    [...closest.matchAll(/data-([\w-]+)="([^"]*)"/g)].map((match) => [match[1], match[2]]),
  );

  assert.equal(closest, html.slice(0, html.indexOf('>') + 1));
  assert.deepEqual(dataset, { w: 'crazy', kind: 'words' });
  assert.doesNotMatch(LVocabUI.renderScreen(entry), /class="(?:[^"]*\s)?vocab-row(?:\s[^"]*)?"/);
});

test('renders context once at entry level only when the entry has no examples', () => {
  const LVocabUI = loadVocabUI();
  const context = { en: 'A contextual clue.', zh: '语境提示。' };
  const withoutExamples = LVocabUI.normalizeEntry({
    kind: 'words',
    item: {
      word: 'ambiguous',
      meanings: [
        { pos: 'n.', meaning: '义项一' },
        { pos: 'n.', meaning: '义项二' },
      ],
    },
  }, context);
  const withMeaningExample = LVocabUI.normalizeEntry({
    kind: 'words',
    item: {
      word: 'example',
      meanings: [
        { pos: 'n.', meaning: '例句', examples: ['A semantic example.'] },
        { pos: 'n.', meaning: '另一个义项' },
      ],
    },
  }, context);
  const withTopLevelExample = LVocabUI.normalizeEntry({
    kind: 'phrases',
    item: { phrase: 'for example', examples: ['A top-level example.'] },
  }, context);

  const contextCount = (html) => (html.match(/class="vw-context"/g) || []).length;
  const fallbackHtml = LVocabUI.renderFull(withoutExamples);
  assert.equal(contextCount(fallbackHtml), 1);
  assert.match(fallbackHtml, /class="vw-context-en">A contextual clue\.<\/div>/);
  assert.match(fallbackHtml, /class="vw-context-zh">语境提示。<\/div>/);
  assert.doesNotMatch(LVocabUI.renderFull(withMeaningExample), /class="vw-context"/);
  assert.doesNotMatch(LVocabUI.renderFull(withTopLevelExample), /class="vw-context"/);
});

test('renders rich details with both accents, every meaning and semantic examples', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    kind: 'words', index: 2,
    item: {
      word: 'crazy', phonetic: '/ˈkreɪzi/',
      pronunciations: [
        { accent: 'us', ipa: '/ˈkreɪzi/' },
        { accent: 'uk', ipa: '/ˈkreɪzi/' },
      ],
      meanings: [
        {
          pos: 'adj.', definition_en: 'extremely unusual', meaning: '疯狂的',
          examples: [{ en: 'That is crazy.', zh: '太疯狂了。' }],
        },
        { pos: 'n.', definition_en: 'a wild or excited person', meaning: '狂热者' },
      ],
      note: 'Used in informal English.',
    },
  }, { en: 'That is crazy.', zh: '太疯狂了。' });
  const html = LVocabUI.renderFull(entry);

  assert.match(html, /^<article class="vocab-detail vw-word"/);
  assert.match(html, /data-vocab-kind="words"/);
  assert.match(html, /data-vocab-index="2"/);
  assert.match(html, /class="vw-category">词汇<\/span>/);
  assert.match(html, /class="vw-title">crazy<\/h2>/);
  assert.match(html, /data-speak="crazy" data-accent="en-US"/);
  assert.match(html, /data-speak="crazy" data-accent="en-GB"/);
  assert.match(html, /<span class="vw-accent">US<\/span>/);
  assert.match(html, /<span class="vw-accent">UK<\/span>/);
  assert.match(html, /class="vw-definition-en">extremely unusual<\/div>/);
  assert.match(html, /class="vw-definition-zh">疯狂的<\/div>/);
  assert.match(html, /class="vw-definition-en">a wild or excited person<\/div>/);
  assert.match(html, /class="vw-definition-zh">狂热者<\/div>/);
  assert.match(html, /class="vw-example-en">That is crazy\.<\/div>/);
  assert.match(html, /class="vw-example-zh">太疯狂了。<\/div>/);
  assert.doesNotMatch(html, /class="vw-context"/);
  assert.match(html, /class="vw-note">Used in informal English\.<\/div>/);
  assert.match(html, /data-vocab-action="speak"/);
  assert.match(html, /data-vocab-action="add"/);
  assert.match(html, /data-vocab-action="copy"/);
});

test('renders legacy top-level examples in a complete word card', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    kind: 'words',
    item: {
      word: 'legacy', meaning: '遗产',
      examples: [{ en: 'This is a legacy example.', zh: '这是一个旧格式例句。' }],
    },
  });
  const html = LVocabUI.renderFull(entry);

  assert.match(html, /class="vw-example-en">This is a legacy example\.<\/div>/);
  assert.match(html, /class="vw-example-zh">这是一个旧格式例句。<\/div>/);
  assert.match(LVocabUI.renderPreview(entry), /class="vw-example-en">This is a legacy example\.<\/div>/);
});

test('renders legacy phonetic fallback and phrase or grammar sections without rich fields', () => {
  const LVocabUI = loadVocabUI();
  const legacy = LVocabUI.renderFull(LVocabUI.normalizeEntry({
    item: { word: 'legacy', phonetic: '/ˈleɡəsi/', meaning: '遗产', note: '旧字段' },
  }));
  const phrase = LVocabUI.renderFull(LVocabUI.normalizeEntry({
    kind: 'phrases',
    item: {
      phrase: 'give up', structure: 'give + noun + up', usage: '停止做某事',
      examples: ['Stop giving up.'],
    },
  }, { en: 'Do not give up.', zh: '别放弃。' }));
  const grammar = LVocabUI.renderFull(LVocabUI.normalizeEntry({
    kind: 'grammar', item: { title: 'Second conditional', structure: 'If + past, would + verb', definition: '假设与现在相反' },
  }));

  assert.match(legacy, /data-speak="legacy" data-accent="en-US"/);
  assert.match(legacy, /class="vw-ipa">\/ˈleɡəsi\/<\/span>/);
  assert.match(legacy, /class="vw-definition-zh">遗产<\/div>/);
  assert.match(legacy, /class="vw-note">旧字段<\/div>/);
  assert.match(LVocabUI.renderPreview(LVocabUI.normalizeEntry({
    item: { word: 'legacy', phonetic: '/ˈleɡəsi/', meaning: '遗产' },
  })), /class="vw-ipa">\/ˈleɡəsi\/<\/span>/);
  assert.match(LVocabUI.renderScreen(LVocabUI.normalizeEntry({
    item: { word: 'legacy', phonetic: '/ˈleɡəsi/', pos: 'n.', meaning: '遗产' },
  })), /class="vw-ph">\/ˈleɡəsi\/<\/span>/);
  assert.match(phrase, /class="vw-structure">give \+ noun \+ up<\/div>/);
  assert.match(phrase, /class="vw-note">停止做某事<\/div>/);
  assert.match(phrase, /class="vw-example-en">Stop giving up\.<\/div>/);
  assert.doesNotMatch(phrase, /class="vw-context"/);
  assert.match(grammar, /class="vw-title">Second conditional<\/h2>/);
  assert.match(grammar, /class="vw-structure">If \+ past, would \+ verb<\/div>/);
  assert.match(grammar, /class="vw-note">假设与现在相反<\/div>/);
  assert.equal(LVocabUI.renderFull(LVocabUI.normalizeEntry({ item: {} })), '');
});

test('drops empty meanings and uses context when a word has no usable meanings', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    item: { word: 'contextual', meanings: [null, 'invalid', {}] },
  }, { en: 'A contextual clue.', zh: '语境提示。' });
  const html = LVocabUI.renderFull(entry);

  assert.deepEqual(plain(entry.meanings), []);
  assert.doesNotMatch(html, /<ol class="vw-meanings">/);
  assert.match(html, /class="vw-context-en">A contextual clue\.<\/div>/);
  assert.match(html, /class="vw-context-zh">语境提示。<\/div>/);
});

test('escapes model text in content and attributes without allowing injected markup', () => {
  const LVocabUI = loadVocabUI();
  const payload = '<img src=x onerror=alert(1)> " onmouseover="alert(1)';
  const entry = LVocabUI.normalizeEntry({
    kind: 'grammar', index: '" autofocus="',
    item: {
      title: payload,
      phonetic: '<script>alert(1)</script>',
      structure: payload,
      definition: '<img src=x onerror=alert(1)>',
      examples: [{ en: '<script>alert(1)</script>', zh: payload }],
      meanings: [{
        pos: payload, definition_en: '<img src=x onerror=alert(1)>',
        meaning: payload, examples: [payload],
      }],
    },
  }, { en: '<img src=x onerror=alert(1)>', zh: payload });

  assert.equal(LVocabUI.esc(payload),
    '&lt;img src=x onerror=alert(1)&gt; &quot; onmouseover=&quot;alert(1)');
  for (const html of [
    LVocabUI.renderCompact(entry), LVocabUI.renderPreview(entry), LVocabUI.renderRow(entry),
    LVocabUI.renderScreen(entry), LVocabUI.renderFull(entry),
  ]) {
    assert.doesNotMatch(html, /<img|<script/i);
    assert.doesNotMatch(html, / onmouseover="alert\(1\)/);
    assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
    assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
    assert.match(html, /&quot; onmouseover=&quot;alert\(1\)/);
  }
  for (const html of [LVocabUI.renderCompact(entry), LVocabUI.renderPreview(entry), LVocabUI.renderRow(entry), LVocabUI.renderFull(entry)]) {
    assert.match(html, /data-vocab-index="&quot; autofocus=&quot;"/);
  }
});

test('original-text examples render as clickable play-seg buttons when a resolver matches', () => {
  const LVocabUI = loadVocabUI();
  const entry = LVocabUI.normalizeEntry({
    kind: 'words',
    item: {
      word: 'clean up', seg: 4,
      meanings: [{ meaning: '清理', examples: [{ en: 'I hate to leave you with the clean up.', zh: '收拾。' }] }],
    },
  });
  // 未注入解析器时保持普通文本，台账等非学习页不会出现死按钮。
  assert.doesNotMatch(LVocabUI.renderFull(entry), /data-play-seg/);

  LVocabUI.setSegResolver((en) => en === 'I hate to leave you with the clean up.' ? 4 : -1);
  const html = LVocabUI.renderFull(entry);
  assert.match(html, /class="vw-example-en vw-example-play" data-play-seg="4"/);
  assert.match(html, /I hate to leave you with the clean up\./);
  assert.match(html, /class="vw-example-zh">收拾。<\/div>/);

  // 例句不是原文引用时仍是普通文本。
  const other = LVocabUI.normalizeEntry({
    item: { word: 'x', meanings: [{ examples: [{ en: 'Made up example.' }] }] },
  });
  assert.doesNotMatch(LVocabUI.renderFull(other), /data-play-seg/);

  LVocabUI.setSegResolver(null);
  assert.doesNotMatch(LVocabUI.renderFull(entry), /data-play-seg/);
});

test('quoted sentences pass the entry seg hint to the resolver in popups and the left panel', () => {
  const LVocabUI = loadVocabUI();
  const calls = [];
  LVocabUI.setSegResolver((en, hintSeg) => {
    calls.push([en, hintSeg]);
    return 7; // resolver validates the hint against the real subtitle row
  });
  const grammar = LVocabUI.normalizeEntry({
    kind: 'grammar',
    item: {
      title: 'There be 存在句·P2', seg: 7,
      definition: '存在句', examples: ["There's a large purple tote bag on the counter."],
    },
  }, { en: "There's a large purple tote bag on the counter.", zh: '柜台上有袋子。' });

  const full = LVocabUI.renderFull(grammar, { alwaysIncludeContext: true });
  const preview = LVocabUI.renderPreview(grammar);
  // 弹层（full）与左侧语言点（row/preview）都给出可点读按钮，且 hint 是条目 seg。
  assert.match(full, /class="vw-example-en vw-example-play" data-play-seg="7"/);
  assert.match(full, /class="vw-context-en vw-context-play" data-play-seg="7"/);
  assert.match(preview, /data-play-seg="7"/);
  assert.ok(calls.some(([, hint]) => hint === 7), 'entry seg hint reaches the resolver');

  // 引用原文句即使无法靠文本整句匹配，也能借校验后的 hint 点读。
  const word = LVocabUI.normalizeEntry({
    kind: 'words',
    item: { word: 'bag', seg: 12, meanings: [{ meaning: '袋子', examples: [{ en: 'A large purple tote bag.' }] }] },
  }, { en: 'A large purple tote bag.', zh: '' });
  assert.match(LVocabUI.renderFull(word), /data-play-seg="7"/);
  LVocabUI.setSegResolver(null);
});
