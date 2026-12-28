/* ORCA spectrum analysis panel (v1.78). Self-contained; does not touch app.js.
 * Backend: choose_out / spectrum_available / spectrum / parse_out.
 * Drawing: inline SVG, Arial, no external libs. pywebview + HTTP fallback.
 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };

  // Minimal API bridge. Param insertion order MUST match backend signature
  // (pywebview flattens Object.keys into positional args).
  async function api(name, params) {
    params = params || {};
    try {
      if (window.pywebview && window.pywebview.api && window.pywebview.api[name]) {
        var fn = window.pywebview.api[name];
        var keys = Object.keys(params);
        return await (keys.length ? fn.apply(null, keys.map(function (k) { return params[k]; })) : fn());
      }
    } catch (e) { console.warn('spectrum pywebview api', name, e); }
    try {
      var opts = { method: 'GET' };
      var url = '/api/' + name;
      if (Object.keys(params).length) {
        opts = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(params) };
      }
      var r = await fetch(url, opts);
      if (r.ok) return await r.json();
    } catch (e) { console.warn('spectrum http api', name, e); }
    return { success: false, error: '接口不可用' };
  }

  function toast(msg, type) {
    var t = $('toast');
    if (!t) return;
    t.textContent = msg;
    t.className = 'toast show' + (type ? ' ' + type : '');
    clearTimeout(t._timer);
    t._timer = setTimeout(function () { t.className = 'toast'; }, 3000);
  }

  // v1.84: nine spectra restored (single-point + frequency jobs), English
  // labels upper-cased. Internal keys remain lowercase for API compatibility.
  var SPEC_LABELS = {
    uvvis: '紫外可见 UVVIS', ecd: '电子圆二色 ECD', nmr: '核磁 NMR',
    fluorescence: '荧光 FLUOR', xps: 'XPS', xas: 'XAS',
    ir: '红外 IR', raman: '拉曼 RAMAN', vcd: 'VCD'
  };
  var SPEC_ORDER = ['uvvis', 'ecd', 'nmr', 'fluorescence', 'xps', 'xas',
                    'ir', 'raman', 'vcd'];

  var st = { path: '', available: [], kind: '', data: null, compare: [], doc: null };

  function setStatus(msg) {
    var el = $('specDetail');
    if (el) el.textContent = msg || '';
  }

  function renderTabs() {
    var host = $('specTabs');
    if (!host) return;
    host.style.display = 'flex';
    var html = '';
    // v1.81: always render all nine spectra. Tabs with no data are visually
    // dimmed but still clickable so the user sees the full capability set.
    SPEC_ORDER.forEach(function (k) {
      var has = st.available.indexOf(k) >= 0;
      var active = st.kind === k ? ' btn-primary' : '';
      var dim = has ? '' : ' opacity:0.45;';
      var mark = has ? '' : ' ·';
      html += '<button class="btn' + active + '" data-spec="' + k + '" title="' +
        (has ? '有数据' : '该文件无此谱数据') + '" style="margin-right:6px;margin-bottom:6px;' + dim + '">' +
        SPEC_LABELS[k] + mark + '</button>';
    });
    host.innerHTML = html;
    host.querySelectorAll('[data-spec]').forEach(function (b) {
      b.addEventListener('click', function () {
        st.kind = b.getAttribute('data-spec');
        renderTabs();
        // ensure controls & chart box are visible even when switching to a
        // spectrum with no data (draw() will show the "no data" message).
        $('specControls').style.display = 'flex';
        $('specTransWrap').style.display = st.kind === 'ir' ? '' : 'none';
        draw();
      });
    });
  }

  function fwhm() { var v = parseFloat(($('specFwhm') || {}).value); return isFinite(v) && v > 0 ? v : 20.0; }
  function shape() { return ($('specShape') || {}).value || 'lorentzian'; }
  function trans() { return !!($('specTrans') && $('specTrans').checked); }

  async function load() {
    st.path = ($('specOutPath') || {}).value.trim();
    if (!st.path) { toast('请先选择 .out 文件', 'error'); return; }
    setStatus('正在解析 ' + st.path + ' …');
    var a = await api('spectrum_available', { path: st.path });
    if (!a.success) { setStatus('解析失败：' + (a.error || '未知错误')); toast('解析失败', 'error'); return; }
    st.available = a.spectra || [];
    // v1.81: default to the first spectrum that actually has data; if none,
    // fall back to IR so the nine tabs still render and the user can explore.
    st.kind = st.available[0] || 'uvvis';
    st.compare = [];
    updateCompareList();
    $('specControls').style.display = 'flex';
    $('specTransWrap').style.display = st.kind === 'ir' ? '' : 'none';
    renderTabs();
    if (!st.available.length) {
      setStatus('该文件未包含可绘制的谱数据；九种谱标签仍全部显示，点标签可查看说明');
      $('specSvg').style.display = 'none';
      $('specEmpty').style.display = '';
      $('specEmpty').textContent = '该文件无 IR 数据（其他谱可点上方标签查看）';
      return;
    }
    await draw();
  }

  async function draw() {
    if (!st.path || !st.kind) return;
    setStatus('正在计算 ' + SPEC_LABELS[st.kind] + ' 曲线 …');
    var d = await api('spectrum', {
      path: st.path, kind: st.kind, fwhm: fwhm(), shape: shape(), transmittance: trans()
    });
    if (!d.success) { setStatus('绘图失败：' + (d.error || '未知错误')); return; }
    if (!d.xs || !d.xs.length) {
      st.data = null;
      setStatus('该文件无 ' + SPEC_LABELS[st.kind] + ' 数据（需对应计算才能生成此谱）');
      $('specSvg').style.display = 'none';
      $('specEmpty').style.display = '';
      $('specEmpty').textContent = '该文件无 ' + SPEC_LABELS[st.kind] + ' 数据';
      return;
    }
    st.data = d;
    var docR = await api('parse_out', { path: st.path });
    st.doc = docR.success ? docR : null;
    var series = [{ label: fileBase(st.path), xs: d.xs, ys: d.ys, peaks: d.peaks, color: '#38bdf8' }];
    st.compare.forEach(function (c) { if (c.kind === st.kind) series.push(c); });
    drawSvg(series, d.xlabel, d.ylabel);
    setStatus('峰数 ' + d.peaks.length + ' · ' + SPEC_LABELS[st.kind] + ' · ' + d.xs.length + ' 点 · 悬停曲线读数值');
  }

  function fileBase(p) { var s = String(p).replace(/\\/g, '/'); return s.split('/').pop(); }

  function drawSvg(series, xlabel, ylabel) {
    var svg = $('specSvg');
    $('specEmpty').style.display = 'none';
    svg.style.display = '';
    var W = 900, H = 380, L = 78, R = 24, T = 24, B = 56;
    var pw = W - L - R, ph = H - T - B;
    var minx = Infinity, maxx = -Infinity, miny = Infinity, maxy = -Infinity;
    series.forEach(function (s) {
      for (var i = 0; i < s.xs.length; i++) {
        var x = +s.xs[i], y = +s.ys[i];
        if (!isFinite(x) || !isFinite(y)) continue;
        if (x < minx) minx = x; if (x > maxx) maxx = x;
        if (y < miny) miny = y; if (y > maxy) maxy = y;
      }
    });
    if (!isFinite(minx)) { minx = 0; maxx = 1; miny = 0; maxy = 1; }
    if (maxx === minx) { maxx = minx + 1; }
    if (maxy === miny) { maxy = miny + 1; }
    var pad = (maxy - miny) * 0.08;
    miny -= pad; maxy += pad;
    var X = function (x) { return L + (x - minx) / (maxx - minx) * pw; };
    var Y = function (y) { return T + ph - (y - miny) / (maxy - miny) * ph; };
    var colors = ['#38bdf8', '#f472b6', '#4ade80', '#fbbf24', '#a78bfa', '#f87171'];
    var p = [];
    p.push('<rect x="0" y="0" width="' + W + '" height="' + H + '" fill="transparent"/>');
    // frame (all four sides, per user preference)
    p.push('<rect x="' + L + '" y="' + T + '" width="' + pw + '" height="' + ph + '" fill="none" stroke="#64748b" stroke-width="1.2"/>');
    // grid + ticks
    for (var gi = 0; gi <= 5; gi++) {
      var gx = L + pw * gi / 5;
      p.push('<line x1="' + gx + '" y1="' + T + '" x2="' + gx + '" y2="' + (T + ph) + '" stroke="#1e293b" stroke-width="1"/>');
      var xv = minx + (maxx - minx) * gi / 5;
      p.push('<text x="' + gx + '" y="' + (T + ph + 18) + '" fill="#94a3b8" font-size="12" text-anchor="middle">' + fmtTick(xv) + '</text>');
    }
    for (var gj = 0; gj <= 4; gj++) {
      var gy = T + ph * gj / 4;
      p.push('<line x1="' + L + '" y1="' + gy + '" x2="' + (L + pw) + '" y2="' + gy + '" stroke="#1e293b" stroke-width="1"/>');
      var yv = maxy - (maxy - miny) * gj / 4;
      p.push('<text x="' + (L - 8) + '" y="' + (gy + 4) + '" fill="#94a3b8" font-size="12" text-anchor="end">' + fmtTick(yv) + '</text>');
    }
    // axis labels
    p.push('<text x="' + (L + pw / 2) + '" y="' + (H - 12) + '" fill="#cbd5e1" font-size="13" text-anchor="middle">' + esc(xlabel) + '</text>');
    p.push('<text transform="translate(18,' + (T + ph / 2) + ') rotate(-90)" fill="#cbd5e1" font-size="13" text-anchor="middle">' + esc(ylabel) + '</text>');
    // series
    series.forEach(function (s, si) {
      var col = colors[si % colors.length];
      var d = '';
      for (var i = 0; i < s.xs.length; i++) {
        var x = +s.xs[i], y = +s.ys[i];
        if (!isFinite(x) || !isFinite(y)) continue;
        d += (i ? 'L' : 'M') + X(x).toFixed(2) + ' ' + Y(y).toFixed(2) + ' ';
      }
      p.push('<path d="' + d + '" fill="none" stroke="' + col + '" stroke-width="1.8"/>');
      // stick peaks for the first series
      if (si === 0 && s.peaks) {
        s.peaks.forEach(function (pk, pi) {
          var px = X(pk.x), py = Y(pk.y);
          var clickable = st.kind === 'ir' ? ' data-peak="' + pi + '" style="cursor:pointer"' : '';
          p.push('<line x1="' + px + '" y1="' + (T + ph) + '" x2="' + px + '" y2="' + py + '" stroke="' + col + '" stroke-width="' + (st.kind === 'ir' ? '1.6' : '1') + '" opacity="' + (st.kind === 'ir' ? '0.7' : '0.45') + '"' + clickable + '/>');
          if (st.kind === 'ir') {
            p.push('<circle cx="' + px + '" cy="' + py + '" r="4" fill="' + col + '" data-peak="' + pi + '" style="cursor:pointer"/>');
            // larger transparent hit area so the peak is easy to click
            p.push('<circle cx="' + px + '" cy="' + py + '" r="12" fill="transparent" data-peak="' + pi + '" style="cursor:pointer"/>');
          }
        });
      }
    });
    // legend
    series.forEach(function (s, si) {
      var ly = T + 14 + si * 18;
      p.push('<line x1="' + (L + 10) + '" y1="' + ly + '" x2="' + (L + 34) + '" y2="' + ly + '" stroke="' + colors[si % colors.length] + '" stroke-width="2"/>');
      p.push('<text x="' + (L + 40) + '" y="' + (ly + 4) + '" fill="#cbd5e1" font-size="11">' + esc(s.label) + '</text>');
    });
    // hover crosshair (updated by mousemove)
    p.push('<g id="specHover" style="display:none"><line id="specHoverV" y1="' + T + '" y2="' + (T + ph) + '" stroke="#94a3b8" stroke-dasharray="4 4"/><circle id="specHoverDot" r="4" fill="#fff"/><text id="specHoverTxt" font-size="12" fill="#fff" stroke="#0f172a" stroke-width="3" paint-order="stroke"></text></g>');
    svg.innerHTML = p.join('');
    attachHover(svg, series, minx, maxx, miny, maxy, L, T, pw, ph, X, Y);
  }

  function attachHover(svg, series, minx, maxx, miny, maxy, L, T, pw, ph, X, Y) {
    svg.onmousemove = function (e) {
      var g = svg.querySelector('#specHover');
      if (!g) return;
      var rect = svg.getBoundingClientRect();
      var px = (e.clientX - rect.left) / rect.width * 900;
      var vx = minx + (px - L) / pw * (maxx - minx);
      var s = series[0];
      if (!s || !s.xs.length) return;
      var best = 0, bd = Infinity;
      for (var i = 0; i < s.xs.length; i++) {
        var d = Math.abs(+s.xs[i] - vx);
        if (d < bd) { bd = d; best = i; }
      }
      var cx = X(+s.xs[best]), cy = Y(+s.ys[best]);
      g.style.display = '';
      var vline = svg.querySelector('#specHoverV');
      vline.setAttribute('x1', cx); vline.setAttribute('x2', cx);
      var dot = svg.querySelector('#specHoverDot');
      dot.setAttribute('cx', cx); dot.setAttribute('cy', cy);
      var txt = svg.querySelector('#specHoverTxt');
      txt.setAttribute('x', Math.min(cx + 8, 870));
      txt.setAttribute('y', Math.max(cy - 8, T + 12));
      txt.textContent = fmtTick(+s.xs[best]) + ', ' + fmtTick(+s.ys[best]);
    };
    svg.onmouseleave = function () {
      var g = svg.querySelector('#specHover');
      if (g) g.style.display = 'none';
    };
    // v1.84: electronic spectra click -> show transition details inline.
    // 3D vibration animation stays removed (user decision).
    svg.onclick = function (e) {
      if (['uvvis', 'ecd', 'fluorescence'].indexOf(st.kind) < 0 || !st.doc) return;
      var key = st.kind === 'uvvis' ? 'uvvis' : st.kind;
      var rows = st.doc[key] || st.doc.uvvis_soc || [];
      if (!rows.length) { setStatus('该峰无跃迁详情'); return; }
      var h = '<b>跃迁详情：</b>';
      rows.slice(0, 12).forEach(function (t) {
        h += '<div>' + esc(t.transition || '') + ' · ' +
          (t.wavelength_nm != null ? t.wavelength_nm.toFixed(1) + ' nm' : '') +
          ' · f=' + (t.fosc != null ? t.fosc.toFixed(4) : '—') + '</div>';
      });
      var box = $('specDetail');
      if (box) box.innerHTML = h;
    };
  }

  function fmtTick(v) {
    if (!isFinite(v)) return '';
    var a = Math.abs(v);
    if (a === 0) return '0';
    if (a >= 1e5 || a < 1e-3) return v.toExponential(2);
    if (a >= 100) return v.toFixed(1);
    if (a >= 1) return v.toFixed(2);
    return v.toFixed(3);
  }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]; }); }

  async function addCompare() {
    if (!st.data || !st.kind) { toast('请先加载光谱', 'error'); return; }
    var c = { kind: st.kind, label: fileBase(st.path), xs: st.data.xs, ys: st.data.ys, peaks: st.data.peaks };
    st.compare.push(c);
    updateCompareList();
    await draw();
    toast('已加入对比（' + st.compare.length + ' 条）', 'success');
  }
  function updateCompareList() {
    var el = $('specCompareList');
    if (!el) return;
    if (!st.compare.length) { el.style.display = 'none'; el.textContent = ''; return; }
    el.style.display = '';
    el.textContent = '对比列表（仅显示同类型谱）：' + st.compare.map(function (c) { return c.label; }).join(' · ');
  }

  function exportSvg() {
    var svg = $('specSvg');
    if (!svg || svg.style.display === 'none') { toast('没有可导出的图', 'error'); return; }
    download(svg.outerHTML, fileBase(st.path).replace(/\.out$/i, '') + '_' + st.kind + '.svg', 'image/svg+xml');
  }
  function exportPng() {
    var svg = $('specSvg');
    if (!svg || svg.style.display === 'none') { toast('没有可导出的图', 'error'); return; }
    var xml = new XMLSerializer().serializeToString(svg);
    var img = new Image();
    var blob = new Blob([xml], { type: 'image/svg+xml;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    img.onload = function () {
      var c = document.createElement('canvas');
      c.width = 1800; c.height = 760;
      var ctx = c.getContext('2d');
      ctx.fillStyle = '#0f172a'; ctx.fillRect(0, 0, c.width, c.height);
      ctx.drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      c.toBlob(function (b) { if (b) download(b, fileBase(st.path).replace(/\.out$/i, '') + '_' + st.kind + '.png', 'image/png'); });
    };
    img.onerror = function () { URL.revokeObjectURL(url); toast('PNG 导出失败，请用 SVG', 'error'); };
    img.src = url;
  }
  function download(data, filename, mime) {
    var blob = data instanceof Blob ? data : new Blob([data], { type: mime + ';charset=utf-8' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
  }

  function bind() {
    // v1.79: export all deep-parsed features as CSV (uses the results root)
    if ($('btnResFeaturesCsv')) $('btnResFeaturesCsv').addEventListener('click', async function () {
      var root = ($('resRoot') || {}).value.trim();
      if (!root) { toast('请先在结果汇总页选择输出根目录', 'error'); return; }
      toast('正在深度解析分子，请稍候…');
      var r = await api('features_csv', { root: root });
      if (!r.success) { toast(r.error || '导出失败', 'error'); return; }
      var blob = new Blob(['\ufeff' + r.csv], { type: 'text/csv;charset=utf-8' });
      var a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'orca_all_features.csv';
      a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
      toast('已导出 ' + r.rows + ' 行 · ' + r.rows + ' 个分子', 'success');
    });
    if ($('btnSpecPick')) $('btnSpecPick').addEventListener('click', async function () {
      var r = await api('choose_out', {});
      if (r.success && r.path) { $('specOutPath').value = r.path; load(); }
      else if (!r.cancelled) toast(r.error || '无法打开文件对话框', 'error');
    });
    if ($('btnSpecLoad')) $('btnSpecLoad').addEventListener('click', load);
    if ($('btnSpecRedraw')) $('btnSpecRedraw').addEventListener('click', draw);
    if ($('btnSpecCompare')) $('btnSpecCompare').addEventListener('click', addCompare);
    if ($('btnSpecClearCompare')) $('btnSpecClearCompare').addEventListener('click', function () { st.compare = []; updateCompareList(); draw(); });
    if ($('btnSpecPng')) $('btnSpecPng').addEventListener('click', exportPng);
    if ($('btnSpecSvg')) $('btnSpecSvg').addEventListener('click', exportSvg);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})();
