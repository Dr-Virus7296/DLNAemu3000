"""Страница «Denon / Marantz» веб-панели — аналог страницы Pioneer / Yamaha / Onkyo.

Команды уходят на /denon/cmd (webui сопоставляет его с /onkyo/cmd — менеджер выбирается по разделу),
состояние читается с /api/denon/live. Протокол — текстовый «Denon AVR control protocol» (см. denon.py).
Только классическое управление (AVR); воспроизведение — по DLNA (UPnP AVTransport). HEOS-API и меню NET ресивера не используются.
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
  function fmtDb(v) { return (v === null || v === undefined) ? '' : ((v > 0 ? '+' : (v < 0 ? '−' : '')) + Math.abs(v).toFixed(1) + ' дБ'); }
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
  function volTxt(v) { return (v === null || v === undefined) ? '—' : String(v / 2); }
  function render(d) {
    if (!d) return;
    for (var k in d) S[k] = d[k];
    var s = S;
    badge('pc-power', s.power);
    txt('pc-model', (s.model || '') + (s.port ? ' · порт ' + s.port : ''));
    txt('pc-vol', volTxt(s.volume));
    txt('pc-vol2', volTxt(s.volume));
    txt('pc-db', fmtDb(s.vol_db));
    txt('pc-mute', s.mute ? 'MUTE' : 'звук вкл.');
    txt('pc-in', s.input_name || s.input || '—');
    txt('pc-lm-live', s.listening_name || s.listening || '—');
    txt('pc-limit', (s.max_db === null || s.max_db === undefined) ? '' : ('предел громкости: ' + fmtDb(s.max_db)));
    seg('pseg-mute', s.mute === null || s.mute === undefined ? null : !!s.mute);
    fill('pc-input', s.inputs || [], s.input);
    fill('pc-lm', s.programs || [], s.listening);
    ['2', '3'].forEach(function (n) {
      var z = (s.zones || {})['zone' + n], box = $('pzone' + n);
      if (!box) return;
      box.style.display = z ? '' : 'none';
      if (!z) return;
      badge('pz' + n + '-pw', z.power);
      txt('pz' + n + '-vol', z.vol_db === null || z.vol_db === undefined ? '—' : fmtDb(z.vol_db));
      txt('pz' + n + '-mute', z.mute ? 'MUTE' : '');
      fill('pzin' + n, s.zone_inputs || s.inputs || [], z.input);
    });
  }
  function pc(cmd, arg, touchId) {
    if (touchId) touch(touchId);
    pending++;
    var body = 'cmd=' + encodeURIComponent(cmd);
    if (arg !== undefined && arg !== null && arg !== '') body += '&arg=' + encodeURIComponent(arg);
    fetch('/denon/cmd', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
      body: body
    }).then(function (r) { return r.json(); }).then(function (d) {
      pending--;
      var m = $('pc-msg');
      if (m) m.textContent = (d && d.ok) ? '' : ((d && d.error) ? d.error : 'ошибка');
      if (d && d.state) render(Object.assign({}, S, d.state));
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
    fetch('/denon/cmd', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
      body: 'cmd=raw&arg=' + encodeURIComponent(v)
    }).then(function (r) { return r.json(); }).then(function (d) {
      out.textContent = d && d.response ? d.response : JSON.stringify(d, null, 2);
    }).catch(function (e) { out.textContent = String(e); });
  }
  function poll(force) {
    if (pending > 0 && !force) return;
    fetch('/api/denon/live', {cache: 'no-store'})
      .then(function (r) { return r.json(); })
      .then(function (d) { if (d && d.ok) render(d); })
      .catch(function () {});
  }
  // крутилка громкости (как у Onkyo / Yamaha / Pioneer)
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


def denon_body(flash: str = "") -> str:
    from . import webui as _w
    from . import denon as _d
    mgr = _d.manager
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
            f'<td><form method="POST" action="/denon/select" style="display:inline">'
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
            '<div class="muted" style="margin-top:4px"><span id="pc-limit"></span></div>'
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
        '<input type="number" id="pc-voldb" min="-80" max="18" step="0.5" placeholder="-35.5" '
        'style="max-width:110px" onkeydown="if(event.key===\'Enter\'){pcVolDb();}">'
        '<button type="button" onclick="pcVolDb()">Установить</button>'
        '<span class="muted" style="font-size:12px">−80 … +18 дБ, шаг 0,5 (0 дБ = MV80)</span>')
    input_row = _row(
        "Вход",
        '<select id="pc-input" onchange="pcSel(this,\'input\')"></select>'
        + _btn("input", "◀", "ghost", "prev") + _btn("input", "▶", "ghost", "next"))
    lm_row = _row("Режим звука", '<select id="pc-lm" onchange="pcSel(this,\'listening\')"></select>')

    main_card = f"""
<div class="card">
  <h2>Denon / Marantz (AVR, telnet)</h2>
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
  <div class="muted" style="font-size:12.5px;margin-top:6px">Списки входов и режимов — общий набор для Denon и Marantz;
  лишнее для вашей модели ресивер молча игнорирует.</div>
  <div class="muted" id="pc-msg" style="min-height:18px;margin-top:6px"></div>
  </div>
  {zone("2")}{zone("3")}
</div>
"""

    play_card = """
<div class="card">
  <h3 style="margin:0 0 8px">Воспроизведение (DLNA)</h3>
  <div class="okpad five">
    <button type="button" class="ghost" onclick="pc('prev')">⏮</button>
    <button type="button" onclick="pc('play')">▶</button>
    <button type="button" class="ghost" onclick="pc('pause')">⏸</button>
    <button type="button" class="ghost" onclick="pc('stop')">⏹</button>
    <button type="button" class="ghost" onclick="pc('next')">⏭</button>
  </div>
  <p class="muted" style="margin:8px 0 0;font-size:12.5px">Треки запускает эмулятор: «▶ Играть на ресивере» в
  каталогах отдаёт ресиверу ссылку через UPnP AVTransport. Кнопки выше тоже работают через UPnP-рендерер ресивера.</p>
</div>
"""

    raw_card = """
<div class="card">
  <h3 style="margin:0 0 8px">Диагностика (Denon AVR control protocol)</h3>
  <div class="okrow"><div class="lbl">Команда</div><div class="okctl">
    <input type="text" id="pc-raw-in" placeholder="PW?  ·  ZM?  ·  MV?  ·  SI?  ·  MS?"
      onkeydown="if(event.key==='Enter'){pcRaw();}">
    <button type="button" onclick="pcRaw()">Отправить</button>
  </div></div>
  <pre class="okout" id="pc-raw-out">—</pre>
  <p class="muted" style="margin:8px 0 0;font-size:12.5px">Запросы заканчиваются на <code>?</code>:
  <code>PW?</code> питание, <code>MV?</code> громкость, <code>SI?</code> вход, <code>MS?</code> режим звука,
  <code>MU?</code> mute, <code>Z2?</code> / <code>Z3?</code> зоны, <code>ZM?</code> главная зона.
  Команды: <code>PWON</code> / <code>PWSTANDBY</code>, <code>ZMON</code> / <code>ZMOFF</code>, <code>MVUP</code> / <code>MVDOWN</code>,
  <code>MV50</code>, <code>MUON</code> / <code>MUOFF</code>, <code>SIDVD</code>, <code>MSSTEREO</code>.
  На неподдерживаемую команду ресивер не отвечает.</p>
</div>
"""

    found_card = f"""
<div class="card">
  <h3 style="margin:0 0 8px">Ресиверы Denon / Marantz в сети</h3>
  {table}
  <div class="row" style="margin-top:14px">
    <form method="POST" action="/denon/discover" style="display:inline">
      <button class="btn" type="submit">🔍 Обнаружить в сети</button>
    </form>
  </div>
  <form method="POST" action="/denon/select" class="row" style="gap:10px;align-items:flex-end">
    <div style="flex:1 1 180px;max-width:220px;min-width:0">
      <label style="margin-top:0">IP вручную</label>
      <input name="host" placeholder="192.168.1.10" required>
    </div>
    <div style="flex:0 1 110px;min-width:0">
      <label style="margin-top:0">Порт</label>
      <input name="port" type="number" value="23">
    </div>
    <button class="btn" type="submit">Подключить</button>
  </form>
  <p class="muted" style="margin-top:10px"><b>Протокол:</b> {html.escape(_d.PROTOCOL_TITLE)}.
  {html.escape(_d.PROTOCOL_NOTE)}</p>
  <p class="muted" style="margin-top:6px">Ресивер принимает мало telnet-соединений: закройте приложение Denon
  (AVR Remote / HEOS) и другие клиенты, если подключиться не получается. Из каталогов эмулятора («Каталоги» → ▶) трек
  запускается по DLNA через UPnP-рендерер ресивера (AVTransport).</p>
</div>
"""

    init_js = json.dumps(init, ensure_ascii=False).replace("</", "<\\/")
    return _w._OK_CSS + main_card + play_card + raw_card + found_card + _JS.replace("__INIT__", init_js)
