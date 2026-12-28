/* ORCA Runner Pro - frontend logic. Uses pywebview.api with /api HTTP fallback. */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var state = {};

  // ---------- API bridge: pywebview first, HTTP fallback ----------
  async function api(name, params) {
    params = params || {};
    try {
      if (window.pywebview && window.pywebview.api && window.pywebview.api[name]) {
        var fn = window.pywebview.api[name];
        var keys = Object.keys(params);
        return await (keys.length ? fn.apply(null, keys.map(function (k) { return params[k]; })) : fn());
      }
    } catch (e) { console.warn('pywebview api', name, e); }

    try {
      var opts = { method: 'GET' };
      var url = '/api/' + name;
      if (Object.keys(params).length) {
        opts = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(params) };
      }
      var r = await fetch(url, opts);
      if (r.ok) return await r.json();
    } catch (e) { console.warn('http api', name, e); }
    return { success: false, error: '接口不可用' };
  }

  // ---------- UI helpers ----------
  function toast(msg, type) {
    var t = $('toast');
    t.textContent = msg;
    t.className = 'toast show' + (type ? ' ' + type : '');
    clearTimeout(t._timer);
    t._timer = setTimeout(function () { t.className = 'toast'; }, 3000);
  }

  function badge(el, st) {
    var map = {
      idle: ['空闲', 'badge-idle'], running: ['运行中', 'badge-running'],
      finished: ['已完成', 'badge-finished'], stopped: ['已停止', 'badge-stopped'],
      error: ['出错', 'badge-error']
    };
    var m = map[st] || map.idle;
    el.textContent = m[0];
    el.className = 'badge ' + m[1];
  }

  function fmtTime(s) { return s ? s + ' 秒' : '—'; }
  function baseName(p) { return p ? p.split(/[\\/]/).pop() : '—'; }
  // v1.29: a native dialog result is either success, user-cancel (silent),
  // or a hard failure (toast with a manual-paste hint). Never toast on cancel.
  function pickFailed(r) {
    return !!r && !r.success && !r.cancelled && !!r.error;
  }
  function showPickError(r) {
    if (pickFailed(r)) toast(r.error, 'error');
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  // v1.64: keep two colour boxes showing the same value (single <-> batch).
  function bindColorSync(idA, idB) {
    var a = $(idA), b = $(idB);
    if (!a || !b) return;
    a.addEventListener('input', function () { b.value = a.value; });
    b.addEventListener('input', function () { a.value = b.value; });
  }

  // v1.63: collect the six optional hex colours from all three pages.
  // Key order locked to vmd_save_colors(hole_color, electron_color,
  //   homo_color, lumo_color, pos_color, neg_color).
  function saveColorArgs() {
    var val = function (id) { return $(id) ? $(id).value.trim() : ''; };
    return {
      hole_color: val('heHoleColor'),
      electron_color: val('heElectronColor'),
      homo_color: val('vrHomoColor'),
      lumo_color: val('vrLumoColor'),
      // v1.64: the single-page fields are synced with the batch fields;
      // prefer the single-page value when present (user edits it in place).
      pos_color: val('espOnePosColor') || val('espPosColor'),
      neg_color: val('espOneNegColor') || val('espNegColor')
    };
  }

  // ---------- Navigation ----------
  function go(page) {
    // v1.67: only real page buttons carry data-page; the dropdown parent
    // (no data-page) is excluded so it never counts as an active tab.
    document.querySelectorAll('.nav-tab[data-page]').forEach(function (b) {
      b.classList.toggle('active', b.dataset.page === page);
    });
    document.querySelectorAll('.page').forEach(function (p) {
      p.classList.toggle('active', p.id === 'page-' + page);
    });
    if (page === 'run') initPipeline();
    if (page === 'settings') loadSettings();
    if (page === 'results') restoreResultsRoot();
    if (page === 'home') refreshHome();
    if (page === 'molgen') initMolGen();
    if (page === 's1opt') initS1Opt();
    if (page === 'socopt') initSocOpt();
    if (page === 't1opt') initT1Opt();
    if (page === 'forceopt') initForceOpt();
    if (page === 'freqopt') initFreqOpt();
    if (page === 'gbw') initGbw();
    if (page === 'vmd') initVmd();
    if (page === 'esp') initEsp();
    if (page === 'adsorption') initAdsorption();
  }

  // v1.67: bind only nav buttons that actually carry data-page. The dropdown
  // parent has none, so it is skipped here (it gets its own toggle handler).
  document.querySelectorAll('.nav-tab[data-page]').forEach(function (b) {
    b.addEventListener('click', function () {
      go(b.dataset.page);
      closeCalcDropdown();  // v1.67: hide the menu after a child is chosen
    });
  });
  // v1.62: nav-tab buttons already carry data-page and are bound above.
  // Excluding them here prevents go() from firing twice per click, which
  // double-bound every page's buttons (e.g. two file dialogs in ESP page).
  document.querySelectorAll('[data-page]:not(.nav-tab)').forEach(function (c) {
    c.addEventListener('click', function () { go(c.dataset.page); });
  });

  // v1.67: "计算任务" dropdown menu toggle.
  function closeCalcDropdown() {
    var g = $('navCalcGroup'), p = $('navCalcParent');
    if (!g || !p) return;
    g.classList.remove('open');
    p.setAttribute('aria-expanded', 'false');
  }
  (function initCalcDropdown() {
    var parent = $('navCalcParent');
    if (!parent) return;
    parent.addEventListener('click', function (e) {
      e.stopPropagation();
      var g = $('navCalcGroup'), menu = $('navCalcDropdown');
      var open = g.classList.toggle('open');
      parent.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open && menu) {
        // position:fixed avoids clipping by .top-nav overflow-x:auto
        var r = parent.getBoundingClientRect();
        menu.style.top = r.bottom + 'px';
        menu.style.left = r.left + 'px';
      }
    });
    // Click outside closes the menu.
    document.addEventListener('click', function (e) {
      if ($('navCalcGroup') && !$('navCalcGroup').contains(e.target)) {
        closeCalcDropdown();
      }
    });
    // Escape closes the menu.
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeCalcDropdown();
    });
  })();

  // ---------- Settings ----------
  function fmtGb(v) { return (v === null || v === undefined) ? '?' : v + ' GB'; }
  function applyDetection(r) {
    if (!r || !r.success) return;
    var gpuText = (r.gpu && r.gpu.detected)
      ? (r.gpu.vendor + ' ' + (r.gpu.name || '') + ' · ' + fmtGb(r.gpu.vram_mb / 1024))
      : '未检测到 NVIDIA GPU';
    var versionText = r.version ? (r.version + (r.version_from_path ? '（由安装目录推断）' : '')) : '未能识别（请手动填写）';
    var el = $('detectStatus');
    if (el) {
      el.textContent = '识别结果：ORCA ' + versionText + ' · ' + (r.cpu ? r.cpu.logical_cores : '?') +
        ' 逻辑核 · 内存 ' + fmtGb(r.ram_gb) + ' · ' + gpuText + ' · 建议并发槽位 ' + r.concurrency;
      el.style.color = r.version ? '#7fd455' : '#ffb86b';
    }
    var vp = $('setOrcaProfile');
    if (vp && r.version && (vp.dataset.touched !== '1')) vp.value = r.version;
    var cp = $('setConcurrency');
    if (cp && r.concurrency && cp.dataset.touched !== '1') cp.value = r.concurrency;
    // v1.26: six single-stage pages default to the hardware recommendation,
    // but a value the user has edited is never overwritten.
    if (r.concurrency) {
      ['mg', 's1', 'soc', 't1', 'force', 'freq'].forEach(function (p) {
        var el = $(p + 'Concurrency');
        if (el && el.dataset.touched !== '1') el.value = r.concurrency;
      });
    }
    ['mg', 's1', 'soc', 't1', 'force', 'freq'].forEach(updateThreadNotice);
  }
  function concurrencyOf(prefix) {
    var el = $(prefix + 'Concurrency');
    var n = el ? parseInt(el.value, 10) : 1;
    return Math.max(1, Math.min(7, isNaN(n) ? 1 : n));
  }
  function nprocsOf(id) {
    var el = $(id);
    var n = el ? parseInt(el.value, 10) : 1;
    return Math.max(1, isNaN(n) ? 1 : n);
  }
  var NPROCS_ID = { mg: 'mgNprocs', s1: 's1Nprocs', soc: 'socNprocs',
    t1: 't1Nprocs', force: 'forceNprocs', freq: 'freqNprocs' };
  function threadNotice(prefix) {
    var slots = concurrencyOf(prefix);
    var per = nprocsOf(NPROCS_ID[prefix]);
    return slots + ' 槽位 × ' + per + ' nprocs = 总线程上限 ' + (slots * per);
  }
  function updateThreadNotice(prefix) {
    var el = $(prefix + 'ThreadNotice');
    if (el) el.textContent = threadNotice(prefix);
  }
  function injectThreadNotices() {
    ['mg', 's1', 'soc', 't1', 'force', 'freq'].forEach(function (p) {
      var input = $(p + 'Concurrency');
      if (!input || !input.parentNode || $(p + 'ThreadNotice')) return;
      var label = document.createElement('span');
      label.className = 'field-label';
      label.id = p + 'ThreadNotice';
      label.style.cssText = 'color:var(--color-text-muted);font-size:11px';
      label.textContent = threadNotice(p);
      input.parentNode.insertBefore(label, input.nextSibling);
      input.addEventListener('input', function () { markTouched(input); updateThreadNotice(p); });
      var n = $(NPROCS_ID[p]);
      if (n) n.addEventListener('input', function () { updateThreadNotice(p); });
    });
  }
  function markTouched(el) {
    if (!el) return;
    el.dataset.touched = '1';
  }

  // v1.28: every single-stage form value survives a restart.
  var STAGE_IDS = {
    molgen: { root: 'mgRoot', maxcore: 'mgMaxcore', nprocs: 'mgNprocs', conc: 'mgConcurrency',
              method: 'mgMethodLine', charge: 'mgCharge', mult: 'mgMultiplicity' },
    s1opt:  { root: 's1TargetRoot', maxcore: 's1Maxcore', nprocs: 's1Nprocs', conc: 's1Concurrency',
              method: 's1MethodLine', charge: 's1Charge', mult: 's1Multiplicity',
              nroots: 's1Nroots', iroot: 's1Iroot', irootmult: 's1Irootmult' },
    socopt: { root: 'socTargetRoot', maxcore: 'socMaxcore', nprocs: 'socNprocs', conc: 'socConcurrency',
              method: 'socMethodLine', charge: 'socCharge', mult: 'socMultiplicity',
              nroots: 'socNroots', dosoc: 'socDosoc', tda: 'socTDA', printlevel: 'socPrintlevel' },
    t1opt:  { root: 't1TargetRoot', maxcore: 't1Maxcore', nprocs: 't1Nprocs', conc: 't1Concurrency',
              method: 't1MethodLine', charge: 't1Charge', mult: 't1Multiplicity',
              nroots: 't1Nroots', iroot: 't1Iroot', irootmult: 't1Irootmult' },
    forceopt: { root: 'forceTargetRoot', maxcore: 'forceMaxcore', nprocs: 'forceNprocs', conc: 'forceConcurrency',
              method: 'forceMethodLine', charge: 'forceCharge', mult: 'forceMultiplicity' },
    freqopt: { root: 'freqTargetRoot', maxcore: 'freqMaxcore', nprocs: 'freqNprocs', conc: 'freqConcurrency',
              method: 'freqMethodLine', charge: 'freqCharge', mult: 'freqMultiplicity' },
  };
  var stageParamsLoaded = false;
  function restoreOne(el, value, touched) {
    if (!el || value === undefined || value === null || value === '') return;
    if (touched && el.dataset.touched === '1') return;
    if (el.type === 'checkbox') el.checked = !!value;
    else el.value = value;
    markTouched(el);
  }
  async function loadStageParams() {
    if (stageParamsLoaded) return;
    stageParamsLoaded = true;
    var r = await api('get_settings');
    if (!r.success) return;
    var saved = (r.settings || {}).stage_params || {};
    Object.keys(STAGE_IDS).forEach(function (target) {
      var p = saved[target];
      if (!p) return;
      var ids = STAGE_IDS[target];
      Object.keys(ids).forEach(function (key) {
        var el = $(ids[key]);
        var value = key === 'maxcore' ? p.maxcore_mb : key === 'conc' ? p.concurrency
          : key === 'mult' ? p.multiplicity : p[key];
        restoreOne(el, value, false);
      });
      updateThreadNotice(target.replace('opt', '').replace('molgen', 'mg'));
    });
  }
  function readStageParams(target) {
    var ids = STAGE_IDS[target] || {};
    function val(id, fallback) { var el = $(id); return el ? el.value.trim() : fallback; }
    function num(id, fallback) {
      var el = $(id); if (!el) return fallback;
      var n = parseInt(el.value, 10); return isNaN(n) ? fallback : n;
    }
    var el = function (id) { return $(id); };
    return {
      root: val(ids.root, ''),
      maxcore_mb: num(ids.maxcore, 2000),
      nprocs: num(ids.nprocs, 1),
      concurrency: num(ids.conc, 1),
      method_line: val(ids.method, ''),
      charge: num(ids.charge, 0),
      multiplicity: num(ids.mult, 1),
      nroots: num(ids.nroots, 5),
      iroot: num(ids.iroot, 1),
      irootmult: val(ids.irootmult, 'singlet'),
      dosoc: el(ids.dosoc) ? !!el(ids.dosoc).checked : true,
      tda: el(ids.tda) ? !!el(ids.tda).checked : false,
      printlevel: num(ids.printlevel, 3)
    };
  }
  function saveStageParam(target) {
    var p = readStageParams(target);
    // v1.38: pywebview passes object values positionally in Object.keys order;
    // backend signature starts with `target`, so it must be the FIRST key.
    api('save_stage_params', Object.assign({ target: target }, p));
  }

  async function loadSettings() {
    var r = await api('get_settings');
    if (r.success) {
      var s = r.settings || {};
      $('setOrcaPath').value = s.orca_path || '';
      $('setExtraArgs').value = s.extra_args || '';
      if ($('setOrcaProfile')) $('setOrcaProfile').value = s.orca_version_profile || 'unknown';
      if ($('setConcurrency')) $('setConcurrency').value = s.concurrency || 1;
      if ($('setNotifications')) $('setNotifications').checked = !!s.notifications_enabled;
      if ($('setManifest')) $('setManifest').checked = s.generate_manifest !== false;
    }
    var info = await api('get_app_info');
    if (info.success) {
      $('appInfo').textContent = '版本 ' + info.version + ' · Python ' + info.python + ' · 数据目录 ' + info.app_home;
    }
  }

  $('btnSetPickOrca').addEventListener('click', async function () {
    var r = await api('choose_orca');
    if (r.success) {
      $('setOrcaPath').value = r.path;
      applyDetection(r);
    } else {
      showPickError(r);  // v1.29: silent on cancel, toast on real failure
    }
  });
  if ($('btnTestBrowse')) $('btnTestBrowse').addEventListener('click', async function () {
    toast('正在打开文件选择窗口…', 'info');
    var r = await api('choose_orca');
    if (r.success) {
      $('setOrcaPath').value = r.path;
      applyDetection(r);
      toast('文件窗口正常，已选择：' + baseName(r.path), 'success');
    } else if (r.cancelled) {
      toast('文件窗口正常弹出（你取消了选择）', 'success');
    } else {
      showPickError(r);
    }
  });
  if ($('btnRedetect')) $('btnRedetect').addEventListener('click', async function () {
    var path = $('setOrcaPath').value.trim();
    if (!path) { toast('请先选择 orca.exe', 'error'); return; }
    var r = await api('detect_orca_profile', { path: path });
    applyDetection(r);
    toast(r.success ? '重新识别完成' : (r.error || '识别失败'), r.success ? 'success' : 'error');
  });
  if ($('setOrcaProfile')) $('setOrcaProfile').addEventListener('input', function () { markTouched(this); });
  if ($('setConcurrency')) $('setConcurrency').addEventListener('input', function () { markTouched(this); });
  if ($('setOrcaPath')) $('setOrcaPath').addEventListener('change', async function () {
    var path = this.value.trim();
    if (!path) return;
    var r = await api('detect_orca_profile', { path: path });
    applyDetection(r);
  });
  $('btnSaveSettings').addEventListener('click', async function () {
    var r = await api('save_settings', {
      orca_path: $('setOrcaPath').value.trim(),
      extra_args: $('setExtraArgs').value.trim(),
      orca_version_profile: ($('setOrcaProfile') ? $('setOrcaProfile').value.trim() : null),
      concurrency: ($('setConcurrency') ? parseInt($('setConcurrency').value, 10) : null),
      notifications_enabled: ($('setNotifications') ? $('setNotifications').checked : null),
      generate_manifest: ($('setManifest') ? $('setManifest').checked : null)
    });
    toast(r.success ? '设置已保存' : (r.error || '保存失败'), r.success ? 'success' : 'error');
  });
  if ($('btnTestNotification')) $('btnTestNotification').addEventListener('click', async function () {
    var r = await api('test_notification');
    if (!r.success) { toast('通知未发出：请确认已勾选「完成通知」', 'error'); return; }
    if (!window.pywebview) {
      // Browser fallback: HTML5 notification when the platform API is unavailable.
      try {
        if (Notification.permission === 'granted') {
          new Notification('ORCA 批次完成', { body: '成功 12 / 失败 1 / 跳过 3' });
        } else if (Notification.permission !== 'denied') {
          var p = await Notification.requestPermission();
          if (p === 'granted') new Notification('ORCA 批次完成', { body: '成功 12 / 失败 1 / 跳过 3' });
        }
      } catch (e) { /* browser may not support notifications */ }
    }
    toast('测试通知已发出', 'success');
  });

  // ---------- Failure records (v1.27) ----------
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (e) { /* no clipboard */ }
    document.body.removeChild(ta);
    return Promise.resolve();
  }
  // ---------- Results summary (v1.28; v1.32 extra features) ----------
  var resState = { rows: [], sort: 'molecule', desc: false,
    columns: { photo: [], global: [] }, active: { photo: false, global: false } };
  function restoreResultsRoot() {
    var map = {
      orcaResultsRoot: 'resRoot', orcaResultsS1Root: 'resS1Root',
      orcaResultsT1Root: 'resT1Root', orcaResultsSocRoot: 'resSocRoot',
      orcaResultsGlobalRoot: 'resGlobalRoot'
    };
    try {
      Object.keys(map).forEach(function (key) {
        var last = localStorage.getItem(key);
        if (last && $(map[key]) && !$(map[key]).value) $(map[key]).value = last;
      });
    } catch (e) { /* storage unavailable */ }
  }
  function resFmt(v, digits) {
    return (v === null || v === undefined || v === '') ? '—'
      : (typeof v === 'number' ? v.toFixed(digits) : esc(String(v)));
  }
  // Render the two optional feature tables; they follow the same filtered row set.
  function renderExtraTables(rows) {
    var host = $('resExtraResult');
    if (!host) return;
    var photoCols = resState.columns.photo || [];
    var globalCols = resState.columns.global || [];
    if (!photoCols.length && !globalCols.length) { host.hidden = true; return; }
    host.hidden = false;
    var groups = [];
    if (photoCols.length) groups.push('光物理参数');
    if (globalCols.length) groups.push('全局特征');
    if ($('resExtraSummary')) $('resExtraSummary').textContent =
      '附加分子级指标：' + groups.join(' + ') + '（默认收起）';
    function fill(headId, bodyId, cols, emptyHint) {
      var head = $(headId), body = $(bodyId), table = head && head.closest('table');
      if (!head || !body) return;
      if (!cols.length) { if (table) table.hidden = true; return; }
      if (table) table.hidden = false;
      head.innerHTML = '<th>分子</th>' + cols.map(function (c) {
        return '<th>' + esc(c[1]) + '</th>';
      }).join('');
      if (!rows.length) {
        body.innerHTML = '<tr><td colspan="' + (cols.length + 1) +
          '" style="text-align:center;color:var(--color-text-muted)">无匹配结果</td></tr>';
        return;
      }
      body.innerHTML = rows.map(function (r) {
        return '<tr><td>' + esc(r.molecule) + '</td>' + cols.map(function (c) {
          var v = r[c[0]];
          return '<td>' + (v === null || v === undefined || v === '' ? '—' : resFmt(v, 6)) + '</td>';
        }).join('') + '</tr>';
      }).join('');
    }
    fill('resPhotoHead', 'resPhotoBody', photoCols, '填写 S1/T1/SOC 路径后扫描显示');
    fill('resGlobalHead', 'resGlobalBody', globalCols, '填写基态路径后扫描显示');
  }
  function resFiltered() {
    var q = ($('resFilter') ? $('resFilter').value.trim().toLowerCase() : '');
    var unfinished = $('resOnlyUnfinished') && $('resOnlyUnfinished').checked;
    var unconverged = $('resOnlyUnconverged') && $('resOnlyUnconverged').checked;
    var states = $('resOnlyStates') && $('resOnlyStates').checked;
    return resState.rows.filter(function (r) {
      if (q && String(r.molecule).toLowerCase().indexOf(q) < 0) return false;
      if (unfinished && r.finished === 'done') return false;
      if (unconverged && r.opt_converged !== false) return false;
      if (states && !(r.state_count > 0)) return false;
      return true;
    });
  }
  function resRender() {
    var rows = resFiltered().slice();
    var key = resState.sort;
    rows.sort(function (a, b) {
      var x = a[key], y = b[key];
      if (x === null || x === undefined) return 1;
      if (y === null || y === undefined) return -1;
      var c = typeof x === 'number' ? (x - y) : String(x).localeCompare(String(y));
      return resState.desc ? -c : c;
    });
    var body = $('resBody');
    if (!body) return;
    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--color-text-muted)">无匹配结果</td></tr>';
    } else {
      body.innerHTML = rows.map(function (r) {
        function fmt(v, digits) {
          return (v === null || v === undefined || v === '') ? '—'
            : (typeof v === 'number' ? v.toFixed(digits) : esc(String(v)));
        }
        var conv = r.opt_converged === null || r.opt_converged === undefined ? '—'
          : (r.opt_converged ? '<span class="res-ok">是</span>' : '<span class="res-bad">否</span>');
        return '<tr>'
          + '<td><button class="link-btn" data-res-open="' + esc(r.out_path || '') + '">'
          + esc(r.molecule) + '</button></td>'
          + '<td>' + fmt(r.energy_hartree, 6) + '</td>'
          + '<td>' + conv + '</td>'
          + '<td>' + fmt(r.state_count, 0) + '</td>'
          + '<td>' + fmt(r.peak_wavelength_nm, 2) + '</td>'
          + '<td>' + fmt(r.peak_osc, 4) + '</td>'
          + '<td><button class="link-btn" data-res-open="' + esc(r.out_path || '') + '">打开 .out</button></td>'
          + '</tr>';
      }).join('');
      body.querySelectorAll('[data-res-open]').forEach(function (b) {
        b.addEventListener('click', async function () {
          var r2 = await api('open_failure_out', { path: b.dataset.resOpen });
          toast(r2.success ? '已打开输出文件' : (r2.error || '打开失败'), r2.success ? 'success' : 'error');
        });
      });
    }
    if ($('resSummary')) {
      $('resSummary').textContent = '共 ' + resState.rows.length + ' 个分子 · 当前显示 ' + rows.length
        + ' 个 · 有激发态 ' + resState.rows.filter(function (r) { return r.state_count > 0; }).length + ' 个';
    }
    renderExtraTables(rows);
  }
  if ($('btnResScan')) $('btnResScan').addEventListener('click', async function () {
    var root = $('resRoot').value.trim();
    if (!root) { toast('请先选择结果根目录', 'error'); return; }
    // Key order MUST match backend signature: root, s1_root, t1_root, soc_root, global_root.
    var params = {
      root: root,
      s1_root: ($('resS1Root') || { value: '' }).value.trim(),
      t1_root: ($('resT1Root') || { value: '' }).value.trim(),
      soc_root: ($('resSocRoot') || { value: '' }).value.trim(),
      global_root: ($('resGlobalRoot') || { value: '' }).value.trim()
    };
    try {
      localStorage.setItem('orcaResultsRoot', params.root);
      localStorage.setItem('orcaResultsS1Root', params.s1_root);
      localStorage.setItem('orcaResultsT1Root', params.t1_root);
      localStorage.setItem('orcaResultsSocRoot', params.soc_root);
      localStorage.setItem('orcaResultsGlobalRoot', params.global_root);
    } catch (e) { /* noop */ }
    var r = await api('results_scan', params);
    if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
    resState.rows = r.rows || [];
    resState.columns = r.columns || { photo: [], global: [] };
    resState.active = r.active || { photo: false, global: false };
    resRender();
    toast('已扫描 ' + resState.rows.length + ' 个分子', 'success');
  });
  if ($('btnResPick')) $('btnResPick').addEventListener('click', async function () {
    var r = await api('choose_folder');
    if (r.success && $('resRoot')) $('resRoot').value = r.path;
    else showPickError(r);
  });
  document.querySelectorAll('[data-res-pick]').forEach(function (btn) {
    btn.addEventListener('click', async function () {
      var r = await api('choose_folder');
      var target = $(btn.getAttribute('data-res-pick'));
      if (r.success && target) target.value = r.path;
      else showPickError(r);
    });
  });
  ['resFilter', 'resOnlyUnfinished', 'resOnlyUnconverged', 'resOnlyStates'].forEach(function (id) {
    var el = $(id);
    if (el) el.addEventListener(el.type === 'checkbox' ? 'change' : 'input', resRender);
  });
  document.querySelectorAll('#resTable th[data-sort]').forEach(function (th) {
    th.addEventListener('click', function () {
      var key = th.dataset.sort;
      resState.desc = resState.sort === key ? !resState.desc : false;
      resState.sort = key;
      resRender();
    });
  });
  if ($('btnResCsv')) $('btnResCsv').addEventListener('click', function () {
    var filtered = resFiltered();
    if (!filtered.length) { toast('无结果可导出', 'error'); return; }
    // v1.33: only successfully finished molecules go into the CSV.
    // Table display is untouched; filtering happens here at export time only.
    var rows = filtered.filter(function (r) { return r.finished === 'done'; });
    var skipped = filtered.length - rows.length;
    if (!rows.length) {
      toast('没有成功的分子可导出（' + skipped + ' 个失败已跳过）', 'error');
      return;
    }
    var cols = ['molecule', 'energy_hartree', 'opt_converged', 'scf_converged',
      'state_count', 'peak_wavelength_nm', 'peak_osc', 'finished', 'out_path'];
    (resState.columns.photo || []).forEach(function (c) { cols.push(c[0]); });
    (resState.columns.global || []).forEach(function (c) { cols.push(c[0]); });
    function cell(v) {
      if (v === null || v === undefined) return '';
      var s = String(v);
      return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    }
    var csvRows = [cols.join(',')].concat(rows.map(function (r) {
      return cols.map(function (c) { return cell(r[c]); }).join(',');
    }));
    var blob = new Blob(['\ufeff' + csvRows.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'orca_results.csv';
    a.click();
    URL.revokeObjectURL(a.href);
    toast('已导出 ' + rows.length + ' 行' + (skipped ? '，跳过 ' + skipped + ' 个失败分子' : ''), 'success');
  });

  // ---------- Polling (shared log helper) ----------
  function appendLines(box, lines) {
    if (!lines || !lines.length) return;
    if (box.querySelector('.log-empty')) box.innerHTML = '';
    lines.forEach(function (item) {
      var text = Array.isArray(item) ? item[0] : item;
      var isErr = Array.isArray(item) ? item[1] : false;
      var div = document.createElement('div');
      div.className = 'log-line' + (isErr ? ' error' : '') +
        (String(text).indexOf('[') === 0 ? ' meta' : '');
      div.textContent = text;
      box.appendChild(div);
    });
    box.scrollTop = box.scrollHeight;
  }

  // v1.28: home reflects any running batch - the pipeline OR any single stage.
  async function refreshHome() {
    var h = await api('home_status');
    if (!h.success) return;
    var pages = h.pages || [];
    var running = pages.length > 0;
    var st = running ? 'running' : 'idle';
    if ($('homeBadge')) badge($('homeBadge'), st);
    var elState = $('homeStateText'); if (elState) elState.textContent = running ? '运行中' : '空闲';
    var elSub = $('homeStateSub');
    if (elSub) elSub.textContent = running
      ? pages.map(function (p) {
          return p.label + ' ' + p.done + '/' + p.total;
        }).join(' · ')
      : '等待任务开始...';
    var elOrbit = $('homeOrbit');
    if (elOrbit && elOrbit.parentElement) {
      elOrbit.parentElement.className = 'status-orbit' + (running ? ' running' : '');
    }
    // Last-completed pipeline stats still appear when nothing is running.
    var p = await api('pipeline_status');
    if ($('homeInp')) $('homeInp').textContent = (p.source_root ? baseName(p.source_root) : '—');
    if ($('homeElapsed')) $('homeElapsed').textContent = running
      ? (pages[0].done + '/' + pages[0].total + ' 分子')
      : ((p.total || 0) ? (p.done + '/' + p.total + ' 分子') : '—');
  }

  // ---------- Settings: data directory ----------
  if ($('btnOpenDataDir')) $('btnOpenDataDir').addEventListener('click', function () {
    api('open_output_folder');
  });

  // ---------- Molecule generation (v1.4) ----------
  var mgState = { presets: null, initialized: false, last: null };
  var MG_ELEMENTS = ['C', 'H', 'N', 'O', 'F', 'P', 'S', 'Si', 'B', 'Cl', 'Br', 'I'];

  function mgFillSelect(sel, items, keep) {
    if (!sel) return;
    var current = keep ? sel.value : '';
    sel.innerHTML = (items || []).map(function (x) {
      return '<option value="' + esc(x) + '">' + esc(x) + '</option>';
    }).join('');
    if (current && items.indexOf(current) >= 0) sel.value = current;
  }

  function applyMolgenPresets(r) {
    if (!r || !r.success) return;
    mgState.presets = r;
    // v1.72: helper-based method-line rebuilding removed. Only fill the
    // editable method-line input when it is empty (first launch default).
    if ($('mgMethodLine') && !$('mgMethodLine').value.trim()) {
      $('mgMethodLine').value = r.method_line || '';
    }
    if ($('molgenStatusText')) {
      $('molgenStatusText').textContent = presetStatusText(r);
    }
  }

  // v1.25: accurate version status. ORCA 5.x is detected but has no preset
  // table (only 6/7 exist), so "unrecognised" was a misleading claim.
  function presetStatusText(r, suffix) {
    suffix = suffix || '';
    if (r.version) return '已按 ORCA ' + r.version + '.x 加载方法清单' + suffix;
    var detected = r.detected_version || '';
    var detail = (r.functionals && r.basis_sets)
      ? '（' + r.functionals.length + ' 泛函 / ' + r.basis_sets.length + ' 基组）' : '';
    if (detected) {
      return '已识别 ORCA ' + detected + '；无对应预设清单，显示全集' + detail + suffix;
    }
    return '版本未识别：显示全集' + detail + suffix;
  }

  async function loadMolgenPresets() {
    var version = $('mgVersion') ? $('mgVersion').value : '__auto__';
    var r = await api('molgen_presets', { version: version === '__auto__' ? null : version });
    applyMolgenPresets(r);
  }

  async function initMolGen() {
    if (mgState.initialized) { await loadMolgenPresets(); return; }
    mgState.initialized = true;
    var st = await api('molgen_status');
    if ($('molgenStatusText')) {
      $('molgenStatusText').textContent = st.rdkit_available
        ? '分子生成引擎就绪（RDKit ' + (st.rdkit_version || '') + '）'
        : '分子生成不可用：' + (st.message || 'RDKit 未安装');
    }
    if ($('mgElements')) {
      $('mgElements').innerHTML = MG_ELEMENTS.map(function (e) {
        var checked = ['C', 'N', 'O'].indexOf(e) >= 0 ? ' checked' : '';
        return '<label class="field-label" style="margin-right:8px"><input type="checkbox" value="' + e + '"' + checked + '> ' + e + '</label>';
      }).join('');
    }
    await loadMolgenPresets();
    await refreshMolgenLast();
    bindCleanup('Mg', 'molgen', 'mgRoot', 'mgMaxcore', 'mgNprocs', 'mgConcurrency');
    if ($('mgVersion')) $('mgVersion').addEventListener('change', loadMolgenPresets);
    if ($('btnMgPickRoot')) $('btnMgPickRoot').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('mgRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnMgScan')) $('btnMgScan').addEventListener('click', async function () {
      var root = $('mgRoot').value.trim();
      if (!root) { toast('请先选择输出目录', 'error'); return; }
      var r = await api('molgen_scan', { root_dir: root });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      $('mgScanSummary').textContent = '已扫描 ' + r.count + ' 个 .inp，其中 ' + r.problem_files.length + ' 个无有效坐标（只看 .inp，不读 .xyz）';
      toast('扫描完成：' + r.count + ' 个分子', 'success');
    });
    if ($('btnMgGenerate')) $('btnMgGenerate').addEventListener('click', async function () {
      var elements = [];
      document.querySelectorAll('#mgElements input:checked').forEach(function (c) { elements.push(c.value); });
      var root = $('mgRoot').value.trim();
      if (!root) { toast('请选择输出目录', 'error'); return; }
      var methodLine = $('mgMethodLine').value.trim() || (mgState.presets && mgState.presets.method_line) || '';
      $('btnMgGenerate').disabled = true;
      $('mgGenStatus').textContent = '正在生成分子与 .inp，请稍候…';
      try {
        var r = await api('molgen_generate', {
          root_dir: root, elements: elements,
          atom_min: parseInt($('mgAtomMin').value, 10), atom_max: parseInt($('mgAtomMax').value, 10),
          ring_min: parseInt($('mgRingMin').value, 10), ring_max: parseInt($('mgRingMax').value, 10),
          count: parseInt($('mgCount').value, 10), seed: parseInt($('mgSeed').value, 10),
          method_line: methodLine, charge: parseInt($('mgCharge').value, 10),
          multiplicity: parseInt($('mgMultiplicity').value, 10),
          maxcore_mb: parseInt($('mgMaxcore').value, 10), nprocs: parseInt($('mgNprocs').value, 10),
          scan_existing: $('mgScanExisting').checked, overwrite: $('mgOverwrite').checked
        });
        if (!r.success) {
          $('mgGenStatus').textContent = r.error || '生成失败';
          toast(r.error || '生成失败', 'error');
        } else {
          $('mgGenStatus').textContent = '已生成 ' + r.generated + ' 个分子，写入 ' + r.written.length + ' 个 .inp' + (r.problems.length ? '（' + r.problems.length + ' 条提示）' : '');
          toast('生成完成：' + r.generated + ' 个分子', 'success');
          await refreshMolgenLast();
        }
      } finally { $('btnMgGenerate').disabled = false; }
    });
    // v1.24: mode switch + read-only precheck.
    applyMgMode();
    document.querySelectorAll('input[name="mgMode"]').forEach(function (r) {
      r.addEventListener('change', applyMgMode);
    });
    if ($('btnMgPrecheck')) $('btnMgPrecheck').addEventListener('click', async function () {
      var root = $('mgRoot').value.trim();
      if (!root) { toast('请先选择分子根目录', 'error'); return; }
      var r = await api('cleanup_precheck', { target: 'molgen', root: root, resume: true });
      if (!r.success) { toast(r.error || '预检失败', 'error'); return; }
      renderMgPrecheck(r);
      toast('预检完成：已完成 ' + r.done + ' / 待算 ' + r.pending
        + ' / 待生成 .inp ' + r.need_inp + ' / 不可算 ' + r.unusable, 'success');
    });
    if ($('btnMgRefreshLast')) $('btnMgRefreshLast').addEventListener('click', refreshMolgenLast);
    if ($('btnMgAddPipeline')) $('btnMgAddPipeline').addEventListener('click', async function () {
      var r = await api('molgen_add_to_pipeline');
      if (!r.success) { toast(r.error || '加入失败', 'error'); return; }
      // Q5: fill the pipeline source root and jump — never auto-start.
      if ($('pipeSourceRoot')) $('pipeSourceRoot').value = r.root || '';
      go('run');
      toast('已填入一键流水基态目录（' + (r.molecules || 0) + ' 个分子），确认参数后再启动', 'success');
    });
    if ($('btnMgOpenRoot')) $('btnMgOpenRoot').addEventListener('click', async function () {
      var root = $('mgRoot').value.trim();
      if (!root) { toast('请先选择输出目录', 'error'); return; }
      await api('open_folder_path', { path: root });
    });
    if ($('btnMgLoadPresets')) $('btnMgLoadPresets').addEventListener('click', async function () {
      var r = await api('molgen_presets', { version: 'unknown' });
      $('mgPresetJson').value = JSON.stringify({ '6': { functionals: r.functionals, basis_sets: r.basis_sets, auxiliaries: r.auxiliaries, flags: r.flags }, '7': { functionals: r.functionals, basis_sets: r.basis_sets, auxiliaries: r.auxiliaries, flags: r.flags }, method_line: r.method_line }, null, 2);
      toast('清单已载入编辑框', 'success');
    });
    if ($('btnMgSavePresets')) $('btnMgSavePresets').addEventListener('click', async function () {
      var data;
      try { data = JSON.parse($('mgPresetJson').value); }
      catch (e) { toast('JSON 格式错误：' + e.message, 'error'); return; }
      // v1.38: wrap as a named param; pywebview flattens Object.keys into
      // positional args, so passing `data` directly sent 4 args to a 1-arg API.
      var r = await api('molgen_save_presets', { data: data });
      toast(r.success ? '清单已保存' : (r.error || '保存失败'), r.success ? 'success' : 'error');
      if (r.success) loadMolgenPresets();
    });
  }

  async function refreshMolgenLast() {
    var r = await api('molgen_last');
    mgState.last = r;
    var rows = (r.written || []);
    if (!$('mgResultBody')) return;
    $('mgResultBody').innerHTML = rows.length ? rows.map(function (m) {
      return '<tr><td>' + esc(m.name) + '</td><td>' + esc(m.formula) + '</td><td>' + esc(m.smiles) + '</td><td>' + m.n_atoms + '</td><td>' + m.n_rings + '</td><td style="font-size:11px">' + esc(m.path) + '</td></tr>';
    }).join('') : '<tr><td colspan="6" style="color:var(--color-text-muted)">尚未生成分子</td></tr>';
    if ($('mgRoot') && !$('mgRoot').value && r.root) $('mgRoot').value = r.root;
    if ($('mgMethodLine') && !$('mgMethodLine').value && r.method_line) $('mgMethodLine').value = r.method_line;
    var problems = (r.skipped || []);
    if ($('mgProblems')) $('mgProblems').textContent = problems.length ? problems.join('；') : '';
  }

  // ---------- Molecule-generation page: mode + precheck (v1.24) ----------
  function isExistingMode() {
    var r = document.querySelector('input[name="mgMode"]:checked');
    return !!r && r.value === 'existing';
  }

  function applyMgMode() {
    var existing = isExistingMode();
    var block = $('mgGenerateBlock');
    if (block) block.style.display = existing ? 'none' : '';
    var label = $('mgRootLabel');
    if (label) label.textContent = existing
      ? '已有分子根目录（root\\分子名\\分子名.inp 或 .xyz）'
      : '输出目录（root\\分子名\\分子名.inp）';
  }

  function renderMgPrecheck(r) {
    var box = $('mgScanSummary');
    if (!box) return;
    if (!r.success) { box.textContent = r.error || '预检失败'; return; }
    var names = Object.keys(r.molecules || {});
    var head = '预检：共 ' + r.count + ' 个 · 已完成 ' + r.done + ' / 待算 ' + r.pending
      + ' / 待生成 .inp ' + r.need_inp + ' / 不可算 ' + r.unusable;
    var marks = { done: '✓ 已完成', pending: '· 待算', need_inp: '+ 待生成 .inp', unusable: '✗ 不可算' };
    var rows = names.map(function (n) {
      var e = r.molecules[n] || {};
      var st = e.status || 'pending';
      var color = st === 'done' ? '#86efac' : (st === 'unusable' ? '#fca5a5' : (st === 'need_inp' ? '#fcd34d' : '#c4b5fd'));
      return '<div style="margin-top:2px"><b>' + esc(n) + '</b> <span style="color:' + color + '">'
        + (marks[st] || st) + '</span>'
        + (e.reason ? '<span style="color:var(--color-text-muted)"> · ' + esc(e.reason) + '</span>' : '')
        + '</div>';
    }).join('');
    var form = readStageParams('molgen');
    var methodLine = '本次生成 .inp 方法行：' + esc(form.method_line || '（默认）')
      + ' · 电荷 ' + form.charge + ' / 自旋 ' + form.multiplicity;
    box.innerHTML = '<div>' + esc(head) + '</div><div style="color:var(--color-primary)">'
      + methodLine + '</div>' + rows;
  }

  // ---------- Single-stage run monitors (v1.23) ----------
  // One monitor per page, independent timers (fixes the old single-timer bug
  // where switching pages overwrote the polling target).
  var cleanupState = { timers: {}, metrics: { cpu: [], mem: [] }, metricTimer: null };

  function stagePrefix(target) {
    return target === 'molgen' ? 'mg' : (target === 'socopt' ? 'soc' :
      (target === 't1opt' ? 't1' : (target === 'forceopt' ? 'force' :
      (target === 'freqopt' ? 'freq' : 's1'))));
  }
  function stageTitle(target) {
    return { molgen: '优化基态', s1opt: 'S1优化', socopt: 'SOC计算',
      t1opt: 'T1优化', forceopt: '力计算', freqopt: '振动' }[target] || target;
  }

  function cleanupLogHtml(logs) {
    if (!logs || !logs.length) return '暂无运行记录。';
    var color = { run: '#7dd3fc', done: '#86efac', fail: '#fca5a5', warn: '#fcd34d', skip: '#c4b5fd', info: 'var(--color-text-muted)' };
    return logs.map(function (x) {
      var c = color[x.level] || 'var(--color-text-primary)';
      return '<div style="color:' + c + '">' + esc(x.time || '') + ' ' + esc(x.text || '') + '</div>';
    }).join('');
  }

  function injectStageMonitor(target) {
    var p = stagePrefix(target);
    if ($(p + 'MonCard')) return;
    var anchor = $(p + 'CleanupLog');
    if (!anchor || !anchor.parentNode) return;
    var wrap = document.createElement('div');
    wrap.innerHTML =
      '<section class="tech-card monitor-card" id="' + p + 'MonCard" style="margin:10px 0">' +
        '<h3 class="tech-card-title"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h4l2-7 4 14 3-9 2 3h3"/></svg>' + esc(stageTitle(target)) + ' · 单阶段监控</h3>' +
        '<div class="monitor-main">' +
          '<div class="ring-wrap"><svg class="progress-ring" viewBox="0 0 120 120">' +
            '<circle class="ring-track" cx="60" cy="60" r="52"></circle>' +
            '<circle class="ring-value" id="' + p + 'MonRing" cx="60" cy="60" r="52"></circle></svg>' +
            '<div class="ring-label"><span id="' + p + 'MonPercent">0%</span><small>本阶段进度</small></div></div>' +
          '<div class="monitor-info">' +
            '<div class="monitor-status-row"><span id="' + p + 'MonBadge" class="tech-pill pill-idle">空闲</span>' +
              '<span class="tech-pill pill-soft" id="' + p + 'MonCounts">0 / 0 / 0</span></div>' +
        '<div class="monitor-focus">正在计算：<strong id="' + p + 'MonCurrent">—</strong></div>' +
        '<div class="pipe-slots" id="' + p + 'MonSlots" style="margin:8px 0"></div>' +
        '<div class="monitor-bar"><div class="monitor-bar-fill" id="' + p + 'MonBar"></div></div>' +
            '<div class="monitor-eta"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>预计剩余 <strong id="' + p + 'MonEta">—</strong></div>' +
          '</div></div>' +
        '<div class="task-grid" id="' + p + 'MonMolecules" style="margin:6px 0 10px"></div>' +
        '<div class="res-grid">' +
          '<div class="res-tile"><div class="res-name">CPU</div><div class="res-val" id="' + p + 'MonCpu">—</div></div>' +
          '<div class="res-tile"><div class="res-name">内存</div><div class="res-val" id="' + p + 'MonMem">—</div></div>' +
          '<div class="res-tile"><div class="res-name">GPU</div><div class="res-val" id="' + p + 'MonGpu">—</div></div>' +
        '</div>' +
        '<div class="res-charts">' +
          '<div class="res-chart"><div class="res-chart-title">CPU 使用率</div><svg id="' + p + 'MonChartCpu" viewBox="0 0 300 90" preserveAspectRatio="none"></svg></div>' +
          '<div class="res-chart"><div class="res-chart-title">内存使用率</div><svg id="' + p + 'MonChartMem" viewBox="0 0 300 90" preserveAspectRatio="none"></svg></div>' +
        '</div>' +
      '</section>';
    anchor.parentNode.insertBefore(wrap.firstElementChild, anchor);
  }

  function renderStageMonitor(r, target) {
    var p = stagePrefix(target);
    var running = !!r.running;
    var pct = r.progress || 0;
    if ($(p + 'MonPercent')) $(p + 'MonPercent').textContent = Math.round(pct) + '%';
    if ($(p + 'MonRing')) $(p + 'MonRing').style.strokeDashoffset = String(326.7 * (1 - pct / 100));
    if ($(p + 'MonBar')) $(p + 'MonBar').style.width = pct + '%';
    var badge = $(p + 'MonBadge');
    if (badge) {
      badge.textContent = running ? '运行中' : (r.done ? '已完成' : '空闲');
      badge.className = 'tech-pill pill-' + (running ? 'running' : (r.done ? 'finished' : 'idle'));
    }
    if ($(p + 'MonCounts')) $(p + 'MonCounts').textContent = (r.done || 0) + ' / ' + (r.failed || 0) + ' / ' + (r.skipped || 0);
    if ($(p + 'MonCurrent')) $(p + 'MonCurrent').textContent = r.current || '—';
    var slotHost = $(p + 'MonSlots');
    if (slotHost) {
      var slots = r.slots || [];
      slotHost.innerHTML = slots.length ? slots.map(function (s) {
        var st = s.status || 'idle';
        var label = st === 'running' ? '运行中' : (st === 'done' ? '完成' :
          (st === 'failed' ? '失败' : (st === 'skipped' ? '跳过' : '空闲')));
        var dur = s.elapsed ? ' · ' + Math.round(s.elapsed) + 's' : '';
        return '<div class="pipe-slot ' + st + '">' +
          '<div class="slot-head"><span>槽位 ' + s.slot + '</span><span>' + label + '</span></div>' +
          '<div class="slot-mol">' + esc(s.molecule || '—') + '</div>' +
          '<div class="slot-stage">' + esc(s.stage || '') + esc(dur) + '</div></div>';
      }).join('') : '';
    }
    var eta = r.eta_seconds;
    if ($(p + 'MonEta')) {
      $(p + 'MonEta').textContent = eta != null
        ? (eta >= 60 ? '约 ' + Math.floor(eta / 60) + ' 分 ' + (eta % 60) + ' 秒' : '约 ' + eta + ' 秒')
        : (running ? '估算中' : '—');
    }
    var grid = $(p + 'MonMolecules');
    if (grid) {
      var mols = r.molecules || {};
      var names = Object.keys(mols);
      var labels = { pending: '待跑', running: '运行中', done: '成功', failed: '失败', skipped: '跳过' };
      grid.innerHTML = names.length ? names.map(function (n) {
        var e = mols[n] || {};
        var st = e.status || 'pending';
        var cls = st === 'done' ? 'pill-finished' : (st === 'failed' ? 'pill-error' : (st === 'running' ? 'pill-running' : 'pill-idle'));
        var dur = e.elapsed ? ' · ' + Math.round(e.elapsed) + 's' : '';
        return '<div class="task-tile"><strong>' + esc(n) + '</strong>' +
          '<span class="tech-pill ' + cls + '">' + (labels[st] || st) + '</span>' +
          (e.reason ? '<div style="color:#fca5a5;font-size:10px;margin-top:2px">' + esc(e.reason) + '</div>' : '') +
          '<div style="color:#8FA8C8;font-size:10px">' + dur + '</div></div>';
      }).join('') : '<div style="color:#8FA8C8;font-size:11px">启动本阶段后显示分子清单。</div>';
    }
  }

  async function pollStageMetrics() {
    try {
      var m = await api('system_metrics');
      if (!m || !m.success) return;
      var cpu = m.cpu || {}, mem = m.memory || {}, gpu = m.gpu || {};
      if (cpu.percent != null) cleanupState.metrics.cpu.push(cpu.percent);
      if (mem.percent != null) cleanupState.metrics.mem.push(mem.percent);
      if (cleanupState.metrics.cpu.length > 40) cleanupState.metrics.cpu.shift();
      if (cleanupState.metrics.mem.length > 40) cleanupState.metrics.mem.shift();
      var gpuTxt = gpu.available && gpu.percent != null ? Math.round(gpu.percent) + '%' : '—';
      ['mg', 's1', 'soc', 't1', 'force', 'freq'].forEach(function (p) {
        if ($(p + 'MonCpu')) $(p + 'MonCpu').textContent = cpu.percent != null ? Math.round(cpu.percent) + '%' : '—';
        if ($(p + 'MonMem')) $(p + 'MonMem').textContent = mem.percent != null ? Math.round(mem.percent) + '%' : '—';
        if ($(p + 'MonGpu')) $(p + 'MonGpu').textContent = gpuTxt;
        if ($(p + 'MonChartCpu')) renderSpark(p + 'MonChartCpu', cleanupState.metrics.cpu, '#38B6FF');
        if ($(p + 'MonChartMem')) renderSpark(p + 'MonChartMem', cleanupState.metrics.mem, '#43D18C');
      });
    } catch (e) { console.warn('stage metrics', e); }
  }

  async function pollCleanup(target) {
    var r = await api('cleanup_status', { target: target });
    if (!r.success) return;
    var p = stagePrefix(target);
    var summary = $(p + 'CleanupSummary');
    var log = $(p + 'CleanupLog');
    if (summary) {
      var slotTag = ' · ' + (r.concurrency || 1) + ' 槽位';
      summary.textContent = r.running
        ? ('运行中：' + (r.current || '—') + slotTag + ' · 成功 ' + r.done + ' / 失败 ' + r.failed + ' / 跳过 ' + r.skipped + ' / 共 ' + r.total)
        : ('上次结果：成功 ' + r.done + ' / 失败 ' + (r.failed || 0) + ' / 跳过 ' + (r.skipped || 0) + ' / 共 ' + r.total + slotTag);
    }
    if (log) {
      log.innerHTML = cleanupLogHtml(r.logs);
      log.scrollTop = log.scrollHeight;
    }
    renderStageMonitor(r, target);
    if (!r.running && cleanupState.timers[target]) {
      clearInterval(cleanupState.timers[target]);
      delete cleanupState.timers[target];
    }
  }

  function bindCleanup(prefix, target, rootId, maxcoreId, nprocsId, concurrencyId) {
    injectThreadNotices();
    injectStageMonitor(target);
    // v1.28: persist ALL of this page's form values whenever a value changes.
    var ids = STAGE_IDS[target] || {};
    Object.keys(ids).forEach(function (key) {
      var input = $(ids[key]);
      if (!input || input.dataset.persistBound === '1') return;
      input.dataset.persistBound = '1';
      input.addEventListener('change', function () { saveStageParam(target); });
    });
    if (!cleanupState.metricTimer) {
      pollStageMetrics();
      cleanupState.metricTimer = setInterval(pollStageMetrics, 2000);
    }
    var runBtn = $('btn' + prefix + 'RunCleanup');
    var stopBtn = $('btn' + prefix + 'StopCleanup');
    if (runBtn) runBtn.addEventListener('click', async function () {
      var root = $(rootId).value.trim();
      if (!root) { toast('请先选择分子根目录', 'error'); return; }
      if (Object.keys(cleanupState.timers).length) { toast('已有单阶段批次正在运行，请先停止', 'error'); return; }

      // v1.28: pywebview bridges these as POSITIONAL args in Object.keys order.
      // Declare EVERY key up front, in EXACTLY the backend cleanup_start order:
      // target, root, maxcore_mb, nprocs, resume, method_line, charge,
      // multiplicity, create_inp, delete_unusable, concurrency,
      // nroots, iroot, irootmult, dosoc, tda, printlevel.
      // Assigning later never reorders. NEVER append a key out of order.
      var nprocsVal = nprocsOf(nprocsId);
      var slotsVal = concurrencyId ? concurrencyOf(stagePrefix(target)) : 1;
      var form = readStageParams(target);
      var opts = {
        target: target,
        root: root,
        maxcore_mb: parseInt($(maxcoreId).value, 10),
        nprocs: nprocsVal,
        resume: true,
        method_line: form.method_line,
        charge: form.charge,
        multiplicity: form.multiplicity,
        create_inp: false,
        delete_unusable: false,
        concurrency: slotsVal,
        nroots: form.nroots,
        iroot: form.iroot,
        irootmult: form.irootmult,
        dosoc: form.dosoc,
        tda: form.tda,
        printlevel: form.printlevel
      };
      var msg;
      var existingMode = (target === 'molgen' && isExistingMode());
      if (existingMode) {
        // v1.24: runtime re-precheck so the dialog shows the truth.
        var pc = await api('cleanup_precheck', { target: target, root: root, resume: true });
        if (!pc.success) { toast(pc.error || '预检失败', 'error'); return; }
        renderMgPrecheck(pc);
        var bad = pc.unusable_names || [];
        msg = '【使用已有分子目录】将按文件真值跳过已完成分子，只算未完成的。\n\n'
          + '已完成 ' + pc.done + ' / 待算 ' + pc.pending + ' / 待生成 .inp ' + pc.need_inp + ' / 不可算 ' + pc.unusable + '\n\n';
        if (bad.length) {
          msg += '⚠️ 危险：以下 ' + bad.length + ' 个文件夹既无 .inp 也无 .xyz，将被【永久删除（不可恢复）】：\n'
            + bad.slice(0, 20).map(function (n) { return '  - ' + n; }).join('\n')
            + (bad.length > 20 ? '\n  … 另有 ' + (bad.length - 20) + ' 个' : '') + '\n\n';
        }
        msg += '有 .xyz 但无 .inp 的分子将用以下参数生成 .inp（不覆盖已有 .inp）：\n'
          + '  方法行：' + (opts.method_line || '（默认方法行）') + '\n'
          + '  电荷 ' + opts.charge + ' / 自旋 ' + opts.multiplicity + '\n'
          + '并发 ' + slotsVal + ' 槽位，总线程上限 ' + (slotsVal * nprocsVal)
          + '（每个分子仍用 nprocs=' + nprocsVal + '）。\n'
          + '失败的分子文件夹直接移入回收站（可恢复），不再额外留存记录文件。\n\n确定开始？';
        var ml = $('mgMethodLine');
        opts.method_line = (ml && ml.value.trim()) || (mgState.presets && mgState.presets.method_line) || '';
        opts.charge = parseInt($('mgCharge').value, 10) || 0;
        opts.multiplicity = parseInt($('mgMultiplicity').value, 10) || 1;
        opts.create_inp = true;
        opts.delete_unusable = true;
      } else {
        var pv = await api('cleanup_preview', { target: target, root: root });
        if (!pv.success) { toast(pv.error || '扫描失败', 'error'); return; }
        msg = '将按 ' + slotsVal + ' 槽位并发运行该目录下所有含 .inp 的分子（共 ' + pv.count + ' 个）。\n'
          + '总线程上限 ' + (slotsVal * nprocsVal) + '（每个分子仍用 nprocs=' + nprocsVal + '）。\n\n'
          + '已正常结束的 .out 会自动跳过；失败的分子文件夹直接移入回收站（可恢复），不再额外留存记录文件。\n\n确定开始？';
      }
      if (!confirm(msg)) return;
      var r = await api('cleanup_start', opts);
      if (!r.success) { toast(r.error || '启动失败', 'error'); return; }
      var extra = '';
      if (r.deleted && r.deleted.length) extra = ' / 永久删除 ' + r.deleted.length + ' 个不可算文件夹';
      toast('已启动：' + r.queued + ' 个分子 / ' + (r.concurrency || slotsVal) + ' 槽位'
        + (r.skipped ? ' / ' + r.skipped + ' 个跳过' : '') + extra, 'success');
      if (cleanupState.timers[target]) clearInterval(cleanupState.timers[target]);
      cleanupState.timers[target] = setInterval(function () { pollCleanup(target); }, 700);
      pollCleanup(target);
    });
    if (stopBtn) stopBtn.addEventListener('click', async function () {
      var r = await api('cleanup_stop', { target: target });
      toast(r.success ? '已请求停止：当前槽位跑完后不再启动新分子' : (r.error || '停止失败'), r.success ? 'success' : 'error');
    });
  }

  // ---------- S1 optimisation batch (v1.5) ----------
  var s1State = { initialized: false };
  var S1_DEFAULT_METHOD_LINE = '! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX Opt TightSCF';

  function s1Bind() {
    if ($('btnS1PickSource')) $('btnS1PickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('s1SourceRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnS1PickTarget')) $('btnS1PickTarget').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('s1TargetRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnS1Preview')) $('btnS1Preview').addEventListener('click', async function () {
      var root = $('s1SourceRoot').value.trim();
      if (!root) { toast('请选择优化基态根目录', 'error'); return; }
      var r = await api('s1_preview', { source_root: root });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      $('s1PreviewSummary').textContent = '已找到 ' + r.count + ' 个含 .xyz 的分子' + (r.skipped.length ? '，' + r.skipped.length + ' 个无有效坐标' : '');
      toast('扫描完成：' + r.count + ' 个分子可用', 'success');
    });
    if ($('btnS1Generate')) $('btnS1Generate').addEventListener('click', async function () {
      var source = $('s1SourceRoot').value.trim();
      var target = $('s1TargetRoot').value.trim();
      if (!source || !target) { toast('请选择优化基态根目录和 S1优化 输出根目录', 'error'); return; }
      $('btnS1Generate').disabled = true;
      $('s1GenStatus').textContent = '正在批量生成 S1 .inp，请稍候…';
      try {
        var r = await api('s1_generate', {
          source_root: source, target_root: target,
          method_line: $('s1MethodLine').value.trim() || S1_DEFAULT_METHOD_LINE,
          maxcore_mb: parseInt($('s1Maxcore').value, 10),
          nprocs: parseInt($('s1Nprocs').value, 10),
          nroots: parseInt($('s1Nroots').value, 10),
          iroot: parseInt($('s1Iroot').value, 10),
          irootmult: $('s1Irootmult').value.trim() || 'singlet',
          charge: parseInt($('s1Charge').value, 10),
          multiplicity: parseInt($('s1Multiplicity').value, 10)
        });
        if (!r.success) {
          $('s1GenStatus').textContent = r.error || '生成失败';
          toast(r.error || '生成失败', 'error');
        } else {
          $('s1GenStatus').textContent = '已扫描 ' + r.scanned + ' 个分子，写入 ' + r.written.length + ' 个 S1 .inp' + (r.skipped.length ? '，跳过 ' + r.skipped.length + ' 个' : '');
          toast('S1 .inp 批量生成完成', 'success');
          await refreshS1Last();
        }
      } finally { $('btnS1Generate').disabled = false; }
    });
    if ($('btnS1RefreshLast')) $('btnS1RefreshLast').addEventListener('click', refreshS1Last);
    if ($('btnS1OpenTarget')) $('btnS1OpenTarget').addEventListener('click', async function () {
      var target = $('s1TargetRoot').value.trim();
      if (!target) { toast('请选择 S1优化 输出根目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });
    if ($('s1Version')) $('s1Version').addEventListener('change', loadS1Presets);
  }

  async function loadS1Presets() {
    var version = $('s1Version') ? $('s1Version').value : '__auto__';
    var r = await api('molgen_presets', { version: version === '__auto__' ? null : version });
    if (!r.success) return;
    s1State.presets = r;
    if ($('s1StatusText')) {
      $('s1StatusText').textContent = r.version
        ? ('已按 ORCA ' + r.version + '.x 加载方法清单；批量生成使用下方方法行')
        : presetStatusText(r, '；批量生成使用下方方法行');
    }
  }

  async function refreshS1Last() {
    var r = await api('s1_last');
    var rows = r.written || [];
    if ($('s1ResultBody')) {
      $('s1ResultBody').innerHTML = rows.length ? rows.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td><td>' + m.n_atoms + '</td><td style="font-size:11px">' + esc(m.xyz) + '</td><td style="font-size:11px">' + esc(m.path) + '</td></tr>';
      }).join('') : '<tr><td colspan="4" style="color:var(--color-text-muted)">尚未生成 S1 .inp</td></tr>';
    }
    var skipped = r.skipped || [];
    if ($('s1Skipped')) $('s1Skipped').textContent = skipped.length ? ('跳过：' + skipped.map(function (s) { return s.name + '（' + s.reason + '）'; }).join('；')) : '';
  }

  function initS1Opt() {
    if (s1State.initialized) return;
    s1State.initialized = true;
    s1Bind();
    loadS1Presets();
    refreshS1Last();
    bindCleanup('S1', 's1opt', 's1TargetRoot', 's1Maxcore', 's1Nprocs', 's1Concurrency');
  }

  // ---------- GBW -> Molden (v1.39, orca_2mkl, no Multiwfn needed) ----------
  var gbwState = { initialized: false };

  async function loadGbwConfig() {
    var r = await api('gbw_converter_config');
    if (!r || !r.success) return;
    if ($('gbwSourceRoot') && !$('gbwSourceRoot').value) $('gbwSourceRoot').value = r.source_root || '';
    if ($('gbwTargetRoot') && !$('gbwTargetRoot').value) $('gbwTargetRoot').value = r.target_root || '';
    if ($('gbwConverterOverride') && !$('gbwConverterOverride').value) $('gbwConverterOverride').value = r.converter_override || '';
    // v1.43: restore the shared stage checkboxes (default all when absent).
    applyConvStages(r.stages || ['base', 's1', 't1']);
    var st = $('gbwConverterStatus');
    if (st) {
      st.textContent = r.available
        ? ('已找到转换器：' + r.converter)
        : (r.hint || '未找到 orca_2mkl.exe');
      st.style.color = r.available ? '#7fd455' : '#ffb86b';
    }
    // v1.40: a saved source with no target needs one derivation on load.
    if ($('gbwSourceRoot') && $('gbwSourceRoot').value.trim()
      && $('gbwTargetRoot') && !$('gbwTargetRoot').value.trim()) {
      syncGbwTarget();
    }
  }

  // v1.40: derive <source parent>/Multiwfn转换 and create it on demand.
  // Key order locked to gbw_sync_target(source_root, target_root).
  async function syncGbwTarget() {
    var sourceEl = $('gbwSourceRoot');
    var targetEl = $('gbwTargetRoot');
    if (!sourceEl || !targetEl) return;
    var r = await api('gbw_sync_target', {
      source_root: sourceEl.value.trim(),
      target_root: targetEl.value.trim()
    });
    if (!r || !r.success) return;
    if (r.target_root && targetEl.value !== r.target_root) targetEl.value = r.target_root;
    if (r.created && r.target_root) toast('已自动创建 Molden 输出目录：' + r.target_root, 'success');
    else if (r.warning) toast(r.warning, 'error');
  }

  // v1.43: one stage selection shared by the GBW->Molden and Molden->FCH
  // sections. At least one stage stays checked so a batch is never empty.
  function readConvStages() {
    var boxes = document.querySelectorAll('.conv-stage');
    var picked = [];
    boxes.forEach(function (b) { if (b.checked) picked.push(b.value); });
    return picked.length ? picked : ['base', 's1', 't1'];
  }

  function applyConvStages(stages) {
    var list = Array.isArray(stages) && stages.length ? stages : ['base', 's1', 't1'];
    var boxes = document.querySelectorAll('.conv-stage');
    boxes.forEach(function (b) { b.checked = list.indexOf(b.value) !== -1; });
  }

  function gbwPathArgs() {
    return {
      source_root: $('gbwSourceRoot').value.trim(),
      target_root: $('gbwTargetRoot').value.trim()
    };
  }

  async function refreshGbwLast() {
    var r = await api('gbw_last');
    var rows = (r && r.results) || [];
    if (!$('gbwResultBody')) return;
    var label = { done: '已转换', skipped: '已跳过', failed: '失败' };
    $('gbwResultBody').innerHTML = rows.length ? rows.map(function (m) {
      var color = m.status === 'done' ? '#7fd455' : (m.status === 'failed' ? '#fca5a5' : '#ffb86b');
      return '<tr><td>' + esc(m.stage_label || '—') + '</td><td>' + esc(m.name) + '</td><td style="color:' + color + '">' + (label[m.status] || esc(m.status)) + '</td>'
        + '<td style="font-size:11px">' + esc(m.output || '—') + '</td>'
        + '<td style="font-size:11px">' + esc(m.reason || (m.size_mb ? m.size_mb + ' MB' : '')) + '</td></tr>';
    }).join('') : '<tr><td colspan="5" style="color:var(--color-text-muted)">尚未转换</td></tr>';
    if ($('gbwConvertStatus') && r.total) {
      $('gbwConvertStatus').textContent = '共 ' + r.total + ' 个：成功 ' + r.done +
        ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
    }
  }

  function initGbw() {
    if (gbwState.initialized) return;
    gbwState.initialized = true;
    loadGbwConfig();
    refreshGbwLast();

    if ($('btnGbwPickSource')) $('btnGbwPickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) {
        $('gbwSourceRoot').value = r.path;
        await syncGbwTarget();
      } else showPickError(r);
    });
    // Typing a source path commits on change/blur (not on every keystroke).
    if ($('gbwSourceRoot')) $('gbwSourceRoot').addEventListener('change', syncGbwTarget);
    if ($('btnGbwPickConverter')) $('btnGbwPickConverter').addEventListener('click', async function () {
      var r = await api('choose_orca');
      if (r.success && r.path) $('gbwConverterOverride').value = r.path;
      else showPickError(r);
    });
    if ($('btnGbwSavePaths')) $('btnGbwSavePaths').addEventListener('click', async function () {
      // Make sure the derived target is settled before persisting it.
      await syncGbwTarget();
      // key order locked to gbw_save_roots(source_root, target_root, converter_override)
      var r = await api('gbw_save_roots', {
        source_root: $('gbwSourceRoot').value.trim(),
        target_root: $('gbwTargetRoot').value.trim(),
        converter_override: $('gbwConverterOverride').value.trim()
      });
      toast(r.success ? '路径已保存' : (r.error || '保存失败'), r.success ? 'success' : 'error');
      if (r.success) loadGbwConfig();
    });
    if ($('btnConvSaveStages')) $('btnConvSaveStages').addEventListener('click', async function () {
      var r = await api('conv_save_stages', { stages: readConvStages() });
      toast(r.success ? ('阶段已保存：' + r.stages.join('、')) : (r.error || '保存失败'),
            r.success ? 'success' : 'error');
    });
    if ($('btnGbwScan')) $('btnGbwScan').addEventListener('click', async function () {
      var p = gbwPathArgs();
      if (!p.source_root || !p.target_root) { toast('请选择两个根目录', 'error'); return; }
      var r = await api('gbw_scan', {
        source_root: p.source_root, target_root: p.target_root, stages: readConvStages()
      });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      var msg = '找到 ' + r.count + ' 个含 .gbw 的分子';
      if (r.existing) msg += '，' + r.existing + ' 个已有 Molden（将跳过）';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个无 .gbw';
      if (r.stage_status && r.stage_status.length) {
        var missing = r.stage_status.filter(function (s) { return !s.exists || !s.count; });
        if (missing.length) msg += '（' + missing.map(function (s) { return s.stage_label + '：' + (s.note || '无 GBW'); }).join('；') + '）';
      }
      $('gbwScanSummary').textContent = msg;
      toast('扫描完成', 'success');
    });
    if ($('btnGbwConvert')) $('btnGbwConvert').addEventListener('click', async function () {
      var p = gbwPathArgs();
      if (!p.source_root || !p.target_root) { toast('请选择两个根目录', 'error'); return; }
      $('btnGbwConvert').disabled = true;
      $('gbwConvertStatus').textContent = '正在批量转换，请稍候…';
      try {
        // key order locked to gbw_convert(source_root, target_root, converter_override,
        //                                  concurrency, overwrite, timeout, stages)
        var r = await api('gbw_convert', {
          source_root: p.source_root,
          target_root: p.target_root,
          converter_override: $('gbwConverterOverride').value.trim(),
          concurrency: parseInt($('gbwConcurrency').value, 10) || 1,
          overwrite: !!($('gbwOverwrite') && $('gbwOverwrite').checked),
          timeout: parseInt($('gbwTimeout').value, 10) || 300,
          stages: readConvStages()
        });
        if (!r.success && !r.total) { toast(r.error || '转换失败', 'error'); $('gbwConvertStatus').textContent = r.error || '转换失败'; return; }
        $('gbwConvertStatus').textContent = '共 ' + r.scanned + ' 个分子（原有 ' + r.existing +
          ' 个）：成功 ' + r.done + ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
        toast('GBW 转换完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshGbwLast();
      } finally { $('btnGbwConvert').disabled = false; }
    });
    if ($('btnGbwOpenTarget')) $('btnGbwOpenTarget').addEventListener('click', async function () {
      var target = $('gbwTargetRoot').value.trim();
      if (!target) { toast('请选择 Molden 输出根目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });

    // v1.41: Molden -> FCH, driven by the bundled Multiwfn binary.
    loadFchConfig();
    refreshFchLast();
    if ($('btnFchScan')) $('btnFchScan').addEventListener('click', async function () {
      // key order locked to fch_scan(molden_root, source_root, stages)
      var r = await api('fch_scan', {
        molden_root: $('gbwTargetRoot').value.trim(),
        source_root: $('gbwSourceRoot').value.trim(),
        stages: readConvStages()
      });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      $('fchScanSummary').textContent = '找到 ' + r.count + ' 个 Molden 文件' +
        (r.existing ? '，' + r.existing + ' 个已有 FCH（将跳过）' : '');
      toast('扫描完成：' + r.count + ' 个 Molden 文件', 'success');
    });
    if ($('btnFchConvert')) $('btnFchConvert').addEventListener('click', async function () {
      if (!$('gbwTargetRoot').value.trim() && !$('gbwSourceRoot').value.trim()) {
        toast('请先设置优化基态根目录或 Molden 输出根目录', 'error'); return;
      }
      $('btnFchConvert').disabled = true;
      $('fchConvertStatus').textContent = '正在批量转换 FCH，请稍候…';
      try {
        // key order locked to fch_convert(molden_root, source_root,
        //   multiwfn_override, concurrency, overwrite, timeout, stages)
        var r = await api('fch_convert', {
          molden_root: $('gbwTargetRoot').value.trim(),
          source_root: $('gbwSourceRoot').value.trim(),
          multiwfn_override: '',
          concurrency: parseInt($('fchConcurrency').value, 10) || 2,
          overwrite: !!($('fchOverwrite') && $('fchOverwrite').checked),
          timeout: parseInt($('fchTimeout').value, 10) || 300,
          stages: readConvStages()
        });
        if (!r.success && !r.total) { toast(r.error || '转换失败', 'error'); $('fchConvertStatus').textContent = r.error || '转换失败'; return; }
        $('fchConvertStatus').textContent = '共 ' + r.scanned + ' 个 Molden（原有 ' + r.existing +
          ' 个 FCH）：成功 ' + r.done + ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
        toast('FCH 转换完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshFchLast();
      } finally { $('btnFchConvert').disabled = false; }
    });

    // v1.44: hole/electron analysis section on the same page.
    initHe();
    // v1.49: natural transition orbital section on the same page.
    initNto();
    // v1.50: orbital cube export subsection inside the NTO card.
    initOrbitalCube();
    // v1.51: orbital cube -> BMP batch rendering inside the NTO card.
    initVmdRender();
  }

  async function loadFchConfig() {
    var r = await api('fch_converter_config');
    var st = $('fchConverterStatus');
    if (!st) return;
    if (!r || !r.success) { st.textContent = '转换器状态检测失败'; return; }
    if (r.available && r.bundled) {
      st.textContent = '内置 Multiwfn 就绪（随 exe 打包，新电脑无需安装）';
      st.style.color = '#7fd455';
    } else if (r.available) {
      st.textContent = 'Multiwfn 就绪（使用手动指定路径；内置副本不可用）';
      st.style.color = '#7fd455';
    } else {
      st.textContent = r.hint || '未找到内置 Multiwfn.exe';
      st.style.color = '#ffb86b';
    }
  }

  async function refreshFchLast() {
    var r = await api('fch_last');
    var rows = (r && r.results) || [];
    if (!$('fchResultBody')) return;
    var label = { done: '已转换', skipped: '已跳过', failed: '失败' };
    $('fchResultBody').innerHTML = rows.length ? rows.map(function (m) {
      var color = m.status === 'done' ? '#7fd455' : (m.status === 'failed' ? '#fca5a5' : '#ffb86b');
      return '<tr><td>' + esc(m.stage_label || '—') + '</td><td>' + esc(m.name) + '</td><td style="color:' + color + '">' + (label[m.status] || esc(m.status)) + '</td>'
        + '<td style="font-size:11px">' + esc(m.output || '—') + '</td>'
        + '<td style="font-size:11px">' + esc(m.reason || (m.size_mb ? m.size_mb + ' MB' : '')) + '</td></tr>';
    }).join('') : '<tr><td colspan="5" style="color:var(--color-text-muted)">尚未转换</td></tr>';
    if ($('fchConvertStatus') && r.total) {
      $('fchConvertStatus').textContent = '共 ' + r.total + ' 个：成功 ' + r.done +
        ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
    }
  }

  // ---------- v1.44: hole/electron distribution analysis ----------
  function readHeStages() {
    var boxes = document.querySelectorAll('.he-stage');
    var picked = [];
    boxes.forEach(function (b) { if (b.checked) picked.push(b.value); });
    return picked.length ? picked : ['s1', 't1'];
  }

  function applyHeStages(stages) {
    var list = Array.isArray(stages) && stages.length ? stages : ['s1', 't1'];
    var boxes = document.querySelectorAll('.he-stage');
    boxes.forEach(function (b) { b.checked = list.indexOf(b.value) !== -1; });
  }

  function hePathArgs() {
    return {
      fch_root: $('heFchRoot') ? $('heFchRoot').value.trim() : '',
      source_root: $('heSourceRoot') ? $('heSourceRoot').value.trim() : ''
    };
  }

  // Keep the FCH root and derived output hint in sync with the upper section.
  function syncHeRoots() {
    var p = hePathArgs();
    if (!$('heFchRoot')) return;
    if (!p.fch_root && $('gbwTargetRoot')) $('heFchRoot').value = $('gbwTargetRoot').value.trim();
    if (!p.source_root && $('gbwSourceRoot')) $('heSourceRoot').value = $('gbwSourceRoot').value.trim();
    var src = $('heSourceRoot') ? $('heSourceRoot').value.trim() : '';
    var hint = $('heOutputRootHint');
    if (hint) {
      if (src) {
        var parent = src.replace(/[\\/]+$/, '');
        var idx = Math.max(parent.lastIndexOf('\\'), parent.lastIndexOf('/'));
        if (idx > 0) parent = parent.slice(0, idx);
        hint.textContent = '输出根目录：' + parent + '\\空穴电子分析（按阶段、分子分目录）';
      } else {
        hint.textContent = '输出根目录将自动派生为同级「空穴电子分析」';
      }
    }
  }

  async function loadHeConfig() {
    var r = await api('he_converter_config');
    var st = $('heConverterStatus');
    if (!st) return;
    if (!r || !r.success) { st.textContent = '转换器状态检测失败'; return; }
    if (r.available && r.bundled) {
      st.textContent = '内置 Multiwfn 就绪（随 exe 打包，新电脑无需安装）';
      st.style.color = '#7fd455';
    } else if (r.available) {
      st.textContent = 'Multiwfn 就绪（使用手动指定路径；内置副本不可用）';
      st.style.color = '#7fd455';
    } else {
      st.textContent = r.hint || '未找到内置 Multiwfn.exe';
      st.style.color = '#ffb86b';
    }
    if ($('heFchRoot') && !$('heFchRoot').value) $('heFchRoot').value = r.fch_root || '';
    if ($('heSourceRoot') && !$('heSourceRoot').value) $('heSourceRoot').value = r.source_root || '';
    if ($('heExcitedState')) $('heExcitedState').value = r.excited_state || 1;
    if ($('heConcurrency')) $('heConcurrency').value = r.concurrency || 1;
    if ($('heTimeout')) $('heTimeout').value = r.timeout || 600;
    if ($('heOverwrite')) $('heOverwrite').checked = !!r.overwrite;
    applyHeStages(r.stages || ['s1', 't1']);
    syncHeRoots();
  }

  async function refreshHeLast() {
    var r = await api('he_last');
    var rows = (r && r.results) || [];
    if (!$('heResultBody')) return;
    var label = { done: '已完成', skipped: '已跳过', failed: '失败' };
    $('heResultBody').innerHTML = rows.length ? rows.map(function (m) {
      var color = m.status === 'done' ? '#7fd455' : (m.status === 'failed' ? '#fca5a5' : '#ffb86b');
      var h = m.hole_mb ? m.hole_mb + ' MB' : '';
      var e = m.electron_mb ? m.electron_mb + ' MB' : '';
      return '<tr><td>' + esc(m.stage_label || '—') + '</td><td>' + esc(m.name) + '</td><td style="color:' + color + '">' + (label[m.status] || esc(m.status)) + '</td>'
        + '<td style="font-size:11px">' + esc(m.hole ? m.hole.split(/[\\/]/).pop() : '—') + (h ? ' (' + h + ')' : '') + '</td>'
        + '<td style="font-size:11px">' + esc(m.electron ? m.electron.split(/[\\/]/).pop() : '—') + (e ? ' (' + e + ')' : '') + '</td>'
        + '<td style="font-size:11px">' + esc(m.reason || '') + '</td></tr>';
    }).join('') : '<tr><td colspan="6" style="color:var(--color-text-muted)">分析后显示结果</td></tr>';
    if ($('heConvertStatus') && r.total) {
      $('heConvertStatus').textContent = '共 ' + r.total + ' 个：成功 ' + r.done +
        ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed +
        '（激发态 ' + (r.excited_state || 1) + '）';
    }
  }

  // ---------- VMD cube visualisation (v1.45) ----------
  var vmdMolecules = [];

  function readVmdStages() {
    var out = [];
    document.querySelectorAll('.vmd-stage').forEach(function (b) {
      if (b.checked) out.push(b.value);
    });
    return out;
  }
  function applyVmdStages(stages) {
    var list = Array.isArray(stages) ? stages : ['s1', 't1'];
    var boxes = document.querySelectorAll('.vmd-stage');
    boxes.forEach(function (b) { b.checked = list.indexOf(b.value) !== -1; });
    if (!readVmdStages().length && boxes.length) {
      boxes.forEach(function (b) { b.checked = true; });
    }
  }
  async function loadVmdConfig() {
    var r = await api('vmd_config');
    if (!r || !r.success) return;
    if ($('vmdHeRoot') && !$('vmdHeRoot').value) $('vmdHeRoot').value = r.he_root || '';
    if ($('vmdIsoval')) $('vmdIsoval').value = r.isoval || '0.05';
    applyVmdStages(r.stages);
    if ($('vmdStatus')) {
      $('vmdStatus').textContent = r.available
        ? '内置 VMD 就绪（随 exe 打包，新电脑无需安装）'
        : (r.hint || 'VMD 不可用');
    }
  }
  function vmdArgs() {
    return {
      he_root: $('vmdHeRoot') ? $('vmdHeRoot').value.trim() : '',
      stages: readVmdStages(),
      isoval: $('vmdIsoval') ? ($('vmdIsoval').value.trim() || '0.05') : '0.05'
    };
  }
  function renderVmdRows() {
    if (!$('vmdResultBody')) return;
    $('vmdResultBody').innerHTML = vmdMolecules.length ? vmdMolecules.map(function (m, i) {
      return '<tr><td><input type="checkbox" class="vmd-pick" data-index="' + i + '" checked></td>'
        + '<td>' + esc(m.stage_label || '—') + '</td><td>' + esc(m.name) + '</td>'
        + '<td style="font-size:11px">hole.cub</td><td style="font-size:11px">electron.cub</td></tr>';
    }).join('') : '<tr><td colspan="5" style="color:var(--color-text-muted)">扫描后显示结果</td></tr>';
  }
  // ---------- v1.56: hole/electron cube pairs -> one BMP per molecule ----------
  async function loadHeBmpConfig() {
    var root = ($('vmdHeRoot') ? $('vmdHeRoot').value.trim() : '');
    var r = await api('he_bmp_config', { he_root: root });
    var st = $('heBmpStatus');
    if (!st || !r || !r.success) return;
    if (r.available && r.bundled) {
      st.textContent = '内置 VMD + Tachyon 就绪（固定参数，随 exe 打包）';
      st.style.color = '#7fd455';
    } else if (r.available) {
      st.textContent = 'VMD + Tachyon 就绪（手动指定路径）';
      st.style.color = '#7fd455';
    } else {
      st.textContent = r.hint || '未找到内置 VMD / Tachyon.exe';
      st.style.color = '#ffb86b';
    }
    if ($('heBmpOverwrite')) $('heBmpOverwrite').checked = !!r.overwrite;
    // v1.63: optional hex colours ("" = stock)
    if ($('heHoleColor')) $('heHoleColor').value = r.hole_color || '';
    if ($('heElectronColor')) $('heElectronColor').value = r.electron_color || '';
  }

  async function refreshHeBmpLast() {
    var r = await api('he_bmp_last');
    var rows = (r && r.results) || [];
    if (!$('heBmpResultBody')) return;
    var label = { done: '已完成', skipped: '已跳过', failed: '失败' };
    $('heBmpResultBody').innerHTML = rows.length ? rows.map(function (m) {
      var color = m.status === 'done' ? '#7fd455' : (m.status === 'failed' ? '#fca5a5' : '#ffb86b');
      var size = m.size ? (m.size / 1048576).toFixed(2) + ' MB' : '—';
      return '<tr><td>' + esc(m.stage_label || m.stage || '—') + '</td><td>' + esc(m.name) + '</td>'
        + '<td style="color:' + color + '">' + (label[m.status] || esc(m.status)) + '</td>'
        + '<td style="font-size:11px">' + esc(size) + '</td>'
        + '<td style="font-size:11px">' + esc(m.reason || '') + '</td></tr>';
    }).join('') : '<tr><td colspan="5" style="color:var(--color-text-muted)">生成后显示结果</td></tr>';
    if ($('heBmpConvertStatus') && r.total) {
      $('heBmpConvertStatus').textContent = '共 ' + r.total + ' 张：成功 ' + r.done +
        ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
    }
  }

  function initVmd() {
    loadVmdConfig();
    loadHeBmpConfig();
    refreshHeBmpLast();
    if ($('btnVmdPickRoot')) $('btnVmdPickRoot').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) $('vmdHeRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnVmdSaveRoot')) $('btnVmdSaveRoot').addEventListener('click', async function () {
      var a = vmdArgs();
      var r = await api('vmd_save_config', { he_root: a.he_root, stages: a.stages, isoval: a.isoval });
      toast(r.success ? '路径已保存' : '保存失败', r.success ? 'success' : 'error');
    });
    if ($('btnVmdSaveCfg')) $('btnVmdSaveCfg').addEventListener('click', async function () {
      var a = vmdArgs();
      var r = await api('vmd_save_config', { he_root: a.he_root, stages: a.stages, isoval: a.isoval });
      toast(r.success ? '设置已保存' : '保存失败', r.success ? 'success' : 'error');
    });
    if ($('btnVmdSaveColors')) $('btnVmdSaveColors').addEventListener('click', async function () {
      var r = await api('vmd_save_colors', saveColorArgs());
      toast(r.success ? '颜色已保存（留空用默认）' : (r.error || '保存失败'),
            r.success ? 'success' : 'error');
    });
    if ($('btnVmdScan')) $('btnVmdScan').addEventListener('click', async function () {
      var a = vmdArgs();
      var r = await api('vmd_scan', { he_root: a.he_root, stages: a.stages });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      vmdMolecules = r.molecules || [];
      renderVmdRows();
      var msg = '找到 ' + r.count + ' 个可显示分子';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个缺少 cub';
      if ($('vmdStatus')) $('vmdStatus').textContent = msg;
    });
    if ($('btnVmdOpen')) $('btnVmdOpen').addEventListener('click', async function () {
      var a = vmdArgs();
      var picks = [];
      document.querySelectorAll('.vmd-pick').forEach(function (b) {
        if (b.checked) picks.push(vmdMolecules[parseInt(b.dataset.index, 10)]);
      });
      picks = picks.filter(Boolean);
      if (!picks.length) { toast('请先扫描并勾选分子', 'error'); return; }
      var selection = picks.map(function (m) { return { stage: m.stage, name: m.name }; });
      var r = await api('vmd_open', {
        he_root: a.he_root, stages: a.stages, isoval: a.isoval, selection: selection
      });
      if (!r.success) { toast(r.error || '打开失败', 'error'); return; }
      toast('VMD 已打开：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
      if ($('vmdStatus')) $('vmdStatus').textContent = '已打开 ' + r.done + ' 个窗口（isoval ' + a.isoval + '）';
    });
    if ($('btnHeBmpScan')) $('btnHeBmpScan').addEventListener('click', async function () {
      var a = vmdArgs();
      // key order locked to he_bmp_scan(he_root, stages)
      var r = await api('he_bmp_scan', { he_root: a.he_root, stages: a.stages });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      var msg = '找到 ' + r.count + ' 个可渲染分子';
      if (r.existing) msg += '，' + r.existing + ' 张 BMP 已存在（将跳过）';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个缺文件已跳过';
      if ($('heBmpScanSummary')) $('heBmpScanSummary').textContent = msg;
      toast('扫描完成', 'success');
    });
    if ($('btnHeBmpConvert')) $('btnHeBmpConvert').addEventListener('click', async function () {
      var a = vmdArgs();
      $('btnHeBmpConvert').disabled = true;
      if ($('heBmpConvertStatus')) $('heBmpConvertStatus').textContent = '正在批量渲染空穴电子 BMP，每张约 8 秒，请稍候…';
      try {
        // key order locked to he_bmp_convert(he_root, stages, overwrite,
        //   concurrency, timeout)
        var r = await api('he_bmp_convert', {
          he_root: a.he_root,
          stages: a.stages,
          overwrite: !!($('heBmpOverwrite') && $('heBmpOverwrite').checked),
          concurrency: 2,
          timeout: 180
        });
        if (!r.success && !r.total) {
          toast(r.error || '渲染失败', 'error');
          if ($('heBmpConvertStatus')) $('heBmpConvertStatus').textContent = r.error || '渲染失败';
          return;
        }
        if ($('heBmpConvertStatus')) $('heBmpConvertStatus').textContent = '共 ' + r.total +
          ' 张：成功 ' + r.done + ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
        toast('空穴电子 BMP 完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshHeBmpLast();
      } finally { $('btnHeBmpConvert').disabled = false; }
    });
    if ($('btnHeBmpOpenOutput')) $('btnHeBmpOpenOutput').addEventListener('click', async function () {
      var a = vmdArgs();
      if (!a.he_root) { toast('请先设置空穴电子分析输出根目录', 'error'); return; }
      await api('open_folder_path', { path: a.he_root });
    });
  }

  function initHe() {
    loadHeConfig();
    refreshHeLast();
    if ($('btnHePickFch')) $('btnHePickFch').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('heFchRoot').value = r.path; syncHeRoots(); }
      else showPickError(r);
    });
    if ($('btnHePickSource')) $('btnHePickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('heSourceRoot').value = r.path; syncHeRoots(); }
      else showPickError(r);
    });
    if ($('heSourceRoot')) $('heSourceRoot').addEventListener('change', syncHeRoots);
    if ($('btnHeSaveConfig')) $('btnHeSaveConfig').addEventListener('click', async function () {
      var p = hePathArgs();
      // key order locked to he_save_config(fch_root, source_root, stages,
      //   excited_state, grid, concurrency, overwrite, timeout)
      var r = await api('he_save_config', {
        fch_root: p.fch_root,
        source_root: p.source_root,
        stages: readHeStages(),
        excited_state: parseInt($('heExcitedState').value, 10) || 1,
        grid: '2',
        concurrency: parseInt($('heConcurrency').value, 10) || 1,
        overwrite: !!($('heOverwrite') && $('heOverwrite').checked),
        timeout: parseInt($('heTimeout').value, 10) || 600
      });
      toast(r.success ? ('设置已保存：' + r.stages.join('、')) : (r.error || '保存失败'),
            r.success ? 'success' : 'error');
      if (r.success) loadHeConfig();
    });
    if ($('btnHeScan')) $('btnHeScan').addEventListener('click', async function () {
      var p = hePathArgs();
      if (!p.fch_root || !p.source_root) { toast('请选择 FCH 根目录和优化基态根目录', 'error'); return; }
      // key order locked to he_scan(fch_root, source_root, stages)
      var r = await api('he_scan', {
        fch_root: p.fch_root, source_root: p.source_root, stages: readHeStages()
      });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      var msg = '找到 ' + r.count + ' 个同时含 .fch 与 .out 的分子';
      if (r.existing) msg += '，' + r.existing + ' 个已有结果（将跳过）';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个缺文件已跳过';
      if (r.stage_status && r.stage_status.length) {
        var missing = r.stage_status.filter(function (s) { return !s.exists || !s.count; });
        if (missing.length) msg += '（' + missing.map(function (s) { return s.stage_label + '：' + (s.note || '无分子'); }).join('；') + '）';
      }
      $('heScanSummary').textContent = msg;
      toast('扫描完成', 'success');
    });
    if ($('btnHeConvert')) $('btnHeConvert').addEventListener('click', async function () {
      var p = hePathArgs();
      if (!p.fch_root || !p.source_root) { toast('请选择 FCH 根目录和优化基态根目录', 'error'); return; }
      $('btnHeConvert').disabled = true;
      $('heConvertStatus').textContent = '正在批量分析，请稍候…';
      try {
        // key order locked to he_convert(fch_root, source_root, stages,
        //   excited_state, concurrency, overwrite, timeout)
        var r = await api('he_convert', {
          fch_root: p.fch_root,
          source_root: p.source_root,
          stages: readHeStages(),
          excited_state: parseInt($('heExcitedState').value, 10) || 1,
          concurrency: parseInt($('heConcurrency').value, 10) || 1,
          overwrite: !!($('heOverwrite') && $('heOverwrite').checked),
          timeout: parseInt($('heTimeout').value, 10) || 600
        });
        if (!r.success && !r.total) { toast(r.error || '分析失败', 'error'); $('heConvertStatus').textContent = r.error || '分析失败'; return; }
        $('heConvertStatus').textContent = '共 ' + r.scanned + ' 个分子（原有 ' + r.existing +
          ' 个结果）：成功 ' + r.done + ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed +
          '（激发态 ' + r.excited_state + '）';
        toast('空穴电子分析完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshHeLast();
      } finally { $('btnHeConvert').disabled = false; }
    });
    if ($('btnHeOpenOutput')) $('btnHeOpenOutput').addEventListener('click', async function () {
      var src = $('heSourceRoot') ? $('heSourceRoot').value.trim() : '';
      if (!src) { toast('请先设置优化基态根目录', 'error'); return; }
      var r = await api('he_scan', { fch_root: '', source_root: src, stages: [] });
      var target = (r && r.output_root) || '';
      if (!target) { toast('无法推导输出目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });
  }

  // ---------- v1.49: natural transition orbitals (NTO, bundled Multiwfn) ----------
  function readNtoStages() {
    var boxes = document.querySelectorAll('.nto-stage');
    var picked = [];
    boxes.forEach(function (b) { if (b.checked) picked.push(b.value); });
    return picked.length ? picked : ['s1', 't1'];
  }

  function applyNtoStages(stages) {
    var list = Array.isArray(stages) && stages.length ? stages : ['s1', 't1'];
    var boxes = document.querySelectorAll('.nto-stage');
    boxes.forEach(function (b) { b.checked = list.indexOf(b.value) !== -1; });
  }

  function ntoPathArgs() {
    return {
      fch_root: $('ntoFchRoot') ? $('ntoFchRoot').value.trim() : '',
      source_root: $('ntoSourceRoot') ? $('ntoSourceRoot').value.trim() : ''
    };
  }

  function syncNtoRoots() {
    var p = ntoPathArgs();
    if (!$('ntoFchRoot')) return;
    if (!p.fch_root && $('gbwTargetRoot')) $('ntoFchRoot').value = $('gbwTargetRoot').value.trim();
    if (!p.source_root && $('gbwSourceRoot')) $('ntoSourceRoot').value = $('gbwSourceRoot').value.trim();
    var src = $('ntoSourceRoot') ? $('ntoSourceRoot').value.trim() : '';
    var hint = $('ntoOutputRootHint');
    if (hint) {
      if (src) {
        var parent = src.replace(/[\\/]+$/, '');
        var idx = Math.max(parent.lastIndexOf('\\'), parent.lastIndexOf('/'));
        if (idx > 0) parent = parent.slice(0, idx);
        hint.textContent = '输出根目录：' + parent + '\\自然轨道跃迁（按阶段、分子分目录）';
      } else {
        hint.textContent = '输出根目录将自动派生为同级「自然轨道跃迁」';
      }
    }
  }

  async function loadNtoConfig() {
    var r = await api('nto_converter_config');
    var st = $('ntoConverterStatus');
    if (!st) return;
    if (!r || !r.success) { st.textContent = '转换器状态检测失败'; return; }
    if (r.available && r.bundled) {
      st.textContent = '内置 Multiwfn 就绪（随 exe 打包，新电脑无需安装）';
      st.style.color = '#7fd455';
    } else if (r.available) {
      st.textContent = 'Multiwfn 就绪（使用手动指定路径；内置副本不可用）';
      st.style.color = '#7fd455';
    } else {
      st.textContent = r.hint || '未找到内置 Multiwfn.exe';
      st.style.color = '#ffb86b';
    }
    if ($('ntoFchRoot') && !$('ntoFchRoot').value) $('ntoFchRoot').value = r.fch_root || '';
    if ($('ntoSourceRoot') && !$('ntoSourceRoot').value) $('ntoSourceRoot').value = r.source_root || '';
    if ($('ntoExcitedState')) $('ntoExcitedState').value = r.excited_state || 1;
    if ($('ntoConcurrency')) $('ntoConcurrency').value = r.concurrency || 1;
    if ($('ntoTimeout')) $('ntoTimeout').value = r.timeout || 600;
    if ($('ntoOverwrite')) $('ntoOverwrite').checked = !!r.overwrite;
    applyNtoStages(r.stages || ['s1', 't1']);
    syncNtoRoots();
  }

  async function refreshNtoLast() {
    var r = await api('nto_last');
    var rows = (r && r.results) || [];
    if (!$('ntoResultBody')) return;
    var label = { done: '已完成', skipped: '已跳过', failed: '失败' };
    $('ntoResultBody').innerHTML = rows.length ? rows.map(function (m) {
      var color = m.status === 'done' ? '#7fd455' : (m.status === 'failed' ? '#fca5a5' : '#ffb86b');
      var f = m.nto || m.output || '';
      var base = f ? f.split(/[\\/]/).pop() : '—';
      var size = m.nto_mb ? ' (' + m.nto_mb + ' MB)' : '';
      var mult = m.multiplicity ? String(m.multiplicity) : '—';
      return '<tr><td>' + esc(m.stage_label || '—') + '</td><td>' + esc(m.name) + '</td><td style="color:' + color + '">' + (label[m.status] || esc(m.status)) + '</td>'
        + '<td style="font-size:11px">' + esc(base) + size + '</td>'
        + '<td style="font-size:11px">' + esc(mult) + '</td>'
        + '<td style="font-size:11px">' + esc(m.reason || '') + '</td></tr>';
    }).join('') : '<tr><td colspan="6" style="color:var(--color-text-muted)">生成后显示结果</td></tr>';
    if ($('ntoConvertStatus') && r.total) {
      $('ntoConvertStatus').textContent = '共 ' + r.total + ' 个：成功 ' + r.done +
        ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed +
        '（激发态 ' + (r.excited_state || 1) + '）';
    }
  }

  function initNto() {
    loadNtoConfig();
    refreshNtoLast();
    if ($('btnNtoPickFch')) $('btnNtoPickFch').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('ntoFchRoot').value = r.path; syncNtoRoots(); }
      else showPickError(r);
    });
    if ($('btnNtoPickSource')) $('btnNtoPickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('ntoSourceRoot').value = r.path; syncNtoRoots(); }
      else showPickError(r);
    });
    if ($('ntoSourceRoot')) $('ntoSourceRoot').addEventListener('change', syncNtoRoots);
    if ($('btnNtoSaveConfig')) $('btnNtoSaveConfig').addEventListener('click', async function () {
      var p = ntoPathArgs();
      // key order locked to nto_save_config(fch_root, source_root, stages,
      //   excited_state, concurrency, overwrite, timeout)
      var r = await api('nto_save_config', {
        fch_root: p.fch_root,
        source_root: p.source_root,
        stages: readNtoStages(),
        excited_state: parseInt($('ntoExcitedState').value, 10) || 1,
        concurrency: parseInt($('ntoConcurrency').value, 10) || 1,
        overwrite: !!($('ntoOverwrite') && $('ntoOverwrite').checked),
        timeout: parseInt($('ntoTimeout').value, 10) || 600
      });
      toast(r.success ? ('设置已保存：' + r.stages.join('、')) : (r.error || '保存失败'),
            r.success ? 'success' : 'error');
      if (r.success) loadNtoConfig();
    });
    if ($('btnNtoScan')) $('btnNtoScan').addEventListener('click', async function () {
      var p = ntoPathArgs();
      if (!p.fch_root || !p.source_root) { toast('请选择 FCH 根目录和优化基态根目录', 'error'); return; }
      // key order locked to nto_scan(fch_root, source_root, stages)
      var r = await api('nto_scan', {
        fch_root: p.fch_root, source_root: p.source_root, stages: readNtoStages()
      });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      var msg = '找到 ' + r.count + ' 个同时含 .fch 与 .out 的分子';
      if (r.existing) msg += '，' + r.existing + ' 个已有 NTO（将跳过）';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个缺文件已跳过';
      if (r.stage_status && r.stage_status.length) {
        var missing = r.stage_status.filter(function (s) { return !s.exists || !s.count; });
        if (missing.length) msg += '（' + missing.map(function (s) { return s.stage_label + '：' + (s.note || '无分子'); }).join('；') + '）';
      }
      $('ntoScanSummary').textContent = msg;
      toast('扫描完成', 'success');
    });
    if ($('btnNtoConvert')) $('btnNtoConvert').addEventListener('click', async function () {
      var p = ntoPathArgs();
      if (!p.fch_root || !p.source_root) { toast('请选择 FCH 根目录和优化基态根目录', 'error'); return; }
      $('btnNtoConvert').disabled = true;
      $('ntoConvertStatus').textContent = '正在批量生成 NTO，请稍候…';
      try {
        // key order locked to nto_convert(fch_root, source_root, stages,
        //   excited_state, concurrency, overwrite, timeout)
        var r = await api('nto_convert', {
          fch_root: p.fch_root,
          source_root: p.source_root,
          stages: readNtoStages(),
          excited_state: parseInt($('ntoExcitedState').value, 10) || 1,
          concurrency: parseInt($('ntoConcurrency').value, 10) || 1,
          overwrite: !!($('ntoOverwrite') && $('ntoOverwrite').checked),
          timeout: parseInt($('ntoTimeout').value, 10) || 600
        });
        if (!r.success && !r.total) { toast(r.error || '生成失败', 'error'); $('ntoConvertStatus').textContent = r.error || '生成失败'; return; }
        $('ntoConvertStatus').textContent = '共 ' + r.scanned + ' 个分子（已有 ' + r.existing +
          ' 个 NTO）：成功 ' + r.done + ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed +
          '（激发态 ' + r.excited_state + '）';
        toast('NTO 生成完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshNtoLast();
      } finally { $('btnNtoConvert').disabled = false; }
    });
    if ($('btnNtoOpenOutput')) $('btnNtoOpenOutput').addEventListener('click', async function () {
      var src = $('ntoSourceRoot') ? $('ntoSourceRoot').value.trim() : '';
      if (!src) { toast('请先设置优化基态根目录', 'error'); return; }
      var r = await api('nto_scan', { fch_root: '', source_root: src, stages: [] });
      var target = (r && r.output_root) || '';
      if (!target) { toast('无法推导输出目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });
  }

  // ---------- v1.50: orbital cube export from NTO .fch (bundled Multiwfn) ----------
  function readOrbStages() {
    var boxes = document.querySelectorAll('.orb-stage');
    var picked = [];
    boxes.forEach(function (b) { if (b.checked) picked.push(b.value); });
    return picked.length ? picked : ['s1', 't1'];
  }

  function applyOrbStages(stages) {
    var list = Array.isArray(stages) && stages.length ? stages : ['s1', 't1'];
    document.querySelectorAll('.orb-stage').forEach(function (b) {
      b.checked = list.indexOf(b.value) !== -1;
    });
  }

  function orbOutputRoot() {
    // Same root as the NTO section: sibling "自然轨道跃迁" of the stage folders.
    var src = $('ntoSourceRoot') ? $('ntoSourceRoot').value.trim() : '';
    if (!src) return '';
    var parent = src.replace(/[\\/]+$/, '');
    var idx = Math.max(parent.lastIndexOf('\\'), parent.lastIndexOf('/'));
    if (idx > 0) parent = parent.slice(0, idx);
    return parent + '\\自然轨道跃迁';
  }

  // v1.52: the BMP block lives on the VMD page now and owns its root input.
  // Auto-fill once from the NTO section so that page stays self-contained.
  function vrRoot() {
    var box = $('vrRoot');
    if (!box) return '';
    var v = box.value.trim();
    if (v) return v;
    var derived = orbOutputRoot();
    if (derived) box.value = derived;
    return derived;
  }

  async function loadOrbConfig() {
    var root = orbOutputRoot();
    var r = await api('orbital_cube_config', { output_root: root });
    var st = $('orbConverterStatus');
    if (!st) return;
    if (!r || !r.success) { st.textContent = '转换器状态检测失败'; return; }
    if (r.available && r.bundled) {
      st.textContent = '内置 Multiwfn 就绪（随 exe 打包，新电脑无需安装）';
      st.style.color = '#7fd455';
    } else if (r.available) {
      st.textContent = 'Multiwfn 就绪（手动指定路径；内置副本不可用）';
      st.style.color = '#7fd455';
    } else {
      st.textContent = r.hint || '未找到内置 Multiwfn.exe';
      st.style.color = '#ffb86b';
    }
    if ($('orbConcurrency')) $('orbConcurrency').value = r.concurrency || 1;
    if ($('orbTimeout')) $('orbTimeout').value = r.timeout || 600;
    if ($('orbOverwrite')) $('orbOverwrite').checked = !!r.overwrite;
    applyOrbStages(r.stages || ['s1', 't1']);
    var hint = $('orbOutputRootHint');
    if (hint) {
      hint.textContent = r.output_root
        ? ('输出根目录：' + r.output_root + '（与 NTO 相同，cub 写入各分子目录）')
        : '输出根目录：与上方 NTO 相同（自然轨道跃迁）';
    }
  }

  async function refreshOrbLast() {
    var r = await api('orbital_cube_last');
    var rows = (r && r.results) || [];
    if (!$('orbResultBody')) return;
    var label = { done: '已完成', skipped: '已跳过', failed: '失败' };
    $('orbResultBody').innerHTML = rows.length ? rows.map(function (m) {
      var color = m.status === 'done' ? '#7fd455' : (m.status === 'failed' ? '#fca5a5' : '#ffb86b');
      var orb = m.homo ? (m.homo + '/' + m.lumo) : '—';
      var h = m.homo_mb ? String(m.homo_mb) + ' MB' : '—';
      var l = m.lumo_mb ? String(m.lumo_mb) + ' MB' : '—';
      return '<tr><td>' + esc(m.stage_label || '—') + '</td><td>' + esc(m.name) + '</td><td style="color:' + color + '">' + (label[m.status] || esc(m.status)) + '</td>'
        + '<td style="font-size:11px">' + esc(orb) + '</td>'
        + '<td style="font-size:11px">' + esc(h) + '</td>'
        + '<td style="font-size:11px">' + esc(l) + '</td>'
        + '<td style="font-size:11px">' + esc(m.reason || '') + '</td></tr>';
    }).join('') : '<tr><td colspan="7" style="color:var(--color-text-muted)">生成后显示结果</td></tr>';
    if ($('orbConvertStatus') && r.total) {
      $('orbConvertStatus').textContent = '共 ' + r.total + ' 个：成功 ' + r.done +
        ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
    }
  }

  function initOrbitalCube() {
    if (!$('orbResultBody')) return;
    loadOrbConfig();
    refreshOrbLast();
    if ($('btnOrbSaveConfig')) $('btnOrbSaveConfig').addEventListener('click', async function () {
      var root = orbOutputRoot();
      if (!root) { toast('请先在上方 NTO 区块设置优化基态根目录', 'error'); return; }
      // key order locked to orbital_cube_save_config(output_root, stages,
      //   concurrency, overwrite, timeout)
      var r = await api('orbital_cube_save_config', {
        output_root: root,
        stages: readOrbStages(),
        concurrency: parseInt($('orbConcurrency').value, 10) || 1,
        overwrite: !!($('orbOverwrite') && $('orbOverwrite').checked),
        timeout: parseInt($('orbTimeout').value, 10) || 600
      });
      toast(r.success ? ('设置已保存：' + r.stages.join('、')) : (r.error || '保存失败'),
            r.success ? 'success' : 'error');
    });
    if ($('btnOrbScan')) $('btnOrbScan').addEventListener('click', async function () {
      var root = orbOutputRoot();
      if (!root) { toast('请先在上方 NTO 区块设置优化基态根目录', 'error'); return; }
      // key order locked to orbital_cube_scan(output_root, stages)
      var r = await api('orbital_cube_scan', { output_root: root, stages: readOrbStages() });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      var msg = '找到 ' + r.count + ' 个 NTO .fch';
      if (r.existing) msg += '，' + r.existing + ' 个已有 cub（将跳过）';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个缺文件已跳过';
      if (r.stage_status && r.stage_status.length) {
        var missing = r.stage_status.filter(function (s) { return !s.exists || !s.count; });
        if (missing.length) msg += '（' + missing.map(function (s) { return s.stage_label + '：' + (s.note || '无分子'); }).join('；') + '）';
      }
      $('orbScanSummary').textContent = msg;
      toast('扫描完成', 'success');
    });
    if ($('btnOrbConvert')) $('btnOrbConvert').addEventListener('click', async function () {
      var root = orbOutputRoot();
      if (!root) { toast('请先在上方 NTO 区块设置优化基态根目录', 'error'); return; }
      $('btnOrbConvert').disabled = true;
      $('orbConvertStatus').textContent = '正在批量生成轨道 cub，请稍候…';
      try {
        // key order locked to orbital_cube_convert(output_root, stages,
        //   concurrency, overwrite, timeout)
        var r = await api('orbital_cube_convert', {
          output_root: root,
          stages: readOrbStages(),
          concurrency: parseInt($('orbConcurrency').value, 10) || 1,
          overwrite: !!($('orbOverwrite') && $('orbOverwrite').checked),
          timeout: parseInt($('orbTimeout').value, 10) || 600
        });
        if (!r.success && !r.total) { toast(r.error || '生成失败', 'error'); $('orbConvertStatus').textContent = r.error || '生成失败'; return; }
        $('orbConvertStatus').textContent = '共 ' + r.scanned + ' 个分子（已有 ' + r.existing +
          ' 个 cub）：成功 ' + r.done + ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
        toast('轨道 cub 生成完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshOrbLast();
      } finally { $('btnOrbConvert').disabled = false; }
    });
    if ($('btnOrbOpenOutput')) $('btnOrbOpenOutput').addEventListener('click', async function () {
      var root = orbOutputRoot();
      if (!root) { toast('请先在上方 NTO 区块设置优化基态根目录', 'error'); return; }
      await api('open_folder_path', { path: root });
    });
  }

  // ---------- VMD orbital BMP rendering (v1.51) ----------
  function readVrStages() {
    var boxes = document.querySelectorAll('.vr-stage');
    var picked = [];
    boxes.forEach(function (b) { if (b.checked) picked.push(b.value); });
    return picked.length ? picked : ['s1', 't1'];
  }

  function applyVrStages(stages) {
    var list = Array.isArray(stages) && stages.length ? stages : ['s1', 't1'];
    document.querySelectorAll('.vr-stage').forEach(function (b) {
      b.checked = list.indexOf(b.value) !== -1;
    });
  }

  async function loadVrConfig() {
    var root = vrRoot();
    var r = await api('vmd_render_config', { output_root: root });
    var st = $('vrStatus');
    if (!st) return;
    if (!r || !r.success) { st.textContent = '转换器状态检测失败'; return; }
    if (r.available && r.bundled) {
      st.textContent = '内置 VMD + Tachyon 就绪（随 exe 打包，无需安装）';
      st.style.color = '#7fd455';
    } else if (r.available) {
      st.textContent = 'VMD + Tachyon 就绪（手动指定路径）';
      st.style.color = '#7fd455';
    } else {
      st.textContent = r.hint || '未找到内置 VMD / Tachyon.exe';
      st.style.color = '#ffb86b';
    }
    if ($('vrIsoval')) $('vrIsoval').value = r.isoval || '0.05';
    if ($('vrRes')) $('vrRes').value = r.res || '2048 1536';
    if ($('vrAa')) $('vrAa').value = r.aasamples || '24';
    if ($('vrRotX')) $('vrRotX').value = r.rot_x || '20';
    if ($('vrRotY')) $('vrRotY').value = r.rot_y || '20';
    if ($('vrScale')) $('vrScale').value = r.scale || '1.3';
    if ($('vrHomoColor')) $('vrHomoColor').value = r.homo_color || '';
    if ($('vrLumoColor')) $('vrLumoColor').value = r.lumo_color || '';
    if ($('vrConcurrency')) $('vrConcurrency').value = r.concurrency || 2;
    if ($('vrTimeout')) $('vrTimeout').value = r.timeout || 180;
    if ($('vrOverwrite')) $('vrOverwrite').checked = !!r.overwrite;
    applyVrStages(r.stages || ['s1', 't1']);
    var hint = $('vrOutputRootHint');
    if (hint) {
      hint.textContent = r.output_root
        ? ('BMP 写入 ' + r.output_root + ' 下各分子目录')
        : 'BMP 写入各 cub 所在分子目录';
    }
  }

  async function refreshVrLast() {
    var r = await api('vmd_render_last');
    var rows = (r && r.results) || [];
    if (!$('vrResultBody')) return;
    var label = { done: '已完成', skipped: '已跳过', failed: '失败' };
    $('vrResultBody').innerHTML = rows.length ? rows.map(function (m) {
      var color = m.status === 'done' ? '#7fd455' : (m.status === 'failed' ? '#fca5a5' : '#ffb86b');
      var size = m.size ? (m.size / 1048576).toFixed(2) + ' MB' : '—';
      return '<tr><td>' + esc(m.stage_label || m.stage || '—') + '</td><td>' + esc(m.name) + '</td>'
        + '<td style="font-size:11px">' + esc(m.number || '—') + '</td>'
        + '<td style="color:' + color + '">' + (label[m.status] || esc(m.status)) + '</td>'
        + '<td style="font-size:11px">' + esc(size) + '</td>'
        + '<td style="font-size:11px">' + esc(m.reason || '') + '</td></tr>';
    }).join('') : '<tr><td colspan="6" style="color:var(--color-text-muted)">生成后显示结果</td></tr>';
    if ($('vrConvertStatus') && r.total) {
      $('vrConvertStatus').textContent = '共 ' + r.total + ' 张：成功 ' + r.done +
        ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
    }
  }

  function initVmdRender() {
    if (!$('vrResultBody')) return;
    loadVrConfig();
    refreshVrLast();
    if ($('btnVrPickRoot')) $('btnVrPickRoot').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('vrRoot').value = r.path; loadVrConfig(); }
      else showPickError(r);
    });
    if ($('btnVrSaveConfig')) $('btnVrSaveConfig').addEventListener('click', async function () {
      var root = vrRoot();
      if (!root) { toast('请先设置自然轨道跃迁根目录', 'error'); return; }
      // key order locked to vmd_render_save_config(output_root, stages, isoval,
      //   res, aasamples, rot_x, rot_y, scale, concurrency, overwrite, timeout)
      var r = await api('vmd_render_save_config', {
        output_root: root,
        stages: readVrStages(),
        isoval: $('vrIsoval').value.trim() || '0.05',
        res: $('vrRes').value.trim() || '2048 1536',
        aasamples: parseInt($('vrAa').value, 10) || 24,
        rot_x: $('vrRotX').value.trim() || '20',
        rot_y: $('vrRotY').value.trim() || '20',
        scale: $('vrScale').value.trim() || '1.3',
        concurrency: parseInt($('vrConcurrency').value, 10) || 2,
        overwrite: !!($('vrOverwrite') && $('vrOverwrite').checked),
        timeout: parseInt($('vrTimeout').value, 10) || 180
      });
      toast(r.success ? ('设置已保存：' + r.stages.join('、')) : (r.error || '保存失败'),
            r.success ? 'success' : 'error');
    });
    if ($('btnVrScan')) $('btnVrScan').addEventListener('click', async function () {
      var root = vrRoot();
      if (!root) { toast('请先设置自然轨道跃迁根目录', 'error'); return; }
      // key order locked to vmd_render_scan(output_root, stages)
      var r = await api('vmd_render_scan', { output_root: root, stages: readVrStages() });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      var total = 0, existing = 0;
      (r.molecules || []).forEach(function (m) {
        (m.cubes || []).forEach(function (c) { total++; if (c.bmp_exists) existing++; });
      });
      var msg = '找到 ' + r.count + ' 个分子、' + total + ' 个轨道 cub';
      if (existing) msg += '，' + existing + ' 张 BMP 已存在（将跳过）';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个缺文件已跳过';
      $('vrScanSummary').textContent = msg;
      toast('扫描完成', 'success');
    });
    if ($('btnVrConvert')) $('btnVrConvert').addEventListener('click', async function () {
      var root = vrRoot();
      if (!root) { toast('请先设置自然轨道跃迁根目录', 'error'); return; }
      $('btnVrConvert').disabled = true;
      $('vrConvertStatus').textContent = '正在批量渲染轨道 BMP，每张约 8 秒，请稍候…';
      try {
        // key order locked to vmd_render_convert(output_root, stages, isoval,
        //   res, aasamples, rot_x, rot_y, scale, concurrency, overwrite, timeout)
        var r = await api('vmd_render_convert', {
          output_root: root,
          stages: readVrStages(),
          isoval: $('vrIsoval').value.trim() || '0.05',
          res: $('vrRes').value.trim() || '2048 1536',
          aasamples: parseInt($('vrAa').value, 10) || 24,
          rot_x: $('vrRotX').value.trim() || '20',
          rot_y: $('vrRotY').value.trim() || '20',
          scale: $('vrScale').value.trim() || '1.3',
          concurrency: parseInt($('vrConcurrency').value, 10) || 2,
          overwrite: !!($('vrOverwrite') && $('vrOverwrite').checked),
          timeout: parseInt($('vrTimeout').value, 10) || 180
        });
        if (!r.success && !r.total) { toast(r.error || '渲染失败', 'error'); $('vrConvertStatus').textContent = r.error || '渲染失败'; return; }
        $('vrConvertStatus').textContent = '共 ' + r.total + ' 张：成功 ' + r.done +
          ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
        toast('轨道 BMP 渲染完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshVrLast();
      } finally { $('btnVrConvert').disabled = false; }
    });
    if ($('btnVrOpenOutput')) $('btnVrOpenOutput').addEventListener('click', async function () {
      var root = vrRoot();
      if (!root) { toast('请先设置自然轨道跃迁根目录', 'error'); return; }
      await api('open_folder_path', { path: root });
    });
  }

  // ---------- SOC single-point batch (v1.7) ----------
  var socState = { initialized: false };
  var SOC_DEFAULT_METHOD_LINE = '! PBE0 def2-TZVP def2/J def2-TZVP/C RIJCOSX tightSCF noautostart miniprint nopop';

  function socBind() {
    if ($('btnSocPickSource')) $('btnSocPickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('socSourceRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnSocPickTarget')) $('btnSocPickTarget').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('socTargetRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnSocPreview')) $('btnSocPreview').addEventListener('click', async function () {
      var root = $('socSourceRoot').value.trim();
      if (!root) { toast('请选择 S1优化 根目录', 'error'); return; }
      var r = await api('soc_preview', { source_root: root });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      $('socPreviewSummary').textContent = '已找到 ' + r.count + ' 个含 .xyz 的分子' + (r.skipped.length ? '，' + r.skipped.length + ' 个无有效坐标' : '');
      toast('扫描完成：' + r.count + ' 个分子可用', 'success');
    });
    if ($('btnSocGenerate')) $('btnSocGenerate').addEventListener('click', async function () {
      var source = $('socSourceRoot').value.trim();
      var target = $('socTargetRoot').value.trim();
      if (!source || !target) { toast('请选择 S1优化 根目录和 SOC计算 输出根目录', 'error'); return; }
      $('btnSocGenerate').disabled = true;
      $('socGenStatus').textContent = '正在批量生成 SOC .inp，请稍候…';
      try {
        var r = await api('soc_generate', {
          source_root: source, target_root: target,
          method_line: $('socMethodLine').value.trim() || SOC_DEFAULT_METHOD_LINE,
          maxcore_mb: parseInt($('socMaxcore').value, 10),
          nprocs: parseInt($('socNprocs').value, 10),
          nroots: parseInt($('socNroots').value, 10),
          dosoc: $('socDosoc').value,
          tda: $('socTDA').value,
          printlevel: parseInt($('socPrintlevel').value, 10),
          charge: parseInt($('socCharge').value, 10),
          multiplicity: parseInt($('socMultiplicity').value, 10)
        });
        if (!r.success) {
          $('socGenStatus').textContent = r.error || '生成失败';
          toast(r.error || '生成失败', 'error');
        } else {
          $('socGenStatus').textContent = '已扫描 ' + r.scanned + ' 个分子，写入 ' + r.written.length + ' 个 SOC .inp' + (r.skipped.length ? '，跳过 ' + r.skipped.length + ' 个' : '');
          toast('SOC .inp 批量生成完成', 'success');
          await refreshSocLast();
        }
      } finally { $('btnSocGenerate').disabled = false; }
    });
    if ($('btnSocRefreshLast')) $('btnSocRefreshLast').addEventListener('click', refreshSocLast);
    if ($('btnSocOpenTarget')) $('btnSocOpenTarget').addEventListener('click', async function () {
      var target = $('socTargetRoot').value.trim();
      if (!target) { toast('请选择 SOC计算 输出根目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });
    if ($('socVersion')) $('socVersion').addEventListener('change', loadSocPresets);
  }

  async function loadSocPresets() {
    var version = $('socVersion') ? $('socVersion').value : '__auto__';
    var r = await api('molgen_presets', { version: version === '__auto__' ? null : version });
    if (!r.success) return;
    socState.presets = r;
    if ($('socStatusText')) {
      $('socStatusText').textContent = r.version
        ? ('已按 ORCA ' + r.version + '.x 加载方法清单；批量生成使用下方 SOC 方法行')
        : presetStatusText(r, '；批量生成使用下方 SOC 方法行');
    }
  }

  async function refreshSocLast() {
    var r = await api('soc_last');
    var rows = r.written || [];
    if ($('socResultBody')) {
      $('socResultBody').innerHTML = rows.length ? rows.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td><td>' + m.n_atoms + '</td><td style="font-size:11px">' + esc(m.xyz) + '</td><td style="font-size:11px">' + esc(m.path) + '</td></tr>';
      }).join('') : '<tr><td colspan="4" style="color:var(--color-text-muted)">尚未生成 SOC .inp</td></tr>';
    }
    var skipped = r.skipped || [];
    if ($('socSkipped')) $('socSkipped').textContent = skipped.length ? ('跳过：' + skipped.map(function (s) { return s.name + '（' + s.reason + '）'; }).join('；')) : '';
  }

  function initSocOpt() {
    if (socState.initialized) return;
    socState.initialized = true;
    socBind();
    loadSocPresets();
    refreshSocLast();
    bindCleanup('Soc', 'socopt', 'socTargetRoot', 'socMaxcore', 'socNprocs', 'socConcurrency');
  }

  // ---------- T1 optimisation batch (v1.8) ----------
  var t1State = { initialized: false };
  var T1_DEFAULT_METHOD_LINE = '! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX Opt TightSCF';

  function t1Bind() {
    if ($('btnT1PickSource')) $('btnT1PickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('t1SourceRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnT1PickTarget')) $('btnT1PickTarget').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('t1TargetRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnT1Preview')) $('btnT1Preview').addEventListener('click', async function () {
      var root = $('t1SourceRoot').value.trim();
      if (!root) { toast('请选择 S1优化 根目录', 'error'); return; }
      var r = await api('t1_preview', { source_root: root });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      $('t1PreviewSummary').textContent = '已找到 ' + r.count + ' 个含 .xyz 的分子' + (r.skipped.length ? '，' + r.skipped.length + ' 个无有效坐标' : '');
      toast('扫描完成：' + r.count + ' 个分子可用', 'success');
    });
    if ($('btnT1Generate')) $('btnT1Generate').addEventListener('click', async function () {
      var source = $('t1SourceRoot').value.trim();
      var target = $('t1TargetRoot').value.trim();
      if (!source || !target) { toast('请选择 S1优化 根目录和 T1优化 输出根目录', 'error'); return; }
      $('btnT1Generate').disabled = true;
      $('t1GenStatus').textContent = '正在批量生成 T1 .inp，请稍候…';
      try {
        var r = await api('t1_generate', {
          source_root: source, target_root: target,
          method_line: $('t1MethodLine').value.trim() || T1_DEFAULT_METHOD_LINE,
          maxcore_mb: parseInt($('t1Maxcore').value, 10),
          nprocs: parseInt($('t1Nprocs').value, 10),
          nroots: parseInt($('t1Nroots').value, 10),
          iroot: parseInt($('t1Iroot').value, 10),
          irootmult: $('t1Irootmult').value.trim() || 'triplet',
          charge: parseInt($('t1Charge').value, 10),
          multiplicity: parseInt($('t1Multiplicity').value, 10)
        });
        if (!r.success) {
          $('t1GenStatus').textContent = r.error || '生成失败';
          toast(r.error || '生成失败', 'error');
        } else {
          $('t1GenStatus').textContent = '已扫描 ' + r.scanned + ' 个分子，写入 ' + r.written.length + ' 个 T1 .inp' + (r.skipped.length ? '，跳过 ' + r.skipped.length + ' 个' : '');
          toast('T1 .inp 批量生成完成', 'success');
          await refreshT1Last();
        }
      } finally { $('btnT1Generate').disabled = false; }
    });
    if ($('btnT1RefreshLast')) $('btnT1RefreshLast').addEventListener('click', refreshT1Last);
    if ($('btnT1OpenTarget')) $('btnT1OpenTarget').addEventListener('click', async function () {
      var target = $('t1TargetRoot').value.trim();
      if (!target) { toast('请选择 T1优化 输出根目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });
    if ($('t1Version')) $('t1Version').addEventListener('change', loadT1Presets);
  }

  async function loadT1Presets() {
    var version = $('t1Version') ? $('t1Version').value : '__auto__';
    var r = await api('molgen_presets', { version: version === '__auto__' ? null : version });
    if (!r.success) return;
    t1State.presets = r;
    if ($('t1StatusText')) {
      $('t1StatusText').textContent = r.version
        ? ('已按 ORCA ' + r.version + '.x 加载方法清单；批量生成使用下方 T1 方法行')
        : presetStatusText(r, '；批量生成使用下方 T1 方法行');
    }
  }

  async function refreshT1Last() {
    var r = await api('t1_last');
    var rows = r.written || [];
    if ($('t1ResultBody')) {
      $('t1ResultBody').innerHTML = rows.length ? rows.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td><td>' + m.n_atoms + '</td><td style="font-size:11px">' + esc(m.xyz) + '</td><td style="font-size:11px">' + esc(m.path) + '</td></tr>';
      }).join('') : '<tr><td colspan="4" style="color:var(--color-text-muted)">尚未生成 T1 .inp</td></tr>';
    }
    var skipped = r.skipped || [];
    if ($('t1Skipped')) $('t1Skipped').textContent = skipped.length ? ('跳过：' + skipped.map(function (s) { return s.name + '（' + s.reason + '）'; }).join('；')) : '';
  }

  function initT1Opt() {
    if (t1State.initialized) return;
    t1State.initialized = true;
    t1Bind();
    loadT1Presets();
    refreshT1Last();
    bindCleanup('T1', 't1opt', 't1TargetRoot', 't1Maxcore', 't1Nprocs', 't1Concurrency');
  }

  // ---------- Force / EnGrad batch (v1.9) ----------
  var forceState = { initialized: false };
  var FORCE_DEFAULT_METHOD_LINE = '! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX tightSCF EnGrad noautostart miniprint nopop';

  function forceBind() {
    if ($('btnForcePickSource')) $('btnForcePickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('forceSourceRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnForcePickTarget')) $('btnForcePickTarget').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('forceTargetRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnForcePreview')) $('btnForcePreview').addEventListener('click', async function () {
      var root = $('forceSourceRoot').value.trim();
      if (!root) { toast('请选择优化基态根目录', 'error'); return; }
      var r = await api('force_preview', { source_root: root });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      $('forcePreviewSummary').textContent = '已找到 ' + r.count + ' 个含 .xyz 的分子' + (r.skipped.length ? '，' + r.skipped.length + ' 个无有效坐标' : '');
      toast('扫描完成：' + r.count + ' 个分子可用', 'success');
    });
    if ($('btnForceGenerate')) $('btnForceGenerate').addEventListener('click', async function () {
      var source = $('forceSourceRoot').value.trim();
      var target = $('forceTargetRoot').value.trim();
      if (!source || !target) { toast('请选择优化基态根目录和力计算输出根目录', 'error'); return; }
      $('btnForceGenerate').disabled = true;
      $('forceGenStatus').textContent = '正在批量生成 力计算 .inp，请稍候…';
      try {
        var r = await api('force_generate', {
          source_root: source, target_root: target,
          method_line: $('forceMethodLine').value.trim() || FORCE_DEFAULT_METHOD_LINE,
          maxcore_mb: parseInt($('forceMaxcore').value, 10),
          nprocs: parseInt($('forceNprocs').value, 10),
          charge: parseInt($('forceCharge').value, 10),
          multiplicity: parseInt($('forceMultiplicity').value, 10)
        });
        if (!r.success) {
          $('forceGenStatus').textContent = r.error || '生成失败';
          toast(r.error || '生成失败', 'error');
        } else {
          $('forceGenStatus').textContent = '已扫描 ' + r.scanned + ' 个分子，写入 ' + r.written.length + ' 个力计算 .inp' + (r.skipped.length ? '，跳过 ' + r.skipped.length + ' 个' : '');
          toast('力计算 .inp 批量生成完成', 'success');
          await refreshForceLast();
        }
      } finally { $('btnForceGenerate').disabled = false; }
    });
    if ($('btnForceRefreshLast')) $('btnForceRefreshLast').addEventListener('click', refreshForceLast);
    if ($('btnForceOpenTarget')) $('btnForceOpenTarget').addEventListener('click', async function () {
      var target = $('forceTargetRoot').value.trim();
      if (!target) { toast('请选择 力计算 输出根目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });
    if ($('forceVersion')) $('forceVersion').addEventListener('change', loadForcePresets);
  }

  async function loadForcePresets() {
    var version = $('forceVersion') ? $('forceVersion').value : '__auto__';
    var r = await api('molgen_presets', { version: version === '__auto__' ? null : version });
    if (!r.success) return;
    forceState.presets = r;
    if ($('forceStatusText')) {
      $('forceStatusText').textContent = r.version
        ? ('已按 ORCA ' + r.version + '.x 加载方法清单；批量生成使用下方力计算方法行')
        : presetStatusText(r, '；批量生成使用下方力计算方法行');
    }
  }

  async function refreshForceLast() {
    var r = await api('force_last');
    var rows = r.written || [];
    if ($('forceResultBody')) {
      $('forceResultBody').innerHTML = rows.length ? rows.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td><td>' + m.n_atoms + '</td><td style="font-size:11px">' + esc(m.xyz) + '</td><td style="font-size:11px">' + esc(m.path) + '</td></tr>';
      }).join('') : '<tr><td colspan="4" style="color:var(--color-text-muted)">尚未生成 力计算 .inp</td></tr>';
    }
    var skipped = r.skipped || [];
    if ($('forceSkipped')) $('forceSkipped').textContent = skipped.length ? ('跳过：' + skipped.map(function (s) { return s.name + '（' + s.reason + '）'; }).join('；')) : '';
  }

  function initForceOpt() {
    if (forceState.initialized) return;
    forceState.initialized = true;
    forceBind();
    loadForcePresets();
    refreshForceLast();
    bindCleanup('Force', 'forceopt', 'forceTargetRoot', 'forceMaxcore', 'forceNprocs', 'forceConcurrency');
  }

  // ---------- Frequency (vibrational) batch (v1.10) ----------
  var freqState = { initialized: false };
  var FREQ_DEFAULT_METHOD_LINE = '! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX tightSCF freq noautostart miniprint nopop';

  function freqBind() {
    if ($('btnFreqPickSource')) $('btnFreqPickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('freqSourceRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnFreqPickTarget')) $('btnFreqPickTarget').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success) $('freqTargetRoot').value = r.path;
      else showPickError(r);
    });
    if ($('btnFreqPreview')) $('btnFreqPreview').addEventListener('click', async function () {
      var root = $('freqSourceRoot').value.trim();
      if (!root) { toast('请选择优化基态根目录', 'error'); return; }
      var r = await api('freq_preview', { source_root: root });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      $('freqPreviewSummary').textContent = '已找到 ' + r.count + ' 个含 .xyz 的分子' + (r.skipped.length ? '，' + r.skipped.length + ' 个无有效坐标' : '');
      toast('扫描完成：' + r.count + ' 个分子可用', 'success');
    });
    if ($('btnFreqGenerate')) $('btnFreqGenerate').addEventListener('click', async function () {
      var source = $('freqSourceRoot').value.trim();
      var target = $('freqTargetRoot').value.trim();
      if (!source || !target) { toast('请选择优化基态根目录和振动输出根目录', 'error'); return; }
      $('btnFreqGenerate').disabled = true;
      $('freqGenStatus').textContent = '正在批量生成 振动 .inp，请稍候…';
      try {
        var r = await api('freq_generate', {
          source_root: source, target_root: target,
          method_line: $('freqMethodLine').value.trim() || FREQ_DEFAULT_METHOD_LINE,
          maxcore_mb: parseInt($('freqMaxcore').value, 10),
          nprocs: parseInt($('freqNprocs').value, 10),
          charge: parseInt($('freqCharge').value, 10),
          multiplicity: parseInt($('freqMultiplicity').value, 10)
        });
        if (!r.success) {
          $('freqGenStatus').textContent = r.error || '生成失败';
          toast(r.error || '生成失败', 'error');
        } else {
          $('freqGenStatus').textContent = '已扫描 ' + r.scanned + ' 个分子，写入 ' + r.written.length + ' 个振动 .inp' + (r.skipped.length ? '，跳过 ' + r.skipped.length + ' 个' : '');
          toast('振动 .inp 批量生成完成', 'success');
          await refreshFreqLast();
        }
      } finally { $('btnFreqGenerate').disabled = false; }
    });
    if ($('btnFreqRefreshLast')) $('btnFreqRefreshLast').addEventListener('click', refreshFreqLast);
    if ($('btnFreqOpenTarget')) $('btnFreqOpenTarget').addEventListener('click', async function () {
      var target = $('freqTargetRoot').value.trim();
      if (!target) { toast('请选择 振动 输出根目录', 'error'); return; }
      await api('open_folder_path', { path: target });
    });
    if ($('freqVersion')) $('freqVersion').addEventListener('change', loadFreqPresets);
  }

  async function loadFreqPresets() {
    var version = $('freqVersion') ? $('freqVersion').value : '__auto__';
    var r = await api('molgen_presets', { version: version === '__auto__' ? null : version });
    if (!r.success) return;
    freqState.presets = r;
    if ($('freqStatusText')) {
      $('freqStatusText').textContent = r.version
        ? ('已按 ORCA ' + r.version + '.x 加载方法清单；批量生成使用下方振动方法行')
        : presetStatusText(r, '；批量生成使用下方振动方法行');
    }
  }

  async function refreshFreqLast() {
    var r = await api('freq_last');
    var rows = r.written || [];
    if ($('freqResultBody')) {
      $('freqResultBody').innerHTML = rows.length ? rows.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td><td>' + m.n_atoms + '</td><td style="font-size:11px">' + esc(m.xyz) + '</td><td style="font-size:11px">' + esc(m.path) + '</td></tr>';
      }).join('') : '<tr><td colspan="4" style="color:var(--color-text-muted)">尚未生成 振动 .inp</td></tr>';
    }
    var skipped = r.skipped || [];
    if ($('freqSkipped')) $('freqSkipped').textContent = skipped.length ? ('跳过：' + skipped.map(function (s) { return s.name + '（' + s.reason + '）'; }).join('；')) : '';
  }

  function initFreqOpt() {
    if (freqState.initialized) return;
    freqState.initialized = true;
    freqBind();
    loadFreqPresets();
    refreshFreqLast();
    bindCleanup('Freq', 'freqopt', 'freqTargetRoot', 'freqMaxcore', 'freqNprocs', 'freqConcurrency');
    // v1.69: live memory-budget hint. ORCA allocates maxcore per core, and
    // slots run concurrently, so the peak is maxcore * nprocs * slots.
    function updateFreqMemBudget() {
      var box = $('freqMemBudget');
      if (!box) return;
      var mc = parseInt(($('freqMaxcore') || {}).value, 10) || 0;
      var np = parseInt(($('freqNprocs') || {}).value, 10) || 0;
      var sl = parseInt(($('freqConcurrency') || {}).value, 10) || 1;
      var gb = mc * np * sl / 1024;
      var warn = gb > 58;
      box.textContent = '内存预算：' + mc + ' × ' + np + ' × ' + sl +
        ' ≈ ' + gb.toFixed(1) + ' GB' + (warn ? ' ⚠ 超过 64 GB，请调小' : '（新电脑 64 GB，留些余量）');
      box.style.color = warn ? '#ffb86b' : 'var(--color-text-muted)';
    }
    ['freqMaxcore', 'freqNprocs', 'freqConcurrency'].forEach(function (id) {
      var el = $(id);
      if (el) el.addEventListener('input', updateFreqMemBudget);
    });
    updateFreqMemBudget();
  }

  // ---------- One-click six-stage pipeline (v1.13) ----------
  var pipeState = {
    initialized: false, timer: null, metricTimer: null, lastLines: 0, presets: null,
    cpuHistory: [], memHistory: [], focus: '', lastStatus: null
  };
  var PIPE_LABELS = { base: '优化基态', s1: 'S1优化', soc: 'SOC计算', t1: 'T1优化', force: '力计算', freq: '振动' };
  var PIPE_ORDER = ['base', 's1', 'soc', 't1', 'force', 'freq'];

  // v1.30: mode is chosen before the run and locked while a batch is active.
  function pipeMode() {
    var five = $('pipeModeFive');
    return five && five.checked ? 'five' : 'six';
  }
  function activeStages() {
    return pipeMode() === 'five' ? PIPE_ORDER.slice(0, 5) : PIPE_ORDER.slice();
  }
  function setPipeMode(mode) {
    if ($('pipeModeSix')) $('pipeModeSix').checked = mode !== 'five';
    if ($('pipeModeFive')) $('pipeModeFive').checked = mode === 'five';
  }
  // v1.38: shared by the page-open path and the startup path so the home card
  // description follows the persisted mode before the user visits the page.
  function setHomeStageDesc(five) {
    if ($('pipeHomeStepDesc')) {
      $('pipeHomeStepDesc').textContent = (five ? '前五阶段' : '六阶段') + '批量计算，进度实时可见';
    }
  }
  function applyPipeModeUI(running) {
    var keys = activeStages();
    var five = keys.length === 5;
    var chain = keys.map(function (k) { return PIPE_LABELS[k]; }).join(' → ');
    if ($('pipeModeTitle')) $('pipeModeTitle').textContent = '一键流水（' + (five ? '前五阶段' : '六阶段') + '）';
    if ($('pipeModeSub')) $('pipeModeSub').textContent = chain;
    if ($('pipeStageSummary')) {
      $('pipeStageSummary').textContent = '展开编辑' + (five ? '前五阶段' : '六阶段') +
        '参数（泛函 / 基组 / 关键词 / 方法行 / 电荷 / 自旋 / maxcore / nprocs / TDDFT）';
    }
    setHomeStageDesc(five);
    var host = $('pipeStageEdit');
    if (host) {
      host.querySelectorAll('.pipe-stage-edit').forEach(function (el) {
        el.style.display = (five && el.getAttribute('data-stage') === 'freq') ? 'none' : '';
      });
    }
    if ($('pipeModeSix')) $('pipeModeSix').disabled = !!running;
    if ($('pipeModeFive')) $('pipeModeFive').disabled = !!running;
  }

  function pipeStageFields(key, cfg, def) {
    var v = cfg || {};
    var methodVal = v.method_line !== undefined ? v.method_line : (def && def.method_line !== undefined ? def.method_line : '');
    var numVal = function (field) {
      return v[field] !== undefined ? v[field] : (def && def[field] !== undefined ? def[field] : '');
    };

    var html = '<div class="pipe-stage-edit" data-stage="' + key + '"><h4>' + PIPE_LABELS[key] + '</h4>';

    // v1.72: method line is editable text ONLY. The former functional/basis/
    // auxiliary/preset helpers rebuilt the line from dropdowns and silently
    // dropped COSX26 (it was not among the selectable auxiliaries). Removing
    // them makes the typed line the single source of truth.
    html += '<div class="pipe-tune">';
    html += '<div class="field-row" style="margin-bottom:4px">'
      + '<label class="field-label" style="width:104px;margin:0;align-self:center">方法行</label>'
      + '<input class="input" data-pipe-stage="' + key + '" data-pipe-field="method_line" type="input" value="' + String(methodVal).replace(/"/g, '&quot;') + '" style="flex:1"></div>';
    html += '<div class="field-row" style="flex-wrap:wrap;margin-bottom:6px">'
      + '<label class="field-label">电荷 <input class="input" data-pipe-stage="' + key + '" data-pipe-field="charge" type="number" value="' + numVal('charge') + '" style="width:60px"></label>'
      + '<label class="field-label">自旋 <input class="input" data-pipe-stage="' + key + '" data-pipe-field="multiplicity" type="number" value="' + numVal('multiplicity') + '" style="width:60px"></label>'
      + '<label class="field-label">Maxcore <input class="input" data-pipe-stage="' + key + '" data-pipe-field="maxcore_mb" type="number" value="' + numVal('maxcore_mb') + '" style="width:90px"></label>'
      + '<label class="field-label">nprocs <input class="input" data-pipe-stage="' + key + '" data-pipe-field="nprocs" type="number" value="' + numVal('nprocs') + '" style="width:60px"></label>'
      + '</div>';
    html += '</div>';

    // --- TDDFT advanced area (S1 / SOC / T1 only) ---
    var tddft = [];
    if (key === 's1' || key === 'soc' || key === 't1') tddft.push(['nroots', 'nroots', 'number']);
    if (key === 's1' || key === 't1') {
      tddft.push(['iroot', 'iroot', 'number']);
      tddft.push(['irootmult', 'irootmult', 'input']);
    }
    if (key === 'soc') tddft.push(['printlevel', 'printlevel', 'number']);
    if (tddft.length) {
      html += '<div class="pipe-advanced"><div class="pipe-advanced-title">TDDFT 高级参数</div>';
      tddft.forEach(function (row) {
        var field = row[0], label = row[1], type = row[2];
        html += '<div class="field-row" style="margin-bottom:4px"><label class="field-label" style="width:104px;margin:0;align-self:center">' + label + '</label>'
          + '<input class="input" data-pipe-stage="' + key + '" data-pipe-field="' + field + '" type="' + type + '" value="' + String(numVal(field)).replace(/"/g, '&quot;') + '" style="flex:1"></div>';
      });
      if (key === 'soc') {
        html += '<label class="field-label" style="margin:4px 0"><input type="checkbox" data-pipe-stage="soc" data-pipe-field="dosoc" ' + (v.dosoc !== false ? 'checked' : '') + '> dosoc</label>'
          + '<label class="field-label" style="margin:0 12px 4px 0"><input type="checkbox" data-pipe-stage="soc" data-pipe-field="tda" ' + (v.tda ? 'checked' : '') + '> TDA</label>';
      }
      html += '</div>';
    }
    return html + '</div>';
  }

  // v1.72: helper-based method-line rebuilding removed entirely. The typed
  // method-line input is now the single source of truth for every stage.

  async function loadPipelineConfig() {
    // Load version-aware method presets once (same source as the static pages).
    if (!pipeState.presets) {
      var pr = await api('molgen_presets');
      if (pr && pr.success) pipeState.presets = pr;
    }
    var r = await api('pipeline_config');
    if (!r.success) return;
    if (!$('pipeSourceRoot').value && r.source_root) $('pipeSourceRoot').value = r.source_root;
    if ($('pipeConcurrency') && !$('pipeConcurrency').value) $('pipeConcurrency').value = r.concurrency || 7;
    setPipeMode(r.mode);
    var host = $('pipeStageEdit');
    if (!host) return;
    var html = '';
    PIPE_ORDER.forEach(function (key) {
      html += pipeStageFields(key, (r.stages || {})[key], (r.defaults || {})[key]);
    });
    host.innerHTML = html;
    applyPipeModeUI(false);
  }

  async function previewPipeline() {
    var root = $('pipeSourceRoot').value.trim();
    if (!root) { toast('请先选择优化基态根目录', 'error'); return; }
    var r = await api('pipeline_preview', { source_root: root, targets: {}, mode: pipeMode() });
    if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
    var stageMap = r.stages || {};
    var reasonMap = r.reasons || {};
    var keys = activeStages();
    var rows = (r.molecules || []).slice(0, 12).map(function (name) {
      var states = stageMap[name] || {};
      var reasons = reasonMap[name] || {};
      var marks = keys.map(function (k) {
        var mark = states[k] === 'done' ? '✓' : '·';
        var tip = states[k] === 'done' ? PIPE_LABELS[k] + '：已完成' : (reasons[k] || '待计算');
        return '<span title="' + esc(tip) + '">' + mark + '</span>';
      }).join('');
      return '<div>' + esc(name) + ' <b>' + marks + '</b></div>';
    }).join('');
    $('pipePreviewSummary').innerHTML =
      '扫描到 ' + r.count + ' 个分子（✓=已完成，·=待计算）' +
      (rows ? '<br>' + rows : '') +
      ((r.count > 12) ? '<div>… 其余 ' + (r.count - 12) + ' 个省略</div>' : '');
  }

  async function savePipelineStages() {
    var stages = {};
    document.querySelectorAll('[data-pipe-stage]').forEach(function (el) {
      var key = el.getAttribute('data-pipe-stage');
      var field = el.getAttribute('data-pipe-field');
      var value = el.type === 'checkbox' ? el.checked : el.value;
      if (el.type === 'number') value = parseFloat(value);
      stages[key] = stages[key] || {};
      stages[key][field] = value;
    });
    // Save defaults in config via a no-op start is not desirable; persist via pipeline_config read-back.
    var r = await api('save_pipeline_stages', { stages: stages });
    toast(r.success ? activeStages().length + ' 个阶段参数已保存为默认' : (r.error || '保存失败'), r.success ? 'success' : 'error');
  }

  function pipeAppendLines(box, rows) {
    if (!rows || !rows.length) return;
    if (box.querySelector('.log-empty')) box.innerHTML = '';
    var auto = $('pipeAutoScroll');
    var stick = !auto || auto.checked;
    rows.forEach(function (row) {
      var div = document.createElement('div');
      div.className = 'log-line log-' + (row.level || 'info');
      div.innerHTML = '<span class="log-time">[' + esc(row.time || '') + ']</span> ' + esc(row.text || '');
      box.appendChild(div);
    });
    if (stick) box.scrollTop = box.scrollHeight;
  }

  function renderPipeSlots(slots) {
    var host = $('pipeSlots');
    if (!host) return;
    if (!slots || !slots.length) { host.innerHTML = ''; return; }
    host.innerHTML = slots.map(function (s) {
      var status = s.status || 'idle';
      var label = status === 'running' ? '运行中' : (status === 'done' ? '完成' : (status === 'failed' ? '失败' : '空闲'));
      return '<div class="pipe-slot ' + status + '" data-mol="' + esc(s.molecule || '') + '">' +
        '<div class="slot-head"><span>槽位 ' + s.slot + '</span><span>' + label + '</span></div>' +
        '<div class="slot-mol">' + esc(s.molecule || '—') + '</div>' +
        '<div class="slot-stage">' + esc(s.stage || '') + '</div></div>';
    }).join('');
    host.querySelectorAll('.pipe-slot').forEach(function (el) {
      var mol = el.getAttribute('data-mol');
      if (mol && mol !== '—') {
        el.style.cursor = 'pointer';
        el.addEventListener('click', function () { pipeState.focus = mol; renderPipeline(pipeState.lastStatus); });
      }
    });
  }

  function renderTimeline(stageStates, stageTimes, focusStage, keys) {
    var host = $('pipeTimeline');
    if (!host) return;
    keys = keys || activeStages();
    var activeKey = null;
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      if (focusStage && (focusStage.indexOf(PIPE_LABELS[key]) >= 0 || focusStage.indexOf(key) >= 0)) {
        activeKey = key; break;
      }
    }
    host.innerHTML = keys.map(function (key, i) {
      var state = (stageStates || {})[key];
      var cls = state === 'done' ? 'done' : (key === activeKey ? 'active' : '');
      var secs = (stageTimes || {})[key];
      var time = secs != null ? (secs >= 60 ? (secs / 60).toFixed(1) + ' min' : Math.round(secs) + ' s') : '';
      return '<div class="tl-stage ' + cls + '">' +
        '<div class="tl-dot">' + (state === 'done' ? '✓' : (i + 1)) + '</div>' +
        '<div class="tl-name">' + PIPE_LABELS[key] + '</div>' +
        '<div class="tl-time">' + (time || '&nbsp;') + '</div></div>';
    }).join('');
  }

  function renderTaskGrid(r, keys) {
    var host = $('pipeTaskGrid');
    if (!host) return;
    keys = keys || activeStages();
    var molecules = r.molecules || {};
    var names = Object.keys(molecules);
    if (!names.length) { host.innerHTML = '<div class="task-tile">尚未扫描分子。</div>'; return; }
    host.innerHTML = names.map(function (name) {
      var entry = molecules[name] || {};
      var stages = entry.stages || {};
      var done = keys.filter(function (k) { return stages[k] === 'done'; }).length;
      var pct = Math.round(100 * done / keys.length);
      var reasons = entry.reasons || {};
      var marks = keys.map(function (k) {
        var mark = stages[k] === 'done' ? '✓' : '·';
        var tip = stages[k] === 'done' ? '已完成' : (reasons[k] || '待计算');
        return '<span title="' + esc(tip) + '">' + mark + '</span>';
      }).join('');
      return '<div class="task-tile"><strong>' + esc(name) + '</strong>' +
        '状态：' + esc(entry.status || 'pending') + ' · ' + done + '/' + keys.length + ' 阶段' +
        '<div class="task-stages">' + marks + '</div>' +
        '<div class="task-bar"><div style="width:' + pct + '%"></div></div></div>';
    }).join('');
  }

  function renderSpark(svgId, values, color) {
    var svg = $(svgId);
    if (!svg || !values || !values.length) return;
    var w = 300, h = 90, n = values.length;
    var pts = values.map(function (v, i) {
      var x = n === 1 ? 0 : (i / (n - 1)) * w;
      var y = h - (Math.max(0, Math.min(100, v)) / 100) * h;
      return x.toFixed(1) + ',' + y.toFixed(1);
    }).join(' ');
    var area = '0,' + h + ' ' + pts + ' ' + w + ',' + h;
    svg.innerHTML =
      '<defs><linearGradient id="grad-' + svgId + '" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="' + color + '" stop-opacity="0.35"/>' +
      '<stop offset="100%" stop-color="' + color + '" stop-opacity="0.02"/></linearGradient></defs>' +
      '<path d="M' + area.replace(/ /g, ' L') + ' Z" fill="url(#grad-' + svgId + ')"/>' +
      '<polyline points="' + pts + '" fill="none" stroke="' + color + '" stroke-width="2" vector-effect="non-scaling-stroke"/>';
  }

  function renderMetrics(m) {
    if (!m || !m.success) return;
    var cpu = m.cpu || {}, mem = m.memory || {}, gpu = m.gpu || {};
    var cpuTxt = cpu.percent != null ? Math.round(cpu.percent) + '%' : '—';
    var memTxt = mem.percent != null ? Math.round(mem.percent) + '%' : '—';
    var gpuTxt = gpu.available && gpu.percent != null ? Math.round(gpu.percent) + '%' : '—';
    $('resCpu').textContent = $('stripCpu').textContent = cpuTxt;
    $('resMem').textContent = $('stripMem').textContent = memTxt;
    $('resGpu').textContent = $('stripGpu').textContent = gpuTxt;
    $('resCpuSub').textContent = (cpu.cores || '—') + ' 核';
    $('resMemSub').textContent = (mem.used_gb != null ? mem.used_gb + ' / ' + mem.total_gb + ' GB' : '—');
    $('stripCpuSub').textContent = (cpu.cores || '—') + ' 核';
    $('stripMemSub').textContent = (mem.used_gb != null ? mem.used_gb + ' / ' + mem.total_gb + ' GB' : '—');
    $('stripGpuSub').textContent = gpu.available ? (gpu.used_mb + ' / ' + gpu.total_mb + ' MB') : '不可用';
    $('resGpuSub').textContent = gpu.available ? (gpu.name || '') : '未检测到 NVIDIA GPU';
    $('resTime').textContent = m.time || '';
    if (cpu.percent != null) pipeState.cpuHistory.push(cpu.percent);
    if (mem.percent != null) pipeState.memHistory.push(mem.percent);
    if (pipeState.cpuHistory.length > 40) pipeState.cpuHistory.shift();
    if (pipeState.memHistory.length > 40) pipeState.memHistory.shift();
    renderSpark('chartCpu', pipeState.cpuHistory, '#38B6FF');
    renderSpark('chartMem', pipeState.memHistory, '#43D18C');
    renderSpark('chartCpuMini', pipeState.cpuHistory, '#38B6FF');
    renderSpark('chartMemMini', pipeState.memHistory, '#43D18C');
  }

  async function pollMetrics() {
    try { renderMetrics(await api('system_metrics')); } catch (e) { console.warn('metrics', e); }
  }

  function renderPipeline(r) {
    if (!r) return;
    pipeState.lastStatus = r;
    var running = !!r.running;
    if (running) setPipeMode(r.stage_mode || 'six');
    applyPipeModeUI(running);
    var keys = running && r.active_stages && r.active_stages.length
      ? r.active_stages : activeStages();
    var statusText = running ? '运行中' : (r.done ? '已完成' : '空闲');
    $('pipeBadge').textContent = statusText;
    $('pipeBadge').className = 'tech-pill pill-' + (running ? 'running' : (r.done ? 'finished' : 'idle'));
    $('pipeCounts').textContent = (r.done || 0) + ' / ' + (r.failed || 0) + ' / ' + (r.skipped || 0);
    var pct = r.progress || 0;
    $('pipePercent').textContent = Math.round(pct) + '%';
    $('pipeRing').style.strokeDashoffset = String(326.7 * (1 - pct / 100));
    $('pipeBar').style.width = pct + '%';
    var focus = pipeState.focus || r.focus_molecule || '';
    $('pipeFocus').textContent = focus || '—';
    var stage = focus === r.focus_molecule ? (r.focus_stage || '') : '';
    $('pipeFocusStage').textContent = stage || '—';
    var entry = (r.molecules || {})[focus] || {};
    var stageStates = entry.stages || {};
    var doneCount = keys.filter(function (k) { return stageStates[k] === 'done'; }).length;
    $('pipeStep').textContent = '第 ' + (Math.min(keys.length, doneCount + (stage ? 1 : 0))) + ' / ' + keys.length + ' 步';
    renderTimeline(stageStates, entry.times || {}, stage, keys);
    var eta = r.eta_seconds;
    $('pipeEta').textContent = eta != null
      ? (eta >= 60 ? '约 ' + Math.floor(eta / 60) + ' 分 ' + (eta % 60) + ' 秒' : '约 ' + eta + ' 秒')
      : (running ? '估算中' : '—');
    renderPipeSlots(r.slots);
    renderTaskGrid(r, keys);
    var logs = r.logs || [];
    if (logs.length < pipeState.lastLines) { $('pipeLog').innerHTML = ''; pipeState.lastLines = 0; }
    pipeAppendLines($('pipeLog'), logs.slice(pipeState.lastLines));
    pipeState.lastLines = logs.length;
    $('btnPipeStop').disabled = !running;
    $('btnPipeStart').disabled = running;
    if (!running && pipeState.timer) { clearInterval(pipeState.timer); pipeState.timer = null; }
  }

  async function pollPipeline() {
    var r = await api('pipeline_status');
    if (!r.success) return;
    renderPipeline(r);
  }

  // ---------- v1.31: final six-directory alignment (preview -> confirm) ----------
  var auditState = { token: '', root: '', open: false, removeCount: 0, mode: 'six' };

  function closeAuditModal() {
    auditState.open = false;
    auditState.token = '';
    if ($('auditModal')) $('auditModal').classList.add('hidden');
  }

  function renderAuditPreview(r) {
    var host = $('auditModalBody');
    if (!host) return;
    auditState.mode = r.mode || pipeMode();
    var html = '';
    var warn = '';
    if (r.mode_warning) warn += '<div class="audit-warn">⚠ ' + esc(r.mode_warning) + '</div>';
    if (r.reason) warn += '<div class="audit-warn">⛔ ' + esc(r.reason) + '</div>';
    html += warn;

    html += '<div class="audit-summary">'
      + '<div class="audit-stat"><b>' + (r.scope_count || (r.dirs || []).length) + '</b><span>检验目录</span></div>'
      + '<div class="audit-stat"><b>' + (r.common_count || 0) + '</b><span>所选目录共有分子</span></div>'
      + '<div class="audit-stat"><b style="color:' + (r.remove_count ? '#FF9A9A' : '#86efac') + '">' + (r.remove_count || 0) + '</b><span>将移除分子</span></div>'
      + '</div>';

    html += '<table class="audit-table"><thead><tr><th>阶段目录</th><th>分子数</th><th>路径</th></tr></thead><tbody>';
    (r.dirs || []).forEach(function (d) {
      var scope = d.in_scope === false
        ? ' <span style="color:#9CA3AF">（本次不检验，不改动）</span>' : '';
      html += '<tr><td>' + esc(d.label || d.stage) + (d.exists ? '' : ' <span style="color:#FF9A9A">（目录不存在）</span>') + scope + '</td>'
        + '<td>' + (d.count || 0) + '</td>'
        + '<td class="path">' + esc(d.path) + '</td></tr>';
    });
    html += '</tbody></table>';

    if (r.aligned) {
      html += '<div class="audit-ok">✔ 所选 ' + (r.scope_count || 6) + ' 个目录的分子已一一对应，无需移除任何文件夹。</div>';
    } else if ((r.remove || []).length) {
      html += '<div style="margin:4px 0 6px;font-weight:600;color:#FFD7A8">将从下列目录中整文件夹移除（移入回收站，可恢复）：</div>';
      html += '<div class="audit-remove-list">';
      (r.remove || []).forEach(function (item) {
        var labels = (item.stages || []).map(function (s) { return PIPE_LABELS[s] || s; }).join('、');
        html += '<div class="audit-remove-item">• ' + esc(item.name) + ' <small>（' + esc(labels) + '，共 ' + (item.stages || []).length + ' 个目录）</small></div>';
      });
      html += '</div>';
    } else {
      html += '<div class="audit-empty">没有可移除的分子。</div>';
    }
    host.innerHTML = html;

    var canApply = !!(r.success && r.safe && !r.aligned && (r.remove_count || 0) > 0);
    auditState.token = r.token || '';
    auditState.root = r.source_root || '';
    auditState.removeCount = r.remove_count || 0;
    if ($('auditBtnApply')) $('auditBtnApply').disabled = !canApply;
  }

  async function openAuditPreview() {
    var root = $('pipeSourceRoot') ? $('pipeSourceRoot').value.trim() : '';
    if (!root) { toast('请先选择优化基态根目录', 'error'); return; }
    var r = await api('directory_audit', {
      source_root: root,
      targets: {},
      mode: pipeMode()
    });
    if (!r || !r.success) { toast((r && r.error) || '检验失败', 'error'); return; }
    // v1.38: title and confirm text must follow the active stage mode.
    // Five-stage runs never touch the `freq` directory.
    var fiveMode = (r.mode || pipeMode()) === 'five';
    if ($('auditModalTitle')) {
      $('auditModalTitle').textContent = '最终检验 · ' + (fiveMode ? '五' : '六') + '目录一致性预览';
    }
    renderAuditPreview(r);
    auditState.open = true;
    if ($('auditModal')) $('auditModal').classList.remove('hidden');
  }

  async function confirmAuditApply() {
    if (!auditState.open || !auditState.token) return;
    var fiveMode = auditState.mode === 'five';
    if (!confirm('将把不一致分子在' + (fiveMode ? '五' : '六') + '个目录中的整个文件夹移入 Windows 回收站（可恢复）。\n'
      + '涉及 ' + (auditState.removeCount || 0) + ' 个分子；其余分子和目录不受影响。\n'
      + (fiveMode ? '前五阶段模式：振动目录不参与检验，不会被改动。\n' : '')
      + '确定执行对齐？')) return;
    var applyBtn = $('auditBtnApply');
    if (applyBtn) { applyBtn.disabled = true; applyBtn.textContent = '执行中…'; }
    var r = await api('directory_audit_apply', {
      source_root: auditState.root,
      targets: {},
      confirm: true,
      token: auditState.token,
      mode: auditState.mode
    });  // key order locked by test_v135
    if (applyBtn) { applyBtn.textContent = '确认对齐（移入回收站）'; }
    if (!r || !r.success) {
      toast((r && r.error) || '对齐失败', 'error');
      // State may have changed - refresh the preview so the user sees fresh data.
      await openAuditPreview();
      return;
    }
    toast(r.message || '目录已对齐', 'success');
    closeAuditModal();
  }

  function initPipeline() {
    if (pipeState.initialized) return;
    pipeState.initialized = true;
    applyPipeModeUI(false);
    loadPipelineConfig();
    ['pipeModeSix', 'pipeModeFive'].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener('change', async function () {
        applyPipeModeUI(false);
        var r = await api('save_pipeline_mode', { mode: pipeMode() });
        if (!r || !r.success) toast((r && r.error) || '模式保存失败', 'error');
        if ($('pipeSourceRoot') && $('pipeSourceRoot').value.trim()) previewPipeline();
      });
    });
    $('btnPipePickSource').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r && r.success) $('pipeSourceRoot').value = r.path;
      else showPickError(r);
    });
    $('btnPipePreview').addEventListener('click', previewPipeline);
    $('btnPipeAudit').addEventListener('click', openAuditPreview);
    if ($('auditModalClose')) $('auditModalClose').addEventListener('click', closeAuditModal);
    if ($('auditBtnCancel')) $('auditBtnCancel').addEventListener('click', closeAuditModal);
    if ($('auditBtnApply')) $('auditBtnApply').addEventListener('click', confirmAuditApply);
    if ($('auditModal')) $('auditModal').addEventListener('click', function (e) {
      if (e.target === $('auditModal')) closeAuditModal();
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && auditState.open) closeAuditModal();
    });
    $('btnPipeSaveStages').addEventListener('click', savePipelineStages);
    $('btnPipeOpenTarget').addEventListener('click', async function () {
      var root = $('pipeSourceRoot').value.trim();
      if (!root) { toast('请先选择优化基态根目录', 'error'); return; }
      await api('open_folder_path', { path: root });
    });
    $('btnPipeStart').addEventListener('click', async function () {
      var root = $('pipeSourceRoot').value.trim();
      if (!root) { toast('请先选择优化基态根目录', 'error'); return; }
      var keys = activeStages();
      var chain = keys.map(function (k) { return PIPE_LABELS[k]; }).join(' → ');
      if (!confirm('将按 ' + chain + ' 依次计算。\n已算完的阶段会自动跳过；任一步失败会把该分子所选 ' + keys.length + ' 个阶段文件夹直接移入回收站（可恢复），不再额外留存记录文件。确定开始？')) return;
      var stages = {};
      document.querySelectorAll('[data-pipe-stage]').forEach(function (el) {
        var key = el.getAttribute('data-pipe-stage');
        var field = el.getAttribute('data-pipe-field');
        var value = el.type === 'checkbox' ? el.checked : el.value;
        if (el.type === 'number') value = parseFloat(value);
        stages[key] = stages[key] || {};
        stages[key][field] = value;
      });
      var r = await api('pipeline_start', {
        source_root: root,
        targets: {},
        concurrency: parseInt($('pipeConcurrency').value, 10) || 7,
        stages: stages,
        resume: $('pipeResume').checked,
        mode: pipeMode()
      });
      if (!r.success) { toast(r.error || '启动失败', 'error'); return; }
      toast('一键流水（' + keys.length + ' 阶段）已启动：' + r.queued + ' 个分子 / ' + r.slots + ' 槽位', 'success');
      $('pipeLog').innerHTML = '';
      pipeState.lastLines = 0;
      if (pipeState.timer) clearInterval(pipeState.timer);
      pipeState.timer = setInterval(pollPipeline, 700);
      pollPipeline();
    });
    $('btnPipeStop').addEventListener('click', async function () {
      if (!confirm('停止后当前阶段结束即不再启动新分子，确定停止？')) return;
      var r = await api('pipeline_stop');
      toast(r.success ? '已发送停止命令' : (r.error || '停止失败'), r.success ? 'success' : 'error');
    });
    $('btnPipeReset').addEventListener('click', async function () {
      if (!confirm('清除断点进度后，下次点一键开始会从头重跑所有分子。确定？')) return;
      var r = await api('pipeline_reset');
      toast(r.success ? '进度已清除' : (r.error || '清除失败'), r.success ? 'success' : 'error');
    });
    $('btnPipeClearLog').addEventListener('click', function () { $('pipeLog').innerHTML = ''; });
    $('btnPipeDownloadLog').addEventListener('click', function () {
      var text = $('pipeLog').innerText || '';
      if (!text.trim()) { toast('暂无日志可下载', 'error'); return; }
      var blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
      var a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'pipeline_log_' + new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19) + '.txt';
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
      toast('日志已下载', 'success');
    });
    document.querySelectorAll('.log-tab').forEach(function (tab) {
      tab.addEventListener('click', function () {
        document.querySelectorAll('.log-tab').forEach(function (t) { t.classList.remove('active'); });
        tab.classList.add('active');
        var which = tab.getAttribute('data-tab') || 'log';
        $('paneLog').classList.toggle('hidden', which !== 'log');
        $('paneTasks').classList.toggle('hidden', which !== 'tasks');
        $('paneResources').classList.toggle('hidden', which !== 'resources');
      });
    });
    pollMetrics();
    if (pipeState.metricTimer) clearInterval(pipeState.metricTimer);
    pipeState.metricTimer = setInterval(pollMetrics, 2000);
    pollPipeline();  // initialize timeline / ring / focus even before a run starts
  }

  // ---------- Oxygen adsorption workflow (v1.58) ----------
  var adsState = { timer: null, started: false };

  function adsRoot() { return $('adsRoot') ? $('adsRoot').value.trim() : ''; }

  function adsStatusLabel(value) {
    var map = {
      pending: '待运行', running: '运行中', done: '完成',
      skipped: '已跳过', failed: '失败'
    };
    return map[value] || value || '待运行';
  }

  function adsStatusColor(value) {
    if (value === 'done') return '#7fd455';
    if (value === 'failed') return '#fca5a5';
    if (value === 'running') return '#7ab8ff';
    if (value === 'skipped') return '#ffb86b';
    return 'var(--color-text-muted)';
  }

  function adsFmt(value, digits) {
    if (value === null || value === undefined || value === '') return '—';
    var n = Number(value);
    if (!isFinite(n)) return String(value);
    return n.toFixed(digits === undefined ? 6 : digits);
  }

  function adsRenderScan(scan) {
    if (!scan || !$('adsScanSummary')) return;
    if (!scan.success) { $('adsScanSummary').textContent = scan.error || '扫描失败'; return; }
    var parts = [];
    (scan.systems || []).forEach(function (m) {
      parts.push(m.name + '：优化' + (m.opt_done ? '完成' : '待算') +
        ' / 单点' + (m.sp_done ? '完成' : '待算') +
        ' / BMP' + (m.bmp_exists ? '已有' : '无'));
    });
    $('adsScanSummary').textContent = parts.join('；');
  }

  function adsRenderStatus(r) {
    if (!r) return;
    var systems = r.systems || [];
    var done = Number(r.done || 0), failed = Number(r.failed || 0);
    var current = r.current || '';
    var running = !!r.running;
    if ($('adsStatus')) {
      $('adsStatus').textContent = running
        ? ('正在运行：' + (current || '准备中'))
        : (r.error ? ('异常：' + r.error) : (done ? '上一次流程已结束' : '尚未运行'));
      $('adsStatus').style.color = running ? '#7fd455' : (r.error ? '#fca5a5' : 'var(--color-text-muted)');
    }
    if ($('adsProgress')) $('adsProgress').textContent = '进度：完成 ' + done + ' / ' + (r.total || 3) + (failed ? '，失败 ' + failed : '');
    if ($('adsProgressBar')) {
      var finished = done + failed;
      $('adsProgressBar').style.width = Math.min(100, Math.round(100 * finished / Math.max(1, r.total || 3))) + '%';
    }
    if ($('adsCurrent')) $('adsCurrent').textContent = '当前体系：' + (current || '—');
    if ($('btnAdsStart')) $('btnAdsStart').disabled = running;
    if ($('btnAdsStop')) $('btnAdsStop').disabled = !running;
    if ($('btnAdsOpenExcel')) $('btnAdsOpenExcel').disabled = !(r.excel && r.excel_status === 'done');

    if ($('adsResultBody')) {
      $('adsResultBody').innerHTML = systems.length ? systems.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td>'
          + '<td style="color:' + adsStatusColor(m.opt) + '">' + adsStatusLabel(m.opt) + '</td>'
          + '<td style="color:' + adsStatusColor(m.sp) + '">' + adsStatusLabel(m.sp) + '</td>'
          + '<td style="font-size:11px">' + adsFmt(m.energy) + '</td>'
          + '<td style="color:' + adsStatusColor(m.draw) + '">' + adsStatusLabel(m.draw) + '</td>'
          + '<td style="font-size:11px">' + esc(m.reason || '') + '</td></tr>';
      }).join('') : '<tr><td colspan="6" style="color:var(--color-text-muted)">尚未运行</td></tr>';
    }

    var eads = r.eads || {};
    if ($('adsEnergyBody')) {
      $('adsEnergyBody').innerHTML = systems.length ? (systems.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td><td>' + adsFmt(m.energy) +
          '</td><td>—</td><td>—</td><td>—</td></tr>';
      }).join('') + '<tr><td><b>吸附能</b></td><td>—</td><td>' + adsFmt(eads.hartree) +
          '</td><td>' + adsFmt(eads.ev) + '</td><td>' + adsFmt(eads.kcal) + '</td></tr>') :
        '<tr><td colspan="5" style="color:var(--color-text-muted)">计算后显示</td></tr>';
    }
    if ($('adsEadsStatus')) {
      $('adsEadsStatus').textContent = (r.excel_status === 'done')
        ? ('Excel：' + (r.excel || ''))
        : (r.excel_status === 'failed' ? 'Excel 写入失败，请检查根目录权限' : '—');
    }
  }

  async function refreshAdsStatus() {
    var r = await api('adsorption_status');
    adsRenderStatus(r);
    return r;
  }

  async function loadAdsConfig() {
    // key order locked to adsorption_config(root)
    var r = await api('adsorption_config', { root: adsRoot() });
    if (!r || !r.success) {
      if ($('adsStatus')) $('adsStatus').textContent = '配置读取失败';
      return;
    }
    if ($('adsRoot') && !$('adsRoot').value) $('adsRoot').value = r.root || '';
    if ($('adsOverwrite')) $('adsOverwrite').checked = !!r.overwrite;
    if ($('adsStatus')) {
      var ready = r.orca_available && r.converter_available && r.multiwfn_available && r.vmd_available;
      $('adsStatus').textContent = ready
        ? ('内置工具就绪 · ORCA/Multiwfn/VMD · ' + r.nprocs + ' 核 · ' + r.maxcore + ' MB')
        : ('工具未就绪：ORCA' + (r.orca_available ? '✓' : '×') +
           ' / orca_2mkl' + (r.converter_available ? '✓' : '×') +
           ' / Multiwfn' + (r.multiwfn_available ? '✓' : '×') +
           ' / VMD' + (r.vmd_available ? '✓' : '×'));
      $('adsStatus').style.color = ready ? '#7fd455' : '#ffb86b';
    }
    adsRenderScan(r.scan);
    await refreshAdsStatus();
  }

  // ---------- Electrostatic potential BMP (v1.60) ----------
  var espState = { initialized: false, molecules: [] };

  function espSize(bytes) {
    if (!bytes) return '—';
    return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + ' MB' : Math.round(bytes / 1024) + ' KB';
  }

  function espRenderRows(rows) {
    if (!$('espResultBody')) return;
    var list = rows || [];
    if (!list.length) {
      $('espResultBody').innerHTML = '<tr><td colspan="6" style="color:var(--color-text-muted)">扫描后显示结果</td></tr>';
      return;
    }
    $('espResultBody').innerHTML = list.map(function (m, i) {
      var checked = espState.molecules.indexOf(m.name) >= 0 ? ' checked' : '';
      var st = m.status || (m.bmp_exists ? 'skipped' : 'idle');
      var stText = { done: '已生成', skipped: '已存在（跳过）', failed: '失败', idle: '待生成' }[st] || st;
      var stColor = st === 'done' ? '#7fd455' : (st === 'failed' ? '#ff6b6b' : 'var(--color-text-muted)');
      var view = m.thin_axis ? ('薄轴' + esc(m.thin_axis) + ' / X' + esc(m.rotate_x || '0')) : '—';
      return '<tr>' +
        '<td><input type="checkbox" class="esp-pick" data-idx="' + i + '"' + checked + '></td>' +
        '<td>' + esc(m.name) + '</td>' +
        '<td style="color:' + stColor + '">' + esc(stText) + '</td>' +
        '<td>' + espSize(m.size) + '</td>' +
        '<td>' + view + '</td>' +
        '<td style="font-size:11px">' + esc(m.reason || '') + '</td>' +
        '</tr>';
    }).join('');
    document.querySelectorAll('.esp-pick').forEach(function (cb) {
      cb.addEventListener('change', function () {
        var idx = parseInt(this.dataset.idx, 10);
        var row = espState.rows[idx];
        if (!row) return;
        var name = row.name;
        var at = espState.molecules.indexOf(name);
        if (this.checked && at < 0) espState.molecules.push(name);
        if (!this.checked && at >= 0) espState.molecules.splice(at, 1);
      });
    });
  }

  async function loadEspConfig() {
    // key order locked to esp_config(source_root, output_root)
    var r = await api('esp_config', { source_root: '', output_root: '' });
    if (!r.success) return;
    if ($('espSrcRoot')) $('espSrcRoot').value = r.source_root || '';
    if ($('espOutRoot')) $('espOutRoot').value = r.output_root || '';
    if ($('espOneOutRoot')) $('espOneOutRoot').value = r.output_root || '';
    if ($('espOverwrite')) $('espOverwrite').checked = !!r.overwrite;
    if ($('espOneOverwrite')) $('espOneOverwrite').checked = !!r.overwrite;
    var pos = r.pos_color || '', neg = r.neg_color || '';
    if ($('espPosColor')) $('espPosColor').value = pos;
    if ($('espNegColor')) $('espNegColor').value = neg;
    if ($('espOnePosColor')) $('espOnePosColor').value = pos;
    if ($('espOneNegColor')) $('espOneNegColor').value = neg;
    if ($('espStatus')) {
      $('espStatus').textContent = 'Multiwfn ' + (r.multiwfn ? '✓' : '×') +
        ' / VMD ' + (r.vmd ? '✓' : '×') + ' / Tachyon ' + (r.tachyon ? '✓' : '×') +
        (r.available ? '（内置就绪）' : (r.hint ? ' · ' + r.hint : ''));
      $('espStatus').style.color = r.available ? '#7fd455' : '#ffb86b';
    }
  }

  async function refreshEspLast() {
    var r = await api('esp_last');
    var rows = r.results || [];
    if (r.mode === 'single' && rows.length) {
      var m = rows[0];
      if ($('espOneResult')) {
        $('espOneResult').innerHTML = m.status === 'done'
          ? '<span style="color:#7fd455">已生成：</span>' + esc(m.bmp)
          : '<span style="color:#ff6b6b">失败：</span>' + esc(m.reason || '未知原因');
      }
      return;
    }
    if (rows.length) espRenderRows(rows);
  }

  function initEsp() {
    if (!$('espResultBody')) return;
    // v1.62: bind every button exactly once. Without this guard, repeated
    // page visits stacked click listeners (one file dialog per listener).
    if (espState.initialized) return;
    espState.initialized = true;
    loadEspConfig();
    refreshEspLast();
    // v1.64: single-page and batch colour boxes share one setting.
    bindColorSync('espOnePosColor', 'espPosColor');
    bindColorSync('espOneNegColor', 'espNegColor');

    // --- single mode ---
    if ($('btnEspPickFch')) $('btnEspPickFch').addEventListener('click', async function () {
      var r = await api('choose_fch');
      if (r.success && r.path) { $('espOneFch').value = r.path; }
      else showPickError(r);
    });
    if ($('btnEspOnePickOut')) $('btnEspOnePickOut').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('espOneOutRoot').value = r.path; }
      else showPickError(r);
    });
    if ($('btnEspOneGenerate')) $('btnEspOneGenerate').addEventListener('click', async function () {
      var fch = $('espOneFch').value.trim();
      if (!fch) { toast('请先选择一个 .fch 文件', 'error'); return; }
      $('btnEspOneGenerate').disabled = true;
      $('espOneStatus').textContent = '正在生成静电势图（Multiwfn → VMD → Tachyon，约需 3 分钟）…';
      $('espOneResult').textContent = '处理中…';
      try {
        // v1.64: persist current colours first so a direct "generate"
        // (without pressing Save) still uses the just-typed hex values.
        await api('vmd_save_colors', saveColorArgs());
        // key order locked to esp_generate_one(fch_path, output_root, overwrite, timeout)
        var r = await api('esp_generate_one', {
          fch_path: fch,
          output_root: $('espOneOutRoot').value.trim(),
          overwrite: !!($('espOneOverwrite') && $('espOneOverwrite').checked),
          timeout: 300
        });
        var m = (r.results && r.results[0]) || {};
        if (m.status === 'done') {
          $('espOneStatus').textContent = '完成';
          $('espOneResult').innerHTML = '<span style="color:#7fd455">已生成：</span>' + esc(m.bmp);
          toast('静电势图已生成', 'success');
        } else if (m.status === 'skipped') {
          $('espOneStatus').textContent = '已存在，跳过';
          $('espOneResult').innerHTML = '<span style="color:var(--color-text-muted)">已存在：</span>' + esc(m.bmp) + '（勾选覆盖可重跑）';
        } else {
          $('espOneStatus').textContent = '失败';
          $('espOneResult').innerHTML = '<span style="color:#ff6b6b">失败：</span>' + esc(m.reason || r.error || '未知原因');
          toast('生成失败：' + (m.reason || r.error || '未知原因'), 'error');
        }
      } finally { $('btnEspOneGenerate').disabled = false; }
    });

    // --- batch mode ---
    if ($('btnEspPickSrc')) $('btnEspPickSrc').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('espSrcRoot').value = r.path; }
      else showPickError(r);
    });
    if ($('btnEspPickOut')) $('btnEspPickOut').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('espOutRoot').value = r.path; }
      else showPickError(r);
    });
    if ($('btnEspSaveCfg')) $('btnEspSaveCfg').addEventListener('click', async function () {
      // key order locked to esp_save_config(source_root, output_root, overwrite)
      var r = await api('esp_save_config', {
        source_root: $('espSrcRoot').value.trim(),
        output_root: $('espOutRoot').value.trim(),
        overwrite: !!($('espOverwrite') && $('espOverwrite').checked)
      });
      // v1.63: saving here also persists the six hex colours so the ESP
      // page's own colour fields take effect without visiting the VMD page.
      var c = await api('vmd_save_colors', saveColorArgs());
      toast((r.success && c.success) ? '设置与颜色已保存' : (r.error || c.error || '保存失败'),
            (r.success && c.success) ? 'success' : 'error');
    });
    if ($('btnEspScan')) $('btnEspScan').addEventListener('click', async function () {
      // key order locked to esp_scan(source_root, output_root)
      var r = await api('esp_scan', {
        source_root: $('espSrcRoot').value.trim(),
        output_root: $('espOutRoot').value.trim()
      });
      if (!r.success) { toast(r.error || '扫描失败', 'error'); return; }
      espState.rows = r.molecules || [];
      espState.molecules = espState.rows.map(function (m) { return m.name; });
      espRenderRows(espState.rows);
      var msg = '找到 ' + r.count + ' 个含 .fch 的分子';
      if (r.existing) msg += '，' + r.existing + ' 张 BMP 已存在（默认跳过）';
      if (r.skipped && r.skipped.length) msg += '，' + r.skipped.length + ' 个缺文件已跳过';
      $('espScanSummary').textContent = msg;
      toast('扫描完成', 'success');
    });
    if ($('btnEspGenerate')) $('btnEspGenerate').addEventListener('click', async function () {
      var names = espState.molecules.slice();
      if (!names.length) { toast('请先扫描并勾选分子', 'error'); return; }
      $('btnEspGenerate').disabled = true;
      $('espConvertStatus').textContent = '正在批量生成 ESP 图（每分子约 3 分钟，请耐心等待）…';
      try {
        // v1.64: persist current colours before the batch (same as single).
        await api('vmd_save_colors', saveColorArgs());
        // key order locked to esp_generate(source_root, output_root, names,
        //   overwrite, concurrency, timeout)
        var r = await api('esp_generate', {
          source_root: $('espSrcRoot').value.trim(),
          output_root: $('espOutRoot').value.trim(),
          names: names,
          overwrite: !!($('espOverwrite') && $('espOverwrite').checked),
          concurrency: 2,
          timeout: 300
        });
        if (!r.success && !r.total) { toast(r.error || '生成失败', 'error'); $('espConvertStatus').textContent = r.error || '生成失败'; return; }
        $('espConvertStatus').textContent = '共 ' + r.total + ' 个：成功 ' + r.done +
          ' / 跳过 ' + r.skipped + ' / 失败 ' + r.failed;
        toast('静电势批量生成完成：成功 ' + r.done + '，失败 ' + r.failed, r.failed ? 'error' : 'success');
        await refreshEspLast();
      } finally { $('btnEspGenerate').disabled = false; }
    });
    if ($('btnEspOpenOutput')) $('btnEspOpenOutput').addEventListener('click', async function () {
      // key order locked to esp_open_output(output_root)
      await api('esp_open_output', { output_root: $('espOutRoot').value.trim() });
    });
  }

  function initAdsorption() {
    if (!$('adsRoot')) return;
    loadAdsConfig();
    if (adsState.timer) clearInterval(adsState.timer);
    adsState.timer = setInterval(function () {
      var active = document.querySelector('.page.active');
      if (active && active.id === 'page-adsorption') refreshAdsStatus();
    }, 1000);

    if ($('btnAdsPickRoot')) $('btnAdsPickRoot').addEventListener('click', async function () {
      var r = await api('choose_folder');
      if (r.success && r.path) { $('adsRoot').value = r.path; loadAdsConfig(); }
      else showPickError(r);
    });
    if ($('btnAdsSaveConfig')) $('btnAdsSaveConfig').addEventListener('click', async function () {
      // key order locked to adsorption_save_config(root, overwrite)
      var r = await api('adsorption_save_config', {
        root: adsRoot(), overwrite: !!($('adsOverwrite') && $('adsOverwrite').checked)
      });
      toast(r.success ? '设置已保存' : (r.error || '保存失败'), r.success ? 'success' : 'error');
    });
    if ($('btnAdsScan')) $('btnAdsScan').addEventListener('click', async function () {
      // key order locked to adsorption_scan(root)
      var r = await api('adsorption_scan', { root: adsRoot() });
      adsRenderScan(r);
      toast(r.success ? '扫描完成' : (r.error || '扫描失败'), r.success ? 'success' : 'error');
    });
    if ($('btnAdsStart')) $('btnAdsStart').addEventListener('click', async function () {
      // key order locked to adsorption_start(root, overwrite)
      var r = await api('adsorption_start', {
        root: adsRoot(), overwrite: !!($('adsOverwrite') && $('adsOverwrite').checked)
      });
      toast(r.success ? '氧吸附流程已启动' : (r.error || '启动失败'), r.success ? 'success' : 'error');
      await refreshAdsStatus();
    });
    if ($('btnAdsStop')) $('btnAdsStop').addEventListener('click', async function () {
      var r = await api('adsorption_stop');
      toast(r.success ? '已发送停止命令' : (r.error || '停止失败'), r.success ? 'success' : 'error');
      await refreshAdsStatus();
    });
    if ($('btnAdsOpenExcel')) $('btnAdsOpenExcel').addEventListener('click', async function () {
      var r = await api('adsorption_open_excel');
      if (!r.success) toast(r.error || '打开失败', 'error');
    });
    if ($('btnAdsOpenRoot')) $('btnAdsOpenRoot').addEventListener('click', async function () {
      var r = await api('open_folder_path', { path: adsRoot() });
      if (!r.success) toast(r.error || '打开失败', 'error');
    });
  }

  // ---------- Init ----------
  function onReady() {
    loadSettings(); loadStageParams(); refreshHome();
    // v1.38: sync the home card to the persisted stage mode at startup;
    // applyPipeModeUI() otherwise only runs after the pipeline page is opened.
    api('pipeline_config').then(function (r) {
      if (r && r.success) setHomeStageDesc(r.mode === 'five');
    });
    if (!window._homeTimer) {
      window._homeTimer = setInterval(function () {
        var active = document.querySelector('.page.active');
        if (active && active.id === 'page-home') refreshHome();
      }, 2000);
    }
  }
  if (window.pywebview) window.addEventListener('pywebviewready', onReady);
  else window.addEventListener('DOMContentLoaded', onReady);
  setTimeout(onReady, 300);
})();
