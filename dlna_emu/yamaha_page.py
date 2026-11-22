"""Страница «Yamaha / YXC» веб-панели (аналог страницы Onkyo / eISCP).

Команды уходят на /yamaha/cmd (webui сопоставляет его с /onkyo/cmd — менеджер выбирается по
remote_control.brand), состояние читается с /api/yamaha/live.
"""

from __future__ import annotations

import html
import json

_JS = r"""
<script>
(function () {
  var S = __INIT__, touched = {}, pending = 0;
  function $(id) { return document.getElementById(id); }
  function touch(k) { touched[k] = Date.now(); }
  function fresh(k) { return !(touched[k] && Date.now() - touched[k] < 2500); }
  function txt(id, v) { var e = $(id); if (e && e.textContent !== v) e.textContent = v; }
  function esc(t) { return String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
  function fill(id, items, cur) {
    var e = $(id); if (!e) return;
    var sig = (items || []).map(function (i) { return i.id; }).join('|');
    if (e.getAttribute('data-sig') !== sig) {
      e.innerHTML = (items || []).map(function (i) {
        return '<option value="' + esc(i.id) + '">' + esc(i.text || i.id) + '</option>';
      }).join('');
      e.setAttribute('data-sig', sig);
    }
    if (cur !== null && cur !== undefined && fresh(id) && document.activeElement !== e) e.value = cur;
  }
  function seg(id, v) {
    var e = $(id); if (!e) return;
    var row = e.closest ? e.closest('.okrow') : e.parentNode.parentNode;
    if (row && row.style) row.style.display = (v === null || v === undefined) ? 'none' : '';
    var b = e.querySelectorAll('button');
    for (var i = 0; i < b.length; i++)
      b[i].classList.toggle('on', v !== null && v !== undefined && b[i].getAttribute('data-v') === (v ? '1' : '0'));
  }
  function render(d) {
    if (!d) return;
    for (var k in d) S[k] = d[k];
    var s = S, p = $('yc-power');
    if (p) {
      p.textContent = s.power === true ? 'ON' : (s.power === false ? 'STANDBY' : '?');
      p.className = 'badge ' + (s.power === true ? 'ok' : 'off');
    }
    var model = (s.model || '') + (s.proto ? ' · ' + s.proto.toUpperCase() : '') + (s.api_version ? ' v' + s.api_version : '');
    txt('yc-model', model);
    var v = s.volume;
    txt('yc-vol', v === null || v === undefined ? '—' : String(v));
    txt('yc-vol2', v === null || v === undefined ? '—' : String(v));
    txt('yc-db', s.vol_db === null || s.vol_db === undefined ? '' : (s.vol_db + ' дБ'));
    txt('yc-mute', s.mute ? 'MUTE' : 'звук вкл.');
    txt('yc-in', s.input_name || s.input || '—');
    txt('yc-prog-live', s.sound_program || '—');
    var pb = s.playing;
    txt('yc-play', pb === 'play' || pb === true ? '▶ играет' : (pb === 'pause' ? '⏸ пауза' : (pb === 'stop' || pb === false ? '⏹ стоп' : '—')));
    seg('yseg-mute', s.mute === null || s.mute === undefined ? null : !!s.mute);
    fill('yc-input', s.inputs || [], s.input);
    var pr = (s.programs || []).map(function (x) { return {id: x, text: x}; });
    var ps = $('yc-prog-row'); if (ps) ps.style.display = pr.length ? '' : 'none';
    fill('yc-prog', pr, s.sound_program);
    scenes(s); gate(s);
    var dr = $('yc-drc');
    if (dr && s.adaptive_drc !== null && s.adaptive_drc !== undefined && fresh('yc-drc') && document.activeElement !== dr)
      dr.value = String(s.adaptive_drc);
    txt('yc-dlg', (s.dialogue_lift !== null && s.dialogue_lift !== undefined) ? String(s.dialogue_lift)
      : (s.dialogue_lvl !== null && s.dialogue_lvl !== undefined ? String(s.dialogue_lvl) : '—'));
    txt('yc-bass', s.bass === null || s.bass === undefined ? '—' : ((s.bass > 0 ? '+' : '') + s.bass));
    txt('yc-treble', s.treble === null || s.treble === undefined ? '—' : ((s.treble > 0 ? '+' : '') + s.treble));
    txt('yc-sub', s.subwoofer_volume === null || s.subwoofer_volume === undefined ? '—' : String(s.subwoofer_volume));
    var sl = $('yc-sleep');
    if (sl && s.sleep !== null && s.sleep !== undefined && fresh('yc-sleep') && document.activeElement !== sl)
      sl.value = String(s.sleep);
    txt('yc-sleep-live', s.sleep ? (s.sleep + ' мин') : 'выкл.');
    ['direct', 'straight', 'pure_direct', 'enhancer', 'extra_bass', 'clear_voice', 'party', 'net_standby'].forEach(function (k) {
      seg('yseg-' + k, s[k]);
    });
    function setNum(id, v) {
      var e = $(id); if (!e) return;
      if (v !== null && v !== undefined && fresh(id) && document.activeElement !== e) e.value = String(v);
    }
    setNum('yc-eq-low', s.eq_low); setNum('yc-eq-mid', s.eq_mid); setNum('yc-eq-high', s.eq_high);
    ['2', '3', '4'].forEach(function (n) {
      var z = (s.zones || {})[n], b = $('yzone' + n); if (!b) return;
      b.style.display = z ? '' : 'none'; if (!z) return;
      var pw = $('yz' + n + '-pw');
      if (pw) {
        pw.textContent = z.power === true ? 'ON' : (z.power === false ? 'OFF' : '?');
        pw.className = 'badge ' + (z.power === true ? 'ok' : 'off');
      }
      txt('yz' + n + '-vol', z.volume === null || z.volume === undefined ? '—' : String(z.volume));
      txt('yz' + n + '-mute', z.mute ? 'MUTE' : 'звук вкл.');
      fill('yzin' + n, s.inputs || [], z.input);
    });
    if (window._ycVolMax !== undefined) window._ycVolMax = s.vol_max || 100;
  }
  function gate(s) {
    var els = document.querySelectorAll('[data-proto],[data-cap]');
    for (var i = 0; i < els.length; i++) {
      var e = els[i], ok = true, pr = e.getAttribute('data-proto'), cp = e.getAttribute('data-cap');
      if (pr && s.proto && pr.split(',').indexOf(s.proto) < 0) ok = false;
      if (ok && cp && s.caps) { ok = cp.split(',').some(function (c) { return s.caps.indexOf(c) >= 0; }); }
      e.style.display = ok ? '' : 'none';
    }
  }
  function scenes(s) {
    var box = $('yc-scenes'); if (!box) return;
    var list = s.scenes || [];
    if (!list.length) { box.style.display = 'none'; return; }
    box.style.display = '';
    var sig = list.map(function (x) { return x.num || x.id || x; }).join('|');
    if (box.getAttribute('data-sig') === sig) return;
    box.setAttribute('data-sig', sig);
    box.innerHTML = list.map(function (sc) {
      var n = sc.num || sc.id || sc, t = sc.name || sc.text || ('Scene ' + n);
      return '<button type="button" class="ghost" onclick="yc(\'scene\',\'' + esc(String(n)) + '\')">' + esc(String(t)) + '</button>';
    }).join('');
  }
  function yc(cmd, arg, touchId) {
    if (touchId) touch(touchId);
    pending++;
    var body = 'cmd=' + encodeURIComponent(cmd);
    if (arg !== undefined && arg !== null && arg !== '') body += '&arg=' + encodeURIComponent(arg);
    fetch('/yamaha/cmd', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
      body: body
    }).then(function (r) { return r.json(); }).then(function (d) {
      pending--;
      var m = $('yc-msg');
      if (m) {
        if (d && d.ok) m.textContent = '';
        else m.textContent = (d && d.error) ? d.error : 'ошибка';
      }
      if (d && d.state) render(Object.assign({}, S, d.state, d));
      else poll(true);
    }).catch(function () {
      pending--;
      var m = $('yc-msg'); if (m) m.textContent = 'сеть: нет ответа';
    });
  }
  function ycSel(el, cmd) { touch(el.id); yc(cmd, el.value, el.id); }
  function ycTone(which, delta) {
    var cur = (which === 'bass' ? S.bass : S.treble);
    if (cur === null || cur === undefined) cur = 0;
    yc(which, String(cur + delta));
  }
  function ycDlg(delta) {
    var cur = (S.dialogue_lift !== null && S.dialogue_lift !== undefined) ? S.dialogue_lift
      : ((S.dialogue_lvl !== null && S.dialogue_lvl !== undefined) ? S.dialogue_lvl : 0);
    yc('dialogue', String(cur + delta));
  }
  function ycSub(delta) {
    var cur = (S.subwoofer_volume !== null && S.subwoofer_volume !== undefined) ? S.subwoofer_volume : 0;
    yc('subwoofer', String(cur + delta));
  }
  function ycRaw() {
    var inp = $('yc-raw-in'), out = $('yc-raw-out');
    if (!inp || !out) return;
    var v = (inp.value || '').trim(); if (!v) return;
    out.textContent = '…';
    fetch('/yamaha/cmd', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
      body: 'cmd=raw&arg=' + encodeURIComponent(v)
    }).then(function (r) { return r.json(); }).then(function (d) {
      out.textContent = d && d.response ? d.response : JSON.stringify(d, null, 2);
    }).catch(function (e) { out.textContent = String(e); });
  }
  function ycTab(i) {
    var tabs = document.querySelectorAll('.oktabs button');
    var panes = document.querySelectorAll('.okpane');
    for (var t = 0; t < tabs.length; t++) tabs[t].classList.toggle('on', t === i);
    for (var p = 0; p < panes.length; p++) panes[p].classList.toggle('on', p === i);
  }
  function poll(force) {
    if (pending > 0 && !force) return;
    fetch('/api/yamaha/live', {cache: 'no-store'})
      .then(function (r) { return r.json(); })
      .then(function (d) { if (d && d.ok) render(d); })
      .catch(function () {});
  }
  // volume knob (как у Onkyo)
  (function () {
    var knob = $('vol-knob'), btns = $('vol-btns'), wrap = $('vol-knobw'), mode = $('vol-mode');
    if (!knob || !btns || !wrap || !mode) return;
    var dragging = false, lastAng = null, acc = 0;
    function ang(e) {
      var r = knob.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      var x = (e.touches ? e.touches[0].clientX : e.clientX) - cx;
      var y = (e.touches ? e.touches[0].clientY : e.clientY) - cy;
      return Math.atan2(y, x);
    }
    function onMove(e) {
      if (!dragging) return;
      e.preventDefault();
      var a = ang(e), d = a - lastAng;
      if (d > Math.PI) d -= 2 * Math.PI;
      if (d < -Math.PI) d += 2 * Math.PI;
      lastAng = a;
      acc += d;
      var steps = Math.trunc(acc / 0.18);
      if (!steps) return;
      acc -= steps * 0.18;
      yc(steps > 0 ? 'vol_up' : 'vol_down', String(Math.abs(steps)));
    }
    function onUp() {
      dragging = false; lastAng = null; acc = 0;
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onUp);
    }
    function onDown(e) {
      dragging = true; lastAng = ang(e); acc = 0;
      document.addEventListener('mousemove', onMove, {passive: false});
      document.addEventListener('mouseup', onUp);
      document.addEventListener('touchmove', onMove, {passive: false});
      document.addEventListener('touchend', onUp);
    }
    knob.addEventListener('mousedown', onDown);
    knob.addEventListener('touchstart', onDown, {passive: true});
    mode.addEventListener('click', function () {
      var k = wrap.hidden;
      wrap.hidden = !k; btns.hidden = k;
    });
  })();
  window.yc = yc; window.ycSel = ycSel; window.ycTone = ycTone;
  window.ycDlg = ycDlg; window.ycSub = ycSub; window.ycRaw = ycRaw; window.ycTab = ycTab;
  render(S);
  ycTab(0);
  setInterval(function () { poll(false); }, 2500);
  poll(true);
})();
</script>
"""


def _btn(cmd: str, label: str, cls: str = "", arg: str = "") -> str:
    a = f", '{html.escape(arg, quote=True)}'" if arg else ""
    c = f' class="{cls}"' if cls else ""
    return f'<button type="button"{c} onclick="yc(\'{cmd}\'{a})">{label}</button>'


def _seg(sid: str, on_js: str, off_js: str, label: str) -> str:
    return (
        f'<div class="okrow"><span class="lbl">{html.escape(label)}</span><div class="okctl">'
        f'<div class="seg" id="yseg-{sid}">'
        f'<button type="button" data-v="1" onclick="{on_js}">Вкл</button>'
        f'<button type="button" data-v="0" onclick="{off_js}">Выкл</button>'
        f'</div></div></div>'
    )


def _seg_cmd(sid: str, label: str) -> str:
    return _seg(sid, f"yc('{sid}','1')", f"yc('{sid}','0')", label)


def _row(label: str, ctl: str) -> str:
    return f'<div class="okrow"><div class="lbl">{label}</div><div class="okctl">{ctl}</div></div>'


def yamaha_body(flash: str = "") -> str:
    from . import webui as _w
    from . import yamaha as _y
    mgr = _y.manager
    recs, active = mgr.receivers, mgr.active
    init: dict = {}
    c = mgr.client()
    if active and c and c.state.last_update:
        init = dict(mgr._state_dict(c))

    rows = []
    for r in recs:
        sel = " selected" if active and r.key() == active.key() else ""
        rows.append(
            f'<tr{sel}><td><strong>{html.escape(r.model or "?")}</strong></td>'
            f'<td class="muted">{html.escape(r.host)}:{r.port}</td>'
            f'<td class="muted">{html.escape((r.proto or "?").upper())} {html.escape(r.identifier or "")}</td>'
            f'<td><form method="POST" action="/yamaha/select" style="display:inline">'
            f'<input type="hidden" name="host" value="{html.escape(r.host)}">'
            f'<input type="hidden" name="port" value="{r.port}">'
            f'<button class="btn small" type="submit">Выбрать</button></form></td></tr>'
        )
    table = (
        '<table class="tbl"><thead><tr><th>Модель</th><th>Адрес</th><th>Протокол / ID</th><th></th></tr></thead>'
        f'<tbody>{"".join(rows) if rows else "<tr><td colspan=4 class=muted>Ничего не найдено — нажмите «Обнаружить»</td></tr>"}</tbody></table>'
    )

    if active:
        head = (
            f'<div class="ok-head"><span class="ttl">{html.escape(active.model or active.host)}</span>'
            f'<span class="muted">{html.escape(active.host)}:{active.port}</span>'
            f'<span id="yc-power" class="badge">?</span></div>'
            '<div class="muted">Vol <b id="yc-vol">—</b> · <span id="yc-mute">—</span> · вход: <b id="yc-in">—</b> · '
            'программа: <b id="yc-prog-live">—</b> · <span id="yc-play">—</span>'
            ' · <span id="yc-model" class="muted"></span></div>'
        )
    else:
        head = (
            '<p class="muted" style="margin:0">Ресивер не выбран — найдите его кнопкой «Обнаружить» ниже '
            'или введите IP.</p>'
        )

    sleep_opts = "".join(
        f'<option value="{v}">{l}</option>'
        for v, l in ((0, "выкл."), (30, "30 мин"), (60, "60 мин"), (90, "90 мин"), (120, "120 мин"))
    )

    def zone(n: str) -> str:
        return (
            f'<div class="okzone" id="yzone{n}" style="display:none"><h4>Зона {n}</h4>'
            f'<div class="okrow"><span class="lbl">Питание</span><div class="okctl">'
            f'<span class="badge" id="yz{n}-pw">?</span>'
            f'{_btn(f"z{n}_power_on", "Вкл")}{_btn(f"z{n}_power_off", "Выкл", "ghost")}</div></div>'
            f'<div class="okrow"><span class="lbl">Вход</span><div class="okctl">'
            f'<select id="yzin{n}" onchange="ycSel(this,\'z{n}_input\')"></select></div></div>'
            f'<div class="okrow"><span class="lbl">Громкость</span><div class="okctl">'
            f'{_btn(f"z{n}_vol_down", "−")}<span class="okval" id="yz{n}-vol">—</span>{_btn(f"z{n}_vol_up", "+")}'
            f'{_btn(f"z{n}_mute_toggle", "Mute", "ghost")}<span class="muted" id="yz{n}-mute"></span></div></div></div>'
        )

    # ---- основная карточка (как у Onkyo) ----
    main_card = f"""
<div class="card">
  <h2>Yamaha (YXC / XML)</h2>
  {head}
  <div style="margin-top:12px">
  {_row("Питание", _btn("power_on", "⏻ Включить") + _btn("power_off", "⏻ Выключить", "ghost") + _btn("status", "⟳ Опросить", "ghost"))}
  {_row("Громкость",
       '<span id="vol-btns" class="okctl" style="gap:8px">'
       + _btn("vol_down", "−") + '<span class="okval" id="yc-vol2">—</span>' + _btn("vol_up", "+")
       + '</span>'
       + '<span id="vol-knobw" class="knobw" hidden>'
       + '<span class="knob" id="vol-knob" role="slider" aria-label="Громкость" tabindex="0"><i></i></span>'
       + '<span class="muted" style="font-size:12px">крутите</span></span>'
       + '<button type="button" class="ghost" id="vol-mode" title="Кнопки / крутилка">🎛</button>'
       + '<span class="muted" id="yc-db"></span>')}
  {_seg("mute", "yc('mute')", "yc('unmute')", "Без звука (Mute)")}
  {_row("Воспроизведение",
       _btn("prev", "⏮") + _btn("play", "▶") + _btn("pause", "⏸") + _btn("stop", "⏹") + _btn("next", "⏭")
       + _btn("input", "Вход Server", "ghost", "server"))}
  </div>
  <div id="yc-msg" class="muted okmsg"></div>
</div>
"""

    # ---- пульт с вкладками ----
    pad_card = f"""
<div class="card">
  <h3 style="margin:0 0 12px">Пульт</h3>
  <div class="oktabs">
    <button type="button" class="on" onclick="ycTab(0)">Плеер · NET / USB</button>
    <button type="button" onclick="ycTab(1)">Источник · Сцены</button>
    <button type="button" onclick="ycTab(2)">Звук · DSP</button>
  </div>

  <div class="okpane on">
    <p class="muted" style="margin:0 0 10px">Транспорт и сетевой плеер ресивера (Music Server / Net Radio / USB).</p>
    <div class="okpad five">
      {_btn("prev", "⏮")}{_btn("play", "▶", "acc")}{_btn("pause", "⏯")}{_btn("stop", "⏹")}{_btn("next", "⏭")}
    </div>
    <div class="okpad">
      {_btn("repeat", "🔁 Повтор")}{_btn("shuffle", "🔀 Случайно")}{_btn("status", "⟳ Статус")}
    </div>
    <div class="okpad two" data-proto="yxc">
      {_btn("play_queue", "📋 Очередь", "ghost")}{_btn("queue_clear", "🗑 Очистить", "ghost")}
      {_btn("dist_info", "🔗 Link", "ghost")}{_btn("signal", "📶 Signal", "ghost")}
    </div>
    <div class="okpad two" data-proto="xml">
      {_btn("list_info", "📂 Список", "ghost")}{_btn("status", "⟳ Статус", "ghost")}
    </div>
    <p class="muted" style="margin:8px 0 0;font-size:12.5px">Текущий трек, обложка и позиция — на странице «Воспроизведение».</p>
  </div>

  <div class="okpane">
    <p class="muted" style="margin:0 0 10px">Вход, звуковая программа и сцены.</p>
    {_row("Вход", '<select id="yc-input" onchange="ycSel(this,\'input\')"></select>')}
    <div class="okrow" id="yc-prog-row" style="display:none"><div class="lbl">Программа</div>
      <div class="okctl"><select id="yc-prog" onchange="ycSel(this,'sound_program')"></select></div></div>
    <div class="okrow"><div class="lbl">Сцены</div><div class="okctl" id="yc-scenes"></div></div>
    <div class="okrow" data-proto="yxc" data-cap="presets"><div class="lbl">Пресеты</div><div class="okctl">
      {_btn("preset", "P1", "ghost", "1")}{_btn("preset", "P2", "ghost", "2")}{_btn("preset", "P3", "ghost", "3")}
      {_btn("preset", "P4", "ghost", "4")}{_btn("preset", "P5", "ghost", "5")}{_btn("preset", "P6", "ghost", "6")}
      {_btn("store_preset", "💾1", "ghost", "1")}{_btn("store_preset", "💾2", "ghost", "2")}
    </div></div>
    {_row("Sleep",
         f'<select id="yc-sleep" onchange="ycSel(this,\'sleep\')">{sleep_opts}</select>'
         f'<span class="muted">сейчас: <b id="yc-sleep-live">—</b></span>')}
  </div>

  <div class="okpane">
    <p class="muted" style="margin:0 0 10px">Тон, диалог, DSP-режимы. Часть пунктов скрывается, если ресивер их не умеет.</p>
    {_row("Bass",
         _btn("bass", "−", "ghost", "-1") + '<span class="okval" id="yc-bass">—</span>'
         + _btn("bass", "+", "ghost", "+1"))}
    {_row("Treble",
         _btn("treble", "−", "ghost", "-1") + '<span class="okval" id="yc-treble">—</span>'
         + _btn("treble", "+", "ghost", "+1"))}
    {_row("Dialogue",
         '<button type="button" class="ghost" onclick="ycDlg(-1)">−</button>'
         + '<span class="okval" id="yc-dlg">—</span>'
         + '<button type="button" class="ghost" onclick="ycDlg(1)">+</button>')}
    <div class="okrow" data-proto="yxc"><div class="lbl">Subwoofer</div><div class="okctl">
      <button type="button" class="ghost" onclick="ycSub(-1)">−</button>
      <span class="okval" id="yc-sub">—</span>
      <button type="button" class="ghost" onclick="ycSub(1)">+</button>
    </div></div>
    {_seg_cmd("clear_voice", "Clear Voice")}
    {_seg_cmd("straight", "Straight")}
    {_seg_cmd("direct", "Direct")}
    {_seg_cmd("pure_direct", "Pure Direct")}
    {_seg_cmd("enhancer", "Enhancer")}
    {_seg_cmd("extra_bass", "Extra Bass")}
    <div class="okrow" data-proto="xml,yxc"><div class="lbl">Adaptive DRC</div><div class="okctl">
      <select id="yc-drc" onchange="ycSel(this,'adaptive_drc')">
        <option value="Off">Off</option><option value="Auto">Auto</option><option value="On">On</option>
      </select>
    </div></div>
    <div class="okrow" data-proto="yxc" data-cap="equalizer"><div class="lbl">EQ (L / M / H)</div><div class="okctl">
      <input id="yc-eq-low" type="number" min="-12" max="12" step="1" placeholder="L" style="width:52px"
        onchange="yc('eq_low', this.value, 'yc-eq-low')">
      <input id="yc-eq-mid" type="number" min="-12" max="12" step="1" placeholder="M" style="width:52px"
        onchange="yc('eq_mid', this.value, 'yc-eq-mid')">
      <input id="yc-eq-high" type="number" min="-12" max="12" step="1" placeholder="H" style="width:52px"
        onchange="yc('eq_high', this.value, 'yc-eq-high')">
    </div></div>
    {_seg_cmd("party", "Party Mode")}
    {_seg_cmd("net_standby", "Network Standby")}
  </div>
</div>
"""

    zones_card = f"""
<div class="card">
  <h3 style="margin:0 0 8px">Дополнительные зоны</h3>
  <p class="muted" style="margin:0 0 6px;font-size:12.5px">Появятся, если ресивер сообщит о Zone 2/3/4.</p>
  {zone("2")}{zone("3")}{zone("4")}
</div>
"""

    raw_card = """
<div class="card">
  <h3 style="margin:0 0 8px">Диагностика (YXC / XML)</h3>
  <div class="okrow"><div class="lbl">Команда</div><div class="okctl">
    <input type="text" id="yc-raw-in" placeholder="main/getStatus  ·  netusb/getPlayInfo  ·  XML-тело"
      onkeydown="if(event.key==='Enter'){ycRaw();}">
    <button type="button" onclick="ycRaw()">Отправить</button>
  </div></div>
  <pre class="okout" id="yc-raw-out">—</pre>
  <p class="muted" style="margin:8px 0 0;font-size:12.5px">YXC: путь после <code>/YamahaExtendedControl/v1/</code>,
  параметры через <code>?a=b&amp;c=d</code> (например <code>main/setInput?input=server</code>).
  Для старых моделей — тело <code>&lt;Main_Zone&gt;…</code> целиком.</p>
</div>
"""

    found_card = f"""
<div class="card">
  <h3 style="margin:0 0 8px">Ресиверы Yamaha в сети</h3>
  {table}
  <div class="row" style="margin-top:14px">
    <form method="POST" action="/yamaha/discover" style="display:inline">
      <button class="btn" type="submit">🔍 Обнаружить в сети</button>
    </form>
  </div>
  <form method="POST" action="/yamaha/select" class="row" style="gap:10px;align-items:flex-end">
    <div style="flex:1 1 180px;max-width:220px;min-width:0">
      <label style="margin-top:0">IP вручную</label>
      <input name="host" placeholder="192.168.1.10" required>
    </div>
    <div style="flex:0 1 110px;min-width:0">
      <label style="margin-top:0">Порт</label>
      <input name="port" type="number" value="80">
    </div>
    <button class="btn" type="submit">Подключить</button>
  </form>
  <p class="muted" style="margin-top:10px">Поиск: SSDP (MediaRenderer), только Yamaha.
  Управление: HTTP :80 — YXC или XML, протокол определяется сам.</p>
</div>
"""

    init_js = json.dumps(init, ensure_ascii=False).replace("</", "<\\/")
    return _w._OK_CSS + main_card + pad_card + zones_card + raw_card + found_card + _JS.replace("__INIT__", init_js)
