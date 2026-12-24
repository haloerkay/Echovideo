(async () => {
  'use strict';

  const data = JSON.parse(document.getElementById('report-search').textContent);
  async function unpack(packed, charset) {
    const alphabet = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%()*+,-.:;=?@[]^_{|}';
    const bytes = new Uint8Array((packed.length - 1) / 5 * 4);
    for (let i = 1, offset = 0; i < packed.length; i += 5, offset += 4) {
      let value = 0;
      for (let n = 0; n < 5; n++) value = value * 85 + alphabet.indexOf(packed[i + n]);
      for (let n = 3; n >= 0; n--) {
        bytes[offset + n] = value & 255;
        value >>>= 8;
      }
    }
    const decoded = new Blob([bytes.subarray(0, bytes.length - Number(packed[0]))])
      .stream().pipeThrough(new DecompressionStream('gzip'));
    return new TextDecoder(charset, {fatal:true}).decode(await new Response(decoded).arrayBuffer());
  }
  if (data.packedStyle) document.getElementById('report-style').textContent = await unpack(data.packedStyle, 'utf-8');
  let originals = data.originalSearchPool;
  if (data.packedOriginals) {
    const rows = JSON.parse(await unpack(data.packedOriginals, 'gb18030'));
    originals = rows.map(([text, source, playbackMs, likes, createdAt, authorNickname, reply]) =>
      ({text, source, playbackMs, likes, createdAt, authorNickname, reply}));
  }
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const colors = ['#D95338', '#1E7A65', '#B86B11', '#4B6584', '#806393', '#917458', '#356B64'];
  const avatars = ['#4A6B5D', '#8E6B3E', '#6B5B7B', '#4B6584', '#5B7052'];
  const localDate = new Intl.DateTimeFormat('sv-SE', {timeZone: 'Asia/Shanghai', dateStyle: 'short'});
  const number = new Intl.NumberFormat('zh-CN');
  const totalOriginals = data.originalTotal;
  const sampled = Number.isInteger(totalOriginals) && totalOriginals > originals.length;
  const included = number.format(originals.length);
  const coverage = document.querySelector('.search-coverage');
  if (sampled && coverage) {
    const basis = document.getElementById('timeline') ? '统计、词云与时间轴'
      : document.getElementById('words') ? '统计与词云' : '统计';
    coverage.textContent = '上方' + basis + '已覆盖全部 ' + number.format(totalOriginals)
      + ' 条留言；受单页体积限制，下方搜索收录其中高互动与各时段代表原话共 ' + included + ' 条';
    coverage.hidden = false;
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function svg(tag, attributes, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function clock(ms) {
    const seconds = Math.floor(ms / 1000);
    return String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
  }

  function addQuoteText(node, text, word) {
    if (!word) {
      node.textContent = text;
      return;
    }
    const folded = text.toLowerCase();
    const key = word.toLowerCase();
    let offset = 0;
    for (let hit = folded.indexOf(key); hit >= 0; hit = folded.indexOf(key, offset)) {
      node.append(text.slice(offset, hit), element('mark', '', text.slice(hit, hit + key.length)));
      offset = hit + key.length;
    }
    node.append(text.slice(offset));
  }

  function quote(row, word, showDate = true) {
    const sent = row.createdAt && Number.isFinite(Date.parse(row.createdAt)) ? row.createdAt : null;
    if (row.source === 'DANMAKU') {
      const line = element('div', 'kw-dm-row');
      const pill = element('div', 'dm-pill');
      const content = element('span', 'dm-text');
      addQuoteText(content, row.text, word);
      pill.append(element('span', 'dm-time', '▶ ' + (Number.isFinite(row.playbackMs) ? clock(row.playbackMs) : '弹幕')), content);
      if (Number.isInteger(row.count) && row.count > 1) {
        const badge = element('span', 'dm-count', '×' + row.count);
        badge.setAttribute('aria-label', '共出现 ' + number.format(row.count) + ' 次');
        pill.append(badge);
      }
      line.append(pill);
      if (showDate && sent) {
        const date = element('time', 'kw-dm-date', localDate.format(new Date(sent)));
        date.dateTime = sent;
        line.append(date);
      }
      return line;
    }

    const card = element('div', 'cm-row');
    const name = row.authorNickname || '观众';
    const avatar = element('span', 'cm-avatar', Array.from(name)[0]);
    avatar.setAttribute('aria-hidden', 'true');
    avatar.style.setProperty('--av-bg', avatars[name.codePointAt(0) % avatars.length]);
    const body = element('div', 'cm-content');
    const head = element('div', 'cm-head');
    head.append(element('span', 'cm-author', name));
    if (row.reply) head.append(element('span', 'cm-reply-tag', '回复评论'));
    if (sent) {
      const date = element('time', 'cm-date', localDate.format(new Date(sent)));
      date.dateTime = sent;
      head.append(date);
    }
    const text = element('blockquote', 'cm-body');
    addQuoteText(text, row.text, word);
    body.append(head, text);
    if (Number.isFinite(row.likes)) {
      const foot = element('div', 'cm-foot');
      const like = element('span', 'cm-like');
      const icon = svg('svg', {width:14,height:14,viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-width':2,'aria-hidden':true});
      icon.append(svg('path', {d:'M7 10v10H3V10zm0 0 4-7c2 0 3 2 2 5h5a2 2 0 0 1 2 2l-2 8a2 2 0 0 1-2 2H7'}));
      like.append(icon, number.format(row.likes) + ' 赞');
      foot.append(like);
      body.append(foot);
    }
    card.append(avatar, body);
    return card;
  }

  function feed(container, matchingRows, selectedWord) {
    const buttons = [...container.querySelectorAll('[data-filter]')];
    const list = container.querySelector('.result-list');
    const query = container.querySelector('.original-query');
    let source = 'ALL';
    function draw() {
      const value = query.value.trim();
      const key = value.toLowerCase();
      const candidates = matchingRows();
      const rows = key ? candidates.filter(row => row.text.toLowerCase().includes(key)) : candidates;
      const counts = {ALL:rows.length, COMMENT:0, DANMAKU:0};
      for (const row of rows) counts[row.source]++;
      for (const button of buttons) {
        const active = source === button.dataset.filter;
        button.classList.toggle('is-active', active);
        button.setAttribute('aria-pressed', String(active));
        button.lastElementChild.textContent = number.format(counts[button.dataset.filter]);
      }
      const filtered = source === 'ALL' ? rows : rows.filter(row => row.source === source);
      const word = value || selectedWord();
      list.replaceChildren();
      let displayed = 0;
      const next = element('button', 'btn-outline', '显示更多原话');
      next.type = 'button';
      function showNext() {
        next.remove();
        const chunk = filtered.slice(displayed, displayed + 60);
        list.append(...chunk.map(row => quote(row, word)));
        displayed += chunk.length;
        if (displayed < filtered.length) list.append(next);
      }
      next.addEventListener('click', showNext);
      showNext();
      if (!filtered.length) list.append(element('p', 'kw-empty', '此筛选下没有原话。'));
      list.scrollTop = 0;
    }
    for (const button of buttons) button.addEventListener('click', () => {
      source = button.dataset.filter;
      draw();
    });
    query.addEventListener('input', draw);
    return function refresh() {
      source = 'ALL';
      draw();
    };
  }

  function connectNavigation() {
    const bar = document.querySelector('.top-bar');
    let last = window.scrollY;
    window.addEventListener('scroll', () => {
      const at = window.scrollY;
      if (at < 24 || Math.abs(at - last) > 3) {
        bar.classList.toggle('is-hidden', at >= 24 && at > last);
        last = at;
      }
    }, {passive:true});

    let flashTimer;
    let highlighted;
    for (const link of document.querySelectorAll('a[href^="#"]')) {
      link.addEventListener('click', event => {
        const target = document.getElementById(link.getAttribute('href').slice(1));
        if (!target) return;
        // A fragment link inside srcdoc otherwise resolves against the host document.
        event.preventDefault();
        target.tabIndex = -1;
        target.focus({preventScroll:true});
        target.scrollIntoView({behavior:reducedMotion.matches ? 'instant' : 'smooth'});
        if (link.classList.contains('switch-btn')) {
          for (const item of bar.querySelectorAll('.switch-btn')) item.classList.toggle('is-active', item === link);
        }
        if (!target.classList.contains('cluster-item')) return;
        clearTimeout(flashTimer);
        highlighted?.classList.remove('is-flash');
        target.classList.add('is-flash');
        highlighted = target;
        flashTimer = setTimeout(() => target.classList.remove('is-flash'), 1400);
      });
    }
  }

  async function copyValue(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const field = element('textarea', 'copy-field', text);
      field.value = text;
      field.readOnly = true;
      document.body.append(field);
      field.select();
      let copied = false;
      try {
        copied = document.execCommand('copy');
      } catch {
        copied = false;
      } finally {
        field.remove();
      }
      return copied;
    }
  }

  function connectCopy() {
    for (const button of document.querySelectorAll('[data-copy]')) {
      const label = button.lastElementChild;
      const originalLabel = label.textContent;
      const content = document.getElementById(button.dataset.copy);
      let reset;
      button.hidden = false;
      button.addEventListener('click', async () => {
        const copied = await copyValue(content.textContent);
        label.textContent = copied ? '已复制' : '已选中，请手动复制';
        if (!copied) {
          const range = document.createRange();
          range.selectNodeContents(content);
          const selection = window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
        }
        clearTimeout(reset);
        reset = setTimeout(() => { label.textContent = originalLabel; }, 2400);
      });
    }
  }

  function connectTabs() {
    const tabs = [...document.querySelectorAll('[role="tab"]')];
    if (tabs.length < 2) return;
    function activate(selected, focus) {
      for (const tab of tabs) {
        const active = tab === selected;
        tab.setAttribute('aria-selected', String(active));
        tab.tabIndex = active ? 0 : -1;
        document.getElementById(tab.getAttribute('aria-controls')).hidden = !active;
      }
      if (focus) selected.focus();
    }
    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => activate(tab, false));
      tab.addEventListener('keydown', event => {
        const destination = {ArrowLeft:1-index, ArrowRight:1-index, Home:0, End:tabs.length-1}[event.key];
        if (destination === undefined) return;
        event.preventDefault();
        activate(tabs[destination], true);
      });
    });
  }

  function cloudLayout(words, mobile) {
    const width = mobile ? 360 : 840;
    const height = mobile ? 330 : 310;
    const measure = document.createElement('canvas').getContext('2d');
    const placed = [];
    for (const [index, word] of words.entries()) {
      const vertical = index >= 2 && index % 4 === 2 && Array.from(word.label).length <= 8;
      const size = Math.round((mobile ? 13 : 17) + word.weight * (mobile ? 20 : 29));
      measure.font = word.bold + ' ' + size + 'px "PingFang SC","Microsoft YaHei","Segoe UI",sans-serif';
      const measured = measure.measureText(word.label).width + 10;
      const rotation = vertical ? -90 : 0;
      const w = vertical ? size + 7 : measured;
      const h = vertical ? measured : size + 7;
      for (let step = 0; step < 1600; step++) {
        const angle = step * 0.16 + index * 2.4;
        const r = step * 0.27;
        const x = width / 2 + (mobile ? 1.12 : 2.45) * r * Math.cos(angle);
        const y = height / 2 + r * Math.sin(angle);
        const left = x - w / 2, right = x + w / 2, top = y - h / 2, bottom = y + h / 2;
        if (left < 5 || right > width - 5 || top < 5 || bottom > height - 5) continue;
        if (placed.some(box => left < box.right && right > box.left && top < box.bottom && bottom > box.top)) continue;
        placed.push({word, size, rotation, x, y, left, right, top, bottom});
        break;
      }
    }
    return {width, height, placed};
  }

  function connectExplorer() {
    const panel = document.getElementById('words');
    const stage = document.getElementById('wc-canvas');
    const cloud = document.getElementById('wc-svg');
    const tooltip = document.getElementById('wc-tooltip');
    const ranks = document.getElementById('wc-rank');
    const rankButton = document.getElementById('toggle-rank');
    const browse = document.getElementById('show-all');
    const idle = document.getElementById('kw-idle');
    const results = document.getElementById('kw-feed');
    const close = document.getElementById('collapse-feed');
    const status = document.getElementById('kw-info');
    const mobile = matchMedia('(max-width: 640px)');
    const folded = originals.map(row => row.text.toLowerCase());
    const available = data.keywords;
    const max = available.length ? Math.max(...available.map(item => item.records), 1) : 1;
    const min = available.length ? Math.min(...available.map(item => item.records)) : max;
    const span = max - min;
    const words = available.map((item, i) => ({
      label:item.word, count:item.records, key:item.word.toLowerCase(), color:colors[i % colors.length],
      weight:Math.pow(item.records / max, 0.62), bold:i < 3 ? 800 : i < 8 ? 700 : 600,
      opacity: i < 3 || span <= 0 ? 1 : Number((0.46 + 0.48 * Math.pow((item.records - min) / span, 0.7)).toFixed(3))
    }));
    let selected = null;
    let rankView = false;
    const matching = () => selected ? originals.filter((row, i) => folded[i].includes(selected.key)) : originals;
    const refresh = feed(results, matching, () => selected?.label);

    function paintSelection() {
      cloud.classList.toggle('has-selection', selected !== null);
      for (const node of panel.querySelectorAll('[data-word]')) {
        const active = node.dataset.word === selected?.label;
        node.classList.toggle('is-selected', active);
        node.setAttribute('aria-pressed', String(active));
      }
    }

    function open(word) {
      selected = word;
      results.querySelector('.original-query').value = '';
      tooltip.hidden = true;
      results.hidden = false;
      idle.hidden = true;
      browse.setAttribute('aria-expanded', 'true');
      status.textContent = word ? '包含「' + word.label + '」' : '';
      paintSelection();
      refresh();
    }

    function choose(word) {
      if (selected !== word) open(word);
      else open(null);
    }

    function drawCloud() {
      const {width, height, placed} = cloudLayout(words, mobile.matches);
      cloud.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
      tooltip.hidden = true;
      cloud.replaceChildren();
      for (const {word, size, rotation, x, y} of placed) {
        const label = word.label + ' · ' + number.format(word.count) + ' 条留言';
        const node = svg('g', {class:'wc-node',role:'button',tabindex:0,'aria-label':label,'data-word':word.label,
          transform:'translate(' + x + ' ' + y + ') rotate(' + rotation + ')'});
        node.style.setProperty('--wc-op', String(word.opacity));
        node.append(svg('text', {fill:word.color,'font-weight':word.bold,'font-size':size,'text-anchor':'middle',
          'dominant-baseline':'central'}, word.label));
        const show = () => {
          tooltip.textContent = label;
          tooltip.style.left = x / width * 100 + '%';
          tooltip.style.top = Math.max(12, y / height * 100) + '%';
          tooltip.hidden = false;
        };
        const hide = () => { tooltip.hidden = true; };
        node.addEventListener('mouseenter', show);
        node.addEventListener('mouseleave', hide);
        node.addEventListener('focus', show);
        node.addEventListener('blur', hide);
        node.addEventListener('click', () => choose(word));
        node.addEventListener('keydown', event => {
          if (event.key !== 'Enter' && event.key !== ' ') return;
          event.preventDefault();
          choose(word);
        });
        cloud.append(node);
      }
      paintSelection();
    }

    for (const word of words) {
      const button = element('button', 'rank-row-btn');
      button.type = 'button';
      button.dataset.word = word.label;
      button.style.setProperty('--wc-c', word.color);
      const track = element('span', 'rank-track');
      const fill = element('span', 'rank-fill');
      fill.style.width = word.count / max * 100 + '%';
      track.append(fill);
      button.append(element('span', 'rank-word', word.label), track, element('span', 'rank-num', number.format(word.count)));
      button.addEventListener('click', () => choose(word));
      ranks.append(button);
    }
    if (words.length) {
      rankButton.hidden = false;
      drawCloud();
      mobile.addEventListener('change', drawCloud);
    } else {
      cloud.hidden = true;
      stage.append(element('p', 'kw-empty', '本次暂无可展示的热词。'));
    }
    rankButton.addEventListener('click', () => {
      rankView = !rankView;
      tooltip.hidden = true;
      stage.hidden = rankView;
      ranks.hidden = !rankView;
      rankButton.setAttribute('aria-pressed', String(rankView));
      rankButton.lastElementChild.textContent = rankView ? '切回词云图' : '切到词频排行';
    });
    if (originals.length) {
      browse.textContent = sampled ? '浏览收录的 ' + included + ' 条原话' : '浏览全部 ' + included + ' 条原话';
      browse.hidden = false;
    }
    browse.addEventListener('click', () => {
      open(null);
      results.querySelector('[data-filter]').focus({preventScroll:true});
    });
    close.addEventListener('click', () => {
      selected = null;
      results.hidden = true;
      idle.hidden = false;
      browse.setAttribute('aria-expanded', 'false');
      paintSelection();
      browse.focus({preventScroll:true});
    });
  }

  function connectTimeline(panel, timeline, peaks) {
    const counts = timeline.counts;
    const step = timeline.bucketMs;
    const top = Math.max(...counts);
    const peakOrder = new Map(peaks.map((bucket, index) => [bucket, index]));
    const chart = svg('svg', {class:'tl-svg',viewBox:'0 0 760 160',role:'group','aria-label':'弹幕热度分布图'});
    const defs = svg('defs', {});
    const chartColors = ['#C9BFA8', ...colors.slice(0, 3)];
    chartColors.forEach((color, i) => {
      const gradient = svg('linearGradient', {id:'bar-gradient-' + i,x1:'0%',y1:'100%',x2:'0%',y2:'0%'});
      gradient.append(svg('stop', {offset:'0%','stop-color':color,'stop-opacity':0.6}), svg('stop', {offset:'100%','stop-color':color}));
      defs.append(gradient);
    });
    chart.append(defs);
    const scale = top < 3 ? top : Math.ceil(top / 2) * 2;
    for (const value of new Set([0, Math.ceil(scale / 2), scale])) {
      const y = 130 - 102 * value / scale;
      chart.append(svg('line', {x1:34,y1:y,x2:742,y2:y,stroke:'#E6E1D6','stroke-dasharray':'3 3'}),
        svg('text', {x:28,y:y+4,'text-anchor':'end',fill:'#8C867A','font-size':11}, value));
    }

    const detail = panel.querySelector('#peak-detail');
    const pills = panel.querySelector('.tl-pills-row');
    const framePool = (data.peakFrames || []).filter(frame => /^[A-Za-z0-9+/=]+$/.test(frame.jpegBase64));
    const controls = [];
    const start = index => timeline.startMs + index * step;
    const end = index => Math.min(start(index) + step, timeline.endMs);
    const range = index => clock(start(index)) + '—' + clock(end(index));
    let active = -1;

    function inspect(index) {
      active = active === index ? -1 : index;
      for (const [bucket, button] of controls) {
        const chosen = bucket === active;
        button.setAttribute('aria-expanded', String(chosen));
        button.classList.toggle('is-active', chosen);
      }
      detail.hidden = active < 0;
      if (active < 0) return;

      const center = start(index) + (end(index) - start(index)) / 2;
      const nearest = framePool.filter(frame => Math.abs(frame.atMs - center) <= Math.max(3000, step / 2))
        .sort((a, b) => Math.abs(a.atMs - center) - Math.abs(b.atMs - center))[0];
      const grid = element('div', 'tl-detail-grid' + (nearest ? '' : ' no-picture'));
      if (nearest) {
        const figure = element('div');
        const image = element('img');
        image.src = 'data:image/jpeg;base64,' + nearest.jpegBase64;
        image.alt = '播放至 ' + clock(nearest.atMs) + ' 的画面';
        figure.append(image, element('div', 'kw-dm-date', '画面参考 ' + clock(nearest.atMs)));
        grid.append(figure);
      }
      const stack = element('div');
      stack.append(element('h3', 'tl-detail-title', range(index) + '　' + number.format(counts[index]) + ' 条弹幕'));
      let samples = (data.peakSamples && data.peakSamples[String(index)]) || null;
      if (samples) {
        samples = samples.map(item => ({text: item.text, source: 'DANMAKU', playbackMs: item.playbackMs, count: item.count}));
      } else {
        const grouped = new Map();
        for (const row of originals) {
          if (row.source !== 'DANMAKU' || !Number.isFinite(row.playbackMs)
              || row.playbackMs < start(index) || row.playbackMs >= end(index)) continue;
          const key = row.text.normalize('NFKC').replace(/\s+/g, ' ').trim().toLowerCase();
          if (!key) continue;
          const existing = grouped.get(key);
          if (existing) existing.count++;
          else grouped.set(key, {text: row.text, source: 'DANMAKU', playbackMs: row.playbackMs, count: 1});
        }
        samples = [...grouped.values()].sort((a, b) => b.count - a.count).slice(0, 6);
      }
      const track = element('div', 'dm-track');
      for (const row of samples) track.append(quote(row, null, false));
      if (!samples.length) stack.append(element('p', 'tl-detail-desc', '本页原话中没有收录该时段的样本。'));
      else stack.append(track);
      grid.append(stack);
      detail.replaceChildren(grid);
    }

    const firstNonzero = counts.findIndex(count => count > 0);
    const startBucket = Math.max(0, firstNonzero - 1);
    const displayed = counts.slice(startBucket);
    const stride = 708 / displayed.length;
    const barWidth = Math.min(34, stride * 0.62);
    const tick = Math.max(1, Math.ceil(displayed.length / 7));
    let lastLabelRight = 0;
    displayed.forEach((count, position) => {
      const index = startBucket + position;
      const leadingRange = position === 0 && startBucket > 0;
      const caption = leadingRange ? clock(timeline.startMs) + '—' + clock(start(firstNonzero)) : clock(start(index));
      const x = 34 + stride * (position + 0.5);
      const height = Math.max(2, count * 102 / scale);
      const colorIndex = 1 + (peakOrder.get(index) ?? -1);
      const isPeak = colorIndex > 0;
      const label = (leadingRange ? caption : range(index)) + '（' + number.format(count) + ' 条弹幕）';
      const bar = svg('rect', {class:isPeak ? 'tl-bar is-peak' : 'tl-bar',x:x-barWidth/2,y:130-height,
        width:barWidth,height,rx:3,fill:'url(#bar-gradient-' + colorIndex + ')'});
      if (isPeak) {
        const color = chartColors[colorIndex];
        chart.append(svg('rect', {x:x-stride*0.43,y:22,width:stride*0.86,height:112,rx:5,fill:color,'fill-opacity':0.10}));
        const button = element('button', 'peak-pill-btn');
        button.type = 'button';
        button.style.setProperty('--pill-c', color);
        button.setAttribute('aria-controls', 'peak-detail');
        button.setAttribute('aria-expanded', 'false');
        const dot = element('span', 'pill-dot');
        dot.setAttribute('aria-hidden', 'true');
        button.append(dot, label, element('span', 'pill-arrow', framePool.length ? '看画面与弹幕 ↓' : '看弹幕 ↓'));
        button.addEventListener('click', () => inspect(index));
        controls.push([index, button]);
        pills.append(button);
        bar.addEventListener('click', () => inspect(index));
      }
      const color = isPeak ? chartColors[colorIndex] : '#787368';
      bar.append(svg('title', {}, label));
      chart.append(bar);
      if (isPeak) chart.append(svg('text', {x,y:124-height,'text-anchor':'middle',fill:color,'font-size':11,'font-weight':700}, count));
      if (position % tick === 0 || isPeak) {
        // Allow for the larger mobile font and the full leading-range label.
        const labelWidth = caption.length * 11;
        const labelLeft = Math.max(0, Math.min(x - labelWidth / 2, 758 - labelWidth));
        if (labelLeft >= lastLabelRight) {
          chart.append(svg('text', {class:'tl-axis-label',x:labelLeft + labelWidth/2,y:152,
            'text-anchor':'middle',fill:color,'font-size':11}, caption));
          lastLabelRight = labelLeft + labelWidth + 8;
        }
      }
    });

    panel.querySelector('.tl-chart-wrap').append(chart);
    const total = counts.reduce((sum, count) => sum + count, 0);
    panel.querySelector('.tl-meta-line').textContent = '按视频播放位置统计 ' + number.format(total) + ' 条原始弹幕'
      + (timeline.omitted ? '，另有 ' + number.format(timeline.omitted) + ' 条未纳入时间轴。' : '。');
  }

  connectNavigation();
  connectCopy();
  const drawer = document.querySelector('.raw-drawer');
  if (drawer) {
    if (sampled) drawer.querySelector('summary').textContent = '查看收录的 ' + included + ' 条原始留言';
    feed(drawer, () => originals, () => null)();
  } else {
    connectTabs();
    connectExplorer();
    const timelinePanel = document.getElementById('timeline');
    if (timelinePanel) connectTimeline(timelinePanel, data.playback, data.timelinePeaks);
  }

  if (window.parent !== window) {
    const content = document.querySelector('main');
    const bar = document.querySelector('.top-bar');
    new ResizeObserver(() => {
      const height = Math.ceil(content.getBoundingClientRect().height + bar.getBoundingClientRect().height);
      window.parent.postMessage({type:'echoframe-report-size',height}, '*');
    }).observe(content);
  }
})();
