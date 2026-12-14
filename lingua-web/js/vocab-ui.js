(function (global) {
  'use strict';

  // 由学习页注入：把例句原文映射回字幕句下标（-1 表示不是原文引用）。
  // 渲染层保持纯函数，是否可点击发音取决于调用方能否定位到真实音频句。
  var segResolver = null;
  function setSegResolver(fn) { segResolver = typeof fn === 'function' ? fn : null; }

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (character) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character];
    });
  }

  function examplesOf(value) {
    var examples = [];
    if (!Array.isArray(value)) return examples;
    value.some(function (example) {
      var en = '', zh = '';
      if (typeof example === 'string') {
        en = example;
      } else if (example && typeof example === 'object' && !Array.isArray(example)) {
        en = example.en || example.source || example.example_source || '';
        zh = example.zh || example.target || example.example_target || '';
      }
      if (typeof en !== 'string' || typeof zh !== 'string' || (!en.trim() && !zh.trim())) return false;
      examples.push({ en: en, zh: zh });
      return examples.length >= 3;
    });
    return examples;
  }

  function normalizeEntry(input, segment) {
    var source = input && typeof input === 'object' ? input : {};
    var item = source.item && typeof source.item === 'object' ? source.item : source;
    if (!item || typeof item !== 'object' || Array.isArray(item)) item = {};
    var kind = source.kind === 'phrases' || source.kind === 'grammar' ? source.kind : 'words';
    var meanings = Array.isArray(item.meanings) ? item.meanings.map(function (meaning) {
      var value = meaning && typeof meaning === 'object' ? meaning : {};
      return {
        pos: value.pos || '',
        definitionEn: value.definition_en || '',
        meaning: value.meaning || '',
        examples: examplesOf(value.examples),
      };
    }) : [];
    meanings = meanings.filter(function (meaning) {
      return hasText(meaning.pos) || hasText(meaning.definitionEn) || hasText(meaning.meaning) || meaning.examples.length > 0;
    });
    if (!meanings.length && (item.meaning || item.pos)) {
      meanings.push({ pos: item.pos || '', definitionEn: '', meaning: item.meaning || '', examples: [] });
    }
    var pronunciations = [];
    var seen = Object.create(null);
    if (Array.isArray(item.pronunciations)) {
      item.pronunciations.forEach(function (pronunciation) {
        if (!pronunciation || typeof pronunciation !== 'object') return;
        var accent = pronunciation.accent;
        var ipa = pronunciation.ipa;
        if ((accent !== 'us' && accent !== 'uk') || typeof ipa !== 'string' || !ipa.trim()) return;
        ipa = ipa.trim();
        if (seen[accent]) return;
        seen[accent] = true;
        pronunciations.push({ accent: accent, ipa: ipa });
      });
    }
    var context = segment && typeof segment === 'object'
      ? { en: segment.en || '', zh: segment.zh || '' } : null;
    return {
      kind: kind,
      item: item,
      snapshot: Object.assign({}, item),
      index: source.index != null ? source.index : item.index,
      title: item.word || item.phrase || item.title || '',
      category: kind === 'words' ? '词汇' : kind === 'phrases' ? '表达' : '其他',
      phonetic: item.phonetic || '',
      pronunciations: pronunciations,
      meanings: meanings,
      note: item.note || item.usage || item.definition || '',
      structure: item.structure || '',
      examples: examplesOf(item.examples),
      context: context,
      seg: item.seg,
    };
  }

  function hasText(value) {
    return value != null && String(value).trim() !== '';
  }

  function firstPronunciation(entry) {
    var pronunciations = Array.isArray(entry.pronunciations) ? entry.pronunciations : [];
    for (var i = 0; i < pronunciations.length; i++) {
      var pronunciation = pronunciations[i];
      if (pronunciation && typeof pronunciation === 'object' && hasText(pronunciation.ipa)) return pronunciation;
    }
    return null;
  }

  function firstPhonetic(entry) {
    var pronunciation = firstPronunciation(entry);
    return pronunciation ? pronunciation.ipa : hasText(entry.phonetic) ? entry.phonetic : '';
  }

  function renderRow(entry) {
    var value = entry && typeof entry === 'object' ? entry : {};
    if (!hasText(value.title)) return '';
    var meanings = Array.isArray(value.meanings) ? value.meanings : [];
    var preferred = meanings[0] && typeof meanings[0] === 'object' ? meanings[0] : {};
    var pos = preferred.pos || '';
    var meaning = preferred.meaning || value.note || '';
    var kind = value.kind === 'phrases' || value.kind === 'grammar' ? value.kind : 'words';
    var variant = kind === 'phrases' ? 'vw-phrase' : kind === 'grammar' ? 'vw-grammar' : 'vw-word';
    var index = value.index == null ? -1 : value.index;
    var phonetic = firstPhonetic(value);
    return '<div class="vocab-list-row ' + variant + '" data-vocab-kind="' + esc(kind) +
      '" data-vocab-index="' + esc(index) + '"><button type="button" class="vocab-row-open">' +
      '<span class="vw-h"><b class="vw-title">' + esc(value.title) + '</b></span>' +
      (hasText(phonetic) ? '<span class="vw-ph">' + esc(phonetic) + '</span>' : '') +
      (hasText(pos) || hasText(meaning) ? '<span class="vw-m">' +
        (hasText(pos) ? '<i class="vw-pos">' + esc(pos) + '</i>' : '') + esc(meaning) + '</span>' : '') +
      '</button><span class="vw-row-actions">' +
      '<button type="button" class="vw-row-action" data-vocab-action="speak" data-speak="' + esc(value.title) +
      '" aria-label="朗读 ' + esc(value.title) + '">♪</button>' +
      '<button type="button" class="vw-row-action" data-vocab-action="add" data-vocab-title="' + esc(value.title) +
      '" aria-label="加入生词本 ' + esc(value.title) + '">+</button></span></div>';
  }

  function renderScreen(entry) {
    var value = entry && typeof entry === 'object' ? entry : {};
    if (!hasText(value.title)) return '';
    var meanings = Array.isArray(value.meanings) ? value.meanings : [];
    var preferred = meanings[0] && typeof meanings[0] === 'object' ? meanings[0] : {};
    var pos = preferred.pos || '';
    var meaning = preferred.meaning || value.note || '';
    var kind = value.kind === 'phrases' || value.kind === 'grammar' ? value.kind : 'words';
    var variant = kind === 'phrases' ? 'vw-phrase' : kind === 'grammar' ? 'vw-grammar' : 'vw-word';
    var phonetic = firstPhonetic(value);
    return '<span class="screen-vocab-row ' + variant + '"><b class="vw-title">' + esc(value.title) + '</b>' +
      (hasText(phonetic) ? '<span class="vw-ph">' + esc(phonetic) + '</span>' : '') +
      (hasText(pos) || hasText(meaning) ? '<span class="vw-m">' +
        (hasText(pos) ? '<i class="vw-pos">' + esc(pos) + '</i>' : '') + esc(meaning) + '</span>' : '') +
      '</span>';
  }

  function renderCompact(entry) {
    var value = entry && typeof entry === 'object' ? entry : {};
    if (!hasText(value.title)) return '';
    var meanings = Array.isArray(value.meanings) ? value.meanings : [];
    var preferred = meanings[0] && typeof meanings[0] === 'object' ? meanings[0] : {};
    var pos = preferred.pos || '';
    var meaning = preferred.meaning || value.note || '';
    var kind = value.kind === 'phrases' || value.kind === 'grammar' ? value.kind : 'words';
    var category = value.category || (kind === 'words' ? '词汇' : kind === 'phrases' ? '表达' : '其他');
    var variant = kind === 'phrases' ? 'vw-phrase' : kind === 'grammar' ? 'vw-grammar' : 'vw-word';
    var index = value.index == null ? -1 : value.index;
    return '<span class="vocab-ui-row ' + variant + '" data-vocab-kind="' + esc(kind) +
      '" data-vocab-index="' + esc(index) + '"><span class="vw-h"><b class="vw-title">' + esc(value.title) +
      '</b><span class="vw-category">' + esc(category) + '</span></span>' +
      (hasText(value.phonetic) ? '<span class="vw-ph">' + esc(value.phonetic) + '</span>' : '') +
      (hasText(pos) || hasText(meaning) ? '<span class="vw-m">' +
        (hasText(pos) ? '<i class="vw-pos">' + esc(pos) + '</i>' : '') + esc(meaning) + '</span>' : '') +
      '</span>';
  }

  // 例句/上下文引用原文时，把条目自带的 seg 作为提示交给 resolver 校验：
  // resolver 拿真实字幕句比对，命中才返回可点读的句号；否则退回文本匹配。
  // 旧实现只做归一化整句文本匹配，一旦音轨分段与教材不同步就按钮消失，用户就无法点读。
  function playableSeg(text, hintSeg) {
    if (!hasText(text) || !segResolver) return -1;
    var seg = segResolver(text, hintSeg);
    return typeof seg === 'number' && isFinite(seg) && seg >= 0 ? seg : -1;
  }

  function exampleHtml(examples, className, entry) {
    if (!Array.isArray(examples)) return '';
    return examples.map(function (example) {
      if (!example || typeof example !== 'object') return '';
      var seg = playableSeg(example.en, entry && entry.seg);
      var playable = seg >= 0;
      var enHtml = hasText(example.en)
        ? (playable
          ? '<button type="button" class="vw-example-en vw-example-play" data-play-seg="' + seg +
            '" title="点击跳到原文并播放">' + esc(example.en) + '<span class="vw-example-play-ico" aria-hidden="true">▶</span></button>'
          : '<div class="vw-example-en">' + esc(example.en) + '</div>')
        : '';
      return '<div class="' + className + '">' + enHtml +
        (hasText(example.zh) ? '<div class="vw-example-zh">' + esc(example.zh) + '</div>' : '') +
        '</div>';
    }).join('');
  }

  function contextHtml(context, entry) {
    if (!context || typeof context !== 'object' || (!hasText(context.en) && !hasText(context.zh))) return '';
    var seg = hasText(context.en) ? playableSeg(context.en, entry && entry.seg) : -1;
    return '<div class="vw-context">' +
      (hasText(context.en)
        ? (seg >= 0
          ? '<button type="button" class="vw-context-en vw-context-play" data-play-seg="' + seg +
            '" title="点击跳到原文并播放">' + esc(context.en) + '<span class="vw-example-play-ico" aria-hidden="true">▶</span></button>'
          : '<div class="vw-context-en">' + esc(context.en) + '</div>')
        : '') +
      (hasText(context.zh) ? '<div class="vw-context-zh">' + esc(context.zh) + '</div>' : '') +
      '</div>';
  }

  function pronunciationHtml(entry) {
    var pronunciations = Array.isArray(entry.pronunciations) ? entry.pronunciations : [];
    if (!pronunciations.length && hasText(entry.phonetic)) {
      pronunciations = [{ accent: '', ipa: entry.phonetic }];
    }
    return pronunciations.map(function (pronunciation) {
      if (!pronunciation || typeof pronunciation !== 'object' || !hasText(pronunciation.ipa)) return '';
      var accent = pronunciation.accent === 'uk' ? 'UK' : pronunciation.accent === 'us' ? 'US' : '';
      var lang = accent === 'UK' ? 'en-GB' : 'en-US';
      return '<button type="button" class="vw-pron" data-speak="' + esc(entry.title) +
        '" data-accent="' + esc(lang) + '" aria-label="' + esc((accent ? accent + ' ' : '') + '朗读 ' + entry.title) + '">' +
        (accent ? '<span class="vw-accent">' + accent + '</span>' : '') +
        '<span class="vw-ipa">' + esc(pronunciation.ipa) + '</span><span class="vw-speak-icon" aria-hidden="true">♪</span></button>';
    }).join('');
  }

  function meaningsHtml(entry) {
    var meanings = Array.isArray(entry.meanings) ? entry.meanings : [];
    return meanings.map(function (meaning, index) {
      if (!meaning || typeof meaning !== 'object') return '';
      var examples = Array.isArray(meaning.examples) ? meaning.examples : [];
      return '<li class="vw-meaning">' +
        (hasText(meaning.pos) ? '<span class="vw-pos">' + esc(meaning.pos) + '</span>' : '') +
        (hasText(meaning.definitionEn) ? '<div class="vw-definition-en">' + esc(meaning.definitionEn) + '</div>' : '') +
        (hasText(meaning.meaning) ? '<div class="vw-definition-zh">' + esc(meaning.meaning) + '</div>' : '') +
        exampleHtml(examples, 'vw-example', entry) +
        '</li>';
    }).join('');
  }

  function actionsHtml(entry, includeCopy) {
    var html = '<div class="vw-actions">' +
      '<button type="button" class="vw-action primary" data-vocab-action="speak" data-speak="' + esc(entry.title) + '">♪ 朗读</button>' +
      '<button type="button" class="vw-action" data-vocab-action="add" data-vocab-title="' + esc(entry.title) + '">+ 加入生词本</button>';
    if (includeCopy !== false) {
      html += '<button type="button" class="vw-action" data-vocab-action="copy" data-vocab-title="' + esc(entry.title) + '">复制</button>';
    }
    return html + '</div>';
  }

  function firstExample(entry, meaning) {
    var lists = [meaning && meaning.examples, entry.examples];
    for (var i = 0; i < lists.length; i++) {
      var examples = lists[i];
      if (!Array.isArray(examples)) continue;
      for (var j = 0; j < examples.length; j++) {
        var example = examples[j];
        if (example && typeof example === 'object' && (hasText(example.en) || hasText(example.zh))) return example;
      }
    }
    return null;
  }

  function renderPreview(entry) {
    var value = entry && typeof entry === 'object' ? entry : {};
    if (!hasText(value.title)) return '';
    var kind = value.kind === 'phrases' || value.kind === 'grammar' ? value.kind : 'words';
    var category = value.category || (kind === 'words' ? '词汇' : kind === 'phrases' ? '表达' : '其他');
    var variant = kind === 'phrases' ? 'vw-phrase' : kind === 'grammar' ? 'vw-grammar' : 'vw-word';
    var index = value.index == null ? -1 : value.index;
    var meanings = Array.isArray(value.meanings) ? value.meanings : [];
    var preferred = meanings[0] && typeof meanings[0] === 'object' ? meanings[0] : {};
    var pos = preferred.pos || '';
    var meaning = preferred.meaning || value.note || '';
    var first = firstPronunciation(value);
    var pronunciations = first ? [first] : [];
    var pronunciation = pronunciationHtml({
      title: value.title, phonetic: value.phonetic, pronunciations: pronunciations,
    });
    var example = firstExample(value, preferred);
    return '<article class="vocab-detail vocab-preview ' + variant + '" data-vocab-kind="' + esc(kind) +
      '" data-vocab-index="' + esc(index) + '"><header class="vw-head">' +
      '<div class="vw-badges"><span class="vw-category">' + esc(category) + '</span></div>' +
      '<h2 class="vw-title">' + esc(value.title) + '</h2>' +
      '<div class="vw-pronunciations">' + pronunciation + '</div></header>' +
      (hasText(meaning) ? '<div class="vw-definition-zh">' + esc(meaning) + '</div>' : '') +
      (example ? exampleHtml([example], 'vw-example', value) : '') +
      actionsHtml(value, false) + '</article>';
  }

  function renderFull(entry, options) {
    var value = entry && typeof entry === 'object' ? entry : {};
    if (!hasText(value.title)) return '';
    var kind = value.kind === 'phrases' || value.kind === 'grammar' ? value.kind : 'words';
    var category = value.category || (kind === 'words' ? '词汇' : kind === 'phrases' ? '表达' : '其他');
    var variant = kind === 'phrases' ? 'vw-phrase' : kind === 'grammar' ? 'vw-grammar' : 'vw-word';
    var index = value.index == null ? -1 : value.index;
    var meanings = Array.isArray(value.meanings) ? value.meanings : [];
    var hasExamples = (Array.isArray(value.examples) && value.examples.length > 0) || meanings.some(function (meaning) {
      return meaning && Array.isArray(meaning.examples) && meaning.examples.length > 0;
    });
    var positions = [];
    meanings.forEach(function (meaning) {
      if (meaning && hasText(meaning.pos) && positions.indexOf(meaning.pos) < 0) positions.push(meaning.pos);
    });
    var meaningList = meaningsHtml(value);
    return '<article class="vocab-detail ' + variant + '" data-vocab-kind="' + esc(kind) +
      '" data-vocab-index="' + esc(index) + '"><header class="vw-head">' +
      '<div class="vw-badges"><span class="vw-category">' + esc(category) + '</span>' +
      (positions.length ? '<span class="vw-pos-list">' + esc(positions.join(' / ')) + '</span>' : '') + '</div>' +
      '<h2 class="vw-title">' + esc(value.title) + '</h2>' +
      '<div class="vw-pronunciations">' + pronunciationHtml(value) + '</div></header>' +
      (meaningList ? '<ol class="vw-meanings">' + meaningList + '</ol>' : '') +
      ((!hasExamples || (options && options.alwaysIncludeContext)) ? contextHtml(value.context, value) : '') +
      (kind !== 'words' && hasText(value.structure) ? '<div class="vw-structure">' + esc(value.structure) + '</div>' : '') +
      exampleHtml(value.examples, 'vw-example', value) +
      (hasText(value.note) ? '<div class="vw-note">' + esc(value.note) + '</div>' : '') +
      actionsHtml(value) + '</article>';
  }

  function counts(content) {
    var source = content && typeof content === 'object' ? content : {};
    var words = Array.isArray(source.words) ? source.words.length : 0;
    var phrases = Array.isArray(source.phrases) ? source.phrases.length : 0;
    var other = Array.isArray(source.grammar) ? source.grammar.length : 0;
    return { all: words + phrases + other, words: words, phrases: phrases, other: other };
  }

  global.LVocabUI = { esc: esc, normalizeEntry: normalizeEntry, renderCompact: renderCompact, renderPreview: renderPreview, renderRow: renderRow, renderScreen: renderScreen, renderFull: renderFull, counts: counts, setSegResolver: setSegResolver };
})(window);
