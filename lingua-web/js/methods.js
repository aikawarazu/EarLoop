/* methods.js — 学习方法页。方法论骨架逆向自 VEL（yueshu365）的四种练法，
   文案与步骤按本应用的能力重写，并把每种方法映射到学习页的具体开关。 */
(function (global) {
  'use strict';
  var C = global.LCore;

  var METHODS = [
    {
      id: 'echo',
      no: '01',
      title: 'Echo · 回音复述法',
      audience: '入门起步 · 一句一句来',
      desc: '听完一句先暂停，在脑子里回响一遍，再模仿着说出来。给声音留出消化的时间，重点体会发音、重音与情绪。',
      setup: { mode: 'both', pauseEach: true, loopCount: 2, loop: 'sentence', rate: 1 },
      cta: '用「双语 + 句停」练这一期',
      steps: [
        ['听一个完整的句子', '播放一句或一个完整意群，听清后暂停。先在心里回响刚才的声音，再准备开口。'],
        ['模仿原声复述', '用相近的节奏、重音和语调复述一遍。卡住就回听，不必急着进下一句。'],
        ['逐渐拉长复述内容', '短句熟了再试长句或连续几个意群，让一次能记住并说出的内容慢慢变多。']
      ],
      tools: '学习页开「句停」，配合单句循环 2 次；熟悉后用跟读面板录下自己的复述，与原声对照。'
    },
    {
      id: 'shadowing',
      no: '02',
      title: 'Shadowing · 影子跟读法',
      audience: '节奏训练 · 紧贴原声',
      desc: '像影子一样跟着说话者，保持短暂延迟，一边听一边说。练的是捕捉声音与连续表达，而不是逐字翻译。',
      setup: { mode: 'both', pauseEach: false, loopCount: 1, loop: 'off', rate: 0.75 },
      cta: '用「0.75× 连读」练这一期',
      steps: [
        ['先盲听，抓住大意', '选一段语速适中的材料，不看文本听 2–3 遍，先理解话题和主要信息。'],
        ['看着文本跟上节奏', '打开原文随音频同步跟读。跟不上就降到 0.75–0.8 倍速，再逐渐恢复原速，此时优先保节奏。'],
        ['隐藏文本，尝试脱稿', '只凭声音跟读。跟不上整句时先跟实词或句末几个词，再逐步补全。'],
        ['录音，找到薄弱处', '对照原声检查重音、语调和卡顿位置。挑最不顺的几句单独练，再回到完整片段。']
      ],
      tools: '用「盲听」「倍速」「片段复读」；一轮结束后到跟读面板录音回放，检查自己的节奏。'
    },
    {
      id: 'ls',
      no: '03',
      title: '100LS · 影视听说循环法',
      audience: '兴趣驱动 · 分段反复听说',
      desc: '围绕一部喜欢的影视作品，分阶段理解、精听、模仿。「100」强调充分重复，进度以「能听懂、能跟上」为准，而不是机械刷遍数。',
      setup: { mode: 'both', pauseEach: false, loopCount: 1, loop: 'ab', rate: 1 },
      cta: '用「双语 + 片段复读」练这一期',
      steps: [
        ['中文字幕看懂剧情', '先完整看一遍，理解人物、情节和对话含义，为后面建立语境。'],
        ['英文字幕梳理语言', '再看一遍英文，记下生词和没听清的句子，查清含义，留意原声怎么表达。'],
        ['分成 5–10 分钟的小段', '隐藏字幕先听一遍，再逐句暂停、模仿跟读。把练习集中在一个片段，熟了再进下一段。'],
        ['反复听说，练到顺耳', '围绕不熟的台词循环练，逐渐达到能听懂、能跟上、不卡壳。'],
        ['完整检验，再尝试输出', '练过所有片段后无字幕完整看一遍。挑实用表达造句、复述剧情，或用在真实对话里。']
      ],
      tools: '双语 → 仅原文 → 盲听 逐步减少提示；用 A-B 片段复读集中练，把想再练的台词加入收藏。'
    },
    {
      id: 'intensive',
      no: '04',
      title: '尚雯婕法 · 深度精听与背诵',
      audience: '进阶挑战 · 需要整块时间',
      desc: '围绕一段材料完成听写、核对、理解与原速背诵。练习量较大，适合愿意反复打磨细节的学习者。',
      setup: { mode: 'en', pauseEach: true, loopCount: 3, loop: 'sentence', rate: 1 },
      cta: '用「仅原文 + 句停」开始听写',
      steps: [
        ['选择准确、陌生的材料', '选约 20 分钟、此前没接触过的新闻或访谈，先确认有可供核对的原文。'],
        ['盲听并逐句听写', '逐句暂停写下听到的内容。听不清就反复回听，尽量按发音记录，再标出仍无法确认的部分。'],
        ['对照原文，吃透细节', '核对并修改听写，查清生词、句型、连读和弱读，同时理解上下文逻辑。'],
        ['按意群背诵，接近原速', '充分理解后按意思单位背诵，逐渐接近原声语速。难点单独循环，再串成完整段落。']
      ],
      tools: '用「听写」全句比对、差异词标红；显示原文后核对；结合单句循环与录音回放逐段完成背诵。'
    }
  ];

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function render(box) {
    if (!box) return;
    var hasUnit = !!(window.LApp && window.LApp.ctx().unit);
    box.innerHTML = ''
      + '<section class="method-choice">'
      + '  <span class="mc-ratio" aria-hidden="true">70%</span>'
      + '  <div><h3>先选对材料，再开始练</h3>'
      + '  <p>优先选不看字幕能听懂约 70% 的材料：大意抓得住，也留有价值得练的细节。'
      + '  刚起步从 Echo 或 Shadowing 入手；喜欢影视情节可以走 100LS；有整块时间、愿意深挖细节，再上深度精听。</p></div>'
      + '</section>'
      + (hasUnit ? '' : '<p class="method-tip">还没有打开任何一期。先从教材库选一期，再回来点「开始练」即可自动套用模式与开关。</p>')
      + '<div class="method-grid">'
      + METHODS.map(function (m) {
        return '<article class="method-card">'
          + '<header class="method-head"><span class="method-no">' + m.no + '</span>'
          + '<div><div class="method-aud">' + esc(m.audience) + '</div>'
          + '<h3>' + esc(m.title) + '</h3></div></header>'
          + '<p class="method-desc">' + esc(m.desc) + '</p>'
          + '<ol class="method-steps">'
          + m.steps.map(function (s) {
            return '<li><b>' + esc(s[0]) + '</b><span>' + esc(s[1]) + '</span></li>';
          }).join('')
          + '</ol>'
          + '<aside class="method-tools"><b>在学习页这样用</b><span>' + esc(m.tools) + '</span></aside>'
          + '<button class="btn primary method-go" data-method="' + m.id + '">' + esc(m.cta) + '</button>'
          + '</article>';
      }).join('')
      + '</div>'
      + '<section class="method-closing"><h3>把每次练习收在一次复盘里</h3>'
      + '<p>选一小段材料，完成一轮听与说，记下今天最容易卡住的句子。下次先回听、再复述，顺畅后再加新内容。'
      + '持续检查自己能否脱离字幕理解和表达，比单纯累积播放次数更有帮助。</p></section>';

    box.onclick = function (e) {
      var b = e.target.closest('.method-go');
      if (!b) return;
      apply(b.dataset.method);
    };
  }

  function apply(id) {
    var m = null;
    METHODS.forEach(function (x) { if (x.id === id) m = x; });
    if (!m || !window.LApp) return;
    var A = window.LApp, ctx = A.ctx();
    if (!ctx.unit) { A.toast('先从教材库选一期，再回来用这套方法'); A.showView('library'); return; }
    var s = C.state().settings;
    s.subMode = m.setup.mode;
    s.pauseEach = !!m.setup.pauseEach;
    s.loop = m.setup.loop || 'off';
    s.loopCount = m.setup.loopCount || 1;
    C.save();
    if (window.LModes) {
      window.LModes.set(m.setup.mode, { keepPause: true });
      window.LModes.applyPlayback();
    }
    var p = ctx.player;
    p.setPauseEach(!!m.setup.pauseEach);
    p.setLoopCount(m.setup.loopCount || 1);
    p.setLoop(m.setup.loop || 'off');
    p.setRate(m.setup.rate || 1);
    C.state().settings.rate = m.setup.rate || 1; C.save();
    A.showView('study');
    if (A.updateControls) A.updateControls();
    if (window.LModes) window.LModes.applyChrome();
    if (p.segments && p.segments.length) {
      p.seekTo(p.segments[0].start);
      p.h.onSegment && p.h.onSegment(0, p.segments[0]);
      p.cur = 0;
    }
    A.toast('已切到「' + (window.LModes ? window.LModes.def().label : m.setup.mode) + '」：' + m.title);
  }

  global.LMethods = { render: render, list: function () { return METHODS.slice(); }, apply: apply };
})(window);
