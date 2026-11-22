"""Страница «Pioneer (старые модели)» веб-панели — аналог страницы Yamaha / Onkyo.

Команды уходят на /pioneer/cmd (webui сопоставляет его с /onkyo/cmd — менеджер выбирается по разделу),
состояние читается с /api/pioneer/live. Протокол — Pioneer «AVR IP & RS-232» (см. pioneer.py).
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
  function fmtDb(v) { return (v === null || v === undefined) ? '' : ((v > 0 ? '+' : (v < 0 ? '\u2212' : '')) + Math.abs(v).toFixed(1) + ' дБ'); }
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
  function badge(id, on) {
    var p = $(id); if (!p) return;
    p.textContent = on === true ? 'ON' : (on === false ? 'STANDBY' : '?');
    p.className = 'badge ' + (on === true ? 'ok' : 'off');
  }
  function render(d) {
    if (!d) return;
    for (var k in d) S[k] = d[k];
    var s = S;
    badge('pc-power', s.power);
    txt('pc-model', (s.model || '') + (s.port ? ' · порт ' + s.port : ''));
    txt('pc-vol', s.volume === null || s.volume === undefined ? '—' : String(s.volume));
    txt('pc-vol2', s.volume === null || s.volume === undefined ? '—' : String(s.volume));
    txt('pc-db', fmtDb(s.vol_db));
    txt('pc-mute', s.mute ? 'MUTE' : 'звук вкл.');
    txt('pc-in', s.input_name || s.input || '—');
    txt('pc-lm-live', s.playing_mode_name || s.listening_name || '—');
    txt('pc-display', s.display || '—');
    txt('pc-gen', s.generation_text || '');
    txt('pc-limit', (s.max_db === null || s.max_db === undefined) ? '' : ('предел громкости: ' + fmtDb(s.max_db)));
    var ex = $('pc-extras');
    if (ex) ex.style.display = (s.hdmi_out != null || s.hdmi_audio != null || s.pqls != null) ? '' : 'none';
    [['pc-hdo', s.hdmi_out], ['pc-ho', s.hdmi_audio], ['pc-pq', s.pqls]].forEach(function (x) {
      var e = $(x[0]);
      if (e && x[1] !== null && x[1] !== undefined && fresh(x[0]) && document.activeElement !== e) e.value = String(x[1]);
    });
    seg('pseg-mute', s.mute === null || s.mute === undefined ? null : !!s.mute);
    fill('pc-input', s.inputs || [], s.input);
    fill('pc-lm', s.programs || [], s.listening);
    renderNet();
    ['2', '3'].forEach(function (n) {
      var z = (s.zones || {})['zone' + n], box = $('pzone' + n);
      if (!box) return;
      box.style.display = z ? '' : 'none';
      if (!z) return;
      badge('pz' + n + '-pw', z.power);
      txt('pz' + n + '-vol', z.vol_db === null || z.vol_db === undefined ? '—' : fmtDb(z.vol_db));
      txt('pz' + n + '-mute', z.mute ? 'MUTE' : '');
      fill('pzin' + n, s.inputs || [], z.input);
    });
  }
  function netIcon(k) { return k === 'dir' ? '\uD83D\uDCC1' : (k === 'audio' ? '\uD83C\uDFB5' : (k === 'video' ? '\uD83C\uDFAC' : (k === 'photo' ? '\uD83D\uDDBC' : (k === 'now' ? '\u25B6' : '\u2022')))); }
  function renderNet() {
    var n = S.net, list = $('pnet-list'), play = $('pnet-play'), info = $('pnet-info');
    if (!n || !list || !play || !info) return;
    if (!n.available) {
      info.textContent = 'Выберите вход NET (Internet Radio / Media Server / Favorites) или USB';
      list.innerHTML = ''; play.style.display = 'none'; return;
    }
    var all = S.netAll;
    if (n.screen === 'play') {
      list.style.display = 'none'; play.style.display = '';
      info.textContent = n.family + ' \u00b7 ' + (n.name || 'Сейчас играет');
      var p = n.play || {};
      txt('pnet-title', p.title || '—'); txt('pnet-artist', p.artist || ''); txt('pnet-album', p.album || '');
      txt('pnet-fmt', [p.format, p.bitrate].filter(Boolean).join(' \u00b7 '));
      txt('pnet-time', (p.pos || '') + (p.dur ? ' / ' + p.dur : ''));
      return;
    }
    play.style.display = 'none'; list.style.display = '';
    var items = all || n.lines || [];
    info.textContent = n.family + ' \u00b7 ' + (n.name || '') + ' \u00b7 ' +
      (all ? ('весь список: ' + all.length + (all.length < n.total ? ' из ' + n.total : '')) :
        (n.total ? (n.first + '\u2013' + n.last + ' из ' + n.total) : 'пусто'));
    var sig = JSON.stringify([all ? 1 : 0, items.map(function (i) { return [i.idx, i.text, i.focus, i.kind]; })]);
    if (list.getAttribute('data-sig') === sig) return;
    list.setAttribute('data-sig', sig);
    list.innerHTML = items.map(function (it) {
      return '<div class="pnr' + (it.focus ? ' foc' : '') + '" data-k="' + (all ? it.idx : it.n) + '">' +
        '<span class="pni">' + netIcon(it.kind) + '</span><span class="pnt">' + esc(it.text) + '</span></div>';
    }).join('') || '<div class="muted" style="padding:10px">Пусто</div>';
    var rows = list.querySelectorAll('.pnr');
    for (var i = 0; i < rows.length; i++) rows[i].onclick = function () {
      pc(all ? 'net_open' : 'net_select', this.getAttribute('data-k'));
    };
  }
  function pcNetInput(code) {
    S.netAll = null; pc('input', code);
    setTimeout(function () { pc('net_refresh'); }, 1500);
  }
  function pcNetAll() {
    var m = $('pc-msg'); if (m) m.textContent = 'Читаю весь список папки (до 160 пунктов, это займёт несколько секунд)…';
    pc('net_all', '160');
  }
  function pcNetPaged() { S.netAll = null; var l = $('pnet-list'); if (l) l.removeAttribute('data-sig'); renderNet(); }
  function pc(cmd, arg, touchId) {
    if (touchId) touch(touchId);
    pending++;
    var body = 'cmd=' + encodeURIComponent(cmd);
    if (arg !== undefined && arg !== null && arg !== '') body += '&arg=' + encodeURIComponent(arg);
    fetch('/pioneer/cmd', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
      body: body
    }).then(function (r) { return r.json(); }).then(function (d) {
      pending--;
      var m = $('pc-msg');
      if (m) m.textContent = (d && d.ok) ? '' : ((d && d.error) ? d.error : 'ошибка');
      if (d && d.state) render(Object.assign({}, S, d.state));
      if (d && d.net) {
        S.net = d.net;
        if (d.items) S.netAll = d.items;
        else if (cmd.indexOf('net_') === 0 && cmd !== 'net_refresh') S.netAll = null;
        var ln = $('pnet-list'); if (ln) ln.removeAttribute('data-sig');
        renderNet();
      }
      setTimeout(function () { poll(true); }, 350);
    }).catch(function () {
      pending--;
      var m = $('pc-msg'); if (m) m.textContent = 'сеть: нет ответа';
    });
  }
  function pcSel(el, cmd) { touch(el.id); pc(cmd, el.value, el.id); }
  function pcVolDb() {
    var i = $('pc-voldb'); if (!i || i.value === '') return;
    pc('vol_set_db', i.value);
  }
  function pcRaw() {
    var inp = $('pc-raw-in'), out = $('pc-raw-out');
    if (!inp || !out) return;
    var v = (inp.value || '').trim(); if (!v) return;
    out.textContent = '…';
    fetch('/pioneer/cmd', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
      body: 'cmd=raw&arg=' + encodeURIComponent(v)
    }).then(function (r) { return r.json(); }).then(function (d) {
      out.textContent = d && d.response ? d.response : JSON.stringify(d, null, 2);
    }).catch(function (e) { out.textContent = String(e); });
  }
  function poll(force) {
    if (pending > 0 && !force) return;
    fetch('/api/pioneer/live', {cache: 'no-store'})
      .then(function (r) { return r.json(); })
      .then(function (d) { if (d && d.ok) render(d); })
      .catch(function () {});
  }
  // крутилка громкости (как у Onkyo / Yamaha)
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
      lastAng = a; acc += d;
      var steps = Math.trunc(acc / 0.18);
      if (!steps) return;
      acc -= steps * 0.18;
      pc(steps > 0 ? 'vol_up' : 'vol_down', String(Math.abs(steps)));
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
      var k = wrap.hidden; wrap.hidden = !k; btns.hidden = k;
    });
  })();
  window.pcNetInput = pcNetInput; window.pcNetAll = pcNetAll; window.pcNetPaged = pcNetPaged;
  setInterval(function () {      // как в AVRPioRemote: раз в 10 с перечитываем экран NET/USB
    if (S.net && S.net.available && pending === 0 && !document.hidden) pc('net_refresh');
  }, 10000);
  window.pc = pc; window.pcSel = pcSel; window.pcVolDb = pcVolDb; window.pcRaw = pcRaw;
  render(S);
  setInterval(function () { poll(false); }, 2500);
  poll(true);
})();
</script>
"""


def _btn(cmd: str, label: str, cls: str = "", arg: str = "") -> str:
    a = f", '{html.escape(arg, quote=True)}'" if arg else ""
    c = f' class="{cls}"' if cls else ""
    return f'<button type="button"{c} onclick="pc(\'{cmd}\'{a})">{label}</button>'


def _seg(sid: str, on_js: str, off_js: str, label: str) -> str:
    return (
        f'<div class="okrow"><span class="lbl">{html.escape(label)}</span><div class="okctl">'
        f'<div class="seg" id="pseg-{sid}">'
        f'<button type="button" data-v="1" onclick="{on_js}">Вкл</button>'
        f'<button type="button" data-v="0" onclick="{off_js}">Выкл</button>'
        f'</div></div></div>'
    )


def _row(label: str, ctl: str) -> str:
    return f'<div class="okrow"><div class="lbl">{label}</div><div class="okctl">{ctl}</div></div>'


def pioneer_body(flash: str = "") -> str:
    from . import webui as _w
    from . import pioneer as _p
    mgr = _p.manager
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
            f'<td class="muted">{html.escape(r.identifier or "")}</td>'
            f'<td><form method="POST" action="/pioneer/select" style="display:inline">'
            f'<input type="hidden" name="host" value="{html.escape(r.host)}">'
            f'<input type="hidden" name="port" value="{r.port}">'
            f'<button class="btn small" type="submit">Выбрать</button></form></td></tr>'
        )
    table = (
        '<table class="tbl"><thead><tr><th>Модель</th><th>Адрес</th><th>UPnP ID</th><th></th></tr></thead>'
        f'<tbody>{"".join(rows) if rows else "<tr><td colspan=4 class=muted>Ничего не найдено — нажмите «Обнаружить»</td></tr>"}</tbody></table>'
    )

    if active:
        head = (
            f'<div class="ok-head"><span class="ttl">{html.escape(active.model or active.host)}</span>'
            f'<span class="muted">{html.escape(active.host)}:{active.port}</span>'
            f'<span id="pc-power" class="badge">?</span></div>'
            '<div class="muted">Vol <b id="pc-vol">—</b> · <span id="pc-mute">—</span> · вход: <b id="pc-in">—</b> · '
            'режим: <b id="pc-lm-live">—</b> · <span id="pc-model" class="muted"></span></div>'
            '<div class="muted" style="margin-top:4px">Дисплей: <b id="pc-display">—</b>'
            ' · <span id="pc-limit"></span></div>'
        )
    else:
        head = (
            '<p class="muted" style="margin:0">Ресивер не выбран — найдите его кнопкой «Обнаружить» ниже '
            'или введите IP.</p>'
        )

    def zone(n: str) -> str:
        return (
            f'<div class="okzone" id="pzone{n}" style="display:none"><h4>Зона {n}</h4>'
            f'<div class="okrow"><span class="lbl">Питание</span><div class="okctl">'
            f'<span class="badge" id="pz{n}-pw">?</span>'
            f'{_btn(f"z{n}_power_on", "Вкл")}{_btn(f"z{n}_power_off", "Выкл", "ghost")}</div></div>'
            f'<div class="okrow"><span class="lbl">Вход</span><div class="okctl">'
            f'<select id="pzin{n}" onchange="pcSel(this,\'z{n}_input\')"></select></div></div>'
            f'<div class="okrow"><span class="lbl">Громкость</span><div class="okctl">'
            f'{_btn(f"z{n}_vol_down", "−")}<span class="okval" id="pz{n}-vol">—</span>{_btn(f"z{n}_vol_up", "+")}'
            f'{_btn(f"z{n}_mute_toggle", "Mute", "ghost")}<span class="muted" id="pz{n}-mute"></span></div></div></div>'
        )

    # строки с кавычками JS собираем вне f-строки (в выражениях f-строк нельзя обратный слэш — Python < 3.12)
    voldb_row = _row(
        "Громкость, дБ",
        '<input type="number" id="pc-voldb" min="-80" max="12" step="0.5" placeholder="-35.5" '
        'style="max-width:110px" onkeydown="if(event.key===\'Enter\'){pcVolDb();}">'
        '<button type="button" onclick="pcVolDb()">Установить</button>'
        '<span class="muted" style="font-size:12px">−80 … +12 дБ, шаг 0,5</span>')
    input_row = _row(
        "Вход",
        '<select id="pc-input" onchange="pcSel(this,\'input\')"></select>'
        + _btn("input", "◀", "ghost", "prev") + _btn("input", "▶", "ghost", "next"))
    lm_row = _row("Режим прослушивания", '<select id="pc-lm" onchange="pcSel(this,\'listening\')"></select>')

    def _sel(sid: str, cmd: str, opts) -> str:
        o = "".join(f'<option value="{v}">{html.escape(t)}</option>' for v, t in opts)
        return f'<select id="{sid}" onchange="pcSel(this,\'{cmd}\')">{o}</select>'

    extras_rows = (
        '<div id="pc-extras" style="display:none">'
        + _row("Выход HDMI", _sel("pc-hdo", "hdmi_out", (("0", "Все (ALL)"), ("1", "HDMI 1"), ("2", "HDMI 2"))))
        + _row("Звук HDMI", _sel("pc-ho", "hdmi_audio", (("0", "Усилитель (AMP)"), ("1", "Сквозной (THROUGH)"))))
        + _row("PQLS", _sel("pc-pq", "pqls", (("0", "Выкл"), ("1", "Авто"))))
        + '</div>'
    )

    main_card = f"""
<div class="card">
  <h2>Pioneer (старые модели, {html.escape(_p.PROTOCOL_YEARS)})</h2>
  {head}
  <div style="margin-top:12px">
  {_row("Питание", _btn("power_on", "⏻ Включить") + _btn("power_off", "⏻ Выключить", "ghost")
        + _btn("power_toggle", "⏻ Переключить", "ghost") + _btn("status", "⟳ Опросить", "ghost"))}
  {_row("Громкость",
       '<span id="vol-btns" class="okctl" style="gap:8px">'
       + _btn("vol_down", "−") + '<span class="okval" id="pc-vol2">—</span>' + _btn("vol_up", "+")
       + '</span>'
       + '<span id="vol-knobw" class="knobw" hidden>'
       + '<span class="knob" id="vol-knob" role="slider" aria-label="Громкость" tabindex="0"><i></i></span>'
       + '<span class="muted" style="font-size:12px">крутите</span></span>'
       + '<button type="button" class="ghost" id="vol-mode" title="Кнопки / крутилка">🎛</button>'
       + '<span class="muted" id="pc-db"></span>')}
  {voldb_row}
  {_seg("mute", "pc('mute')", "pc('unmute')", "Без звука (Mute)")}
  {input_row}
  {lm_row}
  {extras_rows}
  <div class="muted" style="font-size:12.5px;margin-top:6px">Таблицы входов и режимов: <b id="pc-gen">—</b>
  · поколение выбирается в настройках (раздел «Pioneer (старые)»).</div>
  <div class="muted" id="pc-msg" style="min-height:18px;margin-top:6px"></div>
  </div>
  {zone("2")}{zone("3")}
</div>
"""

    net_card = """
<style>
.pnr{display:flex;gap:10px;align-items:center;padding:9px 10px;border-top:1px solid var(--line);cursor:pointer}
.pnr:hover{background:var(--card2)}.pnr.foc{background:var(--card2)}
.pnr .pni{flex:none;width:22px;text-align:center}.pnr .pnt{min-width:0;overflow:hidden;text-overflow:ellipsis}
#pnet-list{max-height:460px;overflow:auto;border:1px solid var(--line);border-radius:10px}
#pnet-play .pt{font-size:20px;font-weight:600}
</style>
<div class="card" id="pnet-card">
  <h3 style="margin:0 0 8px">Каталог ресивера: NET / USB</h3>
  <div class="okpad two">
    <button type="button" onclick="pcNetInput('38')">📻 Internet Radio</button>
    <button type="button" onclick="pcNetInput('44')">🗂 Media Server</button>
    <button type="button" onclick="pcNetInput('45')">★ Favorites</button>
    <button type="button" onclick="pcNetInput('17')">🔌 USB</button>
  </div>
  <div class="muted" id="pnet-info" style="margin:10px 0 6px">—</div>
  <div class="okpad">
    <button type="button" class="ghost" onclick="pc('net_refresh')">⟳ Обновить</button>
    <button type="button" onclick="pc('net_key','up')">▲</button>
    <button type="button" onclick="pc('net_key','back')">↩ Назад</button>
    <button type="button" onclick="pc('net_key','left')">‹</button>
    <button type="button" class="acc" onclick="pc('net_key','enter')">ENTER</button>
    <button type="button" onclick="pc('net_key','right')">›</button>
    <button type="button" class="ghost" onclick="pc('net_page','prev')">◀ Страница</button>
    <button type="button" onclick="pc('net_key','down')">▼</button>
    <button type="button" class="ghost" onclick="pc('net_page','next')">Страница ▶</button>
  </div>
  <div class="okpad two">
    <button type="button" class="ghost" onclick="pcNetAll()">Весь список</button>
    <button type="button" class="ghost" onclick="pcNetPaged()">Постранично</button>
  </div>
  <div id="pnet-list" style="margin-top:8px"></div>
  <div id="pnet-play" style="display:none;margin-top:8px">
    <div class="pt" id="pnet-title">—</div>
    <div id="pnet-artist"></div><div class="muted" id="pnet-album"></div>
    <div class="muted" style="margin-top:4px"><span id="pnet-fmt"></span> · <span id="pnet-time"></span></div>
  </div>
  <div class="okpad five" style="margin-top:10px">
    <button type="button" onclick="pc('net_prev')">⏮</button>
    <button type="button" onclick="pc('net_rev')">⏪</button>
    <button type="button" class="acc" onclick="pc('net_play')">▶</button>
    <button type="button" onclick="pc('net_fwd')">⏩</button>
    <button type="button" onclick="pc('net_next')">⏭</button>
    <button type="button" onclick="pc('net_pause')">⏸</button>
    <button type="button" onclick="pc('net_stop')">⏹</button>
    <button type="button" onclick="pc('net_repeat')">🔁</button>
    <button type="button" onclick="pc('net_random')">🔀</button>
    <button type="button" onclick="pc('net_fav_add')" title="Добавить в Favorites (только NET)">★+</button>
  </div>
  <p class="muted" style="margin:8px 0 0;font-size:12.5px">Ресивер показывает список «экраном» по 8 пунктов:
  клик по папке открывает её, клик по треку запускает его на ресивере. «Весь список» читает папку постранично
  (до 160 пунктов) и позволяет открыть любой пункт. Список обновляется раз в 10 секунд.</p>
</div>
"""

    raw_card = """
<div class="card">
  <h3 style="margin:0 0 8px">Диагностика (Pioneer IP &amp; RS-232)</h3>
  <div class="okrow"><div class="lbl">Команда</div><div class="okctl">
    <input type="text" id="pc-raw-in" placeholder="?P  ·  ?V  ·  25FN  ·  0010SR"
      onkeydown="if(event.key==='Enter'){pcRaw();}">
    <button type="button" onclick="pcRaw()">Отправить</button>
  </div></div>
  <pre class="okout" id="pc-raw-out">—</pre>
  <p class="muted" style="margin:8px 0 0;font-size:12.5px">Запросы начинаются с <code>?</code>
  (<code>?P</code> питание, <code>?V</code> громкость, <code>?F</code> вход, <code>?S</code> режим,
  <code>?FL</code> дисплей). Команды: <code>PO</code>/<code>PF</code>, <code>VU</code>/<code>VD</code>,
  <code>MO</code>/<code>MF</code>, <code>nnFN</code> (вход), <code>nnnnSR</code> (режим), зона 2 — <code>APO</code>,
  <code>ZU</code>, <code>nnZS</code>, зона 3 — <code>BPO</code>, <code>YU</code>, <code>nnZT</code>.
  На неизвестную команду ресивер отвечает <code>E04</code> или молчит.</p>
</div>
"""

    found_card = f"""
<div class="card">
  <h3 style="margin:0 0 8px">Ресиверы Pioneer в сети</h3>
  {table}
  <div class="row" style="margin-top:14px">
    <form method="POST" action="/pioneer/discover" style="display:inline">
      <button class="btn" type="submit">🔍 Обнаружить в сети</button>
    </form>
  </div>
  <form method="POST" action="/pioneer/select" class="row" style="gap:10px;align-items:flex-end">
    <div style="flex:1 1 180px;max-width:220px;min-width:0">
      <label style="margin-top:0">IP вручную</label>
      <input name="host" placeholder="192.168.1.10" required>
    </div>
    <div style="flex:0 1 110px;min-width:0">
      <label style="margin-top:0">Порт</label>
      <input name="port" type="number" value="8102">
    </div>
    <button class="btn" type="submit">Подключить</button>
  </form>
  <p class="muted" style="margin-top:10px"><b>Протокол:</b> {html.escape(_p.PROTOCOL_TITLE)}.
  {html.escape(_p.PROTOCOL_NOTE)}</p>
  <p class="muted" style="margin-top:6px">Включите на ресивере «Network Standby» — иначе из режима ожидания его
  не включить по сети. Ресивер принимает одно соединение: закройте приложение Pioneer (iControlAV) и telnet.
  Каталоги NET/USB и запуск треков на ресивере — в карточке «Каталог ресивера» выше (по протоколу приложения
  Pioneer и программы AVRPioRemote). Из каталогов эмулятора («Каталоги» → ▶) трек запускается через меню Media
  Server ресивера: эмулятор находит свой сервер по имени из настроек и проходит по тем же папкам.</p>
</div>
"""

    init_js = json.dumps(init, ensure_ascii=False).replace("</", "<\\/")
    return _w._OK_CSS + main_card + net_card + raw_card + found_card + _JS.replace("__INIT__", init_js)
