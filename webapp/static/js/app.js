/* ==========================================================================
   男女声互转 · 网页工作台前端
   纯原生 JS，无构建步骤。后端接口：
     POST /api/convert             文件 / 示例 → 转换结果（JSON）
     GET  /api/results/{id}/audio  试听与下载
     WS   /ws/realtime             JSON 握手 + pcm_s16le 二进制帧
   ========================================================================== */
(() => {
  'use strict';

  // ====================================================================== 常量与工具
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const REDUCE_MOTION = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  const CYAN = '#49B6C9';
  const AMBER = '#E0A458';
  const MUTED = '#748195';
  const FONT_MONO = '"Cascadia Mono","JetBrains Mono","SF Mono",Consolas,monospace';
  const FONT_UI = '"Microsoft YaHei UI","Microsoft YaHei","PingFang SC",system-ui,sans-serif';
  const ALLOWED_EXT = ['.wav', '.mp3', '.flac', '.ogg', '.m4a', '.aac', '.opus', '.webm'];
  const EMPTY_TITLE = '还没有转换结果';
  const EMPTY_TEXT = '上传一段录音、用浏览器录一段，或从左侧选一个示例。后端会分离基频与共振峰，分别调节后重新合成。';

  const FALLBACK_MODES = {
    m2f: { id: 'm2f', label: '男声 → 女声', pitch_ratio: 1.75, formant_ratio: 1.13, range_gain: 1.25, target_f0: 195, hint: '声带变短：音高约 ×1.75；声道变短：共振峰约 ×1.13' },
    f2m: { id: 'f2m', label: '女声 → 男声', pitch_ratio: 0.57, formant_ratio: 0.88, range_gain: 0.85, target_f0: 120, hint: '声带变长：音高约 ×0.57；声道变长：共振峰约 ×0.88' },
  };

  const state = {
    view: 'convert',
    meta: null,
    modes: {},
    worldAvailable: true,
    limits: {},
    samples: [],
    mode: 'm2f',
    auto: true,
    k1: 1.75,
    k2: 1.13,
    engine: 'world',
    tilt: 0,
    breath: 0,
    source: null,          // { kind: 'sample'|'upload'|'record', id?, name, label?, file?, size?, duration? }
    result: null,
    resultSourceKey: null,
    loading: false,
    reqSeq: 0,
    controller: null,
    activeAnalysisTab: 'spec',
    hoverF0Index: -1,
    f0Geom: null,
    players: {},
  };

  const el = {};

  function cacheDom() {
    const ids = [
      'serverPill', 'serverStatusText', 'resetBtn', 'fileInput', 'dropzone', 'recordBtn', 'recordBtnText',
      'recordTime', 'recordCancelBtn', 'recMeterWrap', 'recMeter', 'recHint', 'sourceInfo', 'sourceName',
      'sourceMeta', 'sourceKind', 'sampleChips', 'modeSeg', 'modeHint', 'autoToggle', 'autoDesc', 'k1Slider',
      'k1Out', 'k2Slider', 'k2Out', 'advancedBox', 'engineSeg', 'tiltSlider', 'tiltOut', 'breathSlider',
      'breathOut', 'convertBtn', 'convertSpinner', 'convertBtnText', 'execMeta', 'execStatus', 'execStatusText',
      'resultEmpty', 'emptyTitle', 'emptyText', 'emptyChooseBtn', 'resultContent', 'resultSourceBadge',
      'resultModeBadge', 'resultAutoBadge', 'heroModeLabel', 'heroIn', 'heroOut', 'heroRange', 'heroVoiced',
      'heroK1', 'heroK2', 'heroDur', 'playSrc', 'playOut', 'waveSrc', 'waveOut', 'waveWrapSrc', 'waveWrapOut',
      'srcCur', 'outCur', 'srcDur', 'outDur', 'srcTrackMeta', 'outTrackMeta', 'dlSrcWav', 'dlOutWav',
      'dlOutMp3', 'metricK1', 'metricK1Sub', 'metricK2', 'metricK2Sub', 'metricEngine', 'metricEngineSub',
      'metricBand', 'metricCost', 'metricCostSub', 'metricSamples', 'metricSamplesSub', 'paneSpec', 'paneF0',
      'specSrc', 'specOut', 'specSrcEnd', 'specOutEnd', 'f0Chart', 'f0Tooltip', 'audioSrc', 'audioOut',
      'toastStack', 'liveModeSeg', 'liveModeHint', 'liveK1Slider', 'liveK1Out', 'liveK2Slider', 'liveK2Out',
      'liveDenoise', 'liveDynF0', 'liveEngineSeg', 'liveDeviceSelect', 'liveError', 'liveStartBtn',
      'liveSpinner', 'liveStartText', 'liveFactSr', 'liveFactChunk', 'liveFactLatency', 'liveFactEngine',
      'liveMonitor', 'liveStatusText', 'liveTimer', 'liveServerNote', 'scopeIn', 'scopeOut', 'scopeInMeta',
      'scopeOutMeta', 'meterIn', 'meterOut', 'dbIn', 'dbOut', 'liveStatTime', 'liveStatProcessed',
      'liveStatK', 'liveStatQueue', 'liveVolume', 'liveVolumeOut',
    ];
    ids.forEach((id) => { el[id] = document.getElementById(id); });
    el.navTabs = $$('.nav-tab');
    el.views = $$('.view');
    el.analysisTabs = $$('.tab[data-analysis-tab]');
  }

  function fmtInt(n) {
    return Math.round(Number(n) || 0).toLocaleString('en-US');
  }

  function fmtTimer(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const r = s - m * 60;
    return `${String(m).padStart(2, '0')}:${r.toFixed(1).padStart(4, '0')}`;
  }

  function fmtPlayerTime(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const r = s - m * 60;
    return `${m}:${r.toFixed(1).padStart(4, '0')}`;
  }

  function formatStamp(d) {
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
  }

  function apiError(data, status) {
    if (data && data.error && data.error.message) return data.error.message;
    if (data && typeof data.detail === 'string') return data.detail;
    return `请求失败（HTTP ${status}）`;
  }

  function setRangeFill(input) {
    const min = Number(input.min);
    const max = Number(input.max);
    const v = Number(input.value);
    const pct = max > min ? clamp((v - min) / (max - min), 0, 1) * 100 : 0;
    input.style.setProperty('--pct', `${pct.toFixed(2)}%`);
  }

  function setSliderValue(input, output, value, decimals) {
    const v = clamp(Number(value), Number(input.min), Number(input.max));
    input.value = v.toFixed(decimals);
    output.textContent = v.toFixed(decimals);
    setRangeFill(input);
  }

  function setSegActive(container, value, attr) {
    if (!container) return;
    $$('.seg-btn', container).forEach((btn) => {
      const on = btn.dataset[attr] === value;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-checked', on ? 'true' : 'false');
    });
  }

  function toast(message, type = 'info', ms = 4200) {
    if (!message) return;
    const stack = el.toastStack;
    if (!stack) return;
    while (stack.children.length >= 4) stack.firstElementChild.remove();
    const node = document.createElement('div');
    node.className = `toast is-${type}`;
    node.textContent = String(message);
    stack.appendChild(node);
    requestAnimationFrame(() => node.classList.add('is-show'));
    window.setTimeout(() => {
      node.classList.remove('is-show');
      window.setTimeout(() => node.remove(), 260);
    }, ms);
  }

  function setExec(kind, text) {
    el.execStatus.className = `exec-status${kind ? ` is-${kind}` : ''}`;
    el.execStatusText.textContent = text;
  }

  // ====================================================================== 图形基础
  function fitCanvas(canvas) {
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const pw = Math.max(1, Math.round(rect.width * dpr));
    const ph = Math.max(1, Math.round(rect.height * dpr));
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);
    return { ctx, w: rect.width, h: rect.height, dpr };
  }

  // magma 风格色带（与桌面版语谱一致）
  const CMAP_STOPS = [
    [0.00, 7, 5, 20],
    [0.15, 28, 16, 68],
    [0.30, 79, 18, 123],
    [0.45, 129, 37, 129],
    [0.60, 181, 54, 122],
    [0.75, 229, 80, 100],
    [0.88, 251, 135, 97],
    [1.00, 252, 253, 191],
  ];
  const CMAP_LUT = (() => {
    const lut = new Uint8ClampedArray(256 * 3);
    for (let i = 0; i < 256; i++) {
      const t = i / 255;
      let a = CMAP_STOPS[0];
      let b = CMAP_STOPS[CMAP_STOPS.length - 1];
      for (let k = 0; k < CMAP_STOPS.length - 1; k++) {
        if (t >= CMAP_STOPS[k][0] && t <= CMAP_STOPS[k + 1][0]) { a = CMAP_STOPS[k]; b = CMAP_STOPS[k + 1]; break; }
      }
      const span = Math.max(1e-6, b[0] - a[0]);
      const f = clamp((t - a[0]) / span, 0, 1);
      lut[i * 3] = a[1] + (b[1] - a[1]) * f;
      lut[i * 3 + 1] = a[2] + (b[2] - a[2]) * f;
      lut[i * 3 + 2] = a[3] + (b[3] - a[3]) * f;
    }
    return lut;
  })();

  const specOffscreen = new WeakMap();

  function getSpecBitmapCanvas(spec) {
    let off = specOffscreen.get(spec);
    if (off) return off;
    const w = Math.max(1, spec.width | 0);
    const h = Math.max(1, spec.height | 0);
    off = document.createElement('canvas');
    off.width = w;
    off.height = h;
    const c = off.getContext('2d');
    const img = c.createImageData(w, h);
    const px = img.data;
    const data = spec.data || [];
    for (let y = 0; y < h; y++) {
      const row = h - 1 - y; // 数据行是低频 → 高频，画布顶部是高频
      for (let x = 0; x < w; x++) {
        const v = clamp((data[row * w + x] || 0) / 99, 0, 1);
        const ci = Math.round(v * 255) * 3;
        const p = (y * w + x) * 4;
        px[p] = CMAP_LUT[ci];
        px[p + 1] = CMAP_LUT[ci + 1];
        px[p + 2] = CMAP_LUT[ci + 2];
        px[p + 3] = 255;
      }
    }
    c.putImageData(img, 0, 0);
    specOffscreen.set(spec, off);
    return off;
  }

  function drawSpectrogram(canvas, spec) {
    if (!canvas || !spec) return;
    const g = fitCanvas(canvas);
    if (!g) return;
    const { ctx, w, h } = g;
    ctx.fillStyle = '#08090d';
    ctx.fillRect(0, 0, w, h);
    const off = getSpecBitmapCanvas(spec);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(off, 0, 0, w, h);
    // 底部轻微压暗，让坐标文字更稳（不遮住语谱主体）
    const grad = ctx.createLinearGradient(0, h - 22, 0, h);
    grad.addColorStop(0, 'rgba(0,0,0,0)');
    grad.addColorStop(1, 'rgba(0,0,0,0.22)');
    ctx.fillStyle = grad;
    ctx.fillRect(0, h - 22, w, 22);
  }

  function niceStep(raw) {
    if (!(raw > 0)) return 1;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    let s;
    if (norm <= 1) s = 1;
    else if (norm <= 2) s = 2;
    else if (norm <= 5) s = 5;
    else s = 10;
    return s * mag;
  }

  // ====================================================================== 转换参数 UI
  function applyModePreset(mode) {
    const m = state.modes[mode] || FALLBACK_MODES[mode];
    if (!m) return;
    state.mode = mode;
    state.auto = true;
    state.k1 = m.pitch_ratio;
    state.k2 = m.formant_ratio;
    syncConvertParamUI();
  }

  function syncConvertParamUI() {
    setSliderValue(el.k1Slider, el.k1Out, state.k1, 2);
    setSliderValue(el.k2Slider, el.k2Out, state.k2, 2);
    setSliderValue(el.tiltSlider, el.tiltOut, state.tilt, 1);
    setSliderValue(el.breathSlider, el.breathOut, state.breath, 2);
    el.autoToggle.checked = !!state.auto;
    setSegActive(el.modeSeg, state.mode, 'mode');
    setSegActive(el.engineSeg, state.engine, 'engine');
    const m = state.modes[state.mode] || FALLBACK_MODES[state.mode];
    if (m) {
      el.modeHint.textContent = m.hint;
      el.autoDesc.textContent = `按中位基频反算 k1，目标 ${Math.round(m.target_f0)} Hz`;
    }
    el.execMeta.textContent = state.result ? '参数变更后自动重算' : '载入音频后自动转换';
  }

  let convertTimer = 0;
  function scheduleConvert(delay = 380) {
    window.clearTimeout(convertTimer);
    if (!state.source) return;
    convertTimer = window.setTimeout(() => {
      convertTimer = 0;
      if (state.source) convertCurrent();
    }, delay);
  }

  function onModeClick(ev) {
    const btn = ev.target.closest('.seg-btn');
    if (!btn) return;
    const mode = btn.dataset.mode;
    if (!mode || mode === state.mode) return;
    if (rec.active || rec.starting) { toast('请先结束当前录音，再切换模式', 'info'); return; }
    if (!state.modes[mode]) return;
    applyModePreset(mode);
    if (state.source) convertCurrent();
  }

  function onEngineClick(ev) {
    const btn = ev.target.closest('.seg-btn');
    if (!btn || btn.disabled) return;
    const engine = btn.dataset.engine;
    if (!engine || engine === state.engine) return;
    state.engine = engine;
    setSegActive(el.engineSeg, state.engine, 'engine');
    if (state.source) convertCurrent();
  }

  function onAutoToggle() {
    state.auto = !!el.autoToggle.checked;
    if (state.auto) {
      const m = state.modes[state.mode] || FALLBACK_MODES[state.mode];
      if (m) { state.k1 = m.pitch_ratio; state.k2 = m.formant_ratio; }
      syncConvertParamUI();
      if (state.source) convertCurrent();
      else setExec('', '自动匹配已开启');
    } else {
      state.k1 = parseFloat(el.k1Slider.value);
      state.k2 = parseFloat(el.k2Slider.value);
      syncConvertParamUI();
      if (state.source) convertCurrent();
      else setExec('', '已切换为手动参数');
    }
  }

  function onK1Input(ev) {
    state.k1 = parseFloat(ev.target.value);
    el.k1Out.textContent = state.k1.toFixed(2);
    setRangeFill(ev.target);
    if (state.auto) {
      state.auto = false;
      el.autoToggle.checked = false;
    }
    scheduleConvert();
  }

  function onK2Input(ev) {
    state.k2 = parseFloat(ev.target.value);
    el.k2Out.textContent = state.k2.toFixed(2);
    setRangeFill(ev.target);
    if (state.auto) {
      state.auto = false;
      el.autoToggle.checked = false;
    }
    scheduleConvert();
  }

  function onTiltInput(ev) {
    state.tilt = parseFloat(ev.target.value);
    el.tiltOut.textContent = state.tilt.toFixed(1);
    setRangeFill(ev.target);
    scheduleConvert();
  }

  function onBreathInput(ev) {
    state.breath = parseFloat(ev.target.value);
    el.breathOut.textContent = state.breath.toFixed(2);
    setRangeFill(ev.target);
    scheduleConvert();
  }

  function onReset() {
    if (rec.active || rec.starting) { toast('请先结束当前录音', 'info'); return; }
    const m = state.modes[state.mode] || FALLBACK_MODES[state.mode];
    if (!m) return;
    state.auto = true;
    state.k1 = m.pitch_ratio;
    state.k2 = m.formant_ratio;
    state.engine = state.worldAvailable ? 'world' : 'wsola';
    state.tilt = 0;
    state.breath = 0;
    syncConvertParamUI();
    setExec('', '已恢复当前模式的默认参数');
    if (state.source) convertCurrent();
    toast('已恢复当前模式的默认参数', 'info', 2400);
  }

  // ====================================================================== 转换请求与结果渲染
  function sourceKeyOf(src) {
    if (!src) return '';
    if (src.kind === 'sample') return `sample:${src.id}`;
    const lm = src.file && src.file.lastModified ? src.file.lastModified : 0;
    return `file:${src.name}:${src.size || 0}:${lm}`;
  }

  function pauseAllPlayers() {
    Object.values(state.players).forEach((p) => {
      if (!p || !p.audio) return;
      try { p.audio.pause(); } catch (e) { /* ignore */ }
    });
  }

  function setLoadingUI(loading) {
    state.loading = !!loading;
    el.resultContent.classList.toggle('is-loading', state.loading);
    el.convertSpinner.classList.toggle('hidden', !state.loading);
    el.convertBtn.disabled = state.loading;
    el.convertBtnText.textContent = state.loading ? '正在转换…' : '开始转换';

    if (state.loading && !state.result) {
      el.resultEmpty.classList.remove('hidden');
      el.resultEmpty.classList.add('is-loading');
      el.emptyTitle.textContent = '正在转换音频…';
      el.emptyText.textContent = '后端正在分离基频与共振峰，通常 1 秒左右完成。';
      el.resultContent.classList.add('hidden');
    } else if (!state.loading && !state.result) {
      el.resultEmpty.classList.remove('hidden');
      el.resultEmpty.classList.remove('is-loading');
      el.emptyTitle.textContent = EMPTY_TITLE;
      el.emptyText.textContent = EMPTY_TEXT;
      el.resultContent.classList.add('hidden');
    } else if (!state.loading && state.result) {
      el.resultEmpty.classList.add('hidden');
      el.resultEmpty.classList.remove('is-loading');
      el.resultContent.classList.remove('hidden');
    }
  }

  function showEmptyMessage(title, text) {
    el.emptyTitle.textContent = title;
    el.emptyText.textContent = text;
    el.resultEmpty.classList.remove('hidden');
    el.resultEmpty.classList.remove('is-loading');
    el.resultContent.classList.add('hidden');
  }

  async function convertCurrent() {
    if (!state.source) return;
    window.clearTimeout(convertTimer);
    convertTimer = 0;

    const src = state.source;
    const srcKey = sourceKeyOf(src);
    const isNewSource = state.resultSourceKey !== srcKey;
    if (isNewSource && state.result) {
      pauseAllPlayers();
      state.result = null;
      state.hoverF0Index = -1;
      hideF0Tooltip();
    }

    if (state.controller) {
      try { state.controller.abort(); } catch (e) { /* ignore */ }
    }
    const seq = ++state.reqSeq;
    const ctrl = new AbortController();
    state.controller = ctrl;

    setLoadingUI(true);
    setExec('busy', state.auto ? '正在自动匹配音高并转换…' : '正在按手动参数转换…');

    const fd = new FormData();
    if (src.kind === 'sample') fd.append('sample', src.id);
    else fd.append('file', src.file, src.file.name);
    fd.append('mode', state.mode);
    fd.append('auto', state.auto ? 'true' : 'false');
    fd.append('engine', state.engine);
    fd.append('tilt', String(state.tilt));
    fd.append('breath', String(state.breath));
    fd.append('eq_strength', '0.7');
    if (!state.auto) {
      fd.append('pitch_ratio', Number(state.k1).toFixed(2));
      fd.append('formant_ratio', Number(state.k2).toFixed(2));
    }

    try {
      const resp = await fetch('/api/convert', { method: 'POST', body: fd, signal: ctrl.signal });
      let data = null;
      try { data = await resp.json(); } catch (e) { data = null; }
      if (!resp.ok) throw new Error(apiError(data, resp.status));
      if (!data || !data.ok) throw new Error('后端返回了无法识别的结果');
      if (seq !== state.reqSeq) return;

      state.controller = null;
      state.resultSourceKey = srcKey;
      state.result = data;
      state.hoverF0Index = -1;
      hideF0Tooltip();

      // 自动匹配时，把滑块同步到后端实际采用的倍率
      state.k1 = data.params.pitch_ratio;
      state.k2 = data.params.formant_ratio;
      setSliderValue(el.k1Slider, el.k1Out, state.k1, 2);
      setSliderValue(el.k2Slider, el.k2Out, state.k2, 2);
      setSegActive(el.modeSeg, data.mode, 'mode');
      state.mode = data.mode;

      renderResult(data);
      setLoadingUI(false);
      el.execMeta.textContent = '参数变更后自动重算';
      setExec('ok', `转换完成 · ${data.timing.elapsed.toFixed(2)} s`);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      if (seq !== state.reqSeq) return;
      state.controller = null;
      setLoadingUI(false);
      setExec('error', '转换失败');
      if (!state.result) {
        showEmptyMessage('转换失败', (err && err.message) || '请换一段音频或调整参数后重试。');
      }
      toast((err && err.message) || '转换失败，请重试', 'error', 5600);
    }
  }

  function updateHeroNumber(node, value, hasValue) {
    const target = hasValue && value > 0 ? Number(value) : NaN;
    if (!Number.isFinite(target)) {
      if (node._raf) cancelAnimationFrame(node._raf);
      node.textContent = '—';
      node.dataset.raw = '';
      node.classList.add('is-empty');
      return;
    }
    node.classList.remove('is-empty');
    const from = Number(node.dataset.raw || '0') || 0;
    if (REDUCE_MOTION || Math.abs(target - from) < 0.01) {
      node.textContent = target.toFixed(0);
      node.dataset.raw = String(target);
      return;
    }
    if (node._raf) cancelAnimationFrame(node._raf);
    const t0 = performance.now();
    const dur = 560;
    const step = (t) => {
      const k = clamp((t - t0) / dur, 0, 1);
      const e = 1 - Math.pow(1 - k, 3);
      node.textContent = (from + (target - from) * e).toFixed(0);
      if (k < 1) node._raf = requestAnimationFrame(step);
      else { node.dataset.raw = String(target); node.textContent = target.toFixed(0); node._raf = 0; }
    };
    node._raf = requestAnimationFrame(step);
  }

  function renderResult(data) {
    const { source, params, f0, timing, analysis, audio, mode_label: modeLabel } = data;
    const dur = Number(source.duration) || 0;
    const inF = f0.in;
    const outF = f0.out;
    const hasIn = inF.median > 0;
    const hasOut = outF.median > 0;

    el.resultSourceBadge.textContent = `${source.name} · ${dur.toFixed(2)} s`;
    el.resultModeBadge.textContent = `${modeLabel} · k1 ×${params.pitch_ratio.toFixed(2)} · k2 ×${params.formant_ratio.toFixed(2)}`;
    el.resultAutoBadge.textContent = data.auto ? '自动匹配' : '手动参数';
    el.resultAutoBadge.title = data.auto ? '按说话人中位基频自动计算 k1' : '使用手动设定的音高比与共振峰比';

    el.heroModeLabel.textContent = modeLabel;
    updateHeroNumber(el.heroIn, inF.median, hasIn);
    updateHeroNumber(el.heroOut, outF.median, hasOut);
    el.heroRange.textContent = (hasIn && hasOut)
      ? `基频区间 ${inF.p5.toFixed(0)}–${inF.p95.toFixed(0)} → ${outF.p5.toFixed(0)}–${outF.p95.toFixed(0)} Hz`
      : '基频区间 —';
    el.heroVoiced.textContent = `${data.auto ? '自动匹配' : '手动参数'} · 浊音帧 ${inF.n} → ${outF.n}`;
    el.heroK1.textContent = `×${params.pitch_ratio.toFixed(2)}`;
    el.heroK2.textContent = `×${params.formant_ratio.toFixed(2)}`;
    el.heroDur.textContent = `${dur.toFixed(2)} s`;

    el.metricK1.textContent = `×${params.pitch_ratio.toFixed(3)}`;
    el.metricK1Sub.textContent = (hasIn && hasOut)
      ? `中位基频 ${inF.median.toFixed(0)} → ${outF.median.toFixed(0)} Hz`
      : '中位基频 —';
    el.metricK2.textContent = `×${params.formant_ratio.toFixed(3)}`;
    el.metricK2Sub.textContent = params.engine === 'world'
      ? '谱包络在频率轴上伸缩（WORLD）'
      : '倒谱包络搬移修正（WSOLA）';
    el.metricEngine.textContent = params.engine === 'world' ? 'WORLD 声码器' : 'WSOLA 对照';
    el.metricEngineSub.textContent = params.engine === 'world'
      ? (params.eq_strength > 0 ? `目标音色对齐 ${Math.round(params.eq_strength * 100)}% · F0 与包络解耦` : 'F0 / 谱包络 / 非周期成分')
      : '时域伸缩 + 重采样变调';
    el.metricBand.textContent = (hasIn && hasOut)
      ? `${inF.p5.toFixed(0)}–${inF.p95.toFixed(0)} → ${outF.p5.toFixed(0)}–${outF.p95.toFixed(0)} Hz`
      : '—';
    el.metricCost.textContent = `${timing.elapsed.toFixed(2)} s`;
    el.metricCostSub.textContent = `RTF ${timing.rtf.toFixed(2)} · 约 ${(1 / Math.max(timing.rtf, 1e-6)).toFixed(1)}× 实时`;
    const diff = source.samples_out - source.samples;
    el.metricSamples.textContent = `${fmtInt(source.samples)} → ${fmtInt(source.samples_out)}`;
    el.metricSamplesSub.textContent = diff === 0 ? '逐点对齐 · 差 0（时长不变）' : `时长不变校验 · 差 ${diff > 0 ? '+' : ''}${diff}`;

    setPlayerSource('src', audio.src_wav, analysis.waveform.src, `${(source.sample_rate / 1000).toFixed(source.sample_rate % 1000 === 0 ? 0 : 1)} kHz · 单声道 · ${dur.toFixed(2)} s`, dur);
    setPlayerSource('out', audio.out_wav, analysis.waveform.out, `${String(params.engine).toUpperCase()} · k1 ×${params.pitch_ratio.toFixed(2)} · k2 ×${params.formant_ratio.toFixed(2)}`, dur);
    el.srcDur.textContent = fmtPlayerTime(dur);
    el.outDur.textContent = fmtPlayerTime(dur);
    [el.dlSrcWav, el.dlOutWav, el.dlOutMp3].forEach((b) => {
      b.disabled = false;
      b.classList.remove('is-busy');
      b.removeAttribute('aria-busy');
    });
    el.specSrcEnd.textContent = `${dur.toFixed(2)} s`;
    el.specOutEnd.textContent = `${dur.toFixed(2)} s`;

    updateSourceUI();

    el.resultEmpty.classList.add('hidden');
    el.resultEmpty.classList.remove('is-loading');
    el.resultContent.classList.remove('hidden');
    el.execMeta.textContent = '参数变更后自动重算';

    const token = data;
    requestAnimationFrame(() => {
      if (state.result !== token) return;
      drawPlayerWave('src');
      drawPlayerWave('out');
      drawActiveAnalysis();
    });
  }

  // ====================================================================== 波形 / 语谱 / F0
  function drawPlayerWave(key) {
    const p = state.players[key];
    if (!p) return;
    const g = fitCanvas(p.canvas);
    if (!g) return;
    const { ctx, w, h } = g;
    const data = p.data || [];
    const accent = key === 'src' ? CYAN : AMBER;
    const mid = h / 2;

    // 中线
    ctx.strokeStyle = 'rgba(255,255,255,.07)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, Math.round(mid) + 0.5);
    ctx.lineTo(w, Math.round(mid) + 0.5);
    ctx.stroke();
    if (!data.length) return;

    const n = data.length;
    const progress = clamp(p.progress || 0, 0, 1);
    const playX = progress * w;
    const amp = h * 0.44;

    for (let x = 0; x < w; x++) {
      const i = Math.min(n - 1, Math.floor((x / w) * n));
      const lo = data[i][0];
      const hi = data[i][1];
      const top = mid - hi * amp;
      const bot = mid - lo * amp;
      const y0 = Math.min(top, bot);
      const y1 = Math.max(top, bot, y0 + 1);
      ctx.globalAlpha = x <= playX ? 1 : 0.34;
      ctx.fillStyle = accent;
      ctx.fillRect(x, y0, 1, Math.max(1, y1 - y0));
    }
    ctx.globalAlpha = 1;

    // 播放位置
    const px = clamp(playX, 0.5, w - 0.5);
    ctx.fillStyle = 'rgba(255,255,255,.82)';
    ctx.fillRect(Math.round(px) - 0.5, 2, 1, h - 4);
    ctx.fillStyle = accent;
    ctx.beginPath();
    ctx.arc(px, 3.5, 2.4, 0, Math.PI * 2);
    ctx.fill();
  }

  function drawActiveAnalysis() {
    if (!state.result) return;
    if (state.activeAnalysisTab === 'f0') {
      drawF0Chart();
    } else {
      const sp = state.result.analysis.spectrogram;
      drawSpectrogram(el.specSrc, sp.src);
      drawSpectrogram(el.specOut, sp.out);
    }
  }

  function hideF0Tooltip() {
    if (el.f0Tooltip) el.f0Tooltip.hidden = true;
  }

  function drawF0Series(ctx, values, xOf, yOf, color) {
    const n = values.length;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.shadowColor = color;
    ctx.shadowBlur = 8;
    ctx.globalAlpha = 0.96;
    ctx.beginPath();
    let pen = false;
    let lastI = -999;
    for (let i = 0; i < n; i++) {
      const v = values[i];
      if (!(v > 0)) { pen = false; continue; }
      const x = xOf(i);
      const y = yOf(v);
      if (!pen || i - lastI > 2) { ctx.moveTo(x, y); pen = true; }
      else ctx.lineTo(x, y);
      lastI = i;
    }
    ctx.stroke();
    ctx.restore();
  }

  function drawF0Chart() {
    const res = state.result;
    const canvas = el.f0Chart;
    if (!res || !canvas) return;
    const g = fitCanvas(canvas);
    if (!g) return;
    const { ctx, w, h } = g;
    const f0 = res.analysis.f0 || { src: [], out: [], times: [] };
    const srcVals = f0.src || [];
    const outVals = f0.out || [];
    const n = srcVals.length;
    const dur = Number(res.source.duration) || 1;
    const pad = { l: 46, r: 16, t: 16, b: 28 };
    const pw = Math.max(10, w - pad.l - pad.r);
    const ph = Math.max(10, h - pad.t - pad.b);

    const all = [];
    for (let i = 0; i < n; i++) {
      if (srcVals[i] > 0) all.push(srcVals[i]);
      if (outVals[i] > 0) all.push(outVals[i]);
    }
    if (!all.length || n < 2) {
      state.f0Geom = null;
      hideF0Tooltip();
      ctx.fillStyle = MUTED;
      ctx.font = `12px ${FONT_UI}`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('这段音频里没有检测到稳定的浊音，无法绘制基频轨迹', w / 2, h / 2);
      return;
    }

    let lo = Math.min.apply(null, all);
    let hi = Math.max.apply(null, all);
    const step = niceStep(((hi - lo) * 1.18) / 5);
    const ymin = Math.max(0, Math.floor((lo * 0.9) / step) * step);
    const ymax = Math.max(ymin + step * 2, Math.ceil((hi * 1.08) / step) * step);
    const xOf = (i) => pad.l + (i / (n - 1)) * pw;
    const yOf = (v) => pad.t + (1 - (v - ymin) / (ymax - ymin)) * ph;

    // 横向网格 + 频率刻度
    ctx.font = `10px ${FONT_MONO}`;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'right';
    for (let v = ymin; v <= ymax + step * 0.001; v += step) {
      const y = Math.round(yOf(v)) + 0.5;
      ctx.strokeStyle = 'rgba(255,255,255,.065)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(pad.l + pw, y);
      ctx.stroke();
      ctx.fillStyle = '#748195';
      ctx.fillText(String(Math.round(v)), pad.l - 8, y);
    }
    ctx.fillStyle = MUTED;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    ctx.fillText('Hz', 8, 6);

    // 纵向网格 + 时间刻度
    const xTicks = 4;
    for (let k = 0; k <= xTicks; k++) {
      const x = Math.round(pad.l + (pw * k) / xTicks) + 0.5;
      ctx.strokeStyle = 'rgba(255,255,255,.045)';
      ctx.beginPath();
      ctx.moveTo(x, pad.t);
      ctx.lineTo(x, pad.t + ph);
      ctx.stroke();
      const t = (dur * k) / xTicks;
      let label;
      if (k === 0) label = '0 s';
      else if (k === xTicks) label = `${dur.toFixed(1)} s`;
      else label = t.toFixed(1);
      ctx.fillStyle = '#748195';
      ctx.font = `10px ${FONT_MONO}`;
      ctx.textBaseline = 'top';
      ctx.textAlign = k === 0 ? 'left' : (k === xTicks ? 'right' : 'center');
      ctx.fillText(label, k === 0 ? pad.l : x, pad.t + ph + 8);
    }

    // 两条 F0 轨迹
    drawF0Series(ctx, srcVals, xOf, yOf, CYAN);
    drawF0Series(ctx, outVals, xOf, yOf, AMBER);

    state.f0Geom = { pad, pw, ph, n, xOf, yOf, w, h, dur, times: f0.times || [] };

    const idx = state.hoverF0Index;
    if (idx >= 0 && idx < n) {
      const x = xOf(idx);
      ctx.save();
      ctx.strokeStyle = 'rgba(255,255,255,.32)';
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(x, pad.t);
      ctx.lineTo(x, pad.t + ph);
      ctx.stroke();
      ctx.restore();
      for (const [values, color] of [[srcVals, CYAN], [outVals, AMBER]]) {
        const v = values[idx];
        if (v > 0) {
          ctx.beginPath();
          ctx.arc(xOf(idx), yOf(v), 3.6, 0, Math.PI * 2);
          ctx.fillStyle = color;
          ctx.fill();
          ctx.strokeStyle = '#0c1016';
          ctx.lineWidth = 1.6;
          ctx.stroke();
        }
      }
      showF0Tooltip(idx, f0, x, w);
    } else {
      hideF0Tooltip();
    }
  }

  function showF0Tooltip(idx, f0, x, w) {
    const tt = el.f0Tooltip;
    if (!tt) return;
    const srcVals = f0.src || [];
    const outVals = f0.out || [];
    const times = f0.times || [];
    const dur = Number(state.result && state.result.source.duration) || 0;
    const n = srcVals.length;
    const t = (typeof times[idx] === 'number') ? times[idx] : (n > 1 ? (idx / (n - 1)) * dur : 0);
    const s = srcVals[idx];
    const o = outVals[idx];
    const row = (cls, name, v) => `<div class="tt-row"><span class="tt-name"><i class="legend-dot ${cls}"></i>${name}</span><span>${v > 0 ? `${v.toFixed(1)} Hz` : '清音 / 停顿'}</span></div>`;
    tt.innerHTML = `<div class="tt-time">t = ${t.toFixed(2)} s</div>${row('cyan', '原声 F0', s)}${row('amber', '变声 F0', o)}`;
    tt.hidden = false;
    const tw = tt.offsetWidth || 152;
    let left = x + 12;
    if (left + tw > w - 8) left = x - tw - 12;
    left = clamp(left, 8, Math.max(8, w - tw - 8));
    tt.style.left = `${left}px`;
    tt.style.top = '10px';
  }

  function onF0Move(ev) {
    const g = state.f0Geom;
    if (!g) return;
    const rect = el.f0Chart.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const idx = Math.round(((x - g.pad.l) / g.pw) * (g.n - 1));
    if (idx < 0 || idx >= g.n) {
      if (state.hoverF0Index !== -1) { state.hoverF0Index = -1; drawF0Chart(); }
      return;
    }
    if (idx !== state.hoverF0Index) {
      state.hoverF0Index = idx;
      drawF0Chart();
    }
  }

  function onF0Leave() {
    if (state.hoverF0Index !== -1) {
      state.hoverF0Index = -1;
      drawF0Chart();
    } else {
      hideF0Tooltip();
    }
  }

  function switchAnalysisTab(tab) {
    if (!tab || tab === state.activeAnalysisTab) return;
    state.activeAnalysisTab = tab;
    state.hoverF0Index = -1;
    hideF0Tooltip();
    el.analysisTabs.forEach((b) => {
      const on = b.dataset.analysisTab === tab;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    const showSpec = tab === 'spec';
    el.paneSpec.classList.toggle('is-active', showSpec);
    el.paneSpec.hidden = !showSpec;
    el.paneF0.classList.toggle('is-active', !showSpec);
    el.paneF0.hidden = showSpec;
    requestAnimationFrame(() => drawActiveAnalysis());
  }

  // ====================================================================== 播放器
  function initPlayers() {
    const make = (key, audioEl, btn, canvas, wrap, cur, durEl, info) => ({
      key, audio: audioEl, btn, canvas, wrap, cur, durEl, info,
      srcUrl: '', data: [], progress: 0, duration: 0,
    });
    state.players = {
      src: make('src', el.audioSrc, el.playSrc, el.waveSrc, el.waveWrapSrc, el.srcCur, el.srcDur, el.srcTrackMeta),
      out: make('out', el.audioOut, el.playOut, el.waveOut, el.waveWrapOut, el.outCur, el.outDur, el.outTrackMeta),
    };

    Object.keys(state.players).forEach((key) => {
      const p = state.players[key];
      const otherKey = key === 'src' ? 'out' : 'src';
      const playLabel = key === 'src' ? '播放原声' : '播放变声结果';
      const pauseLabel = key === 'src' ? '暂停原声' : '暂停变声结果';

      p.btn.addEventListener('click', () => {
        if (!p.srcUrl) return;
        if (p.audio.paused) {
          const pr = p.audio.play();
          if (pr && pr.catch) {
            pr.catch((err) => {
              if (err && err.name === 'AbortError') return;
              toast('播放失败：' + ((err && err.message) || '请重试'), 'error');
            });
          }
        } else {
          p.audio.pause();
        }
      });

      p.audio.addEventListener('play', () => {
        const other = state.players[otherKey];
        if (other && !other.audio.paused) {
          try { other.audio.pause(); } catch (e) { /* ignore */ }
        }
        p.btn.classList.add('is-playing');
        p.btn.setAttribute('aria-label', pauseLabel);
      });
      p.audio.addEventListener('pause', () => {
        p.btn.classList.remove('is-playing');
        p.btn.setAttribute('aria-label', playLabel);
      });
      p.audio.addEventListener('ended', () => {
        p.btn.classList.remove('is-playing');
        p.btn.setAttribute('aria-label', playLabel);
        try { p.audio.currentTime = 0; } catch (e) { /* ignore */ }
        p.progress = 0;
        p.cur.textContent = fmtPlayerTime(0);
        drawPlayerWave(key);
      });
      p.audio.addEventListener('timeupdate', () => {
        if (p.audio.ended) return;
        updatePlayerProgress(key);
        drawPlayerWave(key);
      });
      p.audio.addEventListener('loadedmetadata', () => {
        if (Number.isFinite(p.audio.duration) && p.audio.duration > 0) {
          p.duration = p.audio.duration;
          p.durEl.textContent = fmtPlayerTime(p.duration);
          p.progress = clamp(p.audio.currentTime / p.duration, 0, 1);
          drawPlayerWave(key);
        }
      });
      p.audio.addEventListener('error', () => {
        if (p.srcUrl) {
          setExec('error', '试听音频加载失败');
        }
      });

      // 波形点击 / 拖动定位
      let dragging = false;
      const seekAt = (ev) => {
        if (!p.srcUrl) return;
        const rect = p.wrap.getBoundingClientRect();
        const ratio = clamp((ev.clientX - rect.left) / Math.max(1, rect.width), 0, 1);
        seekPlayer(key, ratio);
      };
      p.wrap.addEventListener('pointerdown', (ev) => {
        if (!p.srcUrl) return;
        dragging = true;
        try { p.wrap.setPointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
        seekAt(ev);
        ev.preventDefault();
      });
      p.wrap.addEventListener('pointermove', (ev) => { if (dragging) seekAt(ev); });
      const endDrag = (ev) => {
        if (!dragging) return;
        dragging = false;
        try { p.wrap.releasePointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
      };
      p.wrap.addEventListener('pointerup', endDrag);
      p.wrap.addEventListener('pointercancel', endDrag);
    });
  }

  function setPlayerSource(key, url, waveData, infoText, duration) {
    const p = state.players[key];
    if (!p) return;
    try { p.audio.pause(); } catch (e) { /* ignore */ }
    p.srcUrl = url;
    p.data = waveData || [];
    p.progress = 0;
    p.duration = duration || 0;
    p.audio.src = url;
    try { p.audio.load(); } catch (e) { /* ignore */ }
    p.btn.disabled = false;
    p.btn.classList.remove('is-playing');
    p.btn.setAttribute('aria-label', key === 'src' ? '播放原声' : '播放变声结果');
    p.cur.textContent = fmtPlayerTime(0);
    p.durEl.textContent = fmtPlayerTime(p.duration);
    p.info.textContent = infoText;
  }

  function updatePlayerProgress(key) {
    const p = state.players[key];
    const total = (Number.isFinite(p.audio.duration) && p.audio.duration > 0) ? p.audio.duration : (p.duration || 0);
    const cur = Number.isFinite(p.audio.currentTime) ? p.audio.currentTime : 0;
    p.progress = total > 0 ? clamp(cur / total, 0, 1) : 0;
    p.cur.textContent = fmtPlayerTime(cur);
    p.durEl.textContent = fmtPlayerTime(total);
  }

  function seekPlayer(key, ratio) {
    const p = state.players[key];
    const total = (Number.isFinite(p.audio.duration) && p.audio.duration > 0) ? p.audio.duration : (p.duration || 0);
    if (!(total > 0)) return;
    const t = clamp(ratio, 0, 1) * total;
    try { p.audio.currentTime = t; } catch (e) { /* metadata 未就绪时忽略 */ }
    p.progress = clamp(ratio, 0, 1);
    p.cur.textContent = fmtPlayerTime(t);
    drawPlayerWave(key);
  }

  async function downloadAudio(kind, fmt, btn) {
    const data = state.result;
    if (!data) return;
    let url;
    if (fmt === 'mp3') url = data.audio.out_mp3_download;
    else if (kind === 'src') url = `${data.audio.src_wav}&download=1`;
    else url = data.audio.out_wav_download;

    const oldDisabled = btn.disabled;
    btn.classList.add('is-busy');
    btn.setAttribute('aria-busy', 'true');
    try {
      const resp = await fetch(url, { cache: 'no-store' });
      if (!resp.ok) {
        let d = null;
        try { d = await resp.json(); } catch (e) { d = null; }
        throw new Error(apiError(d, resp.status));
      }
      const blob = await resp.blob();
      const base = (data.audio.download_stem || 'voice').replace(/_?m2f$|_?f2m$/, '');
      const tag = kind === 'src' ? '原声' : '变声';
      const fname = `${base}_${tag}.${fmt}`;
      const href = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = href;
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(href), 3000);
      toast(`已开始下载 ${fname}`, 'success', 2400);
    } catch (err) {
      toast((err && err.message) || '导出失败，请重试', 'error', 5600);
    } finally {
      btn.classList.remove('is-busy');
      btn.removeAttribute('aria-busy');
      btn.disabled = oldDisabled && !state.result ? oldDisabled : false;
    }
  }

  // ====================================================================== 音频来源 / 示例 / 文件
  function openFilePicker() {
    if (rec.active || rec.starting) { toast('请先结束当前录音', 'info'); return; }
    el.fileInput.click();
  }

  function buildSampleChips(samples) {
    el.sampleChips.replaceChildren();
    const featured = samples.filter((s) => s.featured);
    const shown = featured.length ? featured : samples.slice(0, 4);
    shown.forEach((s) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sample-chip';
      btn.dataset.sampleId = s.id;
      btn.textContent = s.label;
      btn.title = `${s.name}${s.duration ? ` · ${s.duration} s` : ''}`;
      btn.addEventListener('click', () => chooseSample(s));
      el.sampleChips.appendChild(btn);
    });
  }

  function markActiveSample(sampleId) {
    $$('.sample-chip', el.sampleChips).forEach((btn) => {
      btn.classList.toggle('is-active', !!sampleId && btn.dataset.sampleId === sampleId);
    });
  }

  function chooseSample(s) {
    if (rec.active || rec.starting) { toast('请先结束当前录音', 'info'); return; }
    state.source = { kind: 'sample', id: s.id, name: s.name, label: s.label, duration: s.duration };
    markActiveSample(s.id);
    const m = state.modes[s.suggested_mode] || FALLBACK_MODES[s.suggested_mode];
    if (m) {
      state.mode = s.suggested_mode;
      state.auto = true;
      state.k1 = m.pitch_ratio;
      state.k2 = m.formant_ratio;
      syncConvertParamUI();
    }
    updateSourceUI();
    convertCurrent();
  }

  function updateSourceUI() {
    const s = state.source;
    if (!s) {
      el.sourceName.textContent = '还没有音频';
      el.sourceMeta.textContent = '上传、录音，或从下方选一个示例';
      el.sourceKind.textContent = '未选择';
      el.sourceInfo.classList.remove('has-source');
      return;
    }
    el.sourceInfo.classList.add('has-source');
    const res = state.result;
    const hasResultForSource = !!(res && res.source && res.source.name === s.name && state.resultSourceKey === sourceKeyOf(s));

    if (s.kind === 'sample') {
      el.sourceKind.textContent = '示例音频';
      el.sourceName.textContent = `${s.label} · 示例`;
      if (hasResultForSource) {
        const d = res.source;
        el.sourceMeta.textContent = `${d.duration.toFixed(2)} s · ${d.sample_rate} Hz · ${fmtInt(d.samples)} 点`;
      } else {
        el.sourceMeta.textContent = `预置示例${s.duration ? ` · ${Number(s.duration).toFixed(2)} s` : ''} · 24 kHz`;
      }
      return;
    }

    el.sourceKind.textContent = s.kind === 'record' ? '浏览器录音' : '本地上传';
    el.sourceName.textContent = s.name;
    const mb = ((s.size || 0) / 1024 / 1024).toFixed(2);
    if (hasResultForSource) {
      const d = res.source;
      el.sourceMeta.textContent = `${d.duration.toFixed(2)} s · ${d.sample_rate} Hz · ${mb} MB`;
    } else {
      el.sourceMeta.textContent = `${mb} MB · ${s.kind === 'record' ? '浏览器录音' : '本地上传'} · 待转换`;
    }
  }

  function handleFileSelected(file, origin = 'upload') {
    if (!file) return;
    if (rec.active || rec.starting) return;
    const m = /\.([^.]+)$/.exec(file.name || '');
    const ext = m ? `.${m[1].toLowerCase()}` : '';
    if (!ALLOWED_EXT.includes(ext)) {
      toast(`不支持的文件类型 ${ext || '（无扩展名）'}；支持 ${ALLOWED_EXT.join(' / ')}`, 'error', 5200);
      return;
    }
    const maxBytes = (state.limits && state.limits.max_upload_bytes) || 40 * 1024 * 1024;
    if (file.size > maxBytes) {
      toast(`文件超过 ${Math.round(maxBytes / 1024 / 1024)} MB 上限，请截短后再试`, 'error', 5200);
      return;
    }
    if (file.size === 0) {
      toast('这个文件是空的', 'error');
      return;
    }
    if (live.active || live.starting) stopLive();
    state.source = { kind: origin === 'record' ? 'record' : 'upload', file, name: file.name, size: file.size };
    markActiveSample(null);
    updateSourceUI();
    convertCurrent();
  }

  // ====================================================================== PCM 采集与音频上下文
  function mediaUnsupportedMessage() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      if (!window.isSecureContext) {
        return '浏览器只在安全上下文中开放麦克风。请用 http://127.0.0.1:8000 或 http://localhost:8000 打开本页；用局域网 IP 访问时需要 HTTPS。';
      }
      return '当前浏览器不支持麦克风采集，请使用新版 Chrome / Edge / Firefox。';
    }
    return '当前浏览器不支持麦克风采集。';
  }

  function microphoneConstraints(deviceId) {
    const audio = {
      channelCount: { ideal: 1 },
      echoCancellation: false,
      noiseSuppression: false,
      autoGainControl: false,
      sampleRate: { ideal: 48000 },
    };
    if (deviceId) audio.deviceId = { exact: deviceId };
    return { audio, video: false };
  }

  function micErrorMessage(err) {
    if (!err) return '麦克风启动失败';
    const name = err.name || '';
    if (name === 'NotAllowedError' || name === 'SecurityError' || name === 'PermissionDeniedError') {
      return '麦克风权限被拒绝。请点击地址栏左侧的权限图标允许麦克风，然后重试。';
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
      return '没有找到可用的麦克风设备，请检查系统输入设备。';
    }
    if (name === 'NotReadableError' || name === 'TrackStartError') {
      return '麦克风无法读取：可能被其他程序占用，或系统隐私设置禁止了浏览器访问麦克风。';
    }
    if (name === 'OverconstrainedError' || name === 'ConstraintNotSatisfiedError') {
      return '所选麦克风当前不可用，请在「引擎与输入设备」里改回系统默认设备后重试。';
    }
    if (name === 'AbortError') return '麦克风启动被中断，请重试。';
    return err.message || '麦克风启动失败';
  }

  async function makeAudioContext() {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) throw new Error('当前浏览器不支持 Web Audio API');
    let ctx;
    try {
      ctx = new AC({ latencyHint: 'interactive', sampleRate: 48000 });
    } catch (e) {
      ctx = new AC({ latencyHint: 'interactive' });
    }
    if (ctx.state === 'suspended') {
      try { await ctx.resume(); } catch (e) { /* 需要用户手势时会在后续点击里恢复 */ }
    }
    return ctx;
  }

  class PcmCapture {
    constructor(ctx, stream, onFrame) {
      this.ctx = ctx;
      this.stream = stream;
      this.onFrame = onFrame;
      this.source = ctx.createMediaStreamSource(stream);
      this.mute = ctx.createGain();
      this.mute.gain.value = 0;
      this.mute.connect(ctx.destination);
      this.node = null;
      this.proc = null;
      this.stopped = false;
      this.kind = '';
    }

    async start() {
      const ctx = this.ctx;
      if (ctx.audioWorklet && typeof AudioWorkletNode !== 'undefined') {
        try {
          await ctx.audioWorklet.addModule('/static/js/pcm-worklet.js');
          const node = new AudioWorkletNode(ctx, 'pcm-capture-processor', {
            numberOfInputs: 1,
            numberOfOutputs: 1,
            outputChannelCount: [1],
            channelCount: 1,
            channelCountMode: 'explicit',
            processorOptions: { frameSize: 1024 },
          });
          node.port.onmessage = (ev) => {
            if (this.stopped) return;
            this.onFrame(new Int16Array(ev.data));
          };
          this.source.connect(node);
          node.connect(this.mute);
          this.node = node;
          this.kind = 'worklet';
          return;
        } catch (err) {
          console.warn('[PcmCapture] AudioWorklet 不可用，回退到 ScriptProcessor：', err);
        }
      }

      // 回退路径：ScriptProcessorNode（兼容旧浏览器）
      const proc = ctx.createScriptProcessor(2048, 1, 1);
      const pending = new Float32Array(1024);
      let pn = 0;
      proc.onaudioprocess = (ev) => {
        if (this.stopped) return;
        const ch = ev.inputBuffer.getChannelData(0);
        let off = 0;
        while (off < ch.length) {
          const take = Math.min(ch.length - off, 1024 - pn);
          pending.set(ch.subarray(off, off + take), pn);
          pn += take;
          off += take;
          if (pn === 1024) {
            const i16 = new Int16Array(1024);
            for (let i = 0; i < 1024; i++) {
              let s = pending[i];
              if (s > 1) s = 1; else if (s < -1) s = -1;
              i16[i] = s < 0 ? Math.round(s * 32768) : Math.round(s * 32767);
            }
            pn = 0;
            if (!this.stopped) this.onFrame(i16);
          }
        }
      };
      this.source.connect(proc);
      proc.connect(this.mute);
      this.proc = proc;
      this.kind = 'script';
    }

    stop() {
      this.stopped = true;
      try { if (this.node) { this.node.port.onmessage = null; this.node.disconnect(); } } catch (e) { /* ignore */ }
      try { if (this.proc) { this.proc.onaudioprocess = null; this.proc.disconnect(); } } catch (e) { /* ignore */ }
      try { this.source.disconnect(); } catch (e) { /* ignore */ }
      try { this.mute.disconnect(); } catch (e) { /* ignore */ }
      this.node = null;
      this.proc = null;
    }
  }

  function int16ToFloat32(i16) {
    const out = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i++) out[i] = i16[i] / 32768;
    return out;
  }

  function rmsFloat32(f32) {
    let sum = 0;
    for (let i = 0; i < f32.length; i++) sum += f32[i] * f32[i];
    return f32.length ? Math.sqrt(sum / f32.length) : 0;
  }

  function rmsInt16(i16) {
    let sum = 0;
    for (let i = 0; i < i16.length; i++) {
      const v = i16[i] / 32768;
      sum += v * v;
    }
    return i16.length ? Math.sqrt(sum / i16.length) : 0;
  }

  function levelFromRms(rms) {
    const db = 20 * Math.log10(Math.max(rms, 1e-7));
    return clamp((db + 60) / 50, 0, 1);
  }

  function buildSegments(container, count) {
    if (!container) return [];
    container.replaceChildren();
    const arr = [];
    for (let i = 0; i < count; i++) {
      const s = document.createElement('span');
      container.appendChild(s);
      arr.push(s);
    }
    return arr;
  }

  function setMeter(container, segs, level) {
    if (!container || !segs || !segs.length) return;
    const lv = clamp(level, 0, 1);
    const lit = Math.round(lv * segs.length);
    container.classList.toggle('is-hot', lv > 0.86);
    for (let i = 0; i < segs.length; i++) segs[i].classList.toggle('is-lit', i < lit);
  }

  function ringWrite(ring, pos, f32) {
    if (!ring || !ring.length) return 0;
    const n = ring.length;
    let p = pos;
    for (let i = 0; i < f32.length; i++) {
      ring[p] = f32[i];
      p++;
      if (p === n) p = 0;
    }
    return p;
  }

  // ====================================================================== 浏览器录音
  const rec = {
    active: false, starting: false, ctx: null, stream: null, capture: null,
    chunks: [], samples: 0, sr: 48000, t0: 0, timer: 0, raf: 0,
    target: 0, level: 0, segs: [],
  };

  function updateRecordingTimer() {
    if (!rec.active) return;
    const t = (performance.now() - rec.t0) / 1000;
    el.recordTime.textContent = fmtTimer(t);
    const maxDur = (state.limits && state.limits.max_duration_s) || 120;
    if (t >= maxDur) {
      toast(`已达到 ${Math.round(maxDur)} 秒上限，自动结束录音`, 'info');
      stopRecording(true);
    }
  }

  function recMeterLoop() {
    if (!rec.active) return;
    rec.raf = requestAnimationFrame(recMeterLoop);
    rec.level += (rec.target - rec.level) * 0.3;
    rec.target *= 0.92;
    setMeter(el.recMeter, rec.segs, rec.level);
  }

  function handleRecFrame(frame) {
    if (!rec.active) return;
    rec.chunks.push(frame);
    rec.samples += frame.length;
    rec.target = levelFromRms(rmsInt16(frame));
  }

  function cleanupRecording() {
    if (rec.raf) { cancelAnimationFrame(rec.raf); rec.raf = 0; }
    if (rec.timer) { clearInterval(rec.timer); rec.timer = 0; }
    if (rec.capture) { try { rec.capture.stop(); } catch (e) { /* ignore */ } rec.capture = null; }
    if (rec.stream) { try { rec.stream.getTracks().forEach((t) => t.stop()); } catch (e) { /* ignore */ } rec.stream = null; }
    if (rec.ctx) { const c = rec.ctx; rec.ctx = null; try { c.close(); } catch (e) { /* ignore */ } }
    rec.active = false;
    rec.starting = false;
  }

  function resetRecordUI() {
    el.recordBtn.classList.remove('is-recording');
    el.recordBtn.disabled = false;
    el.recordBtnText.textContent = '浏览器录音';
    el.recordTime.textContent = '00:00.0';
    el.recordCancelBtn.classList.add('hidden');
    el.recMeterWrap.classList.add('hidden');
    el.recHint.textContent = '对着麦克风说话，再点一次结束';
    el.fileInput.disabled = false;
    rec.level = 0;
    rec.target = 0;
    setMeter(el.recMeter, rec.segs, 0);
  }

  async function toggleRecording() {
    if (rec.starting) return;
    if (rec.active) { await stopRecording(true); return; }
    await startRecording();
  }

  async function startRecording() {
    if (rec.starting || rec.active) return;
    if (live.active || live.starting) { toast('实时变声正在运行，请先停止实时变声再录音', 'info'); return; }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      toast(mediaUnsupportedMessage(), 'error', 6200);
      return;
    }
    rec.starting = true;
    el.recordBtn.disabled = true;
    el.recordBtnText.textContent = '正在请求麦克风…';
    try {
      const stream = await navigator.mediaDevices.getUserMedia(microphoneConstraints(''));
      rec.stream = stream;
      const ctx = await makeAudioContext();
      rec.ctx = ctx;
      rec.sr = ctx.sampleRate;
      rec.chunks = [];
      rec.samples = 0;
      rec.level = 0;
      rec.target = 0;
      const capture = new PcmCapture(ctx, stream, handleRecFrame);
      rec.capture = capture;
      await capture.start();

      rec.active = true;
      rec.starting = false;
      rec.t0 = performance.now();
      el.recordBtn.disabled = false;
      el.recordBtn.classList.add('is-recording');
      el.recordBtnText.textContent = '停止录音';
      el.recordCancelBtn.classList.remove('hidden');
      el.recMeterWrap.classList.remove('hidden');
      el.recHint.textContent = '对着麦克风说话，再点一次结束（有效时长 0.4–120 秒）';
      el.fileInput.disabled = true;
      setMeter(el.recMeter, rec.segs, 0);
      rec.timer = setInterval(updateRecordingTimer, 80);
      rec.raf = requestAnimationFrame(recMeterLoop);
    } catch (err) {
      cleanupRecording();
      resetRecordUI();
      toast(micErrorMessage(err), 'error', 6000);
    } finally {
      rec.starting = false;
      if (!rec.active) {
        el.recordBtn.disabled = false;
        if (!el.recordBtn.classList.contains('is-recording')) el.recordBtnText.textContent = '浏览器录音';
      }
    }
  }

  function encodeWavFromInt16Chunks(chunks, totalSamples, sampleRate) {
    const dataBytes = totalSamples * 2;
    const buf = new ArrayBuffer(44 + dataBytes);
    const view = new DataView(buf);
    const writeStr = (off, s) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };
    writeStr(0, 'RIFF');
    view.setUint32(4, 36 + dataBytes, true);
    writeStr(8, 'WAVE');
    writeStr(12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, 'data');
    view.setUint32(40, dataBytes, true);
    let off = 44;
    for (let i = 0; i < chunks.length; i++) {
      const c = chunks[i];
      const src = new Uint8Array(c.buffer, c.byteOffset, c.byteLength);
      new Uint8Array(buf, off, src.length).set(src);
      off += src.byteLength;
    }
    return new Blob([buf], { type: 'audio/wav' });
  }

  async function stopRecording(useIt) {
    if (!rec.active) return;
    rec.active = false;
    const chunks = rec.chunks.slice();
    const samples = rec.samples;
    const sr = rec.sr;
    const duration = samples / sr;
    cleanupRecording();
    resetRecordUI();
    if (!useIt) return;
    if (samples === 0 || duration < 0.4) {
      toast(`只录到 ${duration.toFixed(1)} 秒，太短了（至少 0.4 秒），请重录`, 'error', 4800);
      return;
    }
    try {
      const blob = encodeWavFromInt16Chunks(chunks, samples, sr);
      const file = new File([blob], `浏览器录音_${formatStamp(new Date())}.wav`, { type: 'audio/wav' });
      await handleFileSelected(file, 'record');
    } catch (err) {
      toast('录音保存失败：' + ((err && err.message) || err), 'error');
    }
  }

  // ====================================================================== 实时变声
  const live = {
    active: false, starting: false, stopping: false,
    ws: null, ctx: null, stream: null, capture: null, playbackGain: null,
    mode: 'm2f', k1: 1.75, k2: 1.13, denoise: true, dynF0: true, engine: 'world',
    server: null, note: '', sr: 48000,
    inRing: null, outRing: null, inPos: 0, outPos: 0,
    targetIn: 0, targetOut: 0, levelIn: 0, levelOut: 0,
    samplesIn: 0, samplesOut: 0, dropped: 0, underruns: 0, resyncs: 0,
    startedAt: 0, nextPlayAt: 0, sources: new Set(), raf: 0, configTimer: 0,
    stats: {}, volume: 0.8, lastFrameDraw: 0, lastMetaUpdate: 0,
    meterIn: [], meterOut: [],
  };

  function syncLiveParamUI() {
    setSliderValue(el.liveK1Slider, el.liveK1Out, live.k1, 2);
    setSliderValue(el.liveK2Slider, el.liveK2Out, live.k2, 2);
    setSegActive(el.liveModeSeg, live.mode, 'mode');
    setSegActive(el.liveEngineSeg, live.engine, 'engine');
    el.liveDenoise.checked = !!live.denoise;
    el.liveDynF0.checked = !!live.dynF0;
    setSliderValue(el.liveVolume, el.liveVolumeOut, live.volume * 100, 0);
    el.liveVolumeOut.textContent = `${Math.round(live.volume * 100)}%`;
    const m = state.modes[live.mode] || FALLBACK_MODES[live.mode];
    if (m) el.liveModeHint.textContent = `${m.hint}。运行中修改会立即下发到后端。`;
    const khz = live.sr / 1000;
    el.liveFactSr.textContent = `${Number.isInteger(khz) ? khz.toFixed(0) : khz.toFixed(1)} kHz`;
    el.liveFactChunk.textContent = '300 / 150 ms';
    el.liveFactLatency.textContent = '≈ 0.36 s';
    el.liveFactEngine.textContent = (live.engine === 'world' && state.worldAvailable) ? 'WORLD' : (live.engine === 'world' ? 'WSOLA' : String(live.engine).toUpperCase());
    if (!live.active) el.liveStatK.textContent = Number(live.k1).toFixed(3);
  }

  function updateLiveFacts(info) {
    if (!info) return;
    const sr = Number(info.sample_rate) || live.sr;
    live.sr = sr;
    const khz = sr / 1000;
    el.liveFactSr.textContent = `${Number.isInteger(khz) ? khz.toFixed(0) : khz.toFixed(1)} kHz`;
    el.liveFactChunk.textContent = `${Math.round(info.chunk_ms || 300)} / ${Math.round(info.hop_ms || 150)} ms`;
    el.liveFactLatency.textContent = `≈ ${(((Number(info.latency_ms) || 300) + (Number(info.output_buffer_ms) || 60)) / 1000).toFixed(2)} s`;
    el.liveFactEngine.textContent = String(info.engine_effective || info.engine || 'world').toUpperCase();
  }

  function updateLiveUI() {
    const active = live.active;
    const starting = live.starting;
    el.liveMonitor.classList.toggle('is-live', active);
    el.liveMonitor.classList.toggle('is-connecting', starting && !active);
    el.liveStatusText.textContent = active ? '实时处理中' : (starting ? '正在连接后端与麦克风…' : '等待开始');
    el.liveStartBtn.classList.toggle('is-live', active);
    el.liveStartBtn.disabled = starting;
    el.liveStartText.textContent = active ? '停止实时变声' : (starting ? '正在启动…' : '开始实时变声');
    el.liveSpinner.classList.toggle('hidden', !starting);
    el.liveServerNote.textContent = live.note || '尚未连接后端实时通道';
    if (!active && !starting) el.liveTimer.textContent = '00:00.0';
  }

  function setLiveError(msg) {
    el.liveError.textContent = msg;
    el.liveError.classList.remove('hidden');
  }

  function clearLiveError() {
    el.liveError.textContent = '';
    el.liveError.classList.add('hidden');
  }

  function resetLiveMeasurements() {
    live.samplesIn = 0;
    live.samplesOut = 0;
    live.dropped = 0;
    live.underruns = 0;
    live.resyncs = 0;
    live.levelIn = 0;
    live.levelOut = 0;
    live.targetIn = 0;
    live.targetOut = 0;
    live.stats = {};
    live.nextPlayAt = 0;
    live.inRing = null;
    live.outRing = null;
    live.inPos = 0;
    live.outPos = 0;
    el.liveStatTime.textContent = '00:00.0';
    el.liveStatProcessed.textContent = '0.00 s';
    el.liveStatQueue.textContent = '0 ms';
    el.scopeInMeta.textContent = '未采集';
    el.scopeOutMeta.textContent = '未接收';
    el.dbIn.textContent = '-∞ dBFS';
    el.dbOut.textContent = '-∞ dBFS';
    el.liveTimer.textContent = '00:00.0';
    setMeter(el.meterIn, live.meterIn, 0);
    setMeter(el.meterOut, live.meterOut, 0);
  }

  function cleanupLive() {
    if (live.configTimer) { clearTimeout(live.configTimer); live.configTimer = 0; }
    if (live.raf) { cancelAnimationFrame(live.raf); live.raf = 0; }
    if (live.capture) { try { live.capture.stop(); } catch (e) { /* ignore */ } live.capture = null; }
    for (const s of live.sources) { try { s.stop(); } catch (e) { /* ignore */ } }
    live.sources.clear();
    if (live.ws) {
      const ws = live.ws;
      live.ws = null;
      try { ws.onopen = null; ws.onmessage = null; ws.onerror = null; ws.onclose = null; } catch (e) { /* ignore */ }
      try { if (ws.readyState === 0 || ws.readyState === 1) ws.close(); } catch (e) { /* ignore */ }
    }
    if (live.stream) {
      try { live.stream.getTracks().forEach((t) => t.stop()); } catch (e) { /* ignore */ }
      live.stream = null;
    }
    if (live.ctx) {
      const c = live.ctx;
      live.ctx = null;
      try { c.close(); } catch (e) { /* ignore */ }
    }
    live.playbackGain = null;
  }

  function drawIdleScopes() {
    [[el.scopeIn, 'in'], [el.scopeOut, 'out']].forEach(([canvas, key]) => {
      if (!canvas) return;
      const g = fitCanvas(canvas);
      if (!g) return;
      const { ctx, w, h } = g;
      const mid = Math.round(h / 2) + 0.5;
      ctx.strokeStyle = 'rgba(255,255,255,.07)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, mid);
      ctx.lineTo(w, mid);
      ctx.stroke();
      for (let k = 1; k < 8; k++) {
        const x = Math.round((w * k) / 8) + 0.5;
        ctx.strokeStyle = 'rgba(255,255,255,.028)';
        ctx.beginPath();
        ctx.moveTo(x, 12);
        ctx.lineTo(x, h - 12);
        ctx.stroke();
      }
      ctx.fillStyle = 'rgba(255,255,255,.22)';
      ctx.font = `10px ${FONT_MONO}`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(key === 'in' ? '等待麦克风输入' : '等待后端输出', w / 2, mid - 15);
    });
  }

  function drawLiveScope(canvas, ring, writePos, color) {
    if (!canvas) return;
    const g = fitCanvas(canvas);
    if (!g) return;
    const { ctx, w, h } = g;
    const mid = h / 2;
    ctx.strokeStyle = 'rgba(255,255,255,.07)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, Math.round(mid) + 0.5);
    ctx.lineTo(w, Math.round(mid) + 0.5);
    ctx.stroke();
    if (!ring || !ring.length || !live.sr) return;

    const n = ring.length;
    const span = Math.min(n, Math.floor(live.sr * 2.2));
    if (span < 2) return;
    const start = (((writePos - span) % n) + n) % n;
    const perPx = span / w;
    const amp = h * 0.44;

    ctx.fillStyle = color;
    ctx.globalAlpha = 0.92;
    for (let x = 0; x < w; x++) {
      const a = Math.floor(x * perPx);
      const b = Math.min(span, Math.max(a + 1, Math.floor((x + 1) * perPx)));
      let lo = 0;
      let hi = 0;
      for (let j = a; j < b; j += 1) {
        const v = ring[(start + j) % n];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
      if (hi - lo < 0.002) continue;
      const y0 = mid - hi * amp;
      const y1 = mid - lo * amp;
      ctx.fillRect(x, y0, 1, Math.max(1, y1 - y0));
    }
    ctx.globalAlpha = 1;
  }

  function scheduleLivePlayback(f32) {
    if (!live.ctx || !live.playbackGain || !f32.length) return;
    const ctx = live.ctx;
    const buf = ctx.createBuffer(1, f32.length, ctx.sampleRate);
    if (buf.copyToChannel) buf.copyToChannel(f32, 0);
    else buf.getChannelData(0).set(f32);
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(live.playbackGain);
    const now = ctx.currentTime;
    const lead = ((live.server && live.server.output_buffer_ms) || 60) / 1000;
    if (live.nextPlayAt === 0 || live.nextPlayAt < now + 0.02) {
      if (live.nextPlayAt > 0 && live.nextPlayAt < now - 0.005) live.underruns += 1;
      live.nextPlayAt = now + lead;
    }
    if (live.nextPlayAt - now > 1.5) {
      live.nextPlayAt = now + lead;
      live.resyncs += 1;
    }
    src.start(live.nextPlayAt);
    live.nextPlayAt += buf.duration;
    live.sources.add(src);
    src.onended = () => live.sources.delete(src);
  }

  function handleLiveInput(frame) {
    if (!live.active || !live.ws) return;
    const f32 = int16ToFloat32(frame);
    live.inPos = ringWrite(live.inRing, live.inPos, f32);
    live.samplesIn += frame.length;
    live.targetIn = levelFromRms(rmsFloat32(f32));
    const ws = live.ws;
    if (ws.readyState === WebSocket.OPEN) {
      // 超过约 250 ms 的积压就丢弃新块，防止延迟滚雪球
      if (ws.bufferedAmount > 24 * 1024) { live.dropped += 1; return; }
      try { ws.send(frame.buffer); } catch (e) { live.dropped += 1; }
    }
  }

  function handleLiveOutput(buf) {
    if (!live.active) return;
    let i16;
    try { i16 = new Int16Array(buf); } catch (e) { return; }
    if (!i16.length) return;
    const f32 = int16ToFloat32(i16);
    live.outPos = ringWrite(live.outRing, live.outPos, f32);
    live.samplesOut += i16.length;
    live.targetOut = levelFromRms(rmsFloat32(f32));
    scheduleLivePlayback(f32);
  }

  function liveLoop(ts) {
    if (!live.active) return;
    live.raf = requestAnimationFrame(liveLoop);
    if (ts - live.lastFrameDraw < 32) return;
    live.lastFrameDraw = ts;

    const elapsed = Math.max(0, (performance.now() - live.startedAt) / 1000);
    el.liveTimer.textContent = fmtTimer(elapsed);
    el.liveStatTime.textContent = fmtTimer(elapsed);

    live.levelIn += (live.targetIn - live.levelIn) * 0.3;
    live.targetIn *= 0.94;
    live.levelOut += (live.targetOut - live.levelOut) * 0.3;
    live.targetOut *= 0.95;
    setMeter(el.meterIn, live.meterIn, live.levelIn);
    setMeter(el.meterOut, live.meterOut, live.levelOut);
    el.dbIn.textContent = live.levelIn < 0.004 ? '-∞ dBFS' : `${(-60 + live.levelIn * 50).toFixed(1)} dBFS`;
    el.dbOut.textContent = live.levelOut < 0.004 ? '-∞ dBFS' : `${(-60 + live.levelOut * 50).toFixed(1)} dBFS`;

    drawLiveScope(el.scopeIn, live.inRing, live.inPos, CYAN);
    drawLiveScope(el.scopeOut, live.outRing, live.outPos, AMBER);

    if (live.ctx) {
      const q = Math.max(0, (live.nextPlayAt - live.ctx.currentTime) * 1000);
      el.liveStatQueue.textContent = `${Math.round(q)} ms`;
    }
    if (ts - live.lastMetaUpdate > 180) {
      live.lastMetaUpdate = ts;
      const sIn = live.sr ? live.samplesIn / live.sr : 0;
      const sOut = live.sr ? live.samplesOut / live.sr : 0;
      el.scopeInMeta.textContent = `${live.sr} Hz · 已采集 ${sIn.toFixed(1)} s${live.dropped ? ` · 丢块 ${live.dropped}` : ''}`;
      el.scopeOutMeta.textContent = `已接收 ${sOut.toFixed(1)} s${live.underruns ? ` · 断流 ${live.underruns}` : ''}`;
    }
  }

  function sendLiveConfigNow() {
    if (!live.active || !live.ws || live.ws.readyState !== WebSocket.OPEN) return;
    try {
      live.ws.send(JSON.stringify({
        type: 'config', mode: live.mode, pitch_ratio: live.k1, formant_ratio: live.k2,
        denoise: live.denoise, dyn_f0: live.dynF0, engine: live.engine,
      }));
    } catch (e) { /* ignore */ }
  }

  function queueLiveConfig() {
    if (!live.active) return;
    if (live.configTimer) clearTimeout(live.configTimer);
    live.configTimer = window.setTimeout(() => {
      live.configTimer = 0;
      sendLiveConfigNow();
    }, 110);
  }

  function applyLiveVolume() {
    if (live.playbackGain && live.ctx) {
      const gain = live.volume * 0.9;
      try { live.playbackGain.gain.setTargetAtTime(gain, live.ctx.currentTime, 0.02); }
      catch (e) { try { live.playbackGain.gain.value = gain; } catch (e2) { /* ignore */ } }
    }
  }

  function connectLiveWs(sampleRate) {
    return new Promise((resolve, reject) => {
      let settled = false;
      let timer = 0;
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      let ws;
      try {
        ws = new WebSocket(`${proto}//${window.location.host}/ws/realtime`);
      } catch (err) {
        reject(new Error('无法创建实时连接：' + err.message));
        return;
      }
      ws.binaryType = 'arraybuffer';
      live.ws = ws;

      const fail = (err) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        reject(err);
      };
      timer = window.setTimeout(() => fail(new Error('连接后端实时通道超时，请确认服务正在运行。')), 8000);

      ws.onopen = () => {
        try {
          ws.send(JSON.stringify({
            type: 'start', mode: live.mode, sample_rate: sampleRate,
            denoise: live.denoise, dyn_f0: live.dynF0, engine: live.engine,
            pitch_ratio: live.k1, formant_ratio: live.k2,
          }));
        } catch (err) { fail(err); }
      };
      ws.onmessage = (ev) => {
        if (typeof ev.data === 'string') {
          let m;
          try { m = JSON.parse(ev.data); } catch (e) { return; }
          if (m.type === 'ready') {
            if (!settled) { settled = true; clearTimeout(timer); resolve(m); }
            return;
          }
          if (m.type === 'error') {
            if (!settled) fail(new Error(m.message || '实时会话启动失败'));
            else if (live.active) toast(m.message || '实时通道返回错误', 'error');
            return;
          }
          if (m.type === 'config') {
            if (live.server) {
              live.server = Object.assign({}, live.server, m);
              updateLiveFacts(live.server);
            }
            return;
          }
          if (m.type === 'stats') {
            live.stats = m;
            el.liveStatProcessed.textContent = `${Number(m.input_seconds || 0).toFixed(2)} s`;
            if (typeof m.k_eff === 'number') el.liveStatK.textContent = m.k_eff.toFixed(3);
            return;
          }
        } else if (live.active && ev.data instanceof ArrayBuffer) {
          handleLiveOutput(ev.data);
        }
      };
      ws.onerror = () => {
        if (!settled) fail(new Error('无法连接后端实时通道（WebSocket）'));
        else if (live.active && !live.stopping) handleLiveDisconnect('实时连接异常');
      };
      ws.onclose = () => {
        if (!settled) fail(new Error('实时连接在就绪前被关闭'));
        else if (live.active && !live.stopping) handleLiveDisconnect('实时连接已断开');
      };
    });
  }

  async function refreshDeviceList() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    const devices = await navigator.mediaDevices.enumerateDevices();
    const inputs = devices.filter((d) => d.kind === 'audioinput');
    const current = el.liveDeviceSelect.value;
    el.liveDeviceSelect.replaceChildren();
    const def = document.createElement('option');
    def.value = '';
    def.textContent = '系统默认麦克风';
    el.liveDeviceSelect.appendChild(def);
    inputs.forEach((d, i) => {
      const opt = document.createElement('option');
      opt.value = d.deviceId;
      opt.textContent = d.label || `麦克风 ${i + 1}`;
      el.liveDeviceSelect.appendChild(opt);
    });
    el.liveDeviceSelect.disabled = inputs.length === 0;
    if (current && inputs.some((d) => d.deviceId === current)) el.liveDeviceSelect.value = current;
    else el.liveDeviceSelect.value = '';
  }

  function handleLiveDisconnect(reason) {
    if (!live.active || live.stopping) return;
    live.active = false;
    live.starting = false;
    cleanupLive();
    resetLiveMeasurements();
    live.note = reason;
    setLiveError(`${reason}。请点击「开始实时变声」重新连接。`);
    updateLiveUI();
    if (state.view === 'live') requestAnimationFrame(drawIdleScopes);
    toast(reason, 'error', 5200);
  }

  function stopLive() {
    if (!live.active && !live.starting) return;
    live.stopping = true;
    if (live.ws && live.ws.readyState === WebSocket.OPEN) {
      try { live.ws.send(JSON.stringify({ type: 'stop' })); } catch (e) { /* ignore */ }
    }
    live.active = false;
    live.starting = false;
    cleanupLive();
    live.stopping = false;
    resetLiveMeasurements();
    live.note = '已停止 · 再次开始会新建会话';
    clearLiveError();
    updateLiveUI();
    if (state.view === 'live') requestAnimationFrame(drawIdleScopes);
  }

  async function startLive() {
    if (live.starting) return;
    if (live.active) { stopLive(); return; }
    clearLiveError();
    live.note = '';
    live.server = null;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      const msg = mediaUnsupportedMessage();
      setLiveError(msg);
      toast(msg, 'error', 6200);
      return;
    }

    live.starting = true;
    live.stopping = false;
    resetLiveMeasurements();
    updateLiveUI();

    try {
      const deviceId = el.liveDeviceSelect.value || '';
      const stream = await navigator.mediaDevices.getUserMedia(microphoneConstraints(deviceId));
      live.stream = stream;
      const ctx = await makeAudioContext();
      live.ctx = ctx;
      live.sr = ctx.sampleRate;
      refreshDeviceList().catch(() => {});

      const ringLen = Math.max(1024, Math.ceil(ctx.sampleRate * 2.4));
      live.inRing = new Float32Array(ringLen);
      live.outRing = new Float32Array(ringLen);
      live.inPos = 0;
      live.outPos = 0;

      live.playbackGain = ctx.createGain();
      live.playbackGain.gain.value = live.volume * 0.9;
      live.playbackGain.connect(ctx.destination);

      const info = await connectLiveWs(ctx.sampleRate);
      live.server = info;

      live.active = true;
      live.starting = false;
      live.stopping = false;

      const capture = new PcmCapture(ctx, stream, handleLiveInput);
      live.capture = capture;
      await capture.start();
      if (!live.active) { try { capture.stop(); } catch (e) { /* ignore */ } return; }

      live.startedAt = performance.now();
      live.lastFrameDraw = 0;
      live.lastMetaUpdate = 0;
      live.nextPlayAt = 0;
      updateLiveFacts(info);
      sendLiveConfigNow();

      live.note = `后端实时通道已就绪 · ${String(info.engine_effective || info.engine).toUpperCase()} · ${live.sr} Hz`;
      el.liveServerNote.textContent = live.note;
      el.liveStatK.textContent = Number(info.k_eff || live.k1).toFixed(3);
      el.liveStatProcessed.textContent = '0.00 s';
      el.liveStatQueue.textContent = '0 ms';
      el.scopeInMeta.textContent = `${live.sr} Hz · 采集启动`;
      el.scopeOutMeta.textContent = `${String(info.engine_effective || info.engine).toUpperCase()} · 输出缓冲 ${Number(info.output_buffer_ms) || 60} ms`;
      updateLiveUI();
      live.raf = requestAnimationFrame(liveLoop);
    } catch (err) {
      const msg = micErrorMessage(err);
      live.active = false;
      live.starting = false;
      cleanupLive();
      resetLiveMeasurements();
      live.note = '实时通道未连接';
      setLiveError(msg);
      updateLiveUI();
      if (state.view === 'live') requestAnimationFrame(drawIdleScopes);
      toast(msg, 'error', 5800);
    }
  }

  // ====================================================================== 视图切换与全局事件
  function switchView(view) {
    if (view === state.view) return;
    if (view !== 'live' && live.starting) {
      toast('正在连接实时通道，请稍候…', 'info', 2200);
      return;
    }
    if (view !== 'live' && live.active) stopLive();
    state.view = view;
    el.navTabs.forEach((t) => {
      const on = t.dataset.view === view;
      t.classList.toggle('is-active', on);
      t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    el.views.forEach((v) => v.classList.toggle('is-active', v.id === `view-${view}`));
    if (view === 'live') {
      requestAnimationFrame(() => { if (live.active) { live.lastFrameDraw = 0; } else { drawIdleScopes(); } });
    } else {
      requestAnimationFrame(() => {
        if (state.result) {
          drawPlayerWave('src');
          drawPlayerWave('out');
          drawActiveAnalysis();
        }
      });
    }
    try { window.scrollTo({ top: 0, behavior: REDUCE_MOTION ? 'auto' : 'smooth' }); } catch (e) { /* ignore */ }
  }

  function bindEvents() {
    // 顶部标签
    el.navTabs.forEach((t) => t.addEventListener('click', () => switchView(t.dataset.view)));

    // 文件来源
    el.fileInput.addEventListener('change', () => {
      const f = el.fileInput.files && el.fileInput.files[0];
      el.fileInput.value = '';
      if (f) handleFileSelected(f, 'upload');
    });
    el.emptyChooseBtn.addEventListener('click', openFilePicker);
    el.dropzone.addEventListener('click', openFilePicker);
    el.dropzone.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openFilePicker(); }
    });
    ['dragenter', 'dragover'].forEach((evt) => {
      el.dropzone.addEventListener(evt, (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        if (!rec.active && !rec.starting) el.dropzone.classList.add('is-drag');
      });
    });
    ['dragleave', 'dragend'].forEach((evt) => {
      el.dropzone.addEventListener(evt, (ev) => {
        ev.preventDefault();
        el.dropzone.classList.remove('is-drag');
      });
    });
    el.dropzone.addEventListener('drop', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      el.dropzone.classList.remove('is-drag');
      if (rec.active || rec.starting) { toast('请先结束当前录音', 'info'); return; }
      const dt = ev.dataTransfer;
      const f = dt && dt.files && dt.files[0];
      if (f) handleFileSelected(f, 'upload');
    });
    window.addEventListener('dragover', (ev) => {
      if (!ev.target || !ev.target.closest || !ev.target.closest('#dropzone')) ev.preventDefault();
    });
    window.addEventListener('drop', (ev) => {
      if (!ev.target || !ev.target.closest || !ev.target.closest('#dropzone')) ev.preventDefault();
    });

    // 录音
    el.recordBtn.addEventListener('click', toggleRecording);
    el.recordCancelBtn.addEventListener('click', () => { if (rec.active) stopRecording(false); });

    // 参数控件
    el.modeSeg.addEventListener('click', onModeClick);
    el.engineSeg.addEventListener('click', onEngineClick);
    el.autoToggle.addEventListener('change', onAutoToggle);
    el.k1Slider.addEventListener('input', onK1Input);
    el.k2Slider.addEventListener('input', onK2Input);
    el.tiltSlider.addEventListener('input', onTiltInput);
    el.breathSlider.addEventListener('input', onBreathInput);
    el.resetBtn.addEventListener('click', onReset);

    // 执行
    el.convertBtn.addEventListener('click', () => {
      if (rec.active || rec.starting) { toast('请先结束当前录音', 'info'); return; }
      if (!state.source) { openFilePicker(); return; }
      if (!state.loading) convertCurrent();
    });

    // 下载
    el.dlSrcWav.addEventListener('click', () => downloadAudio('src', 'wav', el.dlSrcWav));
    el.dlOutWav.addEventListener('click', () => downloadAudio('out', 'wav', el.dlOutWav));
    el.dlOutMp3.addEventListener('click', () => downloadAudio('out', 'mp3', el.dlOutMp3));

    // 分析标签
    el.analysisTabs.forEach((b) => b.addEventListener('click', () => switchAnalysisTab(b.dataset.analysisTab)));
    el.f0Chart.addEventListener('pointermove', onF0Move);
    el.f0Chart.addEventListener('pointerleave', onF0Leave);

    // 实时控件
    el.liveStartBtn.addEventListener('click', startLive);
    el.liveModeSeg.addEventListener('click', (ev) => {
      const btn = ev.target.closest('.seg-btn');
      if (!btn || live.starting) return;
      const mode = btn.dataset.mode;
      if (!mode || mode === live.mode) return;
      const m = state.modes[mode] || FALLBACK_MODES[mode];
      if (!m) return;
      live.mode = mode;
      live.k1 = m.pitch_ratio;
      live.k2 = m.formant_ratio;
      syncLiveParamUI();
      queueLiveConfig();
    });
    el.liveK1Slider.addEventListener('input', (ev) => {
      live.k1 = parseFloat(ev.target.value);
      el.liveK1Out.textContent = live.k1.toFixed(2);
      setRangeFill(ev.target);
      if (!live.active) el.liveStatK.textContent = live.k1.toFixed(3);
      queueLiveConfig();
    });
    el.liveK2Slider.addEventListener('input', (ev) => {
      live.k2 = parseFloat(ev.target.value);
      el.liveK2Out.textContent = live.k2.toFixed(2);
      setRangeFill(ev.target);
      queueLiveConfig();
    });
    el.liveDenoise.addEventListener('change', () => {
      live.denoise = !!el.liveDenoise.checked;
      queueLiveConfig();
    });
    el.liveDynF0.addEventListener('change', () => {
      live.dynF0 = !!el.liveDynF0.checked;
      queueLiveConfig();
    });
    el.liveEngineSeg.addEventListener('click', (ev) => {
      const btn = ev.target.closest('.seg-btn');
      if (!btn || btn.disabled || live.starting) return;
      const engine = btn.dataset.engine;
      if (!engine || engine === live.engine) return;
      live.engine = engine;
      setSegActive(el.liveEngineSeg, live.engine, 'engine');
      queueLiveConfig();
    });
    el.liveVolume.addEventListener('input', (ev) => {
      live.volume = clamp(parseFloat(ev.target.value) / 100, 0, 1);
      el.liveVolumeOut.textContent = `${Math.round(live.volume * 100)}%`;
      setRangeFill(ev.target);
      applyLiveVolume();
    });
    el.liveDeviceSelect.addEventListener('change', () => {
      if (live.active) toast('已选择新的麦克风，将在下次点击「开始」时生效', 'info', 3200);
    });
    if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) {
      navigator.mediaDevices.addEventListener('devicechange', () => {
        refreshDeviceList().catch(() => {});
      });
    }

    // 键盘：Ctrl/Cmd + Enter 触发转换
    window.addEventListener('keydown', (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === 'Enter') {
        if (state.view !== 'convert') return;
        ev.preventDefault();
        if (rec.active || rec.starting) return;
        if (!state.source) { openFilePicker(); return; }
        convertCurrent();
      }
    });

    // 窗口尺寸变化：重新按设备像素比重绘
    let resizeTimer = 0;
    window.addEventListener('resize', () => {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(() => {
        if (state.view === 'convert' && state.result) {
          drawPlayerWave('src');
          drawPlayerWave('out');
          drawActiveAnalysis();
        } else if (state.view === 'live') {
          if (!live.active) drawIdleScopes();
        }
      }, 140);
    });
  }

  // ====================================================================== 服务连接与初始化
  function setServerState(ok, data) {
    el.serverPill.classList.toggle('is-ok', ok);
    el.serverPill.classList.toggle('is-error', !ok);
    el.serverStatusText.textContent = ok ? '服务在线' : '服务离线';
    el.serverPill.title = ok
      ? `FastAPI 后端在线 · v${(data && data.version) || ''} · WORLD ${data && data.engines && data.engines.world ? '可用' : '不可用'}`
      : '无法连接后端，请确认 FastAPI 服务已启动';
  }

  async function checkHealth() {
    try {
      const resp = await fetch('/api/health', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      setServerState(true, data);
      return data;
    } catch (err) {
      setServerState(false);
      return null;
    }
  }

  async function loadMeta() {
    const resp = await fetch('/api/meta', { cache: 'no-store' });
    let data = null;
    try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) throw new Error(apiError(data, resp.status));

    state.meta = data;
    state.limits = data.limits || {};
    state.modes = {};
    (data.modes || []).forEach((m) => { state.modes[m.id] = m; });

    const world = (data.engines || []).find((e) => e.id === 'world');
    state.worldAvailable = world ? world.available !== false : false;
    if (!state.worldAvailable) {
      state.engine = 'wsola';
      live.engine = 'wsola';
    }
    [el.engineSeg, el.liveEngineSeg].forEach((seg) => {
      const wb = seg && seg.querySelector('[data-engine="world"]');
      if (wb) {
        wb.disabled = !state.worldAvailable;
        wb.title = state.worldAvailable ? '' : '当前环境未安装 pyworld，无法使用 WORLD 引擎';
      }
    });

    buildSampleChips(data.samples || []);
    state.samples = data.samples || [];
    syncLiveParamUI();
    return data;
  }

  async function init() {
    cacheDom();
    initPlayers();
    rec.segs = buildSegments(el.recMeter, 28);
    live.meterIn = buildSegments(el.meterIn, 40);
    live.meterOut = buildSegments(el.meterOut, 40);
    [el.k1Slider, el.k2Slider, el.tiltSlider, el.breathSlider, el.liveK1Slider, el.liveK2Slider, el.liveVolume].forEach(setRangeFill);
    syncConvertParamUI();
    syncLiveParamUI();
    updateLiveUI();
    setExec('', '等待音频');

    bindEvents();

    const healthPromise = checkHealth();
    try {
      const meta = await loadMeta();
      await healthPromise;
      const samples = meta.samples || [];
      const sample = samples.find((s) => s.featured && s.suggested_mode === 'm2f')
        || samples.find((s) => s.featured)
        || samples[0];
      if (sample) {
        state.source = { kind: 'sample', id: sample.id, name: sample.name, label: sample.label, duration: sample.duration };
        markActiveSample(sample.id);
        state.mode = sample.suggested_mode;
        const m = state.modes[state.mode] || FALLBACK_MODES[state.mode];
        if (m) { state.auto = true; state.k1 = m.pitch_ratio; state.k2 = m.formant_ratio; }
        syncConvertParamUI();
        updateSourceUI();
        convertCurrent();
      } else {
        showEmptyMessage(EMPTY_TITLE, EMPTY_TEXT);
        setExec('', '等待音频');
      }
    } catch (err) {
      setServerState(false);
      showEmptyMessage('无法连接后端服务', '请确认已通过 python web.py 或 启动网页版.bat 启动 FastAPI 服务，然后刷新本页。');
      setExec('error', '服务未连接');
      toast(`后端连接失败：${(err && err.message) || err}`, 'error', 6500);
      console.error(err);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
