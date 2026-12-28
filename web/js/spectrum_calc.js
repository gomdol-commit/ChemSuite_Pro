/* v1.84: spectrum calculation page — nine spectra in two groups.
 * Version-agnostic ORCA inputs; Raman switches syntax for 7.0.
 * Cross-version functional/basis presets + editable method line.
 * Self-contained; does not touch app.js.
 * Backend: spectrum_specs / spectrum_method_line / spectrum_generate /
 * spectrum_last / spectrum_batch_plot / choose_folder.
 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };

  async function api(name, params) {
    params = params || {};
    try {
      if (window.pywebview && window.pywebview.api && window.pywebview.api[name]) {
        var fn = window.pywebview.api[name];
        var keys = Object.keys(params);
        return await (keys.length ? fn.apply(null, keys.map(function (k) { return params[k]; })) : fn());
      }
    } catch (e) { console.warn('speccalc pywebview api', name, e); }
    try {
      var opts = { method: 'GET' };
      var url = '/api/' + name;
      if (Object.keys(params).length) {
        opts = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(params) };
      }
      var r = await fetch(url, opts);
      if (r.ok) return await r.json();
    } catch (e) { console.warn('speccalc http api', name, e); }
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
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
  }); }

  // Internal keys stay lowercase (API / localStorage compatibility).  Only
  // user-visible English is upper-cased here.
  var DISPLAY_EN = {
    uvvis: 'UVVIS', ecd: 'ECD', nmr: 'NMR', fluorescence: 'FLUOR',
    xps: 'XPS', xas: 'XAS', ir: 'IR', raman: 'RAMAN', vcd: 'VCD'
  };
  var specs = {};
  var groups = { single: ['uvvis', 'ecd', 'nmr', 'fluorescence', 'xps', 'xas'],
                 freq: ['ir', 'raman', 'vcd'] };
  var groupLabels = { single: '单点类 · 基于优化结构单点能',
                      freq: '频率类 · 基于优化结构跑频率' };
  var order = ['uvvis', 'ecd', 'nmr', 'fluorescence', 'xps', 'xas', 'ir', 'raman', 'vcd'];
  var versions = ['auto', '5.0.3', '6.1', '7.0'];
  var presets = {};
  var presetOrder = [];
  var localStorageKey = 'specCalcRoots';

  function displayLabel(k) {
    var cn = (specs[k] || {}).label || k;
    var parts = cn.split(' ');
    if (parts.length > 1) parts[parts.length - 1] = DISPLAY_EN[k] || parts[parts.length - 1];
    else parts = [cn, DISPLAY_EN[k] || k.toUpperCase()];
    return parts.join(' ');
  }

  function savedRoots() {
    try { return JSON.parse(localStorage.getItem(localStorageKey) || '{}') || {}; }
    catch (e) { return {}; }
  }
  function saveRoots(r) {
    try { localStorage.setItem(localStorageKey, JSON.stringify(r)); } catch (e) {}
  }

  function versionOptions(sel) {
    return versions.map(function (v) {
      return '<option value="' + v + '"' + (v === sel ? ' selected' : '') + '>' +
             (v === 'auto' ? '自动（版本无关）' : 'ORCA ' + v) + '</option>';
    }).join('');
  }
  function presetOptions(sel, fallback) {
    return '<option value="">默认（' + esc(fallback || '') + '）</option>' +
      presetOrder.map(function (id) {
        return '<option value="' + id + '"' + (id === sel ? ' selected' : '') + '>' +
               esc((presets[id] || {}).label || id) + '</option>';
      }).join('');
  }

  function renderSections() {
    var host = $('specCalcSections');
    if (!host) return;
    var roots = savedRoots();
    var html = '';
    Object.keys(groups).forEach(function (g) {
      html += '<h3 class="section-heading" style="margin:16px 0 2px;font-size:15px">' +
              esc(groupLabels[g] || g) + '</h3>';
      groups[g].forEach(function (k) {
        var s = specs[k] || {};
        var r = roots[k] || {};
        var label = displayLabel(k);
        html += '<details class="info-card" id="specSec_' + k + '" style="margin-top:10px">' +
          '<summary>' + esc(label) + ' · 生成 .inp</summary>' +
          '<p class="tech-hint" style="margin:8px 0">' + esc(s.note || '') + '</p>' +
          '<div class="field-row" style="margin-top:6px">' +
            '<label class="field-label" style="width:110px">ORCA 版本</label>' +
            '<select class="input" id="specVer_' + k + '" style="flex:1">' + versionOptions(r.ver || 'auto') + '</select>' +
          '</div>' +
          '<div class="field-row" style="margin-top:6px">' +
            '<input class="input" id="specSrc_' + k + '" style="flex:1" placeholder="优化基态根目录" value="' + esc(r.src || '') + '">' +
            '<button class="btn" data-pick-src="' + k + '">浏览源目录</button>' +
          '</div>' +
          '<div class="field-row" style="margin-top:6px">' +
            '<input class="input" id="specDst_' + k + '" style="flex:1" placeholder="' + esc(label) + ' 输出根目录" value="' + esc(r.dst || '') + '">' +
            '<button class="btn" data-pick-dst="' + k + '">浏览目标目录</button>' +
            '<button class="btn btn-primary" data-gen="' + k + '">生成 .inp</button>' +
          '</div>' +
          '<details style="margin-top:8px"><summary>高级：泛函/基组预设 · 方法行 / 参数块 / 资源</summary>' +
            '<div class="field-row" style="margin-top:6px">' +
              '<label class="field-label" style="width:110px">方法预设</label>' +
              '<select class="input" id="specPreset_' + k + '" style="flex:1" data-preset="' + k + '">' +
                presetOptions(r.preset || '', s.method || '') + '</select>' +
            '</div>' +
            '<div style="margin-top:6px"><input class="input" id="specMethod_' + k + '" style="width:100%" value="' + esc(s.method || '') + '"></div>' +
            '<div style="margin-top:6px"><textarea class="input" id="specBlock_' + k + '" rows="5" style="width:100%;font-family:monospace">' + esc(s.block || '') + '</textarea></div>' +
            '<div class="field-row" style="margin-top:6px">' +
              '<label class="field-label">Maxcore <input class="input" id="specMc_' + k + '" type="number" value="' + (s.maxcore || 3000) + '" style="width:90px"></label>' +
              '<label class="field-label">nprocs <input class="input" id="specNp_' + k + '" type="number" value="' + (s.nprocs || 16) + '" style="width:80px"></label>' +
              '<label class="field-label">电荷 <input class="input" id="specCh_' + k + '" type="number" value="0" style="width:70px"></label>' +
              '<label class="field-label">自旋 <input class="input" id="specMu_' + k + '" type="number" value="1" style="width:70px"></label>' +
            '</div>' +
          '</details>' +
          '<div id="specStat_' + k + '" class="tech-hint" style="margin-top:8px"></div>' +
          '</details>';
      });
    });
    host.innerHTML = html;
    bindSectionEvents();
  }

  function bindSectionEvents() {
    document.querySelectorAll('[data-pick-src]').forEach(function (b) {
      b.addEventListener('click', function () { pickFolder(b.getAttribute('data-pick-src'), 'src'); });
    });
    document.querySelectorAll('[data-pick-dst]').forEach(function (b) {
      b.addEventListener('click', function () { pickFolder(b.getAttribute('data-pick-dst'), 'dst'); });
    });
    document.querySelectorAll('[data-gen]').forEach(function (b) {
      b.addEventListener('click', function () { generate(b.getAttribute('data-gen')); });
    });
    document.querySelectorAll('[data-preset]').forEach(function (b) {
      b.addEventListener('change', function () { applyPreset(b.getAttribute('data-preset')); });
    });
    Object.keys(groups).forEach(function (g) {
      groups[g].forEach(function (k) {
        var v = $('specVer_' + k);
        if (v) v.addEventListener('change', function () { rememberRoots(); applyPreset(k); });
      });
    });
  }

  async function applyPreset(kind) {
    var pid = ($('specPreset_' + kind) || {}).value || '';
    var ver = ($('specVer_' + kind) || {}).value || 'auto';
    var r = await api('spectrum_method_line', { kind: kind, preset_id: pid, orca_version: ver });
    if (r.success && r.method_line) {
      var el = $('specMethod_' + kind);
      if (el) el.value = r.method_line;
    } else if (!pid && (specs[kind] || {}).method) {
      var m = $('specMethod_' + kind);
      if (m) m.value = specs[kind].method;
    }
  }

  async function pickFolder(kind, which) {
    var r = await api('choose_folder', {});
    if (!r.success || !r.path) { if (!r.cancelled) toast(r.error || '无法打开目录对话框', 'error'); return; }
    var el = $((which === 'src' ? 'specSrc_' : 'specDst_') + kind);
    if (el) { el.value = r.path; rememberRoots(); }
  }

  function rememberRoots() {
    var roots = savedRoots();
    order.forEach(function (k) {
      roots[k] = {
        src: ($('specSrc_' + k) || {}).value || '',
        dst: ($('specDst_' + k) || {}).value || '',
        ver: ($('specVer_' + k) || {}).value || 'auto',
        preset: ($('specPreset_' + k) || {}).value || ''
      };
    });
    saveRoots(roots);
  }

  async function generate(kind) {
    var src = ($('specSrc_' + kind) || {}).value.trim();
    var dst = ($('specDst_' + kind) || {}).value.trim();
    if (!src || !dst) { toast('请先选择源目录和目标目录', 'error'); return; }
    rememberRoots();
    var st = $('specStat_' + kind);
    if (st) st.textContent = '正在生成 ' + displayLabel(kind) + ' .inp …';
    // pywebview flattens Object.keys into POSITIONAL args; order MUST match
    // backend spectrum_generate signature (v1.84 adds ver + preset at END).
    var r = await api('spectrum_generate', {
      kind: kind,
      source_root: src,
      target_root: dst,
      method_line: ($('specMethod_' + kind) || {}).value || '',
      block: ($('specBlock_' + kind) || {}).value || '',
      maxcore_mb: parseInt(($('specMc_' + kind) || {}).value, 10) || 0,
      nprocs: parseInt(($('specNp_' + kind) || {}).value, 10) || 0,
      charge: parseInt(($('specCh_' + kind) || {}).value, 10) || 0,
      multiplicity: parseInt(($('specMu_' + kind) || {}).value, 10) || 1,
      orca_version: ($('specVer_' + kind) || {}).value || 'auto',
      preset_id: ($('specPreset_' + kind) || {}).value || ''
    });
    if (!r.success) { if (st) st.textContent = '生成失败：' + (r.error || ''); toast('生成失败', 'error'); return; }
    if (st) st.textContent = '已扫描 ' + r.scanned + ' 个分子 · 写入 ' + r.written.length +
      ' 个 .inp · 跳过 ' + r.skipped.length + ' 个（' + (r.skipped.slice(0, 3).map(function (x) { return x.name; }).join('、')) + '）' +
      ' · 版本：' + r.orca_version;
    toast('已生成 ' + r.written.length + ' 个 ' + displayLabel(kind) + ' .inp', 'success');
  }

  // ---------------- batch plot ----------------
  function renderBatchRows() {
    var host = $('specBatchRows');
    if (!host) return;
    var roots = savedRoots();
    var html = '';
    order.forEach(function (k) {
      var r = roots[k] || {};
      html += '<div class="field-row" style="margin-top:6px">' +
        '<label class="field-label" style="width:150px">' + esc(displayLabel(k)) + '</label>' +
        '<input class="input" id="specPlotSrc_' + k + '" style="flex:1" placeholder="已算完的 .out 根目录" value="' + esc(r.plot || r.dst || '') + '">' +
        '<button class="btn" data-pick-plot="' + k + '">浏览</button>' +
        '</div>';
    });
    host.innerHTML = html;
    document.querySelectorAll('[data-pick-plot]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var kind = b.getAttribute('data-pick-plot');
        var r = await api('choose_folder', {});
        if (r.success && r.path) {
          var el = $('specPlotSrc_' + kind); if (el) el.value = r.path;
          var roots = savedRoots(); roots[kind] = roots[kind] || {}; roots[kind].plot = r.path; saveRoots(roots);
        } else if (!r.cancelled) toast(r.error || '无法打开目录对话框', 'error');
      });
    });
  }

  async function batchPlot() {
    var saveRoot = ($('specSaveRoot') || {}).value.trim();
    var status = $('specBatchStatus');
    if (!saveRoot) { toast('请先选择保存根目录', 'error'); return; }
    var kinds = order.filter(function (k) {
      var el = $('specPlotSrc_' + k); return el && el.value.trim();
    });
    if (!kinds.length) { toast('请至少为一种谱选择已算完的根目录', 'error'); return; }
    var total = 0, allSkipped = 0;
    for (var i = 0; i < kinds.length; i++) {
      var k = kinds[i];
      var src = $('specPlotSrc_' + k).value.trim();
      if (status) status.textContent = '正在批量出图：' + displayLabel(k) + '（' + (i + 1) + '/' + kinds.length + '）…';
      // positional order MUST match backend spectrum_batch_plot signature
      var r = await api('spectrum_batch_plot', {
        kind: k, source_root: src, save_root: saveRoot,
        fwhm: 20.0, shape: 'lorentzian', transmittance: true
      });
      if (!r.success) {
        if (status) status.textContent = displayLabel(k) + ' 失败：' + (r.error || '');
        continue;
      }
      total += r.written.length; allSkipped += r.skipped.length;
    }
    if (status) status.textContent = '批量出图完成：共 ' + total + ' 个分子文件夹（每个含 PNG/SVG/CSV/JSON 四件套），跳过 ' + allSkipped + ' 个（无数据或失败）。保存根目录：' + saveRoot;
    toast('批量出图完成：' + total + ' 个分子', 'success');
  }

  function bind() {
    if ($('btnSpecSavePick')) $('btnSpecSavePick').addEventListener('click', async function () {
      var r = await api('choose_folder', {});
      if (r.success && r.path) { $('specSaveRoot').value = r.path; }
      else if (!r.cancelled) toast(r.error || '无法打开目录对话框', 'error');
    });
    if ($('btnSpecBatchPlot')) $('btnSpecBatchPlot').addEventListener('click', batchPlot);
  }

  async function init() {
    var r = await api('spectrum_specs', {});
    if (r.success) {
      specs = r.specs || {};
      order = r.kinds || order;
      groups = r.groups || groups;
      groupLabels = r.group_labels || groupLabels;
      versions = r.orca_versions || versions;
      presets = r.presets || {};
      presetOrder = r.preset_order || [];
    }
    renderSections();
    renderBatchRows();
    bind();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
