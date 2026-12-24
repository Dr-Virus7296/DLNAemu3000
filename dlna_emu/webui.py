"""Веб-панель управления DLNA-emu (отдельный порт)."""

from __future__ import annotations

import html
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

log = logging.getLogger("dlna_emu.webui")

_STATE: Dict[str, Any] = {}

# ============================================================
#  Буфер логов
# ============================================================

_LOG_BUFFER: deque = deque(maxlen=2000)
_LOG_LOCK = threading.Lock()
_LOG_COUNTER = 0
_LOG_COUNTER_LOCK = threading.Lock()
_LOG_HANDLER_INSTALLED = False
_STREAMS_INSTALLED = False


class _WebLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        global _LOG_COUNTER
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        with _LOG_COUNTER_LOCK:
            _LOG_COUNTER += 1
            idx = _LOG_COUNTER
        entry = {
            "i": idx,
            "t": record.created,
            "lvl": record.levelname,
            "n": record.name,
            "m": msg,
        }
        with _LOG_LOCK:
            _LOG_BUFFER.append(entry)


class _StreamTee:
    def __init__(self, original, name: str, level_name: str):
        self._original = original
        self._name = name
        self._level = level_name
        self._lock = threading.Lock()
        self._pending = ""

    def write(self, data):
        if not data:
            return 0
        try:
            self._original.write(data)
            self._original.flush()
        except Exception:
            pass
        with self._lock:
            self._pending += data
            while "\n" in self._pending:
                line, self._pending = self._pending.split("\n", 1)
                self._emit(line.rstrip("\r"))
        return len(data)

    def flush(self):
        try:
            self._original.flush()
        except Exception:
            pass

    def _emit(self, line: str):
        if not line:
            return
        global _LOG_COUNTER
        with _LOG_COUNTER_LOCK:
            _LOG_COUNTER += 1
            idx = _LOG_COUNTER
        with _LOG_LOCK:
            _LOG_BUFFER.append({
                "i": idx, "t": time.time(),
                "lvl": self._level, "n": self._name, "m": line,
            })

    def isatty(self):
        try:
            return self._original.isatty()
        except Exception:
            return False

    def fileno(self):
        return self._original.fileno()


def install_log_handler() -> None:
    global _LOG_HANDLER_INSTALLED, _STREAMS_INSTALLED
    if not _LOG_HANDLER_INSTALLED:
        h = _WebLogHandler()
        h.setLevel(logging.DEBUG)
        logging.getLogger().addHandler(h)
        _LOG_HANDLER_INSTALLED = True
    if not _STREAMS_INSTALLED:
        if not isinstance(sys.stdout, _StreamTee):
            sys.stdout = _StreamTee(sys.stdout, "stdout", "STDOUT")  # type: ignore
        if not isinstance(sys.stderr, _StreamTee):
            sys.stderr = _StreamTee(sys.stderr, "stderr", "STDERR")  # type: ignore
        _STREAMS_INSTALLED = True


# ============================================================
#  Состояние
# ============================================================

def set_state(**kwargs) -> None:
    _STATE.update(kwargs)


def _cfg() -> dict:
    return _STATE.get("cfg") or {}


def _config_path() -> str:
    return _STATE.get("config_path") or "config.yaml"


def _dz_cdn_blocked_html() -> str:
    """Список заблокированных CDN Deezer + галка «снять все блокировки» (для настроек)."""
    try:
        from .deezer_cdn import get_cdn_health
        items = get_cdn_health().blocked()
    except Exception:
        items = []
    if not items:
        return '<div class="muted" style="font-size:12px;margin:6px 0">Заблокированных CDN сейчас нет.</div>'
    import time as _t
    rows = "".join(
        f"<li><code>{html.escape(it['host'])}</code> — до "
        f"{_t.strftime('%d.%m.%Y %H:%M', _t.localtime(it['until']))}</li>"
        for it in items
    )
    return (
        '<label>Заблокированные CDN</label><ul>' + rows + '</ul>'
        '<label style="display:flex;align-items:center;gap:8px;color:var(--text);font-size:14px;margin:8px 0">'
        '<input type="checkbox" name="deezer_cdn_unblock" value="1" style="width:auto"> '
        'Снять все блокировки CDN при сохранении</label>'
    )


def _save_yaml(cfg: dict, path: str) -> None:
    try:
        import yaml
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, allow_unicode=True, default_flow_style=False, sort_keys=False)
    except Exception:
        lines = []
        for section, vals in cfg.items():
            if not isinstance(vals, dict):
                lines.append(f"{section}: {vals}")
                continue
            lines.append(f"{section}:")
            for k, v in vals.items():
                if isinstance(v, bool):
                    vv = "true" if v else "false"
                elif v is None:
                    vv = '""'
                else:
                    vv = str(v)
                lines.append(f"  {k}: {vv}")
            lines.append("")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))


# ============================================================
#  Шаблон (чёрно-белая тема: боковая панель + плеер-строка)
# ============================================================

_THEME_BOOT = (
    "(function(){try{if((document.documentElement.getAttribute('data-skin')||'default')!=='default')return;"
    "var t=localStorage.getItem('dlna-theme');"
    "if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);}catch(e){}})();"
)

def _skin_id() -> str:
    """Скин, выбранный в этом запросе (cookie dlna-skin); неизвестный/пустой → default."""
    from . import skins
    return skins.resolve(getattr(_REQ, "skin", ""), _config_path())


def _skin_from_request(handler) -> str:
    from . import skins
    try:
        return skins.skin_from_cookie(handler.headers.get("Cookie") or "")
    except Exception:
        return ""


def _skin_html_attr(skin: str) -> str:
    return f' data-skin="{skin}"'


def _skin_link(skin: str) -> str:
    """<link> на CSS скина; для default доп. CSS не нужен."""
    if not skin or skin == "default":
        return ""
    return f'<link rel="stylesheet" id="skin-css" href="/skins/{skin}.css">'


def _skin_picker_html(skin: str) -> str:
    from . import skins
    try:
        items = skins.list_skins(_config_path())
    except Exception:
        items = [{"id": "default", "name": "Default"}]
    opts = "".join(
        '<option value="%s"%s>%s</option>' % (html.escape(i["id"]), " selected" if i["id"] == skin else "",
                                              html.escape(i["name"]))
        for i in items)
    return ('<div class="skin-pick"><label for="skin-sel">Скин</label>'
            '<select id="skin-sel" title="Оформление панели">' + opts + '</select></div>')


_CSS = """
:root{
  --bg:#050505; --bg2:#0a0a0a; --card:#0e0e0e; --card2:#161616;
  --line:#222; --line2:#333; --text:#f5f5f5; --text2:#c8c8c8; --muted:#8a8a8a;
  --acc:#fff; --acc-fg:#000; --acc-soft:rgba(255,255,255,.08);
  --ok:#fff; --ok-bg:#1a1a1a; --err:#fff; --err-bg:#262626; --warn:#bdbdbd;
  --shadow:0 1px 0 rgba(255,255,255,.04) inset,0 10px 30px rgba(0,0,0,.45);
  --side:252px; --player:0px;
  --sans:"Inter",ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  --mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace;
  color-scheme:dark;
}
:root[data-theme=light]{
  --bg:#f4f4f4; --bg2:#fff; --card:#fff; --card2:#efefef;
  --line:#e3e3e3; --line2:#cfcfcf; --text:#0a0a0a; --text2:#333; --muted:#6c6c6c;
  --acc:#000; --acc-fg:#fff; --acc-soft:rgba(0,0,0,.06);
  --ok:#000; --ok-bg:#ececec; --err:#000; --err-bg:#e2e2e2; --warn:#555;
  --shadow:0 1px 2px rgba(0,0,0,.06),0 10px 30px rgba(0,0,0,.06);
  color-scheme:light;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;overflow-x:clip;font-family:var(--sans);background:var(--bg);color:var(--text);line-height:1.5;font-size:14px;
  -webkit-font-smoothing:antialiased;letter-spacing:-.003em}
::selection{background:var(--acc);color:var(--acc-fg)}
a{color:var(--text);text-decoration-color:var(--line2);text-underline-offset:3px}
a:hover{text-decoration-color:var(--text)}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:var(--line2);border-radius:10px;border:2px solid var(--bg)}
::-webkit-scrollbar-thumb:hover{background:var(--muted)}
::-webkit-scrollbar-track{background:transparent}

/* ---------- каркас ---------- */
.side{position:fixed;inset:0 auto 0 0;width:var(--side);background:var(--bg);border-right:1px solid var(--line);
  display:flex;flex-direction:column;padding:18px 14px 14px;z-index:30;overflow-y:auto;transition:transform .25s ease}
.brand{display:flex;align-items:center;gap:12px;padding:4px 8px 22px}
.mark{width:42px;height:42px;border-radius:12px;flex:none;line-height:0;box-shadow:0 0 0 1px rgba(128,128,128,.25)}
.mark svg{width:100%;height:100%;display:block;border-radius:12px}
.bname{font-weight:700;font-size:17px;letter-spacing:-.02em;line-height:1.1}
.bsub{font-family:var(--mono);font-size:10px;letter-spacing:.14em;color:var(--muted);margin-top:3px;text-transform:uppercase}
.navgrp{font-family:var(--mono);font-size:10px;letter-spacing:.16em;text-transform:uppercase;color:var(--muted);padding:16px 12px 6px}
.side a.nav{display:flex;align-items:center;gap:12px;padding:9px 12px;border-radius:10px;color:var(--muted);
  text-decoration:none;font-size:14px;font-weight:500;position:relative;transition:background .15s,color .15s}
.side a.nav svg{width:18px;height:18px;flex:none;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.side a.nav:hover{color:var(--text);background:var(--acc-soft)}
.side a.nav.active{color:var(--text);background:var(--card2);box-shadow:inset 0 0 0 1px var(--line2)}
.side a.nav.active::before{content:"";position:absolute;left:-14px;top:9px;bottom:9px;width:3px;border-radius:0 3px 3px 0;background:var(--acc)}
.side-foot{margin-top:auto;padding-top:14px;display:flex;flex-direction:column;gap:10px}
.srv{display:flex;align-items:center;gap:10px;padding:11px 12px;border:1px solid var(--line);border-radius:12px;background:var(--card)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--acc);box-shadow:0 0 0 3px var(--acc-soft);flex:none;animation:pulse 2.4s infinite}
@keyframes pulse{0%,100%{box-shadow:0 0 0 3px var(--acc-soft)}50%{box-shadow:0 0 0 6px transparent}}
.srv b{display:block;font-size:12.5px;font-weight:600}
.srv span{font-family:var(--mono);font-size:11px;color:var(--muted)}
.tgl{display:flex;gap:6px}
.tgl button{flex:1;background:transparent;border:1px solid var(--line);color:var(--muted);border-radius:9px;padding:8px;font-size:12px;cursor:pointer;
  display:flex;align-items:center;justify-content:center;gap:6px;font-family:inherit}
.tgl button:hover{color:var(--text);border-color:var(--line2)}
.tgl svg{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.skin-pick{display:flex;align-items:center;gap:8px}
.skin-pick label{margin:0;flex:none;font-family:var(--mono);font-size:10px;letter-spacing:.14em;text-transform:uppercase}
.skin-pick select{padding:7px 10px;font-size:12.5px}
.wrap{margin-left:var(--side);min-height:100vh}
.topbar{display:none;position:sticky;top:0;z-index:20;background:color-mix(in srgb,var(--bg) 88%,transparent);backdrop-filter:blur(10px);
  border-bottom:1px solid var(--line);padding:10px 14px;align-items:center;gap:12px}
.burger{background:transparent;border:1px solid var(--line);color:var(--text);border-radius:10px;width:38px;height:38px;padding:0;display:grid;place-items:center;cursor:pointer}
.burger svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round}
.topbar .t{font-weight:600}
.scrim{display:none;position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:25}
main{max-width:1060px;margin:0 auto;padding:34px 34px calc(var(--player) + 48px)}
.pagehead{margin:0 0 26px}
.eyebrow{font-family:var(--mono);font-size:11px;letter-spacing:.18em;text-transform:uppercase;color:var(--muted);margin-bottom:8px}
.pagehead h1{margin:0;font-size:40px;line-height:1.05;font-weight:700;letter-spacing:-.035em}

/* ---------- плеер-строка ---------- */
body.rx-on{--player:64px}
.player{position:fixed;left:var(--side);right:0;bottom:0;height:var(--player);z-index:20;display:flex;align-items:center;gap:16px;
  padding:0 26px;background:color-mix(in srgb,var(--bg) 90%,transparent);backdrop-filter:blur(14px);border-top:1px solid var(--line)}
.np-tile{width:48px;height:48px;border-radius:10px;background:var(--card2);border:1px solid var(--line2);display:grid;place-items:center;
  font-weight:700;font-size:18px;flex:none;text-transform:uppercase}
.np-main{min-width:0;flex:0 0 clamp(190px,27vw,400px);width:clamp(190px,27vw,400px);overflow:hidden}
.np-spacer{flex:1 1 0;min-width:0}
.np-title{font-weight:600;font-size:14.5px;white-space:nowrap;overflow:hidden;position:relative}
.np-title .mq{display:inline-block;white-space:nowrap;will-change:transform}
.np-title .mq-gap{display:inline-block;width:3em}
.np-title.mq-run{-webkit-mask-image:linear-gradient(90deg,transparent 0,#000 10px,#000 calc(100% - 14px),transparent 100%);
  mask-image:linear-gradient(90deg,transparent 0,#000 10px,#000 calc(100% - 14px),transparent 100%)}
.np-title.mq-run .mq{animation:mq var(--mq-dur,14s) linear infinite}
.np-title.mq-run:hover .mq{animation-play-state:paused}
@keyframes mq{from{transform:translateX(0)}to{transform:translateX(var(--mq-dist,-50%))}}
@media (prefers-reduced-motion:reduce){.np-title.mq-run .mq{animation:none}.np-title.mq-run .mq>span:nth-child(n+2){display:none}.np-title.mq-run{-webkit-mask-image:none;mask-image:none}}
.np-sub{font-family:var(--mono);font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.eq{display:flex;align-items:flex-end;gap:3px;height:22px;flex:none}
.eq i{display:block;width:3px;background:var(--acc);border-radius:2px;height:30%;animation:eq 1s ease-in-out infinite}
.eq i:nth-child(2){animation-delay:.18s}.eq i:nth-child(3){animation-delay:.36s}.eq i:nth-child(4){animation-delay:.1s}.eq i:nth-child(5){animation-delay:.28s}
@keyframes eq{0%,100%{height:25%}50%{height:100%}}
.player.idle .eq i{animation:none;height:18%;background:var(--line2)}
.player.idle .np-title{color:var(--muted);font-weight:500}
.player .np-art{width:48px;height:48px;border-radius:10px;object-fit:cover;background:var(--card2);border:1px solid var(--line2);flex:none}
.player .np-btns{display:flex;gap:6px;align-items:center;flex:none;min-width:max-content}
.player .np-btns button{min-width:36px;height:36px;padding:0 10px;border-radius:10px;font-size:14px}
.player .np-vol{display:flex;align-items:center;gap:6px;flex:none}
.player .np-vol button{min-width:32px;height:32px;padding:0;border-radius:8px}
.player .np-src{font-family:var(--mono);font-size:10px;color:var(--muted);letter-spacing:.06em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media (max-width:700px){
  body.rx-on{--player:64px}
  .player .eq,.player .np-spacer{display:none}
  .player{height:calc(var(--player) + env(safe-area-inset-bottom,0px));padding:0 10px env(safe-area-inset-bottom,0px);gap:8px;flex-wrap:nowrap;overflow:hidden}
  .player .np-art,.player .np-tile{width:42px;height:42px;border-radius:9px}
  .np-main{flex:1 1 0;width:auto;min-width:0}
  .player .np-btns{gap:4px}
  .player .np-btns button{min-width:34px;height:34px;padding:0 6px;font-size:13px}
  .player .np-vol{gap:4px}
  .player .np-vol button{min-width:30px;height:30px}
}
@media (max-width:420px){.player .np-vol{display:none}}


/* спойлеры настроек — не вылезают за экран */
details.settings-spoiler{
  background:var(--card);border:1px solid var(--line);border-radius:16px;
  margin-bottom:16px;box-shadow:var(--shadow);overflow:hidden;max-width:100%;
}
details.settings-spoiler>summary{
  cursor:pointer;list-style:none;padding:16px 22px;user-select:none;
  font-size:12px;font-weight:600;font-family:var(--mono);letter-spacing:.16em;
  text-transform:uppercase;color:var(--muted);display:flex;align-items:center;gap:10px;
}
details.settings-spoiler>summary::-webkit-details-marker{display:none}
details.settings-spoiler>summary::before{
  content:"";width:0;height:0;border-left:5px solid var(--acc);
  border-top:4px solid transparent;border-bottom:4px solid transparent;
  transition:transform .15s;flex:none;
}
details.settings-spoiler[open]>summary::before{transform:rotate(90deg)}
details.settings-spoiler[open]>summary{border-bottom:1px solid var(--line);color:var(--text)}
details.settings-spoiler .settings-body{padding:8px 22px 20px;max-width:100%;box-sizing:border-box}
details.settings-spoiler .settings-body label{margin-top:12px}
details.settings-spoiler .settings-nest{padding-top:16px}
details.settings-spoiler .settings-nest details.settings-spoiler{background:var(--card2);box-shadow:none}
.settings-link{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:16px 22px;margin-bottom:16px;
  background:var(--card2);border:1px solid var(--line);border-radius:16px;text-decoration:none;color:var(--muted);
  font-size:12px;font-weight:600;font-family:var(--mono);letter-spacing:.16em;text-transform:uppercase}
.settings-link:hover{color:var(--text);border-color:var(--line2)}
.settings-link i{font-style:normal;font-size:18px;letter-spacing:0}
.dev-row{display:flex;gap:12px;align-items:center;padding:10px 0;border-bottom:1px solid var(--line)}
.dev-row:last-child{border-bottom:none}
.dev-art{width:56px;height:56px;border-radius:10px;object-fit:cover;background:var(--card2);border:1px solid var(--line2);flex:none}
.dev-art-ph{width:56px;height:56px;border-radius:10px;background:var(--card2);border:1px solid var(--line2);
  display:grid;place-items:center;color:var(--muted);font-size:20px;flex:none}
.np-tile.has-cover{background-size:cover;background-position:center;color:transparent}

.np-count{font-family:var(--mono);font-size:11px;letter-spacing:.08em;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:5px 11px;white-space:nowrap;text-decoration:none}
.np-count:hover{color:var(--text);border-color:var(--line2)}

/* ---------- карточки и формы ---------- */
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:20px 22px;margin-bottom:16px;box-shadow:var(--shadow);transition:border-color .2s}
.card:hover{border-color:var(--line2)}
.card h2{margin:0 0 14px;font-size:12px;font-weight:600;font-family:var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--muted)}
.card h3{font-size:16px;letter-spacing:-.01em}
label{display:block;margin:14px 0 6px;color:var(--muted);font-size:12.5px;font-weight:500}
input,select,textarea{width:100%;padding:11px 13px;border-radius:10px;border:1px solid var(--line2);background:var(--bg2);color:var(--text);
  font-size:14px;font-family:inherit;transition:border-color .15s,box-shadow .15s}
input::placeholder,textarea::placeholder{color:var(--muted);opacity:.7}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--text);box-shadow:0 0 0 3px var(--acc-soft)}
input[type=checkbox],input[type=radio]{width:auto;accent-color:var(--acc)}
textarea{min-height:76px;font-family:var(--mono);font-size:12px}
.row{display:flex;gap:10px;flex-wrap:wrap;margin-top:16px;align-items:center}
button,.btn{appearance:none;border:1px solid var(--acc);border-radius:10px;padding:10px 18px;font-size:13.5px;font-weight:600;cursor:pointer;
  background:var(--acc);color:var(--acc-fg);text-decoration:none;display:inline-block;font-family:inherit;transition:transform .08s,opacity .15s,background .15s}
button:hover,.btn:hover{opacity:.88}
button:active,.btn:active{transform:translateY(1px)}
button:disabled{opacity:.35;cursor:not-allowed}
button.ghost,.btn.ghost{background:transparent;color:var(--text);border-color:var(--line2)}
button.ghost:hover,.btn.ghost:hover{background:var(--acc-soft);opacity:1;border-color:var(--muted)}
button.small,.btn.small{padding:6px 12px;font-size:12.5px;border-radius:8px}
.muted{color:var(--muted);font-size:13px}
.badge{white-space:nowrap;flex:none;display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;font-size:11.5px;font-weight:600;font-family:var(--mono);letter-spacing:.04em}
.badge.ok{background:var(--acc);color:var(--acc-fg)}
.badge.off{background:transparent;color:var(--muted);border:1px dashed var(--line2)}
.badge.err{background:#d93a3a;color:#fff;border:1px solid #ff8a8a;cursor:help}
.flash.err.auth-banner{border-left:5px solid #d93a3a;background:rgba(217,58,58,.14)}
.auth-banner::before{display:none}
.auth-banner b{color:#ff6b6b}
.flash{background:var(--ok-bg);color:var(--text);border:1px solid var(--line2);border-left:3px solid var(--acc);padding:12px 16px;border-radius:12px;margin-bottom:18px}
.flash.err{background:var(--err-bg);border-left-style:double;border-left-width:5px}
.flash.err::before{content:"! ";font-weight:800}
table{width:100%;border-collapse:collapse;font-size:13px}
th{font-family:var(--mono);font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);font-weight:500}
td,th{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line)}
tr:last-child td{border-bottom:0}
/* списки плейлистов: путь к файлу не раздувает строку, на телефоне — карточками */
table.pl-table td.pl-path code{display:block;max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (max-width:700px){
  table.pl-table,table.pl-table tbody{display:block}
  table.pl-table tr.pl-head{display:none}
  table.pl-table tr{display:block;padding:12px 0;border-bottom:1px solid var(--line)}
  table.pl-table tr:last-child{border-bottom:0}
  table.pl-table td{display:block;padding:2px 0;border:0}
  table.pl-table td.pl-name{font-size:15px;overflow-wrap:anywhere}
  table.pl-table td.pl-count{color:var(--muted)}
  table.pl-table td.pl-count::after{content:" " attr(data-unit)}
  table.pl-table td.pl-path code{max-width:100%;font-size:11px}
  table.pl-table td.pl-act{padding-top:8px;white-space:normal !important}
}
code{background:var(--card2);border:1px solid var(--line);padding:1px 7px;border-radius:6px;font-size:12px;font-family:var(--mono)}
hr{border:0;border-top:1px solid var(--line);margin:18px 0}
details>summary{cursor:pointer}
.logs{background:var(--bg2);font-family:var(--mono);font-size:12px;line-height:1.55;padding:14px;border-radius:12px;height:62vh;min-height:320px;overflow-y:auto;
  white-space:pre-wrap;word-break:break-word;color:var(--text2);border:1px solid var(--line)}
.logs .lvl-ERROR,.logs .lvl-STDERR{color:var(--acc-fg);background:var(--acc);font-weight:700;padding:0 4px;border-radius:3px}
.logs .lvl-WARNING{color:var(--text);font-weight:600;text-decoration:underline;text-decoration-style:dotted}
.logs .lvl-INFO{color:var(--text2)}
.logs .lvl-DEBUG{color:var(--muted)}
.logs .lvl-STDOUT{color:var(--text2)}
.logs .ts{color:var(--muted);margin-right:6px}
.logs .name{color:var(--text);opacity:.65}
.logs-toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
.search-card{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:13px 16px;margin-bottom:10px;display:flex;gap:14px;align-items:center;flex-wrap:wrap;transition:border-color .15s,background .15s}
.search-card:hover{border-color:var(--line2);background:var(--card2)}
.search-card .name{font-weight:600;color:var(--text)}
.s-art{display:inline-flex;align-items:center;justify-content:center;position:relative;width:48px;height:48px;flex:none;margin-right:10px;vertical-align:middle;border-radius:8px;overflow:hidden;background:var(--card2);font-size:20px}
.s-art.round{border-radius:50%}
.s-art img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.search-card .desc{color:var(--muted);font-size:13px}
.search-card .actions{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap;align-items:center;min-width:0;max-width:100%}
.search-card .actions button,.search-card .actions .btn,.ex-acts button{white-space:nowrap}
.search-card .actions .dl-ctl,.ex-acts .dl-ctl{margin-left:0;max-width:100%;flex-wrap:wrap}
.search-card .actions .dl-ctl select,.ex-acts .dl-ctl select{flex:none;min-width:5.2em}
.ex-num{min-width:2.4em;font-family:var(--mono);font-size:12px;color:var(--muted);flex:none}
.ex-main{min-width:0;flex:1;overflow-wrap:anywhere}
.ex-sub{font-size:12.5px;color:var(--muted)}
.ex-dur{font-family:var(--mono);font-size:12px;color:var(--muted);flex:none}
.ex-acts{display:flex;gap:8px;align-items:center;flex-wrap:wrap;flex:none;max-width:100%}
.ex-acts form{margin:0;display:inline}
img{border-radius:6px}
img:not(.dev-art):not(.color-img){filter:grayscale(1)}   /* .color-img — обложки плеера остаются цветными */
/* интерфейс монохромный, но карточка «Устройства онлайн» показывает цветные обложки */
main>*:not(.keep-color){filter:grayscale(1)}
.keep-color h2,.keep-color p,.keep-color .dev-meta,.keep-color .dev-title,.keep-color .dev-art-ph{filter:grayscale(1)}
.keep-color .dev-art{filter:none}
.dev-art-wrap{display:block;flex:none;line-height:0}
.icon-btn{display:inline-grid;place-items:center;width:28px;height:28px;padding:0;margin-left:6px;vertical-align:middle;border-radius:50%;
  background:transparent;border:1px solid var(--line2);color:var(--muted);cursor:pointer}
.icon-btn:hover{color:var(--text);border-color:var(--text)}
.icon-btn svg{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.icon-btn.spin svg{animation:rot .8s linear infinite}
@keyframes rot{to{transform:rotate(360deg)}}
a.open-link{color:inherit;text-decoration:none;border-bottom:1px dashed var(--line2)}
a.open-link:hover{border-bottom-color:var(--text)}
a.open-link::after{content:" ›";color:var(--muted)}
a.stat-link{display:block;text-decoration:none;color:inherit}
a.stat-link:hover{border-color:var(--text)}
.stat form.inl{display:inline}
.ex-row{display:flex;align-items:center;gap:10px;padding:7px 4px;border-bottom:1px solid var(--line)}
.ex-row:last-child{border-bottom:0}
.ex-row a{color:var(--text);text-decoration:none}
.ex-row a:hover{text-decoration:underline}
.ex-sel{display:flex;gap:8px;align-items:center;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--line);font-size:13px;overflow-wrap:anywhere}
/* статистика */
.bar{height:8px;background:var(--card2);border:1px solid var(--line);border-radius:6px;overflow:hidden}
.bar>i{display:block;height:100%;background:var(--acc)}
.ybars{display:grid;grid-template-columns:repeat(12,1fr);gap:8px;align-items:end}
.ybar{display:flex;flex-direction:column;align-items:center;gap:6px;min-width:0}
.ycol{width:100%;height:110px;display:flex;align-items:flex-end;background:var(--bg2);border:1px solid var(--line);border-radius:8px;overflow:hidden}
.ycol>i{display:block;width:100%;background:var(--acc);min-height:2px}
.ybar span{font-family:var(--mono);font-size:10.5px;color:var(--muted)}
.st-table td:nth-child(2){overflow-wrap:anywhere}
.rh-table td{vertical-align:middle}
/* топ треков на телефоне: карточкой — название в строку, ниже площадка · прослушивания · время */
@media (max-width:700px){
  table.tt-table,table.tt-table tbody{display:block}
  table.tt-table tr.tt-head{display:none}
  table.tt-table tr{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 12px;padding:10px 0;border-bottom:1px solid var(--line)}
  table.tt-table tr:last-child{border-bottom:0}
  table.tt-table td{display:block;padding:0;border:0}
  table.tt-table td.tt-n{flex:0 0 1.8em;color:var(--muted);font-family:var(--mono);font-size:12px}
  table.tt-table td.tt-t{flex:1 1 calc(100% - 2.6em);min-width:0;overflow-wrap:break-word;word-break:normal}
  table.tt-table td.tt-s,table.tt-table td.tt-p,table.tt-table td.tt-d{font-size:12px;color:var(--muted)}
  table.tt-table td.tt-s{margin-left:calc(1.8em + 12px)}
  table.tt-table td.tt-p::after{content:" " attr(data-unit)}
}
@media (max-width:700px){.ybars{gap:4px}.ybar span{font-size:9px}.stats{grid-template-columns:1fr 1fr}}


/* ---------- статус ---------- */
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:16px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px 18px;min-width:0;transition:border-color .2s}
.stat:hover{border-color:var(--line2)}
.stat-k{font-family:var(--mono);font-size:10.5px;letter-spacing:.16em;text-transform:uppercase;color:var(--muted)}
.stat-v{font-size:26px;font-weight:700;letter-spacing:-.03em;margin:8px 0 4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stat-s{font-size:12.5px;color:var(--muted)}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px}
.tile{position:relative;background:var(--bg2);border:1px solid var(--line);border-radius:14px;padding:15px 16px 14px;min-height:112px;transition:border-color .15s,transform .15s,background .15s}
.tile:hover{border-color:var(--text);background:var(--card2);transform:translateY(-2px)}
.tile-top{display:flex;justify-content:space-between;align-items:center;gap:8px}
.tile-name{font-weight:600;font-size:15px;letter-spacing:-.01em}
.tile-meta{margin-top:12px;font-size:12.5px;color:var(--muted);line-height:1.55}
.tile-meta b{color:var(--text)}
.tile-meta code{display:block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:4px;direction:rtl;text-align:left}
.tile-name{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tile-go{position:absolute;right:14px;bottom:12px;text-decoration:none;font-size:18px;color:var(--muted);transition:transform .15s,color .15s}
.tile:hover .tile-go{color:var(--text);transform:translateX(3px)}
@media (max-width:900px){.stats{grid-template-columns:repeat(2,1fr)}.stat-v{font-size:21px}}

/* ---------- адаптив ---------- */
@media (max-width:900px){
  .side{transform:translateX(-100%);box-shadow:var(--shadow)}
  body.nav-open .side{transform:none}
  body.nav-open .scrim{display:block}
  .wrap{margin-left:0}
  .topbar{display:flex}
  .player{left:0;padding:0 14px;gap:12px}
  main{padding:22px 14px calc(var(--player) + 36px)}
  .pagehead h1{font-size:30px}
  .np-count{display:none}
  main{min-width:0}
  .card{padding:16px 16px}
  .tbl-scroll{overflow-x:auto}
  /* список ресиверов карточками */
  table.tbl,table.tbl tbody{display:block}
  table.tbl thead{display:none}
  table.tbl tr{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px;align-items:center;padding:10px 0;border-bottom:1px solid var(--line)}
  table.tbl tr:last-child{border-bottom:0}
  table.tbl td{display:block;padding:0;border:0;min-width:0;overflow-wrap:anywhere}
  table.tbl td:nth-child(1){grid-column:1}
  table.tbl td:nth-child(2){grid-column:1;font-family:var(--mono);font-size:12px}
  table.tbl td:nth-child(3){grid-column:1;font-family:var(--mono);font-size:11px}
  table.tbl td:nth-child(4){grid-column:2;grid-row:1 / span 3}
}
/* списки найденного (альбомы / синглы / треки): название на всю ширину, кнопки — отдельной строкой ниже */
@media (max-width:700px){
  .search-card{gap:10px;padding:12px 12px}
  .search-card>div:first-child{flex:1 1 100%;min-width:0;overflow-wrap:anywhere}
  .search-card .actions{margin-left:0;flex:1 1 100%;gap:8px}
  .ex-row{flex-wrap:wrap;align-items:flex-start;gap:6px 10px;padding:11px 2px}
  .ex-num{min-width:1.8em;padding-top:2px}
  .ex-main{flex:1 1 0}
  .ex-dur{padding-top:2px}
  .ex-acts{flex:1 0 100%;margin-left:calc(1.8em + 10px);max-width:calc(100% - 1.8em - 10px)}
  .ex-acts:empty{display:none}
}
"""

_ICONS = {
    "status": '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>',
    "current": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "radio": '<circle cx="12" cy="12" r="2"/><path d="M16.2 7.8a6 6 0 010 8.4M7.8 16.2a6 6 0 010-8.4M19 5a10 10 0 010 14M5 19A10 10 0 015 5"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    "favorites": '<path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z"/>',
    "settings": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    "logs": '<path d="M4 17l6-5-6-5M12 19h8"/>',
    "usb": '<path d="M9 18V6l10-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/>',
    "stats": '<path d=\"M4 20V10M10 20V4M16 20v-8M22 20H2\"/>',
    "radiohist": '<path d=\"M3 12a9 9 0 109-9 9 9 0 00-6.4 2.6L3 8\"/><path d=\"M3 3v5h5M12 7v5l3 2\"/>',
    "onkyo": '<path d="M4 8h16v8H4z"/><path d="M8 12h.01M12 12h.01M16 12h.01"/><path d="M2 12h2M20 12h2"/>',
    "yamaha": '<path d="M4 8h16v8H4z"/><path d="M8 12h.01M12 12h.01M16 12h.01"/><path d="M2 12h2M20 12h2"/>',
    "pioneer": '<path d="M4 8h16v8H4z"/><path d="M8 12h.01M12 12h.01M16 12h.01"/><path d="M2 12h2M20 12h2"/>',
    "denon": '<path d="M4 8h16v8H4z"/><path d="M8 12h.01M12 12h.01M16 12h.01"/><path d="M2 12h2M20 12h2"/>',
    "browse": '<path d="M3 7h18M3 12h18M3 17h12"/>',
    "player": '<circle cx="12" cy="12" r="9"/><path d="M10 8.6l5.4 3.4-5.4 3.4z"/>',
    "listen": '<path d="M4 14v-2a8 8 0 0116 0v2"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/>',
}

_RX_TITLES = {"onkyo": "Onkyo", "yamaha": "Yamaha", "pioneer": "Pioneer", "denon": "Denon / Marantz"}


def _rx_label(brand: str) -> str:
    """Название вкладки ресивера: марка + модель, если ресивер уже найден."""
    name = _RX_TITLES.get(brand, brand)
    try:
        act = getattr(_rx_module(brand).manager, "active", None)
        model = str(getattr(act, "model", "") or "").strip() if act else ""
        if model and model.lower() not in name.lower():
            name = f"{name} {model}"
    except Exception:   # noqa: BLE001
        pass
    return name


_NAV = [
    ("Обзор", [("status", "/", "Статус")]),
    ("Музыка", [
        ("search", "/search", "Поиск"),
        ("radiohist", "/radio-history", "Ротация радио"),
        ("stats", "/stats", "Статистика"),
        ("favorites", "/favorites", "Избранное"),
        ("current", "/current", "Текущие плейлисты"),
    ]),
    # «Воспроизведение»: «Этот браузер» — всегда; по вкладке на каждый включённый ресивер (собираются в _page)
    ("Воспроизведение", [("listen", "/listen", "Этот браузер"), ("player", "/player", "Ресивер")]),
    ("Система", [("settings", "/settings", "Настройки"), ("logs", "/logs", "Консоль")]),
]

_EYEBROW = {
    "status": "Обзор", "settings": "Конфигурация", "radio": "Конфигурация",
    "stats": "Музыка", "radiohist": "Музыка", "usb": "Источники", "search": "Источники",
    "favorites": "Библиотека", "current": "Библиотека", "logs": "Система",
    "onkyo": "Ресивер", "yamaha": "Ресивер", "pioneer": "Ресивер", "denon": "Ресивер", "browse": "Ресивер",
    "player": "Воспроизведение", "listen": "Воспроизведение",
}

# Самым первым скриптом страницы: запросы адресуем ресиверу открытой вкладки (?rx=<марка>) ещё до того, как
# скрипты страницы начнут опрос (иначе первый опрос плеера уходил «ресиверу по умолчанию» и мелькал чужой трек).
_RX_BOOT = r"""
(function(){
  var of=window.fetch&&window.fetch.bind(window);if(!of)return;
  function brand(){
    if(window.PAGE_RX)return window.PAGE_RX;
    var v='';try{v=localStorage.getItem('dlna-out')||'';}catch(e){}
    return v.indexOf('rx:')===0?v.slice(3):'';
  }
  window.fetch=function(i,o){
    try{
      var b=brand();
      if(b&&typeof i==='string'){
        var u=new URL(i,location.href);
        if(u.origin===location.origin&&!/^\/(app|skins|stream|cover|static)\//.test(u.pathname)&&!u.searchParams.has('rx')){
          u.searchParams.set('rx',b);i=u.pathname+u.search+u.hash;}
      }
    }catch(e){}
    return of(i,o);
  };
})();
"""

_PAGE_JS = """
(function(){
  var b=document.body;
  function $(i){return document.getElementById(i);}
  var burger=$('burger'),scrim=$('scrim');
  if(burger)burger.onclick=function(){b.classList.toggle('nav-open');};
  if(scrim)scrim.onclick=function(){b.classList.remove('nav-open');};
  function theme(t){
    document.documentElement.setAttribute('data-theme',t);
    try{localStorage.setItem('dlna-theme',t);}catch(e){}
  }
  var d=$('th-dark'),l=$('th-light');
  if(d)d.onclick=function(){theme('dark');};
  if(l)l.onclick=function(){theme('light');};
  var sk=$('skin-sel');
  if(sk)sk.onchange=function(){
    try{document.cookie='dlna-skin='+encodeURIComponent(sk.value)+'; path=/; max-age=31536000; SameSite=Lax';}catch(e){}
    location.reload();
  };
})();
"""


_CSS += """
.rx-only{display:none !important}
body.rx-on .rx-only{display:inline-block !important}
.dl-ctl{display:inline-flex;align-items:center;gap:6px;vertical-align:middle;margin-left:4px}
.dl-ctl select{width:auto;min-width:0;padding:5px 8px;font-size:12.5px;height:auto}
.dl-ctl button[disabled]{opacity:.45;cursor:not-allowed}
.rx-toasts{position:fixed;right:18px;bottom:calc(var(--player,0px) + 18px);z-index:60;display:flex;flex-direction:column;gap:8px;
  max-width:min(420px,calc(100vw - 36px))}
.rx-toast{padding:10px 14px;border-radius:12px;background:var(--card2);border:1px solid var(--line2);box-shadow:var(--shadow);
  font-size:13.5px;line-height:1.35;overflow-wrap:anywhere}
.rx-toast.err{border-color:#b4443c}
.rx-toast small{display:block;color:var(--muted);font-size:12px;margin-top:2px}
.rx-dlq{position:fixed;inset:0;z-index:80;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;padding:16px}
.rx-dlq-box{background:var(--card2);border:1px solid var(--line2);border-radius:14px;box-shadow:var(--shadow);padding:16px;width:min(420px,100%);display:flex;flex-direction:column;gap:10px}
.rx-dlq-h{font-size:16px;font-weight:600}
.rx-dlq-s{font-size:13px;color:var(--muted);overflow-wrap:anywhere}
.rx-dlq-o{display:block;width:100%;text-align:left;background:var(--card);border:1px solid var(--line);color:var(--text);border-radius:12px;padding:12px 14px;cursor:pointer;font-size:14px}
.rx-dlq-o:hover{border-color:var(--acc)}
.rx-dlq-o small{display:block;color:var(--muted);font-size:12px;margin-top:2px;overflow-wrap:anywhere}
.rx-dlq-c{align-self:flex-end}
"""

_RX_JS = r"""
(function(){
  function toast(id,msg,sub,kind,ttl){
    var box=document.getElementById('rx-toasts');
    if(!box){box=document.createElement('div');box.id='rx-toasts';box.className='rx-toasts';document.body.appendChild(box);}
    var t=document.getElementById('rxt-'+id);
    if(!t){t=document.createElement('div');t.id='rxt-'+id;box.appendChild(t);}
    t.className='rx-toast'+(kind==='err'?' err':'');
    t.textContent=msg; if(sub){var s=document.createElement('small');s.textContent=sub;t.appendChild(s);}
    if(t._h)clearTimeout(t._h);
    if(ttl){t._h=setTimeout(function(){if(t.parentNode)t.parentNode.removeChild(t);},ttl);}
  }
  window.rxToast=toast;
  var enc=encodeURIComponent;
  function form(o){var a=[];for(var k in o){if(o[k]!==undefined&&o[k]!==null)a.push(enc(k)+'='+enc(o[k]));}return a.join('&');}

  window.dlnaSearchParams=function(f){
    var params=new URLSearchParams(new FormData(f));
    if(location.pathname==='/search'&&params.get('type')==='track'&&!params.get('list_artist_id')){
      var rows=Array.from(document.querySelectorAll('form.rx-play'));
      var start=rows.indexOf(f);
      if(start>=0){
        var hits=rows.slice(start).map(function(r){return new URLSearchParams(new FormData(r))})
          .filter(function(r){return r.get('site')===params.get('site')&&r.get('type')==='track'&&r.get('track_id')})
          .slice(0,300).map(function(r){return {id:r.get('track_id'),title:r.get('name')||r.get('title'),artist:r.get('artist'),album:r.get('album'),duration:r.get('duration')}});
        if(hits.length)params.set('search_tracks',JSON.stringify(hits));
      }
    }
    return params;
  };
  /* ▶ из поиска — без перезагрузки страницы */
  document.addEventListener('submit',function(e){
    var f=e.target; if(!f||!f.classList||!f.classList.contains('rx-play'))return;
    e.preventDefault();
    var b=f.querySelector('button'); if(b)b.disabled=true;
    var title=(f.querySelector('[name=title]')||{}).value||'';
    var params=window.dlnaSearchParams(f);
    toast('play','▶ Запускаю на ресивере…',title,'',0);
    fetch('/search/play',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},
      body:params.toString()})
      .then(function(r){return r.json();})
      .then(function(d){ if(d&&d.ok)toast('play','▶ '+(d.title||title),d.note||'','',5000);
        else toast('play','Не удалось запустить',(d&&d.error)||'','err',9000); })
      .catch(function(x){toast('play','Нет связи с сервером',String(x),'err',6000);})
      .then(function(){if(b)b.disabled=false;});
  },true);

  /* ⬇ скачивание: очередь на сервере, прогресс опросом */
  var mine={}, timer=null;
  function pollJobs(){
    fetch('/api/download/jobs',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){
      var left=0;
      (d.jobs||[]).forEach(function(j){
        if(!mine[j.id])return;
        var name=j.label||j.title||'';
        if(j.state==='done'){
          var f=(j.files||[]).slice(-1)[0]||'';
          toast(j.id,'✔ Скачано: '+name,(j.kind==='track'?f:(j.done+' из '+j.total+(j.error?' · '+j.error:'')+' · '+f.replace(/[\/][^\/]*$/,''))),'',12000);
          delete mine[j.id];
        }else if(j.state==='error'){
          toast(j.id,'Ошибка загрузки: '+name,j.error||'','err',12000); delete mine[j.id];
        }else{
          left++;
          toast(j.id,(j.state==='queued'?'⏳ В очереди: ':'⬇ Скачиваю: ')+name,
            (j.total>1?(j.done+' из '+j.total):(j.bytes?(Math.round(j.bytes/1048576*10)/10+' МБ'):''))
              +(j.speed>0?' · '+(Math.round(j.speed/1048576*10)/10)+' МБ/с':''),'',0);
        }
      });
      if(!left&&timer){clearInterval(timer);timer=null;}
    }).catch(function(){});
  }
  function rxToServer(p){
    fetch('/download',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},body:form(p)})
      .then(function(r){return r.json();}).then(function(d){
        if(d&&d.ok){mine[d.job]=1;toast(d.job,'⏳ В очереди: '+(p.title||p.label||''),'','',0);
          if(!timer){timer=setInterval(pollJobs,1500);} pollJobs();}
        else toast('dl','Не удалось начать загрузку',(d&&d.error)||'','err',9000);
      }).catch(function(x){toast('dl','Нет связи с сервером',String(x),'err',6000);});
  }
  /* ⬇ на этот компьютер: файл идёт прямо в браузер (через сервер, без временных файлов).
     Есть «Сохранить как…» (Chrome/Edge, https или localhost) — спрашиваем, куда; иначе обычная загрузка браузера. */
  function rxToPc(p){
    var url='/download/file?'+form({site:p.site,id:p.id,artist:p.artist||'',title:p.title||'',album:p.album||'',fmt:p.fmt||'',page_url:p.page_url||''});
    var label=p.title||p.id||'';
    function viaLink(){
      var a=document.createElement('a'); a.href=url; a.download=''; a.style.display='none';
      document.body.appendChild(a); a.click(); setTimeout(function(){if(a.parentNode)a.parentNode.removeChild(a);},1500);
      toast('pc','⬇ Скачивание на этот компьютер: '+label,'Файл сохранится так, как настроено в браузере','',7000);
    }
    if(!window.showSaveFilePicker||!window.isSecureContext||!window.AbortController){viaLink();return;}
    var ctl=new AbortController();
    toast('pc','⏳ Готовлю файл: '+label,'','',0);
    fetch(url,{signal:ctl.signal}).then(function(r){
      if(!r.ok)return r.json().catch(function(){return {};}).then(function(d){throw new Error((d&&d.error)||('HTTP '+r.status));});
      var xn=r.headers.get('X-File-Name'), fn='';
      try{fn=xn?decodeURIComponent(xn):'';}catch(x){fn='';}
      if(!fn)fn=((p.artist?p.artist+' - ':'')+(label||'track')).replace(/[\\\/:*?"<>|]+/g,'_')+'.mp3';
      return window.showSaveFilePicker({suggestedName:fn}).then(function(h){return h.createWritable();}).then(function(w){
        toast('pc','⬇ Сохраняю: '+fn,'','',0);
        return r.body.pipeTo(w);
      }).then(function(){toast('pc','✔ Сохранено: '+fn,'','',8000);});
    }).catch(function(e){
      if(e&&e.name==='SecurityError'){ctl.abort();viaLink();return;}   // браузер счёл, что клик был слишком давно
      if(e&&e.name==='AbortError'){ctl.abort();toast('pc','Сохранение отменено','','',3000);return;}
      toast('pc','Не удалось скачать',(e&&e.message)||String(e),'err',9000);
    });
  }
  /* выбор для одного трека, когда на сервере задана папка загрузок */
  function rxAsk(p,dir){
    var old=document.getElementById('rx-dlq'); if(old&&old.parentNode)old.parentNode.removeChild(old);
    var ov=document.createElement('div'); ov.id='rx-dlq'; ov.className='rx-dlq';
    var box=document.createElement('div'); box.className='rx-dlq-box'; ov.appendChild(box);
    function txt(cls,t){var e=document.createElement('div');e.className=cls;e.textContent=t;return e;}
    function close(){if(ov.parentNode)ov.parentNode.removeChild(ov);document.removeEventListener('keydown',esc);}
    function esc(e){if(e.key==='Escape')close();}
    function opt(title,sub,fn){
      var b=document.createElement('button'); b.type='button'; b.className='rx-dlq-o';
      var t=document.createElement('b'); t.textContent=title; var s=document.createElement('small'); s.textContent=sub;
      b.appendChild(t); b.appendChild(s); b.addEventListener('click',function(){close();fn();}); return b;
    }
    box.appendChild(txt('rx-dlq-h','Скачать трек'));
    box.appendChild(txt('rx-dlq-s',[p.artist,p.title].filter(Boolean).join(' — ')));
    box.appendChild(opt('На этот компьютер','Сохранить файл через браузер',function(){rxToPc(p);}));
    box.appendChild(opt('В хранилище сервера',dir||'Папка из Настройки → Загрузки',function(){rxToServer(p);}));
    var c=document.createElement('button'); c.type='button'; c.className='small ghost rx-dlq-c'; c.textContent='Отмена'; c.addEventListener('click',close);
    box.appendChild(c);
    ov.addEventListener('click',function(e){if(e.target===ov)close();});
    document.addEventListener('keydown',esc);
    document.body.appendChild(ov);
  }
  window.rxDownload=function(p){
    var single=(p.kind||'track')==='track'&&p.site!=='akniga';
    fetch('/api/download/jobs',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){
      var on=!!(d&&d.enabled);
      if(single){ if(on)rxAsk(p,d.dir||''); else rxToPc(p); }
      else if(on)rxToServer(p);
      else toast('dl','Не удалось начать загрузку','Альбомы, плейлисты и книги скачиваются в хранилище сервера: укажите папку в Настройки → Загрузки','err',9000);
    }).catch(function(x){toast('dl','Нет связи с сервером',String(x),'err',6000);});
  };
  document.addEventListener('click',function(e){
    var b=e.target.closest&&e.target.closest('[data-dl]'); if(!b||b.disabled)return;
    e.preventDefault();
    var p; try{p=JSON.parse(b.getAttribute('data-dl'));}catch(x){return;}
    var sel=b.parentNode.querySelector('select.dl-fmt'); if(sel)p.fmt=sel.value;
    var w=b.parentNode.querySelector('select.dl-what');
    if(w&&w.value!==p.kind){            // выбран не тот вариант, что в кнопке: альбом/плейлист трека
      p.kind=w.value; p.artist=''; p.page_url='';
      if(p.kind==='album_of_track')p.title=p.album||p.title;
    }
    window.rxDownload(p);
  });
})();
"""


def _svg(name: str) -> str:
    return (
        '<svg viewBox="0 0 24 24" aria-hidden="true">' + _ICONS.get(name, "") + "</svg>"
    )


_EMBED_CSS = """
body.embed{background:var(--card);min-height:0}
body.embed main{max-width:none;margin:0;padding:16px 18px 28px}
body.embed .card{background:transparent;border:0;box-shadow:none;padding:0;border-radius:0}
body.embed .b-wrap{max-width:none}
/* консоль в приложении: высота в vh в WebView схлопывается до одной строки — задаём в px */
body.embed .logs{height:480px;min-height:320px;padding:10px;font-size:11.5px}
"""


# страница каталога в iframe грузится долго, пока ресивер открывает папку: сообщаем родителю («Воспроизведение»),
# чтобы он показал спиннер и уведомление (клик по ссылке/папке/▶ или отправка формы)
_EMBED_LOADING_JS = ("<script>(function(){var s=false;function go(){if(s)return;s=true;"
                     "try{parent.postMessage('rx-loading',location.origin);}catch(e){}}"
                     "document.addEventListener('click',function(e){if(e.defaultPrevented||e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey)return;"
                     "var a=e.target.closest&&e.target.closest('a[href]');if(!a||a.target||a.hasAttribute('download'))return;"
                     "var h=a.getAttribute('href')||'';if(h.charAt(0)==='#'||/^javascript:/i.test(h))return;go();});"
                     "document.addEventListener('submit',function(e){if(!e.defaultPrevented)go();});"
                     "window.addEventListener('pageshow',function(){s=false;});})();</script>")


from .local_web import page_parts as _lw_parts   # «Этот браузер»: переключатель, плеер, перехват ▶
_LW = _lw_parts()


def _embed_doc(title: str, body: str, flash_html: str, flash: str) -> bytes:
    """Каталог внутри вкладки «Каталоги» страницы «Воспроизведение»: без меню, шапки и нижнего плеера."""
    # после успешного ▶ сообщаем родительской странице — пусть сразу обновит «что играет»
    notify = ("<script>try{parent.postMessage('rx-played',location.origin);}catch(e){}</script>"
              if (flash or "").startswith("▶") else "")
    _skin = _skin_id()
    doc = f"""<!DOCTYPE html>
<html lang="ru" data-theme="dark"{_skin_html_attr(_skin)}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark light">
<link rel="icon" href="{_LOGO_FAVICON}">
<title>{html.escape(title)}</title>
<script>{_THEME_BOOT}</script>
<script>{_RX_BOOT}</script>
<style>{_CSS}{_EMBED_CSS}{_LW["css"]}</style>
{_skin_link(_skin)}
</head>
<body class="embed">
<script>{_LW["js"]}</script>
<main>{flash_html}{body}</main>
{notify}
{_EMBED_LOADING_JS}
</body>
</html>"""
    return doc.encode("utf-8")


def _page(title: str, body: str, flash: str = "", active: str = "", embed: bool = False) -> bytes:
    if active == "search":
        try:
            body = _inject_rx_buttons(body)
        except Exception:
            log.exception("inject rx buttons")
    if flash:
        is_err = "лимит" in flash.lower() or "ошибка" in flash.lower() or "не удалось" in flash.lower()
        cls = "flash err" if is_err else "flash"
        flash_html = f'<div class="{cls}">{html.escape(flash)}</div>'
    else:
        flash_html = ""
    try:                                          # токен площадки не работает — видно на любой странице
        from . import auth_watch
        if active == "status":
            auth_watch.poke()
            flash_html = '<div id="auth-warnings" style="display:contents">' + auth_watch.banner_html(live=False) + '</div>' + flash_html
        else:
            flash_html = auth_watch.banner_html() + flash_html
    except Exception:   # noqa: BLE001
        log.debug("auth banner", exc_info=True)

    if embed or getattr(_REQ, "app_embed", False):
        return _embed_doc(title, body, flash_html, flash)

    nav_html = []
    rx_online = _receiver_online()
    eiscp_on = _eiscp_enabled()
    for grp, items in _NAV:
        if any(it[0] == "player" for it in items):
            # вкладка на каждый включённый ресивер: там играет и управляется только он
            exp = []
            for it in items:
                if it[0] != "player":
                    exp.append(it)
                    continue
                for b in _BRANDS:
                    if _brand_on(b):
                        exp.append(("player:" + b, "/player?rx=" + b, _rx_label(b)))
            if _flag((_cfg().get("remote_control") or {}).get("wiim"), True):
                from .wiim_page import targets
                devices=targets()
                if not devices:
                    exp.append(("player:wiim", "/player?rx=wiim", "WiiM"))
                for rid,dev in devices.items():
                    label=dev["name"]
                    if "wiim" not in label.lower():
                        label="WiiM · "+label
                    if len(devices)>1:
                        label+=" · "+dev["ip"]
                    exp.append(("player:"+rid,"/player?rx="+rid,label))
            items = exp
        vis = [it for it in items
               if not (it[0] == "player" and not eiscp_on)               # «Воспроизведение» — только при включённом управлении
               and not (it[0] == "onkyo" and not _brand_on("onkyo"))      # разделы ресивера — только если марка включена
               and not (it[0] == "yamaha" and not _brand_on("yamaha"))
               and not (it[0] == "pioneer" and not _brand_on("pioneer"))
               and not (it[0] == "denon" and not _brand_on("denon"))]
        if not vis:
            continue
        nav_html.append(f'<div class="navgrp">{html.escape(grp)}</div>')
        for key, href, label in vis:
            # страница настроек ресивера (⚙ на его плеере) подсвечивает вкладку этого ресивера
            on = " active" if (active == key or key == "player:" + active) else ""
            ico = _svg("player" if key.startswith("player") or key=="wiim" else key)
            nav_html.append(f'<a class="nav{on}" href="{href}">{ico}<span>{html.escape(label)}</span></a>')
    nav_s = "".join(nav_html)

    try:
        cfg = _cfg()
        srv_cfg = cfg.get("server") or {}
        announce = _STATE.get("announce_ip") or srv_cfg.get("announce_ip") or ""
        dlna_port = srv_cfg.get("port") or 8200
        srv_name = srv_cfg.get("name") or "DLNA-emu"
    except Exception:
        announce, dlna_port, srv_name = "", 8200, "DLNA-emu"
    srv_addr = f"{announce}:{dlna_port}" if announce else f":{dlna_port}"
    eyebrow = _EYEBROW.get(active.split(":")[0], "DLNA emu 3000")

    _skin = _skin_id()
    skin_pick_html = _skin_picker_html(_skin)
    # тёмную / светлую тему умеет только стандартный скин
    theme_btns = '' if _skin != 'default' else (
        '''<div class="tgl">
      <button type="button" class="ghost" id="th-dark" title="Тёмная тема"><svg viewBox="0 0 24 24"><path d="M20 14.5A8 8 0 019.5 4a8 8 0 1010.5 10.5z"/></svg>Тёмная</button>
      <button type="button" class="ghost" id="th-light" title="Светлая тема"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>Светлая</button>
    </div>''')

    player_html = ""
    if eiscp_on and not active.startswith("player") and active != "listen":
        player_html = (
            '<div class="player" id="rx-player" style="display:' + ('flex' if rx_online else 'none') + '">'
            '<img class="np-art color-img" id="np-art" alt="" width="48" height="48" '
            'style="display:none" referrerpolicy="no-referrer">'
            '<div class="np-tile" id="np-tile">♪</div>'
            '<div class="np-main">'
            '<div class="np-title" id="np-title"><span class="mq"><span>—</span></span></div>'
            '<div class="np-sub" id="np-sub">ресивер online</div>'
            '<div class="np-src" id="np-src"></div>'
            '</div>'
            '<div class="np-btns">'
            '<button type="button" class="ghost small" id="np-prev" data-cmd="prev" title="Предыдущий">⏮</button>'
            '<button type="button" class="small" id="np-pause" data-cmd="pause" title="Пауза">⏸</button>'
            '<button type="button" class="ghost small" id="np-next" data-cmd="next" title="Следующий">⏭</button>'
            '<button type="button" class="ghost small" id="np-shuffle" data-cmd="shuffle" title="Случайный порядок" style="display:none">🔀</button>'
            '<button type="button" class="ghost small" id="np-repeat" data-cmd="repeat" title="Повтор" style="display:none">🔁</button>'
            '</div>'
            '<div class="np-vol">'
            '<button type="button" class="ghost small" id="np-vol-down" data-cmd="vol_down" title="Тише">−</button>'
            '<button type="button" class="ghost small" id="np-vol-up" data-cmd="vol_up" title="Громче">+</button>'
            '<button type="button" class="ghost small" id="np-mute" data-cmd="mute_toggle" title="Без звука">🔊</button>'
            '</div>'
            '<div class="np-spacer"></div>'
            '<div class="eq" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>'
            '</div>'
        )
        # hide placeholder tile when art loads — handled in JS partially

    doc = f"""<!DOCTYPE html>
<html lang="ru" data-theme="dark"{_skin_html_attr(_skin)}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark light">
<link rel="icon" href="{_LOGO_FAVICON}">
<title>{html.escape(title)} — DLNA emu 3000</title>
<script>{_THEME_BOOT}</script>
<script>{_RX_BOOT}</script>
<style>{_CSS}{_LW["css"]}</style>
{_skin_link(_skin)}
</head>
<body class="{'rx-on' if rx_online else ''}">
<aside class="side" id="side">
  <div class="brand">
    <div class="mark">{_LOGO_SVG}</div>
    <div><div class="bname">DLNA emu 3000</div><div class="bsub">DLNA → online</div></div>
  </div>
  <nav>{nav_s}</nav>
  <div class="side-foot">
    <div class="srv"><i class="dot"></i><div><b>{html.escape(str(srv_name))}</b><span>{html.escape(srv_addr)}</span></div></div>
    {theme_btns}
    {skin_pick_html}
    {_LW["switch"]}
  </div>
</aside>
<div class="scrim" id="scrim"></div>
<div class="wrap">
  <header class="topbar">
    <button type="button" class="burger" id="burger" aria-label="Меню"><svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16"/></svg></button>
    <span class="t">{html.escape(title)}</span>
  </header>
  <main>
    <div class="pagehead"><div class="eyebrow">{html.escape(eyebrow)}</div><h1>{html.escape(title)}</h1></div>
    {flash_html}
    {body}
  </main>
</div>

{player_html}
{_LW["bar"]}
<script>{_LW["js"]}</script>
<script>{_PAGE_JS}</script>
<script>{_RX_JS}</script>
<script>
(function(){{
  var bar=document.getElementById('rx-player');
  function $(id){{return document.getElementById(id);}}
  /* «Каталоги» появляются/исчезают сами, без перезагрузки страницы */
  function navBrowse(on){{
    var a=$('nav-browse'); if(!a)return;
    if(on) a.style.display=''; else if(!a.classList.contains('active')) a.style.display='none';
  }}
  if(!bar){{
    if($('nav-browse')){{
      var navPoll=function(){{
        if(document.hidden)return;
        fetch('/api/nowplaying',{{cache:'no-store'}}).then(function(r){{return r.json();}})
          .then(function(j){{navBrowse(!!(j&&j.online));}}).catch(function(){{}});
      }};
      navPoll(); setInterval(navPoll,5000);
    }}
    return;
  }}
  function setTxt(id,t){{var e=$(id);if(e)e.textContent=t||'';}}

  /* ---- бегущая строка: если заголовок не влезает — крутим по кругу ---- */
  function setMq(id,text){{
    var el=$(id); if(!el)return;
    text=text||'';
    var w=el.clientWidth;
    if(el._t===text && el._w===w)return;
    el._t=text; el._w=w;
    el.classList.remove('mq-run'); el.removeAttribute('title');
    var mq=el.firstElementChild;
    if(!mq||mq.className!=='mq'){{mq=document.createElement('span');mq.className='mq';el.textContent='';el.appendChild(mq);}}
    mq.textContent='';
    var a=document.createElement('span'); a.textContent=text; mq.appendChild(a);
    if(!w||a.offsetWidth<=w+1)return;                 // влезает (или панель скрыта) — без анимации
    var g1=document.createElement('span'); g1.className='mq-gap';
    var b=document.createElement('span'); b.textContent=text;
    var g2=document.createElement('span'); g2.className='mq-gap';
    mq.appendChild(g1); mq.appendChild(b); mq.appendChild(g2);
    var dist=a.offsetWidth+g1.offsetWidth;            // ширина одного «круга»
    el.style.setProperty('--mq-dist',(-dist)+'px');
    el.style.setProperty('--mq-dur',Math.max(8,dist/45)+'s');   // ~45 px/с
    el.classList.add('mq-run'); el.title=text;
  }}
  window.addEventListener('resize',function(){{var e=$('np-title');if(e)setMq('np-title',e._t);}});

  /* ---- обложка в реальном времени ---- */
  var curKey='', keyV='', curCover='', coverKey='', wanted='', host='', srvSig='', polling=false, lastPoll=0;
  function hash(s){{var h=0;for(var i=0;i<s.length;i++){{h=(h*31+s.charCodeAt(i))|0;}}return (h>>>0).toString(36);}}
  function withV(u,v){{return u+(u.indexOf('?')<0?'?':'&')+'v='+v;}}
  function showCover(url){{
    var art=$('np-art'), tile=$('np-tile'); if(!art)return;
    if(!url){{wanted='';curCover='';art.style.display='none';if(tile)tile.style.display='';return;}}
    if(url===curCover||url===wanted)return;
    wanted=url;
    var im=new Image(); im.referrerPolicy='no-referrer';
    im.onload=function(){{
      if(url!==wanted)return;                          // за это время пришла более новая
      curCover=url; coverKey=curKey; art.src=url; art.style.display='block'; if(tile)tile.style.display='none';
    }};
    im.onerror=function(){{
      if(url!==wanted)return; wanted='';
      /* у нового трека обложки нет — картинку прошлого трека не держим */
      if(!curCover||coverKey!==curKey){{curCover='';art.style.display='none';if(tile)tile.style.display='';}}
    }};
    im.src=url;
  }}

  function cmd(c){{
    fetch('/rx/cmd',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},
      body:'cmd='+encodeURIComponent(c)+'&ajax=1'}}).then(function(r){{return r.json().catch(function(){{return {{}};}});}})
      .then(function(){{poll();}}).catch(function(){{}});
  }}
  ['np-prev','np-pause','np-next','np-shuffle','np-repeat','np-vol-down','np-vol-up','np-mute'].forEach(function(id){{
    var el=$(id);if(!el)return;
    el.addEventListener('click',function(e){{e.preventDefault();cmd(el.getAttribute('data-cmd'));}});
  }});

  function poll(){{
    if(polling)return; polling=true; lastPoll=Date.now();
    fetch('/api/nowplaying',{{cache:'no-store'}}).then(function(r){{return r.json();}}).then(function(j){{
      polling=false;
      navBrowse(!!(j&&j.online));
      if(!j||!j.online){{bar.style.display='none';document.body.classList.remove('rx-on');return;}}
      if(j.busy){{return;}}
      host=j.host||host;
      bar.style.display='flex';document.body.classList.add('rx-on');
      var title=j.title||'\\u2014';
      var artist=j.artist||'';
      setMq('np-title', artist && title && title!=='\\u2014' ? (artist+' \\u2014 '+title) : title);
      setTxt('np-sub', (j.model||'')+(j.host?(' \\u00b7 '+j.host):'')+(j.source?(' \\u00b7 '+j.source):''));
      /* кнопки не «прыгают»: shuffle/repeat всегда занимают место, просто скрываются visibility */
      var sh=$('np-shuffle'), rp=$('np-repeat'), show=(j.playing!==null&&j.playing!==undefined&&!j.stream);
      if(sh){{sh.style.visibility=show?'visible':'hidden';sh.className=(j.shuffle&&j.shuffle!=='-')?'small':'ghost small';
        sh.title='\\u0421\\u043b\\u0443\\u0447\\u0430\\u0439\\u043d\\u044b\\u0439 \\u043f\\u043e\\u0440\\u044f\\u0434\\u043e\\u043a: '+((j.shuffle&&j.shuffle!=='-')?'\\u0432\\u043a\\u043b.':'\\u0432\\u044b\\u043a\\u043b.');}}
      if(rp){{rp.style.visibility=show?'visible':'hidden';rp.className=(j.repeat&&j.repeat!=='-')?'small':'ghost small';
        rp.textContent=(j.repeat==='1')?'\\u{{1F502}}':'\\u{{1F501}}';
        rp.title='\\u041f\\u043e\\u0432\\u0442\\u043e\\u0440: '+(j.repeat==='1'?'\\u0442\\u0440\\u0435\\u043a':(j.repeat&&j.repeat!=='-'?'\\u0432\\u0441\\u0435':'\\u0432\\u044b\\u043a\\u043b.'));}}
      var mu=$('np-mute');
      if(mu){{mu.textContent=j.mute?'🔇':'🔊';mu.className=j.mute?'small':'ghost small';mu.title=j.mute?'Вернуть звук':'Без звука';}}
      var st=j.playing===true?'PLAY':(j.playing===false?'PAUSE':'IDLE');
      setTxt('np-src', j.quality ? (st+' \\u00b7 '+j.quality) : st);

      /* обложка: меняется сразу при смене трека; у картинки ресивера URL всегда один и тот же,
         поэтому добавляем «версию» трека (иначе браузер держит старую) и перезапрашиваем позже,
         пока ресивер сам не обновил album_art */
      var key=[j.title,j.artist,j.album,j.source].join('|');
      var base=j.cover||'', fromSrv=(j.cover_src==='server');
      var changed=(key!==curKey);
      if(changed){{curKey=key;keyV=hash(key+Date.now());}}
      showCover(base ? (fromSrv ? base : withV(base,keyV)) : '');
      if(changed && base && !fromSrv){{
        [1800,4500].forEach(function(ms){{setTimeout(function(){{
          if(curKey!==key)return;
          showCover(withV(base,hash(key+Date.now())));
        }},ms);}});
      }}
      bar.classList.toggle('idle', j.playing!==true);
    }}).catch(function(){{polling=false;}});
  }}

  /* лёгкая проверка раз в 2 с (без запросов к ресиверу): ресивер взял новый поток с нашего сервера →
     сразу обновляем обложку/название, не дожидаясь обычного опроса */
  function pollSrv(){{
    if(!host||bar.style.display==='none')return;
    fetch('/api/now',{{cache:'no-store'}}).then(function(r){{return r.json();}}).then(function(d){{
      var cl=null,list=(d&&d.clients)||[];
      for(var i=0;i<list.length;i++){{if(list[i].ip===host){{cl=list[i];break;}}}}
      var sig=cl?[cl.title,cl.track_id].join('|'):'';
      if(sig&&sig!==srvSig){{
        var first=(srvSig==='');srvSig=sig;
        if(!first){{poll();setTimeout(poll,2500);setTimeout(poll,6000);}}
      }}else if(!cl){{srvSig='';}}
    }}).catch(function(){{}});
  }}

  ['np-art','np-tile','np-title'].forEach(function(id){{
    var el=$(id);if(!el)return;el.style.cursor='pointer';
    el.addEventListener('click',function(){{location.href='/player';}});
  }});
  poll();
  setInterval(poll, 5000);
  setInterval(pollSrv, 2000);
}})();
</script>
</body>
</html>"""
    return doc.encode("utf-8")


# ============================================================
#  Перезапуск службы
# ============================================================

INIT_SCRIPT = "/opt/etc/init.d/S99dlna-emu"


def _exec_self() -> None:
    """Запасной вариант без init-скрипта: процесс заново запускает сам себя."""
    try:
        os.execv(sys.executable, [sys.executable, "-m", "dlna_emu"] + sys.argv[1:])
    except Exception as e:  # pragma: no cover
        log.error("restart exec failed: %s", e)


def restart_service() -> str:
    """Перезапуск после отправки ответа браузеру.

    Если есть init-скрипт — зовём stop/start в отдельной сессии (иначе stop
    убьёт и сам перезапуск). Нет скрипта — exec самого себя.
    Возвращает 'init' или 'exec'.
    """
    if os.path.isfile(INIT_SCRIPT) and os.access(INIT_SCRIPT, os.X_OK):
        # в команде нет подстроки «dlna_emu», чтобы pkill -f из stop её не задел
        cmd = f"sleep 1; {INIT_SCRIPT} stop; sleep 1; {INIT_SCRIPT} start"
        subprocess.Popen(
            ["/bin/sh", "-c", cmd],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True,
        )
        log.warning("Restart requested: %s stop/start", INIT_SCRIPT)
        return "init"
    log.warning("Restart requested: init-скрипт не найден, перезапуск через exec")
    threading.Timer(1.0, _exec_self).start()
    return "exec"


def _restarting_body(port: int) -> str:
    return """
<div class="card">
  <h2>Перезапуск службы…</h2>
  <p class="muted" id="rs-msg">Подожди несколько секунд, страница обновится сама.</p>
</div>
<script>
(function () {
  var port = __PORT__, tries = 0, started = Date.now();
  var url = location.protocol + '//' + location.hostname + ':' + port + '/';
  function ping() {
    tries++;
    fetch(url, {mode: 'no-cors', cache: 'no-store'}).then(function () {
      // сервер может ответить ещё до остановки — даём ему время упасть
      if (Date.now() - started < 3500) { setTimeout(ping, 800); return; }
      location.href = url;
    }).catch(function () {
      if (tries > 60) {
        document.getElementById('rs-msg').textContent =
          'Служба не отвечает. Проверь лог: /opt/var/log/dlna-emu.log';
        return;
      }
      setTimeout(ping, 1000);
    });
  }
  setTimeout(ping, 1500);
})();
</script>
""".replace("__PORT__", str(int(port)))


# ============================================================
#  Страницы
# ============================================================

def _folder_queue(tree, cl: dict, svc: str, limit: int = 0) -> dict:
    """«Далее» для сетевого хранилища / USB / локальных файлов: аудио из папки играющего файла,
    в том же порядке, что и на ресивере (папки сверху нет — только файлы). Список показываем целиком,
    с первого файла папки (предыдущие треки тоже видны), без ограничения длины; limit > 0 — обрезать.
    «browse» — ключ этой папки для обзора соседних/верхних папок во вкладке «Далее»."""
    import posixpath
    from .files_lib import AUDIO_EXT
    from urllib.parse import quote as _q
    tid = cl.get("track_id") or ""
    entries = []   # (имя файла, размер/длительность не знаем)
    folder_title = ""
    cur_name = ""
    sid = parent = ""
    try:
        if svc == "net":
            mgr = getattr(tree, "netstorage", None)
            sid, _, rel = tid.partition("/")
            st = mgr.get(sid) if mgr else None
            if st is None or not rel:
                return {}
            parent, _, cur_name = rel.rpartition("/")
            folder_title = (st.name + (" / " + parent if parent else "")).strip()
            entries = [e.name for e in st.list_dir(parent)
                       if not e.is_dir and posixpath.splitext(e.name)[1].lower() in AUDIO_EXT]
        else:
            from pathlib import Path
            from .files_lib import FilesLibrary
            p = Path(cl.get("path") or "")
            if not cl.get("path") or not p.parent.is_dir():
                return {}
            cur_name = p.name
            folder_title = p.parent.name
            parent = str(p.parent)
            files_lib = getattr(tree, "files", None)
            names = []
            if files_lib is not None:
                try:   # тот же порядок, в каком папку видит ресивер (files.list_dir)
                    from .files_lib import _safe_seg
                    names = [n for n, _r in files_lib.list_dir(_safe_seg(parent))[1]]
                except Exception:   # noqa: BLE001
                    names = []
            if cur_name not in names:
                names = sorted((x.name for x in p.parent.iterdir()
                                if x.is_file() and not x.name.startswith(".")
                                and x.suffix.lower() in AUDIO_EXT), key=FilesLibrary._natkey)
            entries = names
    except Exception as e:   # noqa: BLE001
        log.debug("folder queue: %s", e, exc_info=True)
        return {}
    if cur_name not in entries:
        return {}
    i = entries.index(cur_name)
    items = []
    shown = entries if limit <= 0 else entries[i:i + limit]
    base = 0 if limit <= 0 else i
    for n, name in enumerate(shown, start=base):
        title = re.sub(r"\.[^.]{1,5}$", "", name)
        it = {"title": title, "artist": "", "album": "", "duration": 0, "cover": "",
              "current": n == i}
        if svc == "net":
            key = f"{sid}/{parent + '/' if parent else ''}{name}"
            it["key"] = "net|" + key
            it["playable"] = True
            it["cover"] = _dlna_cover_url("/cover/net/" + _q(key, safe="/"))
        else:
            abs_p = f"{parent}/{name}"
            it["key"] = "file|" + abs_p
            it["playable"] = True
            cov = getattr(tree, "covers_svc", None)
            fid = cov.register_file_path(abs_p) if cov is not None else ""
            if fid:
                it["cover"] = _dlna_cover_url(f"/cover/file/{fid}")
            elif n == i and cl.get("cover"):
                it["cover"] = _dlna_cover_url(cl["cover"])
        items.append(it)
    browse = ("net|" + sid + ("/" + parent if parent else "")) if svc == "net" else ("file|" + parent)
    return {"ok": True, "title": folder_title, "total": len(entries), "index": i, "items": items,
            "browse": browse}


def _queue_browse(host: str, dkey: str) -> dict:
    """Вкладка «Далее» → «📁 Папки»: обзор каталогов выше и рядом с играющей папкой, чтобы запустить
    трек из другой папки. dkey: «net|» — список хранилищ, «net|sid/путь» — папка хранилища,
    «file|» — корни USB/локальной папки, «file|/абс/путь» — папка внутри корней. Выше корня не выйти."""
    from .files_lib import AUDIO_EXT, FilesLibrary
    import posixpath
    tree = _STATE.get("tree")
    if tree is None:
        return {"ok": False, "reason": "каталог недоступен"}
    kind, _, body = (dkey or "").partition("|")
    nat = FilesLibrary._natkey
    out = {"ok": True, "title": "", "parent": None, "dirs": [], "files": []}
    try:
        if kind == "net":
            mgr = getattr(tree, "netstorage", None)
            if mgr is None:
                return {"ok": False, "reason": "сетевые хранилища не подключены"}
            sid, _, rel = body.partition("/")
            if not sid:                                    # верхний уровень: список хранилищ
                out["title"] = "Сетевые хранилища"
                out["dirs"] = [{"title": st.name, "dir": f"net|{st.sid}"} for st in mgr.all()]
                return out
            st = mgr.get(sid)
            if st is None:
                return {"ok": False, "reason": "хранилище не найдено"}
            rel = rel.strip("/")
            out["title"] = st.name + (" / " + rel if rel else "")
            up = rel.rpartition("/")[0]
            out["parent"] = (f"net|{sid}/{up}" if up else f"net|{sid}") if rel else "net|"
            ents = sorted(st.list_dir(rel), key=lambda e: nat(e.name))
            for e in ents:
                if e.name.startswith("."):
                    continue
                path = f"{rel}/{e.name}" if rel else e.name
                if e.is_dir:
                    out["dirs"].append({"title": e.name, "dir": f"net|{sid}/{path}"})
                elif posixpath.splitext(e.name)[1].lower() in AUDIO_EXT:
                    out["files"].append({"title": re.sub(r"\.[^.]{1,5}$", "", e.name),
                                         "key": f"net|{sid}/{path}"})
        elif kind == "file":
            fl = getattr(tree, "files", None)
            if fl is None:
                return {"ok": False, "reason": "локальные файлы не подключены"}
            r = fl.browse(body)                            # сам проверяет, что путь внутри корней
            if r.get("error"):
                return {"ok": False, "reason": r["error"]}
            out["title"] = r.get("path") or "Корни"
            par = r.get("parent")
            out["parent"] = None if par is None else ("file|" + par)
            out["dirs"] = [{"title": d["name"], "dir": "file|" + d["path"]} for d in r.get("dirs") or []]
            out["files"] = [{"title": re.sub(r"\.[^.]{1,5}$", "", f["name"]), "key": "file|" + f["path"]}
                            for f in r.get("files") or []]
        else:
            return {"ok": False, "reason": "обзор папок недоступен для этого источника"}
    except Exception as e:   # noqa: BLE001
        log.debug("queue browse: %s", e, exc_info=True)
        return {"ok": False, "reason": "не удалось прочитать папку: " + str(e)}
    return out


def _search_save_item(tree, site: str, form: dict):
    """Добавить найденный трек/артиста/альбом в «🔍 Мои поиски» площадки. Возвращает текст-подтверждение или None."""
    added = None
    if tree:
        stype = form.get("type") or ""
        title = form.get("title") or ""
        query = form.get("query") or ""
        if stype == "track" and site in ("deezer", "yandex", "kion", "zvuk") and hasattr(tree, "add_saved_track"):
            if tree.add_saved_track(site, form.get("track_id") or "", title, query, form.get("artist") or "",
                                    int(form.get("duration") or 0), form.get("album") or "", form.get("name") or ""):
                added = f"Трек «{title}» → {_SITE_LABELS.get(site, site)} → 🔍 Мои поиски"
        elif site == "drivemusic":
            if stype == "artist" and hasattr(tree, "add_dm_saved_artist"):
                tree.add_dm_saved_artist(form.get("artist_id") or "", title, query)
                added = f"Артист «{title}» → DriveMusic → 🔍 Мои поиски"
            elif stype == "track" and hasattr(tree, "add_dm_saved_track"):
                tree.add_dm_saved_track(form.get("track_id") or "", title, query, form.get("page_url") or "",
                                        form.get("artist") or "", int(form.get("duration") or 0))
                added = f"Трек «{title}» → DriveMusic → 🔍 Мои поиски"
        elif site == "akniga":
            if stype == "book" and hasattr(tree, "add_ak_saved_book"):
                tree.add_ak_saved_book(form.get("slug") or "", title, query)
                added = f"«{title}» → akniga.org → 🔍 Мои книги"
        elif site == "kion":
            if stype == "artist" and hasattr(tree, "add_kion_saved_artist"):
                tree.add_kion_saved_artist(form.get("artist_id") or "", title, query)
                added = f"Артист «{title}» → КИОН → 🔍 Мои поиски"
            elif stype == "album" and hasattr(tree, "add_kion_saved_album"):
                tree.add_kion_saved_album(form.get("album_id") or "", title, query)
                added = f"Альбом «{title}» → КИОН → 🔍 Мои поиски"
        elif site == "yandex":
            if stype == "artist" and hasattr(tree, "add_ya_saved_artist"):
                tree.add_ya_saved_artist(form.get("artist_id") or "", title, query)
                added = f"Артист «{title}» → Яндекс.Музыка → 🔍 Мои поиски"
            elif stype == "album" and hasattr(tree, "add_ya_saved_album"):
                tree.add_ya_saved_album(form.get("album_id") or "", title, query)
                added = f"Альбом «{title}» → Яндекс.Музыка → 🔍 Мои поиски"
        elif site == "zvuk":
            if stype == "artist" and hasattr(tree, "add_zv_saved_artist"):
                tree.add_zv_saved_artist(form.get("artist_id") or "", title, query)
                added = f"Артист «{title}» → Звук → 🔍 Мои поиски"
            elif stype == "album" and hasattr(tree, "add_zv_saved_album"):
                tree.add_zv_saved_album(form.get("album_id") or "", title, query)
                added = f"Альбом «{title}» → Звук → 🔍 Мои поиски"
            elif stype == "playlist" and hasattr(tree, "add_zv_saved_playlist"):
                tree.add_zv_saved_playlist(form.get("playlist_id") or "", title, query)
                added = f"Плейлист «{title}» → Звук → 🔍 Мои поиски"
        elif site == "zaycev":
            if stype == "artist" and hasattr(tree, "add_zy_saved_artist"):
                tree.add_zy_saved_artist(form.get("artist_id") or "", title, query)
                added = f"Артист «{title}» → Zaycev.net → 🔍 Мои поиски"
            elif stype == "track" and hasattr(tree, "add_zy_saved_track"):
                tree.add_zy_saved_track(form.get("track_id") or "", title, query, form.get("artist") or "",
                                        int(form.get("duration") or 0), form.get("album") or "")
                added = f"Трек «{title}» → Zaycev.net → 🔍 Мои поиски"
        elif site == "promodj":
            if stype == "artist" and hasattr(tree, "add_pd_saved_artist"):
                tree.add_pd_saved_artist(form.get("artist_id") or "", title, query)
                added = f"Артист «{title}» → PromoDJ → 🔍 Мои поиски"
        else:
            if stype == "artist" and hasattr(tree, "add_saved_artist"):
                tree.add_saved_artist(form.get("artist_id") or "", title, query)
                added = f"Артист «{title}» → Deezer → 🔍 Мои поиски"
            elif stype == "album" and hasattr(tree, "add_saved_album"):
                tree.add_saved_album(form.get("album_id") or "", title, query)
                added = f"Альбом «{title}» → Deezer → 🔍 Мои поиски"
    return added


def _pause_current(mgr) -> None:
    """Играющий трек — на паузу перед запуском другого (любой ресивер; сбой не мешает запуску)."""
    try:
        fn = getattr(mgr, "pause_before_switch", None)
        if fn:
            fn()
    except Exception:                      # noqa: BLE001
        log.debug("pause_before_switch", exc_info=True)


_AK_UNAVAILABLE = ("Akniga не предоставила доступный аудиопоток. "
                   "Откройте книгу повторно через 30 секунд или проверьте её на сайте Akniga.")


def _ak_invalid_stream(parent, url):
    path = urlparse(url or "").path
    return (path.rstrip("/") == "/stream/akniga" or
            (str(parent).startswith("akniga:book:") and not path))


def _nav_track(title, idx, url):
    track = {"title": title, "index": idx}
    from urllib.parse import urlsplit
    path = urlsplit(url or "").path
    if path.startswith(("/stream/file/", "/stream/local/")):
        try:
            from .shuffle import read_tags
            files = _STATE["tree"].files
            resolved = files.resolve_file(path.split("/", 3)[3])
            if resolved:
                artist, tag = read_tags(str(resolved))
                track["aliases"] = [resolved.name, tag, f"{artist} - {tag}" if artist and tag else ""]
        except Exception:
            log.debug("Нет метаданных для навигации Pioneer")
    return track


def _play_on_receiver(mgr, parent: str, title: str, url: str, idx, trail_json: str = "",
                     allow_upnp: bool = True, via: str = "") -> dict:
    """Запустить трек на ресивере: UPnP-push (если можно), затем меню Music Server по пути папок каталога.
    Вызывающий держит _PLAY_LOCK."""
    res: dict = {"ok": False}
    if _ak_invalid_stream(parent, url):
        return {"ok": False, "error": _AK_UNAVAILABLE}
    # Onkyo may accept SetAVTransportURI but only probe the URL with HEAD.
    # Its Music Server path confirms playback and retains the playlist.
    if allow_upnp and parent not in ("", "0") and idx is not None and _rx_brand() == "onkyo":
        if url.startswith("http") and "/stream/" in url and hasattr(mgr, "play_server_path"):
            res = _play_on_receiver(mgr, parent, title, url, idx, trail_json, False, via)
            if res.get("ok"):
                return res
            log.warning("Music Server failed for %s, trying direct playback: %s", parent, res.get("error"))
            from .server import checked_push
            return checked_push(mgr, url, title)
    # 1) UPnP-push (часть моделей). Если ресивер недавно отказал — не тратим секунды зря.
    if allow_upnp and url.startswith("http") and time.time() >= getattr(mgr, "_upnp_skip_until", 0):
        _pause_current(mgr)
        try:
            res = mgr.play_url(url, title=title)
        except Exception as e:
            log.exception("play_url")
            res = {"ok": False, "error": str(e)}
        if not res.get("ok"):
            mgr._upnp_skip_until = time.time() + 600
    # 2) как в приложении Onkyo: меню NET → Music Server → … по тем же папкам, что в каталоге
    if not res.get("ok"):
        trail, known = [], False
        if parent not in ("", "0"):
            # Путь строим по РЕАЛЬНОМУ дереву сейчас: реестр иерархии и trail из формы запоминаются при просмотре и
            # устаревают, если структура изменилась (добавили папку / второй корень USB — уровни сдвинулись).
            chain = _trail_chain(_STATE.get("tree"), parent, via)
            if chain:
                _learn_trail(chain)
                trail = [{"title": n["title"], "index": n["index"]} for n in chain]
                known = True
        if not known:
            trail, known = _browse_trail(parent)
        if not known and (trail_json or "").strip():
            try:
                import json as _json
                trail = [{"title": str(n.get("title") or ""), "index": n.get("index")}
                         for n in _json.loads(trail_json)]
                known = True
            except Exception:
                known = False
        if not known and parent not in ("", "0"):
            # реестр пуст (перезапуск/прямая ссылка): спускаемся от корня по реальному дереву
            chain = _trail_chain(_STATE.get("tree"), parent, via)
            if chain:
                _learn_trail(chain)
                trail = [{"title": n["title"], "index": n["index"]} for n in chain]
                known = True
        if not known:
            # крайний случай — угадать по id (files:/abs/path → сегменты пути)
            trail = _trail_from_parent(parent, title, idx)
            known = bool(trail)
        if not known and parent not in ("", "0"):
            res = {"ok": False, "error": "путь к папке неизвестен — откройте её заново из корня каталога"}
        else:
            hint = str((_cfg().get("server") or {}).get("name") or "DLNA")
            trail = _fill_trail_indexes(_STATE.get("tree"), trail)
            log.info("путь для ресивера: %s", " / ".join(f"{n.get('title')}[{n.get('index')}]" for n in trail) or "(корень)")
            try:
                res = mgr.play_server_path(trail, _nav_track(title, idx, url), server_hint=hint)
            except Exception as e:
                log.exception("play_server_path")
                res = {"ok": False, "error": str(e)}
            log.info("music_server play: %s", res)
    return res


# ============================================================
#  Загрузки (скачивание треков/альбомов) и ▶ из поиска на ресивер
# ============================================================

def _dl_mgr():
    m = _STATE.get("_dl")
    if m is None:
        from .downloader import DownloadManager
        m = DownloadManager(lambda: str((_cfg().get("download") or {}).get("dir") or ""),
                            lambda site: _STATE.get(site),
                            lambda: bool((_cfg().get("download") or {}).get("artist_folder")),
                            lambda: (_cfg().get("download") or {}).get("threads") or 3)
        _STATE["_dl"] = m
    return m


def _dl_enabled() -> bool:
    return _dl_mgr().enabled()


def _dl_sites() -> dict:
    """{площадка: [{id,label}]} — только подключённые источники."""
    from .downloader import FORMATS, formats_for
    return {s_: formats_for(s_, _STATE.get(s_)) for s_ in FORMATS if _STATE.get(s_) is not None}


_DL_WHAT_LABELS = {"track": "Трек", "album_of_track": "Альбом", "album": "Альбом", "playlist": "Плейлист", "book": "Книга"}


def _dl_ctl(payload: dict, what: Optional[list] = None) -> str:
    """Одна кнопка «⬇ Скачать»: выбор «что» (трек / альбом / плейлист — если вариантов несколько) и формата
    (если их несколько). Без папки в настройках — неактивна."""
    from .downloader import formats_for
    site = payload.get("site", "")
    fm = formats_for(site, _STATE.get(site))
    on = _dl_enabled()
    dis_attr = ""   # без папки на сервере трек всё равно качается на компьютер
    sel = ""
    if what and len(what) > 1:
        sel += ('<select class="dl-what" title="Что скачать"' + dis_attr + ">"
                + "".join(f'<option value="{html.escape(k)}">{html.escape(_DL_WHAT_LABELS.get(k, k))}</option>' for k in what)
                + "</select>")
    if len(fm) > 1:
        sel += ('<select class="dl-fmt" title="Формат"' + dis_attr + ">"
                + "".join(f'<option value="{html.escape(f["id"])}">{html.escape(f["label"])}</option>' for f in fm)
                + "</select>")
    label = "⬇ Книга" if payload.get("kind") == "book" else "⬇ Скачать"
    dis = ""
    data = html.escape(json.dumps(payload, ensure_ascii=False), quote=True)
    return (f'<span class="dl-ctl">{sel}<button type="button" class="small ghost" data-dl="{data}"{dis}>{label}</button></span>')


_COVER_SITES = ("yandex", "kion", "zvuk", "deezer", "drivemusic", "promodj", "zaycev")
_STREAM_ID_RE = re.compile(r"/stream/([a-z_]+)/(?:a\d+/)?([^/?#]+)")


def _playlist_items(site: str, tracks: list) -> list:
    """Треки списка ресивера → [{id, artist, title, page_url}] для скачивания (только этой площадки)."""
    out = []
    for t in tracks:
        m = _STREAM_ID_RE.search(t.get("url") or "")
        if not m or m.group(1) != site:
            continue
        artist = (t.get("artist") or "").strip()
        title = (t.get("title") or "").strip()
        if artist and title.lower().startswith(artist.lower() + " — "):
            title = title[len(artist) + 3:].strip()
        out.append({"id": m.group(2), "artist": artist, "title": title, "page_url": t.get("page_url") or ""})
    return out


_SAVE_FORM_RE = re.compile(r'<form\b[^>]*action="/search/save"[^>]*>(.*?)</form>', re.S)
_INPUT_RE = re.compile(r"<input\b[^>]*>", re.S)


def _inject_rx_buttons(body: str) -> str:
    """К каждой кнопке «+ В DLNA» на странице поиска добавляет «▶ Играть» (видна, только пока ресивер в сети)
    и «⬇ Скачать»/«⬇ Альбом». Данные берутся из тех же скрытых полей формы."""
    from .downloader import FORMATS
    rx_on = _eiscp_enabled()

    def sub(m):
        inputs = _INPUT_RE.findall(m.group(1))
        d = {}
        for tag in inputs:
            nm = re.search(r'name="([^"]*)"', tag)
            vl = re.search(r'value="([^"]*)"', tag)
            if nm:
                d[nm.group(1)] = html.unescape(vl.group(1)) if vl else ""
        stype, site = d.get("type", ""), (d.get("site") or "").lower()
        extra = ""
        if stype in ("artist", "album", "track"):   # без ресивера кнопка видна в режиме «Этот браузер»
            extra += ('<form method="POST" action="/search/play" class="rx-only rx-play" style="display:inline;margin:0">'
                      + "".join(inputs)
                      + '<button type="submit" class="small acc" title="Воспроизвести на ресивере">▶ Играть</button></form>')
        if site in FORMATS and _STATE.get(site) is not None:
            if stype == "track" and d.get("track_id"):
                extra += _dl_ctl({"kind": "track", "site": site, "id": d["track_id"], "artist": d.get("artist", ""),
                                  "title": d.get("name") or d.get("title", ""), "album": d.get("album", ""),
                                  "page_url": d.get("page_url", "")},
                                 what=["track"] + ([] if site in ("drivemusic", "zaycev") else ["album_of_track"]))
            elif stype == "album" and d.get("album_id"):
                extra += _dl_ctl({"kind": "album", "site": site, "id": d["album_id"], "title": d.get("title", "")})
            elif stype == "book" and d.get("slug"):
                extra += _dl_ctl({"kind": "book", "site": site, "id": d["slug"], "title": d.get("title", "")})
        return m.group(0) + (" " + extra if extra else "")

    return _SAVE_FORM_RE.sub(sub, body)


_SAVED_ROOT = {
    "deezer": "deezer:saved", "drivemusic": "drivemusic:saved", "yandex": "yandex:saved",
    "kion": "kion:saved", "zvuk": "zvuk:saved", "zaycev": "zaycev:saved",
}


def _tree_rows(tree, cid: str) -> list:
    _browse_client_scope(tree)
    try:
        xml, _c, _t = tree.browse(cid, 0, 10000)
        return _parse_didl(xml or "")
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")


def _first_playable(tree, cid: str, depth: int = 0):
    """Первый трек в папке (спускаясь во вложенные папки): (id папки, индекс, строка DIDL) или None."""
    rows = _tree_rows(tree, cid)
    for i, r in enumerate(rows):
        if r[0] == "item":
            return cid, i, r
    if depth < 3:
        for r in rows:
            if r[0] == "container":
                sub = _first_playable(tree, r[1], depth + 1)
                if sub:
                    return sub
    return None


def _album_id_of_track(site: str, tid: str) -> str:
    """id альбома (релиза) трека площадки — если форма поиска его не передала."""
    cl = _STATE.get(site)
    if cl is None or not tid:
        return ""
    try:
        if site == "deezer":
            r = cl.session.get(f"https://api.deezer.com/track/{tid}", timeout=5).json()
            return str((r.get("album") or {}).get("id") or "") if isinstance(r, dict) else ""
        if site in ("yandex", "kion"):
            t = (cl._tracks_by_ids([tid]) or {}).get(str(tid))
            return str(getattr(t, "album_id", "") or "") if t else ""
        if site == "zvuk":
            lst = cl.get_tracks_by_ids([tid]) or []
            t = lst[0] if lst else None
            return str((getattr(t, "release_id", "") or getattr(t, "album_id", "")) if t else "")
    except Exception as ex:                                   # noqa: BLE001
        log.debug("album id of %s/%s: %s", site, tid, ex)
    return ""


# хост ресивера -> {service, parent, via}: папка (в «🔍 Мои поиски»), из которой веб запустил трек.
# По ней клик в «Далее» запускает следующий трек тем же путём (меню ресивера), а не голой ссылкой.
_WEB_CTX: dict = {}


def _set_web_ctx(mgr, site: str, parent: str, via: str) -> None:
    try:
        host = (mgr.active.host if mgr.active else "") or ""
        if host:
            _WEB_CTX[host] = {"service": site, "parent": parent, "via": via}
    except Exception:                                         # noqa: BLE001
        pass


def _folder_play_fallback(mgr, row, title: str, res: dict, out: dict) -> dict:
    """Папку артиста/альбома через меню ресивера запустить не вышло — как раньше играем одиночный трек по
    ссылке (UPnP). Список «Далее» при этом известен: он запомнен при открытии папки."""
    try:
        if row[4].startswith("http"):
            _pause_current(mgr)
            alt = mgr.play_url(row[4], title=row[3] or title)
            if alt.get("ok"):
                log.info("search/play: папку запустить не вышло (%s) — играет одиночный трек", res.get("error"))
                return {"ok": True, "title": row[3] or title,
                        "note": "играет без папки (ресивер не принял путь), «Далее» известно"}
    except Exception:                                         # noqa: BLE001
        log.exception("search/play fallback")
    return out


def _play_track_in_artist(mgr, tree, site: str, form: dict, tid: str, title: str):
    """DriveMusic / Zaycev: альбомов нет, треки идут списком страницы артиста. ▶ на треке: артист добавляется в
    «🔍 Мои поиски» и играет с этого трека в его папке — следующие треки ресивер берёт из неё.
    None — не вышло (играет одиночный трек по-старому)."""
    aid = str(form.get("list_artist_id") or "").strip()
    if not aid:
        return None
    atitle = (form.get("list_artist_title") or form.get("artist") or aid).strip()
    _search_save_item(tree, site, {"type": "artist", "artist_id": aid, "title": atitle,
                                   "query": form.get("query") or ""})
    if hasattr(tree, "save_search_history"):
        tree.save_search_history()
    if hasattr(tree, "bump_update_id"):
        tree.bump_update_id()
    root = _SAVED_ROOT[site]
    cont = next((r for r in _tree_rows(tree, root)
                 if r[0] == "container" and ":artist:" in r[1] and r[1].rsplit(":", 1)[-1] == aid), None)
    if cont is None:
        log.info("search/play: артист %s не появился в «Мои поиски» %s — играет одиночный трек", aid, site)
        return None
    rows = _tree_rows(tree, cont[1])
    pos = next(((i, r) for i, r in enumerate(rows) if r[0] == "item" and tid in r[1].split(":")), None)
    if pos is None:
        log.info("search/play: трека %s нет в списке артиста %s (%d треков) — играет одиночный трек",
                 tid, aid, sum(1 for x in rows if x[0] == "item"))
        return None
    i, r = pos
    log.info("search/play: трек %s/%s из списка артиста %s (пункт %d из %d) — играем папку артиста",
             site, tid, aid, i + 1, len(rows))
    _set_web_ctx(mgr, site, cont[1], root)
    res = _play_on_receiver(mgr, cont[1], r[3] or title, r[4], i, allow_upnp=False, via=root)
    out = {**res, "title": r[3] or title}
    if res.get("ok"):
        out["note"] = f"артист «{atitle}» добавлен в «Мои поиски», играет с этого трека"
    else:
        out = _folder_play_fallback(mgr, r, title, res, out)
    return out


def _play_track_in_album(mgr, tree, site: str, form: dict, tid: str, title: str):
    """▶ на отдельном треке из поиска: кладём в «🔍 Мои поиски» весь его альбом и запускаем с этого трека —
    тогда у ресивера в папке есть следующие треки и он играет дальше. None — альбом определить не удалось
    (вызывающий играет трек по-старому, одиночкой)."""
    album_id = str(form.get("album_id") or "").strip() or _album_id_of_track(site, tid)
    if not album_id:
        log.info("search/play: у трека %s/%s не нашёлся альбом — играет одиночный трек", site, tid)
        return None
    art = (form.get("artist") or "").strip()
    alb = (form.get("album") or "").strip()
    atitle = f"{art} — {alb}" if (art and alb) else (alb or title)
    _search_save_item(tree, site, {"type": "album", "album_id": album_id, "title": atitle,
                                   "query": form.get("query") or ""})
    if hasattr(tree, "save_search_history"):
        tree.save_search_history()
    if hasattr(tree, "bump_update_id"):
        tree.bump_update_id()
    root = _SAVED_ROOT[site]
    cont = next((r for r in _tree_rows(tree, root)
                 if r[0] == "container" and r[1].rsplit(":", 1)[-1] == album_id), None)
    if cont is None:
        log.info("search/play: альбом %s не появился в «Мои поиски» %s — играет одиночный трек", album_id, site)
        return None
    rows = _tree_rows(tree, cont[1])
    pos = next(((i, r) for i, r in enumerate(rows) if r[0] == "item" and tid in r[1].split(":")), None)
    if pos is None:
        log.info("search/play: трека %s нет в альбоме %s — играет одиночный трек", tid, album_id)
        return None
    i, r = pos
    log.info("search/play: трек %s/%s из альбома %s (пункт %d из %d) — играем папку альбома",
             site, tid, album_id, i + 1, sum(1 for x in rows if x[0] == "item"))
    _set_web_ctx(mgr, site, cont[1], root)
    res = _play_on_receiver(mgr, cont[1], r[3] or title, r[4], i, allow_upnp=False, via=root)
    out = {**res, "title": r[3] or title}
    if res.get("ok"):
        out["note"] = f"альбом добавлен в «Мои поиски», играет с этого трека" + (f" («{alb}»)" if alb else "")
    else:
        out = _folder_play_fallback(mgr, r, title, res, out)
    return out


def _receiver_command(mgr, cmd, arg):
    # A direct search session can exist only after search_queue.run().
    # Normal controls must never import the queue or wait on its lock.
    if cmd in ("next","prev","previous","stop","input","standby","power_off"):
        queue = sys.modules.get(__package__ + ".search_queue")
        hook = getattr(queue, "command", None)
        if hook is not None:
            result = hook(mgr, cmd)
            if result is not None:
                return result
    return mgr.cmd(cmd, arg)


def _search_play(form: dict) -> dict:
    """▶ из поиска: добавляем в «🔍 Мои поиски» (как «+ В DLNA») и запускаем на ресивере.
    Трек — UPnP-push, затем меню Music Server; артист/альбом/сингл — с первого трека папки (дальше ресивер
    играет папку сам)."""
    tree = _STATE.get("tree")
    site = (form.get("site") or "").lower()
    stype = (form.get("type") or "").lower()
    title = form.get("title") or ""
    if not _eiscp_enabled():
        return {"ok": False, "error": "удалённое управление ресивером выключено"}
    if tree is None or (site not in _SAVED_ROOT and not (site=="files" and form.get("search_tracks"))) or stype not in ("artist", "album", "track"):
        return {"ok": False, "error": "это нельзя запустить на ресивере"}
    mgr = _rx().manager
    if not mgr.is_online():
        return {"ok": False, "error": "ресивер не в сети"}
    ident = str(form.get("track_id") if stype == "track" else (form.get("artist_id") or form.get("album_id")) or "").strip()
    if not ident:
        return {"ok": False, "error": "не указан идентификатор"}
    if not _PLAY_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "ресивер ещё выполняет предыдущую команду — подождите пару секунд"}
    try:
        if stype=="track" and form.get("search_tracks") and not form.get("list_artist_id"):
            from . import local_play
            try:
                from . import search_queue
            except ImportError as exc:
                log.error("search/play: %s", exc)
                return {"ok":False,"error":"Не загружен dlna_emu/search_queue.py. Установите полный патч сервера и перезапустите службу."}
            if not hasattr(tree,"search_queues"):
                return {"ok":False,"error":"Обновите dlna_emu/content.py и перезапустите службу."}
            q=local_play.resolve_web("/search/play",form)
            if not q.get("ok"):return q
            return search_queue.run(tree,mgr,site,q)
        if stype == "track" and site in ("deezer", "yandex", "kion", "zvuk") and not form.get("list_artist_id") \
                and hasattr(tree, "find_page_artist"):
            _aid = tree.find_page_artist(site, ident)       # страница могла быть открыта старой версией
            if _aid:
                form = {**form, "list_artist_id": _aid, "list_artist_title": form.get("artist") or _aid}
        log.info("search/play: site=%s type=%s id=%s list_artist_id=%r album_id=%r", site, stype, ident,
                 form.get("list_artist_id") or "", form.get("album_id") or "")
        if stype == "track" and form.get("list_artist_id") and site in ("deezer", "yandex", "kion", "zvuk"):
            res_art = _play_track_in_artist(mgr, tree, site, form, ident, title)
            if res_art is not None:
                return res_art
        if stype == "track" and site in ("deezer", "yandex", "kion", "zvuk"):
            res_alb = _play_track_in_album(mgr, tree, site, form, ident, title)
            if res_alb is not None:
                return res_alb
        if stype == "track" and site in ("drivemusic", "zaycev"):
            res_art = _play_track_in_artist(mgr, tree, site, form, ident, title)
            if res_art is not None:
                return res_art
        _search_save_item(tree, site, form)
        if hasattr(tree, "save_search_history"):
            tree.save_search_history()
        if hasattr(tree, "bump_update_id"):
            tree.bump_update_id()
        root = _SAVED_ROOT[site]
        rows = _tree_rows(tree, root)
        hit = next(((i, r) for i, r in enumerate(rows) if r[1].rsplit(":", 1)[-1] == ident
                    and (r[0] == "item") == (stype == "track")), None)
        if hit is None:
            return {"ok": False, "error": "не нашёл добавленное в каталоге"}
        i, r = hit
        if r[0] == "item":
            # одиночный трек (UPnP-push) — ресивер папку не открывает, поэтому запоминаем сами:
            # по этому списку работают «Далее» и поиск страницы трека (drivemusic без page_url не играет)
            try:
                host = (mgr.active.host if mgr.active else "") or ""
                tr_dicts = [{
                    "oid": rr[1], "title": rr[3], "url": rr[4], "mime": "audio/mpeg",
                    "artist": (form.get("artist") or "") if rr[1] == r[1] else "",
                    "duration": (int(form.get("duration") or 0) if rr[1] == r[1] else 0),
                    "album": "", "page_url": (form.get("page_url") or "") if rr[1] == r[1] else "",
                } for rr in rows if rr[0] == "item"]
                if site == "drivemusic" and form.get("page_url") and hasattr(_STATE.get("drivemusic"), "register_track"):
                    _STATE["drivemusic"].register_track(ident, form.get("page_url"))
                if hasattr(tree, "remember_web_list"):
                    tree.remember_web_list(site, _SITE_LABELS.get(site, site), tr_dicts, host)
            except Exception:                                 # noqa: BLE001
                log.debug("search/play: remember list", exc_info=True)
            res = _play_on_receiver(mgr, root, r[3] or title, r[4], i, allow_upnp=True)
            if res.get("ok"):
                _set_web_ctx(mgr, site, root, "")      # «Далее»: следующие треки — из этой же папки, через меню ресивера
            return {**res, "title": r[3] or title}
        fp = _first_playable(tree, r[1])
        if fp is None:
            return {"ok": False, "error": "в этой папке нет треков"}
        parent, idx, row = fp
        res = _play_on_receiver(mgr, parent, row[3], row[4], idx, allow_upnp=False)
        if not res.get("ok") and row[4].startswith("http"):
            _pause_current(mgr)
            alt = mgr.play_url(row[4], title=row[3])          # запасной путь: только первый трек
            if alt.get("ok"):
                return {"ok": True, "title": title, "note": "играет только первый трек (ресивер не принял папку)"}
        return {**res, "title": title}
    except Exception as e:                                    # noqa: BLE001
        log.exception("search/play")
        return {"ok": False, "error": str(e)}
    finally:
        _PLAY_LOCK.release()



def _play_net_track(key: str) -> dict:
    """Запустить на ресивере трек из списка «Далее» (key = «net|sid/путь» или «file|/абс/путь») —
    так же, как ▶ в «Каталогах»: сначала UPnP-push, затем меню NET → Music Server → … → трек."""
    from urllib.parse import quote as _q
    _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
    tree = _STATE.get("tree")
    mgr = _onkyo.manager
    kind, _, body = (key or "").partition("|")
    via = ""
    if tree is None or kind not in ("net", "file", "svc") or not body:
        return {"ok": False, "error": "трек не указан"}
    if not mgr.is_online():
        return {"ok": False, "error": "ресивер не в сети"}
    if kind == "net":
        sid, _, rel = body.partition("/")
        parent, _, _name = rel.rpartition("/")
        parent_ids = [f"net:{sid}:{_q(parent, safe='/')}" if parent else f"net:{sid}"]
        track_cid = f"netf:{sid}:{_q(rel, safe='/')}"
    elif kind == "svc":
        svc_, _, rest_ = body.partition("|")
        fid_, _, track_cid = rest_.partition("|")
        parent_ids = [f"{svc_}:current:{fid_}"] if fid_ else []
        if not fid_:
            # список из веб-поиска: папка известна по последнему запуску из веба
            ctx = _WEB_CTX.get((mgr.active.host if mgr.active else "") or "") or {}
            if ctx.get("service") == svc_ and ctx.get("parent"):
                parent_ids = [ctx["parent"]]
                via = ctx.get("via") or ""
            saved_ = _SAVED_ROOT.get(svc_)
            if saved_ and saved_ not in parent_ids:
                parent_ids.append(saved_)          # одиночные треки из поиска лежат в «🔍 Мои поиски»
    else:
        parent, _, _name = body.rpartition("/")
        parent_ids = [f"files:{_q(parent, safe='')}", "files"]   # «files» — если это корень единственной папки
        track_cid = f"file:{_q(body, safe='')}"
    if not _PLAY_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "ресивер ещё выполняет предыдущую команду — подождите пару секунд"}
    try:
        row, parent_id = None, (parent_ids[0] if parent_ids else "")
        for pid_ in parent_ids:
            _browse_client_scope(tree)
            try:
                xml, _c, _t = tree.browse(pid_, 0, 10000)
                rows = _parse_didl(xml or "")
            finally:
                if hasattr(tree, "set_request_client"):
                    tree.set_request_client("")
            row = next(((i, r) for i, r in enumerate(rows) if r[1] == track_cid), None)
            if row is not None:
                parent_id = pid_
                if kind == "svc" and pid_ == _SAVED_ROOT.get(svc_):
                    via = ""                       # «Мои поиски» — корневая папка, обходной путь не нужен
                break
        if row is None and kind == "svc":
            # папки нет или трек из неё уже убран — пробуем просто отдать ресиверу ссылку на поток
            td = tree.find_current_track(svc_, track_cid, (mgr.active.host if mgr.active else "")) if hasattr(tree, "find_current_track") else None
            if td and (td.get("url") or "").startswith("http"):
                row = (None, (None, track_cid, "", td.get("title") or "", td["url"]))
        if row is None:
            return {"ok": False, "error": "трека нет в каталоге (папка изменилась?)"}
        idx, (_k, _cid, _pid, title, url) = row
        log.info("queue/play title=%r parent=%s idx=%s", title, parent_id, idx)
        res: dict = {"ok": False}
        if parent_id=="searchqueue" and idx is not None:
            from . import search_queue
            return search_queue.resume(tree,mgr,idx)
        menu_first = bool(via) and idx is not None      # папка из веб-поиска: как при ▶ — через меню, чтобы дальше шёл список
        if (url.startswith("http") and not menu_first
                and (idx is None or time.time() >= getattr(mgr, "_upnp_skip_until", 0))):
            _pause_current(mgr)
            try:
                res = mgr.play_url(url, title=title)
            except Exception as e:   # noqa: BLE001
                log.exception("play_url")
                res = {"ok": False, "error": str(e)}
            if not res.get("ok"):
                mgr._upnp_skip_until = time.time() + 600
        if not res.get("ok") and idx is None:
            # папку трека в каталоге не нашли, а напрямую (UPnP) ресивер ссылку не берёт
            why = res.get("error") or "ресивер не принял ссылку"
            log.warning("queue/play: нет папки в каталоге, UPnP не помог: %s", why)
            return {"ok": False, "error": f"{why} — папка трека в каталоге не найдена, запустите его из поиска или каталога заново",
                    "title": title}
        if not res.get("ok"):
            chain = _trail_chain(tree, parent_id, via)
            if not chain:
                return {"ok": False, "error": "не удалось определить путь к папке в каталоге"}
            _learn_trail(chain)
            trail = _fill_trail_indexes(tree, [{"title": n["title"], "index": n["index"]} for n in chain])
            hint = str((_cfg().get("server") or {}).get("name") or "DLNA")
            try:
                res = mgr.play_server_path(trail, _nav_track(title, idx, url), server_hint=hint)
            except Exception as e:   # noqa: BLE001
                log.exception("play_server_path")
                res = {"ok": False, "error": str(e)}
        if not res.get("ok") and menu_first and url.startswith("http"):
            try:                                          # меню не вышло — хотя бы ссылкой
                _pause_current(mgr)
                res = mgr.play_url(url, title=title)
            except Exception as e:   # noqa: BLE001
                res = {"ok": False, "error": str(e)}
        if not res.get("ok"):
            log.warning("queue/play failed: %s", res)
        return {"ok": bool(res.get("ok")), "error": res.get("error") or "", "title": title}
    finally:
        _PLAY_LOCK.release()


def _queue_for_host(host: str) -> dict:
    """«Далее»: список, который играет этот ресивер с нашего сервера. У плейлистов и альбомов площадок перед
    играющим — до 50 уже сыгранных треков (раньше список начинался с текущего, и к предыдущим было не
    вернуться). «Недослушанное» — как прежде, с играющего трека (там прослушанное подрезается). Только чтение:
    Flow / волны идут своими потоками и в эти списки не попадают."""
    try:
        from .server import get_active_clients, _cover_for
        tree = _STATE.get("tree")
        if not host or tree is None:
            return {"ok": False, "reason": "очередь недоступна"}
        cl = next((c for c in get_active_clients() if c.get("ip") == host), None)
        if not cl or not cl.get("track_id"):
            return {"ok": False, "reason": "ресивер сейчас играет не с этого сервера — очередь неизвестна"}
        svc = cl.get("service") or ""
        if svc in ("net", "usb", "local"):
            # у этих источников сервер не хранит список — берём файлы из папки играющего трека
            r = _folder_queue(tree, cl, svc)
            if r:
                return r
        q = tree.peek_queue(svc, cl["track_id"], host, limit=40, include_current=True, before=50)
        if q.get("fid"):
            # список из «Недослушанного» (папка «:current:<fid>»): там прослушанное подрезается — как и раньше,
            # показываем с играющего трека. Уже сыгранные — только у обычных плейлистов/альбомов площадок.
            c0 = int(q.get("cur") or 0)
            q = dict(q, tracks=list(q.get("tracks") or [])[c0:], cur=0)
        if not q.get("tracks"):
            # список не нашли — показываем хотя бы играющий трек, чтобы вкладка не была пустой с ошибкой
            cur = {"oid": "", "title": cl.get("title") or "", "artist": "", "album": "", "duration": 0}
            q = {"title": "", "index": 0, "total": 1, "tracks": [cur]}
        cover_svc = {"files": "file"}.get(svc, svc)
        items = []
        for n, t in enumerate(q["tracks"]):
            oid = str(t.get("oid") or "")
            parts = oid.split(":")
            tid = parts[2] if (cover_svc == "akniga" and len(parts) > 2) else parts[-1]
            rel = _cover_for(cover_svc, tid)
            it = {
                "title": t.get("title") or "", "artist": t.get("artist") or "",
                "album": t.get("album") or "", "duration": t.get("duration") or 0,
                "cover": _dlna_cover_url(rel) if rel else "",
                "current": n == int(q.get("cur") or 0),
            }
            if oid and svc != "radio":
                it["key"] = f"svc|{svc}|{q.get('fid') or ''}|{oid}"
                it["playable"] = True
            items.append(it)
        return {"ok": True, "title": q.get("title") or "", "total": q.get("total") or 0,
                "index": q.get("index", -1), "items": items}
    except Exception as e:   # noqa: BLE001
        log.debug("queue: %s", e, exc_info=True)
        return {"ok": False, "reason": "очередь недоступна"}


def _norm_title(t: str) -> str:
    """Для сравнения названий: без расширения файла, регистра, ё/е и знаков препинания."""
    t = re.sub(r"\.(flac|mp3|m4a|aac|ogg|opus|wav|wma|ape|alac|dsf|dff)$", "", (t or "").strip(), flags=re.I)
    t = t.lower().replace("ё", "е")
    try:
        import unicodedata
        t = "".join(ch for ch in unicodedata.normalize("NFKD", t) if not unicodedata.combining(ch))
    except Exception:   # noqa: BLE001
        pass
    return re.sub(r"[\W_]+", "", t, flags=re.UNICODE)


def _untranslit(d):
    """Ресивер сообщает название уже в транслите — в веб-панели и приложении показываем оригинал.

    1) по карте «что мы транслитерировали» (translit.restore); 2) если трек идёт с нашего сервера — по тому, что
    сервер прямо сейчас отдаёт этому ресиверу: транслит его названия совпал с тем, что показывает ресивер, —
    значит это он, берём оригинал. Второе спасает после перезапуска сервера (карта пуста), при вытеснении из
    карты длинными каталогами и при расхождении в экранировании (&amp; в DIDL против & на экране ресивера)."""
    try:
        from . import translit as _tl
        d = _tl.restore_obj(d)
    except Exception:
        pass
    try:
        return _restore_from_server(d)
    except Exception:   # noqa: BLE001
        log.debug("untranslit: server", exc_info=True)
        return d


_CYR_ANY = re.compile(r"[\u0400-\u04FF]")


def _restore_from_server(d):
    if not isinstance(d, dict) or not d.get("online") or d.get("other_input"):
        return d
    host = d.get("host") or ""
    title = d.get("title") or ""
    if not host or not title or _CYR_ANY.search(title):
        return d
    from .server import get_active_clients
    from .translit import _translit_core
    cl = next((c for c in get_active_clients() if c.get("ip") == host), None)
    label = (cl or {}).get("title") or ""
    if not label or not _CYR_ANY.search(label):
        return d
    art, sep, tit = label.partition(" \u2014 ")
    if not sep:
        art, tit = "", label

    def same(shown: str, orig: str) -> bool:
        a, b = _norm_title(shown), _norm_title(_translit_core(orig))
        # совпало целиком или ресивер обрезал длинное название дисплеем
        return len(a) >= 3 and (a == b or (len(a) >= 8 and b.startswith(a)))

    if tit and same(title, tit):
        d = dict(d)
        d["title"] = tit
        if art and d.get("artist") and same(d["artist"], art):
            d["artist"] = art
    elif same(title, label):
        d = dict(d)
        d["title"] = label
    return d


# Последний «снимок» ответа /api/nowplaying. Страница «Воспроизведение» кладёт его в HTML и рисуется мгновенно,
# не дожидаясь опроса ресивера (до ~1,5 с); живой опрос идёт сразу следом и всё исправляет.
_NP_CACHE: Dict[str, Any] = {"d": None, "t": 0.0}
_NP_CACHE_MAX_AGE = 30.0


def _np_remember(d: dict) -> None:
    try:
        if d and d.get("online") and not d.get("busy") and d.get("title"):
            _NP_CACHE[_rx_brand()] = (dict(d), time.time())   # у каждого ресивера — свой снимок
    except Exception:
        pass


def _np_snapshot() -> dict | None:
    """Свежий снимок для первой отрисовки; позиция трека сдвинута на прошедшее время, если он играл."""
    d, t = _NP_CACHE.get(_rx_brand()) or (None, 0.0)
    age = time.time() - t
    if not d or age > _NP_CACHE_MAX_AGE:
        return None
    d = dict(d)
    d["pos_age"] = float(d.get("pos_age") or 0.0) + (age if d.get("playing") is True else 0.0)
    d["snapshot"] = True
    return d


def _enrich_now_cover(d: dict) -> dict:
    """Если ресивер играет трек с нашего DLNA-сервера — берём обложку, которую знает сервер
    (она точно соответствует треку и известна сразу при старте потока), а не album_art.cgi ресивера.

    Сначала сверяем название с тем, что сервер отдаёт ресиверу прямо сейчас; если не совпало
    (ресивер ещё показывает прошлый трек, онлайн-сервис подписал трек иначе, ресивер взял
    следующий трек вперёд) — ищем трек с таким названием в списках этого ресивера."""
    try:
        if not d or not d.get("online") or d.get("busy") or d.get("other_input"):
            return d
        host = d.get("host") or ""
        rt = _norm_title(d.get("title") or "")
        if not host:
            return d
        ra = _norm_title(d.get("artist") or "")
        from .server import get_active_clients, _cover_for
        cl = next((c for c in get_active_clients() if c.get("ip") == host), None)
        if cl is None:
            return d
        # Радио: у станции ОДИН URL обложки (/cover/radio/<плейлист>/<станция>), а картинку под ним сервер подбирает
        # по текущему ICY-названию. Страница при том же URL ничего не перезапрашивает — обложка «застревала» на первом
        # треке. Добавляем в URL версию по ICY-названию из проксируемого потока: сменился трек — сменился URL (один раз).
        if (cl.get("service") or "") == "radio" and cl.get("cover"):
            try:
                _cvs = getattr(_STATE.get("tree"), "covers_svc", None)
                if _cvs is not None and getattr(_cvs, "radio_nowplaying", False):
                    from . import radio_proxy
                    _p, _i, _stn = _radio_cur_station(host)
                    live = (radio_proxy.live_title(_stn.url) or "") if _stn is not None else ""
                    if live:
                        import hashlib
                        ver = hashlib.md5(live.encode("utf-8", "replace")).hexdigest()[:8]
                        base = _dlna_cover_url(cl["cover"])
                        d["cover"] = base + ("&" if "?" in base else "?") + "v=" + ver
                        d["cover_src"] = "server"
                        d["cover_why"] = "сервер: радио, обложка по ICY-названию"
                        return d
            except Exception:
                log.debug("radio cover version", exc_info=True)
        if len(rt) < 3:
            return d
        ct = _norm_title(cl.get("title") or "")
        if cl.get("cover") and len(ct) >= 3 and (rt in ct or ct in rt):
            d["cover"] = _dlna_cover_url(cl["cover"])
            d["cover_src"] = "server"
            d["cover_why"] = "сервер: название совпало"
            return d
        svc = cl.get("service") or ""
        tree = _STATE.get("tree")
        if tree is None or svc in ("", "radio", "net", "usb", "file", "local") \
                or not hasattr(tree, "find_queue_track"):
            return d

        def _same(t: dict) -> bool:
            tt = _norm_title(t.get("title") or "")
            if len(tt) < 3 or not (rt in tt or tt in rt):
                return False
            ta = _norm_title(t.get("artist") or "")
            return not (ra and ta and ra not in ta and ta not in ra)

        t = tree.find_queue_track(svc, host, _same)
        if t:
            parts = str(t.get("oid") or "").split(":")
            tid = parts[2] if (svc == "akniga" and len(parts) > 2) else parts[-1]
            rel = _cover_for(svc, tid)
            if rel:
                d["cover"] = _dlna_cover_url(rel)
                d["cover_src"] = "server"
                d["cover_why"] = "сервер: трек найден в списке ресивера"
                return d
        # Не совпало ничего. Если ресивер тянет наш поток уже давно (не момент смены трека, когда
        # он ещё показывает прошлое название) — верим серверу: он точно знает, что отдаёт.
        if cl.get("cover") and svc != "radio" and time.time() - float(cl.get("since") or time.time()) > 15:
            d["cover"] = _dlna_cover_url(cl["cover"])
            d["cover_src"] = "server"
            d["cover_why"] = "сервер: трек взят >15 с назад, названия не совпали"
        else:
            d["cover_why"] = "ресивер: названия не совпали (смена трека?)"
    except Exception:
        log.debug("enrich cover", exc_info=True)
    return d


_YEAR_CACHE: Dict[Any, Any] = {}


def _file_tag_year(path: str):
    """(год, название) из тегов файла; кэш по пути и времени изменения. Год — первые 4 цифры тега даты."""
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return "", ""
    hit = _YEAR_CACHE.get(key)
    if hit is not None:
        return hit
    year = title = ""
    try:
        from . import tagedit
        f = tagedit.read_fields(path)
        m = re.match(r"\s*(\d{4})", str(f.get("date") or ""))
        year = m.group(1) if m else ""
        title = str(f.get("title") or "")
    except Exception:
        log.debug("year tag read", exc_info=True)
    if len(_YEAR_CACHE) > 256:
        _YEAR_CACHE.clear()
    _YEAR_CACHE[key] = (year, title)
    return year, title


def _enrich_now_year(d: dict) -> dict:
    """Год выпуска текущего трека — из тегов файла, который сервер сейчас отдаёт ресиверу
    (локальные файлы и треки, подменённые файлом с накопителя). Кладём в d["year"]."""
    try:
        if not d or not d.get("online") or d.get("busy") or d.get("other_input"):
            return d
        host = d.get("host") or ""
        if not host:
            return d
        from .server import get_active_clients
        cl = next((c for c in get_active_clients() if c.get("ip") == host), None)
        path = (cl or {}).get("path") or ""
        if not path or not os.path.isfile(path):
            return d
        year, ttl = _file_tag_year(path)
        if not year:
            return d
        rt = _norm_title(d.get("title") or "")
        tt = _norm_title(ttl or cl.get("title") or "")
        if len(rt) >= 3 and tt and not (rt in tt or tt in rt):
            return d                                  # ресивер ещё показывает прошлый трек
        d["year"] = year
    except Exception:
        log.debug("enrich year", exc_info=True)
    return d


def _dlna_cover_url(rel: str) -> str:
    """Префикс обложки хостом DLNA-порта (веб и DLNA могут быть на разных портах)."""
    if not rel:
        return ""
    if rel.startswith("http://") or rel.startswith("https://"):
        return rel
    try:
        from .server import detect_lan_ip
        cfg = _cfg()
        srv = cfg.get("server") or {}
        host = detect_lan_ip(srv.get("announce_ip"))
        port = int(srv.get("port") or 8200)
        if not rel.startswith("/"):
            rel = "/" + rel
        return f"http://{host}:{port}{rel}"
    except Exception:
        return rel


# ============================================================
#  Статистика, история эфира радио, «живые» устройства онлайн
# ============================================================

_MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
              "сентября", "октября", "ноября", "декабря"]
_MONTHS_NOM = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август",
               "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
_MONTHS_SHORT = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]

_SVC_LABELS = {
    "usb": "Локальные файлы", "file": "Локальные файлы", "local": "Локальные файлы",
    "net": "Сетевое хранилище", "yandex": "Яндекс.Музыка", "kion": "КИОН Музыка",
    "zvuk": "Звук", "deezer": "Deezer", "radio": "Радио", "drivemusic": "DriveMusic",
    "promodj": "PromoDJ", "zaycev": "Zaycev.net", "akniga": "akniga.org",
}


def _svc_label(svc: str) -> str:
    if svc and svc.startswith("input:"):
        return "Вход: " + (svc[6:] or "?")
    return _SVC_LABELS.get(svc, svc or "?")


def _fmt_total(sec) -> str:
    """Суммарное время для статистики: 35 с · 42 мин · 5 ч 07 мин · 2 д 3 ч 05 мин."""
    sec = int(sec or 0)
    if sec < 60:
        return f"{sec} с"
    m = sec // 60
    if m < 60:
        return f"{m} мин"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} ч {m:02d} мин"
    d, h = divmod(h, 24)
    return f"{d} д {h} ч {m:02d} мин"


def _bar(pct: float) -> str:
    pct = max(0.0, min(100.0, pct))
    return f'<div class="bar"><i style="width:{pct:.1f}%"></i></div>'


def _stats_settings() -> dict:
    from . import stats as _st
    return _st.clean_settings(_cfg().get("stats"))


def _stats_body(year: int = 0, flash_extra: str = "", month: str = "") -> str:
    from . import stats as _st
    S = _st.get_stats()
    if S is None:
        return '<div class="card"><p class="muted">Статистика не инициализирована.</p></div>'
    cfg_s = _stats_settings()
    if month and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        month = ""
    d = S.summary(top_artists=cfg_s["top_artists"], top_tracks=cfg_s["top_tracks"], year=year or None, month=month)
    total = d["total"] or 1
    esc = html.escape

    def _month_label(m: str) -> str:
        return f"{_MONTHS_NOM[int(m[5:7]) - 1]} {m[:4]}"

    # --- выбор месяца ---
    months_avail = S.available_months()
    cur_m = time.strftime("%Y-%m")
    mopts = "".join(
        f'<option value="{m}"{" selected" if m == month else ""}>{esc(_month_label(m))}</option>'
        for m in months_avail
    )
    ly, lm = time.localtime().tm_year, time.localtime().tm_mon - 1
    if lm == 0:
        ly, lm = ly - 1, 12
    prev_m = f"{ly}-{lm:02d}"
    picker = f"""
<div class="card" style="padding:14px 22px">
  <form method="GET" action="/stats" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:0">
    <label style="margin:0">Период</label>
    <select name="month" style="max-width:220px" onchange="this.form.submit()">
      <option value=""{"" if month else " selected"}>За всё время</option>{mopts}
    </select>
    <a class="btn small ghost" href="/stats?month={prev_m}">Прошлый месяц</a>
    {'<a class="btn small ghost" href="/stats">← За всё время</a>' if month else ''}
  </form>
  <p class="muted" style="font-size:12px;margin:8px 0 0">Прошлые месяцы хранятся сжатыми (gzip); при просмотре они распаковываются в памяти и сразу забываются.</p>
</div>"""
    disabled_note = ("" if cfg_s["enabled"] else
                     '<div class="flash err">Сбор статистики выключен — новые прослушивания не записываются '
                     '(включить можно внизу страницы).</div>')

    # --- верхние карточки ---
    ts = d["top_service"]
    top_svc = _svc_label(ts["svc"]) if ts else "—"
    top_svc_s = f"{_fmt_total(ts['sec'])} · {ts['plays']} прослуш." if ts else "пока нет данных"
    head_month = f'<h2 style="font-size:20px;margin:0 0 12px;text-transform:none;letter-spacing:0;color:var(--text)">{esc(_month_label(month))}</h2>' if month else ""
    cards = f"""{head_month}
<div class="stats">
  <div class="stat"><div class="stat-k">Всего слушал</div><div class="stat-v">{esc(_fmt_total(d['total']))}</div><div class="stat-s">{d['plays']} прослушиваний</div></div>
  <div class="stat"><div class="stat-k">Музыка</div><div class="stat-v">{esc(_fmt_total(d['music']))}</div><div class="stat-s">треки с USB и стримингов</div></div>
  <div class="stat"><div class="stat-k">Радио</div><div class="stat-v">{esc(_fmt_total(d['radio']))}</div><div class="stat-s">интернет-потоки</div></div>
  <div class="stat"><div class="stat-k">Любимая площадка</div><div class="stat-v">{esc(top_svc)}</div><div class="stat-s">{esc(top_svc_s)}</div></div>
</div>"""
    _extra = []
    if d["books"]:
        _extra.append(f'Аудиокниги: {esc(_fmt_total(d["books"]))}')
    if d.get("inputs"):
        _extra.append(f'Другие входы ресивера (TV и т. п.): {esc(_fmt_total(d["inputs"]))}')
    if _extra:
        cards += f'<p class="muted" style="margin:-6px 0 14px">{" · ".join(_extra)}</p>'

    # --- площадки ---
    rows = []
    for r in d["services"]:
        share = r["sec"] * 100.0 / total
        rows.append(
            f"<tr><td>{esc(_svc_label(r['svc']))}</td><td>{esc(_fmt_total(r['sec']))}</td>"
            f"<td>{r['plays']}</td><td style='width:34%'>{_bar(share)}</td><td>{share:.0f}%</td></tr>"
        )
    svc_card = (
        '<div class="card"><h2>Площадки</h2>'
        + ("<table><tr><th>Площадка</th><th>Время</th><th>Прослуш.</th><th></th><th></th></tr>"
           + "".join(rows) + "</table>" if rows else '<p class="muted">Пока нет данных — включите музыку на ресивере.</p>')
        + "</div>"
    )

    # --- топ исполнителей ---
    arow = []
    for i, a in enumerate(d["artists"], 1):
        arow.append(f"<tr><td>{i}</td><td><strong>{esc(a['name'])}</strong></td><td>{a['plays']}</td><td>{esc(_fmt_total(a['sec']))}</td></tr>")
    art_card = (
        f'<div class="card"><h2>Топ исполнителей ({cfg_s["top_artists"]})</h2>'
        + ("<table class='st-table'><tr><th>#</th><th>Исполнитель</th><th>Прослуш.</th><th>Время</th></tr>"
           + "".join(arow) + "</table>" if arow else '<p class="muted">Исполнители появятся после первых прослушиваний.</p>')
        + "</div>"
    )

    # --- топ треков ---
    trow = []
    for i, t in enumerate(d["tracks"], 1):
        who = f"<div class='muted' style='font-size:12px'>{esc(t['artist'])}</div>" if t.get("artist") else ""
        trow.append(
            f"<tr><td class='tt-n'>{i}</td><td class='tt-t'><strong>{esc(t['title'])}</strong>{who}</td>"
            f"<td class='tt-s'>{esc(_svc_label(t['svc']))}</td><td class='tt-p' data-unit='прослуш.'>{t['plays']}</td>"
            f"<td class='tt-d'>{esc(_fmt_total(t['sec']))}</td></tr>"
        )
    trk_card = (
        f'<div class="card"><h2>Топ треков ({cfg_s["top_tracks"]})</h2>'
        + ("<table class='st-table tt-table'><tr class='tt-head'><th>#</th><th>Трек</th><th>Площадка</th><th>Прослуш.</th><th>Время</th></tr>"
           + "".join(trow) + "</table>" if trow else '<p class="muted">Треки появятся после первых прослушиваний.</p>')
        + "</div>"
    )

    # --- по месяцам ---
    mx = max([m["sec"] for m in d["months"]] or [1]) or 1
    mrow = []
    for m in d["months"]:
        y, mo = m["month"].split("-")
        label = f"{_MONTHS_NOM[int(mo) - 1]} {y}"
        mrow.append(
            f"<tr><td><a href='/stats?month={m['month']}'>{esc(label)}</a></td><td>{esc(_fmt_total(m['sec']))}</td><td>{m['plays']}</td>"
            f"<td>{esc(_svc_label(m['top_svc']))}</td><td style='width:28%'>{_bar(m['sec'] * 100.0 / mx)}</td></tr>"
        )
    month_card = (
        '<div class="card"><h2>По месяцам</h2>'
        + ("<table class='st-table'><tr><th>Месяц</th><th>Время</th><th>Прослуш.</th><th>Площадка №1</th><th></th></tr>"
           + "".join(mrow) + "</table>" if mrow else '<p class="muted">Пока нет данных.</p>')
        + "</div>"
    )

    # --- за год ---
    y = d["year"]
    ys = d["year_sum"]
    ymax = max([m["sec"] for m in ys["months"]] or [1]) or 1
    year_opts = "".join(f'<option value="{yy}"{" selected" if yy == y else ""}>{yy}</option>' for yy in d["years"])
    bars = "".join(
        f'<div class="ybar"><div class="ycol"><i style="height:{m["sec"] * 100.0 / ymax:.0f}%" title="{esc(_fmt_total(m["sec"]))}"></i></div>'
        f'<span>{_MONTHS_SHORT[i]}</span></div>'
        for i, m in enumerate(ys["months"])
    )
    ta, tt = ys["top_artist"], ys["top_track"]
    year_lines = [
        f"<li>Всего: <b>{esc(_fmt_total(ys['sec']))}</b>, прослушиваний: <b>{ys['plays']}</b></li>",
        f"<li>Главная площадка: <b>{esc(_svc_label(ys['top_service']) if ys['top_service'] else '—')}</b></li>",
    ]
    if ta:
        year_lines.append(f"<li>Исполнитель года: <b>{esc(ta['name'])}</b> ({ta['plays']} прослуш.)</li>")
    if tt:
        who = f"{tt['artist']} — " if tt.get("artist") else ""
        year_lines.append(f"<li>Трек года: <b>{esc(who + tt['title'])}</b> ({tt['plays']} прослуш.)</li>")
    year_card = f"""
<div class="card"><h2>Статистика за год</h2>
  <form method="GET" action="/stats" style="display:flex;gap:8px;align-items:center;margin-bottom:10px">
    <label style="margin:0">Год</label>
    <select name="year" onchange="this.form.submit()" style="max-width:120px">{year_opts}</select>
  </form>
  <ul style="margin:0 0 14px;padding-left:18px;line-height:1.8">{''.join(year_lines)}</ul>
  <div class="ybars">{bars}</div>
</div>"""

    # --- радио ---
    srow = []
    smax = max([s["sec"] for s in d["stations"]] or [1]) or 1
    for s in d["stations"][:30]:
        last = datetime.fromtimestamp(s["last"]).strftime("%d.%m.%Y") if s["last"] else ""
        srow.append(
            f"<tr><td><strong>{esc(s['name'])}</strong></td><td>{esc(_fmt_total(s['sec']))}</td>"
            f"<td>{s['sessions']}</td><td>{esc(last)}</td><td style='width:26%'>{_bar(s['sec'] * 100.0 / smax)}</td></tr>"
        )
    pop_html = ""
    try:
        radio = _STATE.get("radio")
        pop = radio.popular.top()[:10] if radio is not None and getattr(radio, "popular", None) else []
        if pop:
            pop_html = (
                "<h3 style='margin:18px 0 8px'>Ваши популярные радиостанции</h3>"
                "<p class='muted' style='margin:0 0 6px;font-size:12.5px'>Станции, которые вы слушали подолгу "
                "(тот же список, что в «Радио → Ваше популярное радио»).</p>"
                "<table><tr><th>Станция</th><th>Долгих прослушиваний</th><th>Время</th></tr>"
                + "".join(f"<tr><td>{esc(p['name'])}</td><td>{p['count']}</td><td>{esc(_fmt_total(p['sec']))}</td></tr>" for p in pop)
                + "</table>"
            )
    except Exception:  # noqa: BLE001
        pass
    radio_card = (
        f'<div class="card"><h2>Радио</h2><p style="margin-top:0">Всего слушал радио: <b>{esc(_fmt_total(d["radio"]))}</b>'
        f' · станций: <b>{len(d["stations"])}</b></p>'
        + ("<table class='st-table'><tr><th>Станция</th><th>Время</th><th>Включений</th><th>Последний раз</th><th></th></tr>"
           + "".join(srow) + "</table>" if srow else '<p class="muted">Время радио считается, пока эмулятор держит поток станции. '
           'Пока записей нет.</p>')
        + pop_html + "</div>"
    )

    # --- автоплейлист + настройки ---
    auto_status = esc(S.auto_last_status() or "ещё не собирался")
    chk = " checked" if cfg_s["auto_playlist"] else ""
    enabled_chk = " checked" if cfg_s["enabled"] else ""
    si = S.storage_info()
    storage_line = (f"Хранилище: текущий месяц {si['plain'] // 1024} КБ; архив — {si['months_gz']} мес. "
                    f"в сжатом виде, {si['gz'] // 1024} КБ.")
    settings_card = f"""
<div class="card"><h2>Настройки статистики и автоплейлист USB</h2>
  <form method="POST" action="/stats/settings">
    <label style="display:flex;gap:8px;align-items:center;margin:0 0 6px"><input type="checkbox" name="enabled" value="1"{enabled_chk} style="width:auto">
      <b>Собирать статистику прослушивания</b></label>
    <p class="muted" style="font-size:12.5px;margin:0 0 12px">{esc(storage_line)}</p>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px">
      <div><label>Топ исполнителей (1–100)</label><input type="number" name="top_artists" min="1" max="100" value="{cfg_s['top_artists']}"></div>
      <div><label>Топ треков (1–500)</label><input type="number" name="top_tracks" min="1" max="500" value="{cfg_s['top_tracks']}"></div>
      <div><label>Засчитывать прослушивание, если играло дольше (сек)</label><input type="number" name="min_sec" min="1" max="3600" value="{cfg_s['min_sec']}"></div>
      <div><label>Автоочистка: если статистика больше (МБ; 0 — выкл.)</label><input type="number" name="max_mb" min="0" max="100000" value="{cfg_s['max_mb']}"></div>
    </div>
    <p class="muted" style="font-size:12.5px;margin:8px 0 0">Короче порога (по умолчанию 30 секунд) — пропуск, в статистику не попадает.
      Когда данные занимают больше указанного размера, автоматически удаляются 3 самых старых месяца (текущий не трогается).</p>
    <hr>
    <label style="display:flex;gap:8px;align-items:center;margin:0 0 10px"><input type="checkbox" name="auto_playlist" value="1"{chk} style="width:auto">
      Автоматически создавать и обновлять USB-плейлист по статистике</label>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px">
      <div><label>Название плейлиста</label><input name="auto_title" value="{esc(cfg_s['auto_title'])}" maxlength="80"></div>
      <div><label>Макс. треков (10–1000)</label><input type="number" name="auto_max" min="10" max="1000" value="{cfg_s['auto_max']}"></div>
      <div><label>Обновлять раз в (часов)</label><input type="number" name="auto_hours" min="1" max="720" value="{cfg_s['auto_hours']}"></div>
    </div>
    <p class="muted" style="font-size:12.5px">В плейлист попадают файлы с USB — ваши самые часто прослушиваемые треки по статистике
      (прослушивания трека на разных площадках и на флешке складываются; если трека со стриминга нет на флешке, он пропускается).
      Берутся только прослушанные треки, а не все песни топ-исполнителей; количество ограничено «Макс. треков».
      Порядок перемешан так, чтобы исполнители не шли подряд. Плейлист появится в «Локальные плейлисты» и на ресивере.</p>
    <p class="muted" style="font-size:12.5px;margin-top:0">Состояние: {auto_status}</p>
    <div style="display:flex;gap:10px;flex-wrap:wrap">
      <button type="submit">Сохранить</button>
      <button type="submit" formaction="/stats/playlist" class="ghost">🎧 Собрать плейлист сейчас</button>
      <button type="submit" formaction="/stats/clear" class="ghost"
              onclick="return confirm('Удалить всю статистику прослушивания? Это необратимо.')">🗑 Сбросить статистику</button>
    </div>
  </form>
</div>"""

    import json as _json
    exclude_card = f"""
<div class="card"><h2>Не учитывать папки USB</h2>
  <p class="muted" style="margin-top:0;font-size:12.5px">Отметьте галочкой папки, которые не должны попадать в статистику
    (в них не будут записываться новые прослушивания, а уже записанные скрываются из отчётов). Клик по названию папки — открыть её и отметить вложенные.</p>
  <form method="POST" action="/stats/exclude" id="ex-form">
    <input type="hidden" name="exclude_dirs" id="ex-val">
    <div class="muted" style="font-size:12.5px;margin-bottom:6px">Сейчас открыто: <code id="ex-path">…</code></div>
    <div id="ex-list" style="max-height:340px;overflow:auto;border:1px solid var(--line);border-radius:10px;padding:4px 10px"></div>
    <h3 style="margin:14px 0 6px;font-size:14px">Исключены (<span id="ex-count">0</span>)</h3>
    <div id="ex-sel"></div>
    <div style="margin-top:12px"><button type="submit">Сохранить список</button></div>
  </form>
</div>
<script>window.EX_SEL={_json.dumps(cfg_s["exclude_dirs"], ensure_ascii=False)};</script>
<script>{_EXCLUDE_JS}</script>
"""
    note = (f'<p class="muted" style="font-size:12.5px;margin:0 0 14px">Время — оценка по запросам ресивера: '
            'для радио и потоковых треков точно, для треков, которые ресивер загружает в буфер целиком — '
            f'по моменту запуска следующего трека (не больше длительности). Короче {cfg_s["min_sec"]} сек. не считаем.</p>')
    if month:
        return picker + disabled_note + cards + svc_card + art_card + trk_card + radio_card + flash_extra
    return (picker + disabled_note + cards + note + svc_card + art_card + trk_card + month_card + year_card
            + radio_card + settings_card + exclude_card + flash_extra)


# ---------- Ротация радио (бывш. «История эфира») ----------

def _radiohist_settings() -> dict:
    return _stats_settings()


def _radio_names() -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        radio = _STATE.get("radio")
        if radio is not None:
            for pl in radio.list_playlists():
                for st in pl.stations:
                    out[st.url] = st.name
    except Exception:  # noqa: BLE001
        pass
    return out


def _radio_history_data() -> dict:
    from . import stats as _st
    rh = _st.get_radio_history()
    cfg_s = _radiohist_settings()
    items = rh.latest(cfg_s["radio_stations"], cfg_s["radio_tracks"], _radio_names()) if rh else []
    return {"now": time.time(), "stations": items,
            "n_stations": cfg_s["radio_stations"], "n_tracks": cfg_s["radio_tracks"]}


def _radio_cur_station(host: str):
    """(pid, idx, station) станции, которую ресивер host тянет с нашего сервера; иначе (None, -1, None)."""
    try:
        from .server import get_active_clients
        cl = next((c for c in get_active_clients() if c.get("ip") == host), None)
        if not cl or cl.get("service") != "radio":
            return None, -1, None
        parts = str(cl.get("track_id") or "").split(":", 2)
        if len(parts) < 3:
            return None, -1, None
        pid, idx = parts[1], int(parts[2])
        return pid, idx, _STATE["radio"].get_station(pid, idx)
    except Exception:   # noqa: BLE001
        return None, -1, None


def _radio_now_data(host: str) -> dict:
    """Вкладка плеера «Ротация радио»: что играет и что звучало раньше на текущей станции."""
    from . import stats as _st
    from . import radio_proxy
    pid, idx, stn = _radio_cur_station(host)
    if stn is None:
        return {"ok": False, "reason": "ресивер сейчас играет не радио с этого сервера"}
    live = None
    try:
        live = radio_proxy.live_title(stn.url)
    except Exception:   # noqa: BLE001
        pass
    rh = _st.get_radio_history()
    cfg_s = _radiohist_settings()
    tracks: list = []
    if rh:
        for e in rh.latest(10000, cfg_s["radio_tracks"], _radio_names()):
            if e.get("url") == stn.url:
                tracks = e.get("tracks") or []
                break
    return {"ok": True, "now": time.time(), "pid": pid, "idx": idx, "station": stn.name,
            "live": live or "", "tracks": tracks}


def _radio_stations_data(host: str) -> dict:
    """Вкладка плеера «Радиостанции»: плейлисты и станции каталога «Радио»."""
    radio = _STATE.get("radio")
    if radio is None:
        return {"ok": False, "reason": "радио не настроено"}
    pid, idx, _stn = _radio_cur_station(host)
    pls = []
    for pl in radio.list_playlists():
        pls.append({"id": pl.id, "title": pl.title,
                    "stations": [{"i": i, "name": st.name} for i, st in enumerate(pl.stations)]})
    rec = radio.vtuner_playlist()
    recent = ({"id": rec.id, "title": "Недавние",
               "stations": [{"i": i, "name": st.name} for i, st in enumerate(rec.stations)]}
              if rec is not None else None)
    return {"ok": True, "cur_pid": pid or "", "cur_idx": idx, "playlists": pls, "vt_recent": recent}


def _radio_vt_data(by: str, path: str) -> dict:
    """Каталог vTuner для вкладки «Радиостанции»: тот же обход, что и в папке vTuner на ресивере
    (группы → категории → «Страницы» по vtuner_client.CHUNK станций; у языков ещё «Все / По странам / По жанрам»).
    path — токены через точку (g0.c3.p1); пусто — верхний уровень раздела."""
    from . import vtuner_client as vtc
    if by not in dict(vtc.BROWSE_TYPES):
        return {"ok": False, "error": "неизвестный раздел"}
    toks = [t for t in (path or "").split(".") if t]
    if any(not re.fullmatch(r"[gcp]\d{1,4}", t) for t in toks):
        return {"ok": False, "error": "неверный путь"}
    try:
        folders, sts = vtc.browse(vtc.shared(), by, toks)
    except Exception as ex:   # noqa: BLE001
        log.warning("radio vt data: %s", ex)
        return {"ok": False, "error": f"vTuner недоступен: {ex}"}
    return {"ok": True,
            "folders": [{"path": ".".join(f["tok"]), "title": f["title"]} for f in folders],
            "stations": [{"id": s.id, "k": s.k, "name": _vt_clean_name(s.name), "bitrate": s.bitrate} for s in sts]}


def _radio_play_station(pid: str, idx: int) -> dict:
    """Включить станцию из каталога «Радио» на ресивере через меню NET → сервер → Radio → плейлист → станция (как ▶ во вкладке «Каталоги» страницы «Воспроизведение»)."""
    tree = _STATE.get("tree")
    radio = _STATE.get("radio")
    mgr = _rx().manager
    if tree is None or radio is None:
        return {"ok": False, "error": "радио не настроено"}
    stn = radio.get_station(pid, idx)
    if stn is None:
        return {"ok": False, "error": "станции нет в каталоге"}
    if not mgr.is_online():
        return {"ok": False, "error": "ресивер не в сети"}
    if not _PLAY_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "ресивер ещё выполняет предыдущую команду — подождите пару секунд"}
    try:
        # только через меню ресивера (как ▶ во вкладке «Каталоги» страницы «Воспроизведение»): позиция станции в плейлисте = её индекс
        parent_id = f"radio:{pid}"
        chain = _trail_chain(tree, parent_id, "")
        if not chain:
            return {"ok": False, "error": "не удалось определить путь к плейлисту в каталоге"}
        _learn_trail(chain)
        trail = _fill_trail_indexes(tree, [{"title": n["title"], "index": n["index"]} for n in chain])
        hint = str((_cfg().get("server") or {}).get("name") or "DLNA")
        title = f"{idx + 1}. {stn.name}"
        try:
            res = mgr.play_server_path(trail, {"title": title, "index": idx}, server_hint=hint)
        except Exception as e:   # noqa: BLE001
            log.exception("radio play_server_path")
            res = {"ok": False, "error": str(e)}
        if not res.get("ok"):
            log.warning("radio/play failed: %s", res)
        return {"ok": bool(res.get("ok")), "error": res.get("error") or "", "title": stn.name}
    finally:
        _PLAY_LOCK.release()


def _api_search_tracks(site: str, q: str) -> dict:
    """Мини-поиск на странице «Воспроизведение»: треки на ОДНОЙ площадке (той, откуда играет текущий трек)."""
    site = (site or "").lower()
    q = (q or "").strip()
    if site not in _SAVED_ROOT:
        return {"ok": False, "error": "на этой площадке поиск треков не поддерживается"}
    if len(q) < 2:
        return {"ok": True, "site": site, "tracks": []}
    cl = _STATE.get(site)
    if cl is None or not (getattr(cl, "enabled", False) or (getattr(cl, "token", "") or "").strip()):
        return {"ok": False, "error": "площадка не подключена"}
    try:
        items = cl.search_tracks(q, limit=15) or []
    except Exception as e:   # noqa: BLE001
        log.warning("api search tracks %s: %s", site, e)
        return {"ok": False, "error": f"ошибка поиска: {e}"}
    if site == "zvuk" and not items:
        pause = getattr(cl, "pause_message", "")
        if pause:
            return {"ok": False, "error": pause}
    from . import search_art
    out = []
    for tr in items[:15]:
        tid = str(getattr(tr, "id", "") or "")
        if not tid:
            continue
        out.append({
            "id": tid, "artist": (getattr(tr, "artist", "") or "").strip(),
            "title": (getattr(tr, "title", "") or "").strip() or tid,
            "album": getattr(tr, "album", "") or "",
            "album_id": getattr(tr, "release_id", "") or getattr(tr, "album_id", "") or "",
            "duration": int(getattr(tr, "duration", 0) or 0),
            "page_url": getattr(tr, "page_url", "") or "",
            "art": search_art.src("track", tr, getattr(tr, "title", "") or "", getattr(tr, "artist", "") or ""),
        })
    return {"ok": True, "site": site, "tracks": out}


_EXCLUDE_JS = r"""
(function(){
  function $(i){return document.getElementById(i);}
  function esc(t){var d=document.createElement('div');d.textContent=t==null?'':t;return d.innerHTML;}
  var sel=(window.EX_SEL||[]).slice(), cur='';
  function covered(p){ // папка внутри уже исключённой (выше по дереву)
    for(var i=0;i<sel.length;i++){var s=sel[i]; if(p!==s && p.indexOf(s+'/')===0) return s;} return '';
  }
  function renderSel(){
    $('ex-count').textContent=sel.length;
    var h='';
    sel.forEach(function(p,i){h+='<div class="ex-sel"><span>📁 '+esc(p)+'</span><button type="button" class="ghost small" data-rm="'+i+'">✕</button></div>';});
    $('ex-sel').innerHTML=h||'<p class="muted" style="margin:0">Ничего не исключено — учитываются все папки.</p>';
    $('ex-val').value=sel.join('\n');
  }
  function load(path){
    var list=$('ex-list');list.innerHTML='<p class="muted">Загрузка…</p>';
    fetch('/api/usb/ls?path='+encodeURIComponent(path||''),{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
      cur=j.path||'';$('ex-path').textContent=cur||'(корни USB)';
      var h='';
      if(j.error)h+='<p class="muted">'+esc(j.error)+'</p>';
      if(j.parent!==null&&j.parent!==undefined&&cur)h+='<div class="ex-row"><a href="#" data-go="'+esc(j.parent)+'">⬆ Вверх</a></div>';
      (j.dirs||[]).forEach(function(d){
        var up=covered(d.path), on=sel.indexOf(d.path)>=0||!!up;
        h+='<div class="ex-row"><input type="checkbox" data-p="'+esc(d.path)+'"'+(on?' checked':'')+(up?' disabled':'')+'> '+
           '<a href="#" data-go="'+esc(d.path)+'">📁 '+esc(d.name)+'</a>'+(up?' <span class="muted" style="font-size:11.5px">(исключена папкой выше)</span>':'')+'</div>';
      });
      if(!(j.dirs||[]).length&&!j.error)h+='<p class="muted">Вложенных папок нет</p>';
      list.innerHTML=h;
    }).catch(function(){list.innerHTML='<p class="muted">Не удалось загрузить каталог</p>';});
  }
  $('ex-list').addEventListener('click',function(e){
    var a=e.target.closest?e.target.closest('a[data-go]'):null;
    if(a){e.preventDefault();load(a.getAttribute('data-go'));}
  });
  $('ex-list').addEventListener('change',function(e){
    var t=e.target;if(!t.getAttribute||!t.getAttribute('data-p'))return;
    var p=t.getAttribute('data-p'), i=sel.indexOf(p);
    if(t.checked&&i<0){sel=sel.filter(function(x){return x.indexOf(p+'/')!==0;});sel.push(p);}  // вложенные поглощаются
    if(!t.checked&&i>=0)sel.splice(i,1);
    renderSel();load(cur);
  });
  $('ex-sel').addEventListener('click',function(e){
    var b=e.target.closest?e.target.closest('button[data-rm]'):null;
    if(b){sel.splice(+b.getAttribute('data-rm'),1);renderSel();load(cur);}
  });
  renderSel();load('');
})();
"""


_RADIOHIST_JS = r"""
(function(){
  function $(i){return document.getElementById(i);}
  function esc(t){var d=document.createElement('div');d.textContent=t==null?'':t;return d.innerHTML;}
  var data=window.RH_DATA||{stations:[]}, off=0;
  function ago(s){s=Math.max(0,Math.round(s));
    if(s<60)return 'только что';
    var m=Math.floor(s/60);if(m<60)return m+' мин назад';
    var h=Math.floor(m/60);return h+' ч '+(m%60)+' мин назад';}
  function hm(t){var d=new Date(t*1000);return ('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2);}
  function nowS(){return Date.now()/1000+off;}
  function render(){
    var box=$('rh-list');if(!box)return;
    var st=data.stations||[];
    if(!st.length){box.innerHTML='<div class="card"><p class="muted">Пока пусто. Названия треков появятся, когда вы включите радиостанцию, '+
      'которая передаёт их в потоке (ICY).</p></div>';return;}
    var h='';
    st.forEach(function(s){
      h+='<div class="card"><h2>'+esc(s.name)+' <span class="muted" style="text-transform:none;letter-spacing:0;font-family:inherit">· слушали '+ago(nowS()-s.last)+'</span></h2>'+
         '<table class="rh-table"><tr><th style="width:4.5em">Время</th><th style="width:9em">Прошло</th><th>Трек</th><th style="width:7em"></th></tr>';
      (s.tracks||[]).forEach(function(t){
        var name=(t.artist?t.artist+' — ':'')+t.title;
        var q=(t.artist?t.artist+' ':'')+t.title;
        h+='<tr><td>'+hm(t.t)+'</td><td class="muted" data-ago="'+t.t+'">'+ago(nowS()-t.t)+'</td><td><strong>'+esc(name)+'</strong></td>'+
           '<td><a class="btn small ghost" href="/search?pick=1&q='+encodeURIComponent(q)+'">🔍 Найти</a></td></tr>';
      });
      h+='</table></div>';
    });
    box.innerHTML=h;
  }
  function tickAgo(){
    var cells=document.querySelectorAll('#rh-list [data-ago]');
    for(var i=0;i<cells.length;i++)cells[i].textContent=ago(nowS()-(+cells[i].getAttribute('data-ago')));
  }
  function load(){
    fetch('/api/radio/history',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
      data=j;off=j.now-Date.now()/1000;render();
    }).catch(function(){});
  }
  off=(data.now||0)-Date.now()/1000;render();
  setInterval(function(){if(!document.hidden)load();},10000);
  setInterval(tickAgo,15000);
})();
"""


def _radiohist_body() -> str:
    import json as _json
    cfg_s = _radiohist_settings()
    data = _radio_history_data()
    return f"""
<div class="card">
  <h2>Настройки</h2>
  <form method="POST" action="/radio-history/settings" style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end">
    <div><label>Сколько последних радиопотоков (1–10)</label>
      <input type="number" name="radio_stations" min="1" max="10" value="{cfg_s['radio_stations']}" style="max-width:150px"></div>
    <div><label>Сколько последних треков на поток (1–30)</label>
      <input type="number" name="radio_tracks" min="1" max="30" value="{cfg_s['radio_tracks']}" style="max-width:150px"></div>
    <button type="submit">Сохранить</button>
    <button type="submit" formaction="/radio-history/clear" class="ghost"
            onclick="return confirm('Очистить историю эфира?')">Очистить историю</button>
  </form>
  <p class="muted" style="font-size:12.5px;margin-bottom:0">Показываются потоки, которые вы слушали последними, и что на них играло
    (по названиям трека, которые станция передаёт в потоке). Список обновляется сам. Кнопка «Найти» откроет поиск с готовым
    названием — останется выбрать площадку.</p>
</div>
<div id="rh-list"></div>
<script>window.RH_DATA={_json.dumps(data, ensure_ascii=False)};</script>
<script>{_RADIOHIST_JS}</script>
"""


def _api_crumbs(folder: str, track: str, host: str) -> dict:
    """Путь для меню «Каталоги»: к открытой папке (id) или к папке играющего в браузере трека (/stream/…)."""
    tree = _STATE.get("tree")
    if tree is None:
        return {"ok": False, "chain": []}
    title = ""
    m = re.search(r"/stream/([a-z]+)/([^/?#]+)", track or "")
    if not folder and m:
        folder, title = tree.playing_source(m.group(1), m.group(2), host)
    if not folder or folder == "0":
        return {"ok": True, "chain": []}
    try:
        chain = tree.chain_of(folder) or _trail_by_descent(tree, folder)
        if not chain:          # глубину не восстановить — хотя бы площадка и сама папка
            base = _trail_by_descent(tree, folder.split(":", 1)[0]) or []
            chain = base + ([] if base and base[-1]["id"] == folder
                            else [{"id": folder, "title": title or "Эта папка"}])
    except Exception:   # noqa: BLE001
        log.debug("crumbs %s", folder, exc_info=True)
        chain = []
    return {"ok": True, "chain": chain}


def _search_pick_body(q: str) -> str:
    """Поиск с готовым названием: пользователь выбирает площадку."""
    sites = [
        ("deezer", "Deezer", "deezer"), ("yandex", "Яндекс.Музыка", "yandex"),
        ("kion", "КИОН Музыка", "kion"), ("zvuk", "Звук", "zvuk"),
        ("drivemusic", "DriveMusic", "drivemusic"), ("promodj", "PromoDJ", "promodj"),
        ("zaycev", "Zaycev.net", "zaycev"),
    ]
    btns = []
    for key, label, state_key in sites:
        cl = _STATE.get(state_key)
        ok = bool(cl and (getattr(cl, "enabled", False) or (getattr(cl, "token", "") or "").strip()))
        dis = "" if ok else ' disabled title="Площадка не подключена"'
        btns.append(f'<button type="submit" name="site" value="{key}"{dis}>{html.escape(label)}</button>')
    return f"""
<div class="card">
  <h2>Найти трек</h2>
  <form method="GET" action="/search">
    <label>Что искать (можно поправить)</label>
    <input name="q" value="{html.escape(q, quote=True)}" autofocus>
    <p class="muted" style="font-size:12.5px;margin:10px 0 8px">Выберите, где искать:</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap">{''.join(btns)}</div>
  </form>
</div>
"""


# ---------- Лог-файл: размер, предупреждение, очистка ----------

def _log_files() -> list:
    """Файлы, куда пишет служба (stdout/stderr, если это файлы) + типовой путь на Entware."""
    paths: list = []
    for fd in (1, 2):
        try:
            pth = os.readlink(f"/proc/self/fd/{fd}")
            if pth.startswith("/") and os.path.isfile(pth):
                paths.append(pth)
        except OSError:
            pass
    for pth in ((_cfg().get("log_file") or ""), "/opt/var/log/dlna-emu.log"):
        if pth and os.path.isfile(pth):
            paths.append(pth)
    out: list = []
    for pth in paths:
        if pth not in out:
            out.append(pth)
    return out


def _log_size_bytes() -> int:
    total = 0
    for pth in _log_files():
        try:
            total += os.path.getsize(pth)
        except OSError:
            pass
    return total


def _fmt_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} МБ"
    return f"{n / 1024:.0f} КБ"


def _log_clear() -> int:
    """Обнулить лог-файлы; указатель записи у stdout/stderr возвращаем в начало (иначе остались бы «дыры»)."""
    n = 0
    for pth in _log_files():
        try:
            os.truncate(pth, 0)
            n += 1
            for fd in (1, 2):
                try:
                    if os.readlink(f"/proc/self/fd/{fd}") == pth:
                        os.lseek(fd, 0, os.SEEK_SET)
                except OSError:
                    pass
        except OSError as e:
            log.warning("не удалось очистить %s: %s", pth, e)
    return n


LOG_MAX_MB_DEFAULT = 0.5
LOG_MAX_MB_LIMIT = 10.0


def _log_max_mb() -> float:
    """Порог автоочистки лога, МБ: 0 — выключена, максимум 10, по умолчанию 0.5 (500 КБ)."""
    raw = _cfg().get("log_max_mb", LOG_MAX_MB_DEFAULT)
    try:
        v = float(str(raw).replace(",", "."))
    except (TypeError, ValueError):
        v = LOG_MAX_MB_DEFAULT
    return max(0.0, min(LOG_MAX_MB_LIMIT, v))


def _fmt_mb(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".") or "0"


def _log_autoclean_once() -> bool:
    limit = _log_max_mb()
    if limit <= 0:
        return False
    if _log_size_bytes() <= limit * 1024 * 1024:
        return False
    n = _log_clear()
    if n:
        log.info("Лог-файл превысил %s МБ — очищен автоматически", _fmt_mb(limit))
    return bool(n)


def _log_autoclean_loop() -> None:
    while True:
        time.sleep(30)
        try:
            _log_autoclean_once()
        except Exception as e:  # noqa: BLE001
            log.debug("автоочистка лога: %s", e)


def _service_card() -> str:
    return """
<div class="card">
  <h2>Служба</h2>
  <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
    <form method="POST" action="/restart" onsubmit="return confirm('Перезапустить службу DLNA emu 3000?')" style="margin:0">
      <button type="submit" class="ghost">Перезапустить службу</button>
    </form>
    <span class="muted" style="font-size:12.5px">Полный перезапуск (как stop + start в SSH); панель пропадёт на несколько секунд.</span>
  </div>
</div>
"""


def _log_file_card() -> str:
    size = _log_size_bytes()
    files = _log_files()
    where = ", ".join(files) if files else "лог пишется не в файл (консоль/syslog)"
    limit = _log_max_mb()
    return f"""
<div class="card">
  <h2>Лог-файл</h2>
  <p style="margin:0 0 8px">Размер лога: <b>{html.escape(_fmt_size(size))}</b>
    <span class="muted" style="font-size:12px"> · {html.escape(where)}</span></p>
  <form method="POST" action="/service/logmax" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;margin:0">
    <div><label>Очищать лог автоматически, если он больше (МБ, не более {_fmt_mb(LOG_MAX_MB_LIMIT)}; 0 — не очищать)</label>
      <input type="number" name="log_max_mb" min="0" max="{_fmt_mb(LOG_MAX_MB_LIMIT)}" step="0.1" value="{_fmt_mb(limit)}" style="max-width:140px"></div>
    <button type="submit">Сохранить</button>
    <button type="submit" formaction="/service/logclear" class="ghost"
            onclick="return confirm('Очистить лог-файл службы?')">Очистить лог сейчас</button>
  </form>
  <p class="muted" style="font-size:12.5px;margin:8px 0 0">По умолчанию 0.5 МБ (500 КБ). Проверка — раз в 30 секунд; файл обнуляется целиком.</p>
</div>
"""


# ---------- «Устройства онлайн» в реальном времени ----------

_DEVLIVE_JS = r"""
(function(){
  var box=document.getElementById('dev-rows');if(!box)return;
  var L=window.DEV_LABELS||{}, off=0, rows={};
  function esc(t){var d=document.createElement('div');d.textContent=t==null?'':t;return d.innerHTML;}
  function ago(s){s=Math.max(0,Math.round(s));return s<60?s+' сек. назад':Math.floor(s/60)+' мин. назад';}
  function nowS(){return Date.now()/1000+off;}
  function metaText(x){
    var st=x.streaming?' ▶':'';
    var lbl=L[x.service]||x.service||'?';
    var extra=(x.service==='radio'&&x.track)?' · '+esc(x.title):'';
    var rate=Number(x.bitrate_kbps)||0;
    var quality=[x.audio_format,rate>0?(x.bitrate_estimated?'≈ ':'')+rate+' кбит/с':''].filter(Boolean).join(' · ');
    var info=quality?' · <span class="dev-rate" style="color:var(--text);font-weight:600;white-space:nowrap" title="'+(x.bitrate_estimated?'Оценка среднего битрейта':'Параметры аудиопотока')+'">'+esc(quality)+'</span>':'';
    return '<code>'+esc(x.ip||'?')+'</code> · '+esc(lbl)+st+extra+info+' · <span data-ts="'+x.ts+'">'+ago(nowS()-x.ts)+'</span>';
  }
  function art(x){
    if(x.cover){return '<img class="dev-art" src="'+esc(x.cover)+'" alt="" onerror="this.outerHTML=\'<div class=dev-art-ph>♪</div>\'">';}
    return '<div class="dev-art-ph">♪</div>';
  }
  function update(j){
    function refresh(id,html){
      var el=document.getElementById(id);
      if(el && typeof html==='string' && el.innerHTML!==html)el.innerHTML=html;
    }
    refresh('auth-warnings',j.auth_banner);
    refresh('dz-auth-badge',j.dz_badge);
    off=j.now-Date.now()/1000;
    var list=(j.clients||[]);
    var empty=document.getElementById('dev-empty');
    if(!list.length){
      for(var k in rows){rows[k].el.remove();delete rows[k];}
      if(empty)empty.style.display='';return;
    }
    if(empty)empty.style.display='none';
    var seen={};
    list.forEach(function(x){
      seen[x.ip]=1;
      var title=(x.service==='radio'&&x.track)?x.track:(x.title||'?');
      var r=rows[x.ip];
      if(!r){
        var el=document.createElement('div');el.className='dev-row';
        el.innerHTML='<span class="dev-art-wrap"></span><div style="min-width:0;flex:1"><div class="dev-title" style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis"></div><div class="muted dev-meta" style="font-size:12.5px;margin-top:2px"></div></div>';
        box.appendChild(el);
        r=rows[x.ip]={el:el,cover:null,title:null};
      }
      if(r.cover!==(x.cover||'')){r.cover=x.cover||'';r.el.querySelector('.dev-art-wrap').innerHTML=art(x);}
      if(r.title!==title){r.title=title;r.el.querySelector('.dev-title').textContent=title;}
      r.el.querySelector('.dev-meta').innerHTML=metaText(x);
    });
    for(var ip in rows){if(!seen[ip]){rows[ip].el.remove();delete rows[ip];}}
  }
  function load(){
    fetch('/api/now',{cache:'no-store'}).then(function(r){return r.json();}).then(update).catch(function(){});
  }
  function tick(){
    var c=box.querySelectorAll('[data-ts]');
    for(var i=0;i<c.length;i++)c[i].textContent=ago(nowS()-(+c[i].getAttribute('data-ts')));
  }
  load();
  setInterval(function(){if(!document.hidden)load();},2000);
  setInterval(tick,1000);
})();
"""


def _devices_card() -> str:
    """Карточка «Устройства онлайн»: рисуется на клиенте и обновляется каждые 2 с."""
    import json as _json
    return f"""
<div class="card keep-color" id="dev-card">
  <h2>Устройства онлайн</h2>
  <p class="muted" id="dev-empty">Сейчас никто не слушает. Пока ресивер играет, здесь видно трек и обложку в реальном времени.</p>
  <div id="dev-rows"></div>
</div>
<script>window.DEV_LABELS={_json.dumps(_SVC_LABELS, ensure_ascii=False)};</script>
<script>{_DEVLIVE_JS}</script>
"""


def _acc_names(svc: str) -> str:
    """« · аккаунты: Alice, Bob» для статуса сервиса (если аккаунтов больше одного)."""
    pool = _STATE.get(svc)
    try:
        if pool is not None and getattr(pool, "count", 0) > 1:
            return " · аккаунты: <strong>" + html.escape(", ".join(pool.names())) + "</strong>"
    except Exception:
        pass
    return ""


def _dz_badge():
    from . import auth_watch
    state = auth_watch.state("deezer")
    if state == "ok":
        return '<span class="badge ok">вход OK</span>'
    if state == "fail":
        return '<span class="badge err">вход не удался</span>'
    if getattr(_STATE.get("deezer"), "enabled", False):
        return '<span class="badge off">вход не подтверждён</span>'
    return '<span class="badge off">нет ARL</span>'


def _status_body() -> str:
    cfg = _cfg()
    server = cfg.get("server") or {}
    radio = cfg.get("radio") or {}
    deezer = cfg.get("deezer") or {}
    web = cfg.get("web") or {}
    announce = _STATE.get("announce_ip") or server.get("announce_ip") or "?"
    dlna_port = server.get("port") or 8200
    web_port = web.get("port") or 8088
    radio_lib = _STATE.get("radio")
    deezer_cli = _STATE.get("deezer")
    dm_cli = _STATE.get("drivemusic")
    ya_cli = _STATE.get("yandex")
    zv_cli = _STATE.get("zvuk")
    pdj_cli = _STATE.get("promodj")
    zy_cli = _STATE.get("zaycev")
    tree = _STATE.get("tree")
    n_pl = len(radio_lib.list_playlists()) if radio_lib else 0
    n_zy_saved = len(tree.zy_saved_searches()) if (tree and hasattr(tree, "zy_saved_searches")) else 0
    n_saved = len(tree.saved_searches()) if (tree and hasattr(tree, "saved_searches")) else 0
    n_dm_saved = len(tree.dm_saved_searches()) if (tree and hasattr(tree, "dm_saved_searches")) else 0
    n_ya_saved = len(tree.ya_saved_searches()) if (tree and hasattr(tree, "ya_saved_searches")) else 0
    n_zv_saved = len(tree.zv_saved_searches()) if (tree and hasattr(tree, "zv_saved_searches")) else 0

    from . import auth_watch

    def _auth_fail(site: str) -> str:
        """Карточка площадки: «вход не удался», если фоновая проверка токена не прошла."""
        if auth_watch.state(site) != "fail":
            return ""
        err = next((p["error"] for p in auth_watch.problems() if p["site"] == site), "")
        return f'<span class="badge err" title="{html.escape(err)}">вход не удался</span>'

    ki_cli = _STATE.get("kion")
    n_kion_saved = len(tree.kion_saved_searches()) if (tree and hasattr(tree, "kion_saved_searches")) else 0
    kion_cfg = cfg.get("kion") or {}
    kion_badge = _auth_fail("kion") or (
        '<span class="badge ok">вход OK</span>'
        if (ki_cli and ki_cli.enabled and getattr(ki_cli, "_account_ok", None))
        else (
            '<span class="badge ok">токен задан</span>'
            if (kion_cfg.get("token") or "").strip()
            else '<span class="badge off">нет токена</span>'
        )
    )
    n_ak_saved = len(tree.ak_saved_books()) if (tree and hasattr(tree, "ak_saved_books")) else 0
    n_ak_fav = len(tree.ak_favorites()) if (tree and hasattr(tree, "ak_favorites")) else 0
    dz_badge = '<span id="dz-auth-badge">' + _dz_badge() + '</span>'
    dm_badge = (
        '<span class="badge ok">вкл</span>'
        if (dm_cli and dm_cli.enabled)
        else '<span class="badge off">выкл</span>'
    )
    ak_cli = _STATE.get("akniga")
    ak_badge = (
        '<span class="badge ok">вкл</span>'
        if (ak_cli and ak_cli.enabled and getattr(ak_cli, "ffmpeg_ok", False))
        else (
            '<span class="badge off">нет ffmpeg</span>'
            if (ak_cli and ak_cli.enabled)
            else '<span class="badge off">выкл</span>'
        )
    )
    ya_cfg = cfg.get("yandex") or {}
    ya_badge = _auth_fail("yandex") or (
        '<span class="badge ok">вход OK</span>'
        if (ya_cli and ya_cli.enabled and getattr(ya_cli, "_account_ok", None))
        else (
            '<span class="badge ok">токен задан</span>'
            if (ya_cfg.get("token") or "").strip()
            else '<span class="badge off">нет токена</span>'
        )
    )
    zv_cfg = cfg.get("zvuk") or {}
    zv_badge = _auth_fail("zvuk") or (
        '<span class="badge ok">вход OK</span>'
        if (zv_cli and zv_cli.enabled and getattr(zv_cli, "_account_ok", None))
        else (
            '<span class="badge ok">токен задан</span>'
            if (zv_cfg.get("token") or "").strip()
            else '<span class="badge off">нет токена</span>'
        )
    )
    if getattr(zv_cli, "pause_message", ""):
        zv_badge = '<span class="badge off">' + html.escape(zv_cli.pause_message) + '</span>'
    elif getattr(zv_cli, "profile_message", ""):
        zv_badge = '<span class="badge off">' + html.escape(zv_cli.profile_message) + '</span>'
    pdj_badge = (
        '<span class="badge ok">вкл</span>'
        if (pdj_cli and pdj_cli.enabled)
        else '<span class="badge off">выкл</span>'
    )
    zy_badge = (
        '<span class="badge ok">вкл</span>'
        if (zy_cli and zy_cli.enabled)
        else '<span class="badge off">выкл</span>'
    )
    ssdp = _STATE.get("ssdp")
    ssdp_line = ""
    if ssdp is not None:
        if getattr(ssdp, "ok", False):
            ssdp_line = '<p>SSDP: <span class="badge ok">OK</span></p>'
        else:
            err = html.escape(str(getattr(ssdp, "last_error", "") or "не OK"))
            ssdp_line = f'<p>SSDP: <span class="badge off">проблема</span> <span class="muted">{err}</span></p>'
    desc_url = f"http://{announce}:{dlna_port}/description.xml"
    radio_dir = str(getattr(radio_lib, "folder", "") or radio.get("folder") or "")
    srv_name = html.escape(str(server.get("name") or "DLNA-emu"))
    ssdp_ok = ssdp is not None and getattr(ssdp, "ok", False)
    ssdp_html = (
        '<span class="badge ok">OK</span>' if ssdp_ok else
        ('<span class="badge off">проблема</span>' if ssdp is not None else '<span class="badge off">—</span>')
    )
    ssdp_err = ""
    if ssdp is not None and not ssdp_ok:
        ssdp_err = f'<div class="muted" style="margin-top:6px">{html.escape(str(getattr(ssdp, "last_error", "") or "не OK"))}</div>'

    def _tile(name, badge, extra, meta, site=""):
        link = (f'<a class="tile-go" href="/search?site={site}" title="Поиск">→</a>' if site else "")
        return (
            f'<div class="tile"><div class="tile-top"><span class="tile-name">{name}</span>{badge}</div>'
            f'{("<div class=tile-meta style=margin-top:6px>" + extra.replace(" · ", "", 1) + "</div>") if extra else ""}<div class="tile-meta">{meta}</div>{link}</div>'
        )

    tiles = "".join([
        _tile("Radio", '<span class="badge ok">M3U</span>', "",
              f'плейлистов: <b>{n_pl}</b><br><code title="{html.escape(radio_dir)}">{html.escape(radio_dir or "—")}</code>'),
        _tile("Deezer", dz_badge, _acc_names("deezer"), f'сохранённых: <b>{n_saved}</b>', "deezer"),
        _tile("Яндекс.Музыка", ya_badge, _acc_names("yandex"), f'сохранённых: <b>{n_ya_saved}</b>', "yandex"),
        _tile("Звук", zv_badge, _acc_names("zvuk"), f'сохранённых: <b>{n_zv_saved}</b>', "zvuk"),
        _tile("КИОН", kion_badge, _acc_names("kion"), f'сохранённых: <b>{n_kion_saved}</b>', "kion"),
        _tile("DriveMusic", dm_badge, "", f'сохранённых: <b>{n_dm_saved}</b>', "drivemusic"),
        _tile("Zaycev.net", zy_badge, "", f'сохранённых: <b>{n_zy_saved}</b>', "zaycev"),
        _tile("PromoDJ", pdj_badge, "", "каталог миксов и треков", "promodj"),
        _tile("akniga.org", ak_badge, "", f'книги: <b>{n_ak_saved}</b> · избранное: <b>{n_ak_fav}</b>/500'),
    ])
    return f"""
<div class="stats">
  <div class="stat"><div class="stat-k">DLNA-сервер</div><div class="stat-v">{srv_name}</div>
    <div class="stat-s"><code>{html.escape(str(announce))}:{dlna_port}</code></div></div>
  <div class="stat"><div class="stat-k">Веб-панель</div><div class="stat-v">:{web_port}</div>
    <div class="stat-s"><a href="{html.escape(desc_url)}">description.xml</a></div></div>
  <div class="stat"><div class="stat-k">SSDP</div><div class="stat-v">{ssdp_html}</div>
    <div class="stat-s">анонс в сети{ssdp_err}
      <form class="inl" method="POST" action="/ssdp/announce"><button type="submit" class="icon-btn" title="Объявить сервер в сети заново (SSDP)" onclick="this.classList.add('spin')"><svg viewBox="0 0 24 24"><path d="M21 12a9 9 0 11-2.6-6.4L21 8"/><path d="M21 3v5h-5"/></svg></button></form>
    </div></div>
  <a class="stat stat-link" href="/radio" title="Открыть радио"><div class="stat-k">Радио</div><div class="stat-v">{n_pl}</div>
    <div class="stat-s">плейлистов M3U</div></a>
</div>
{_service_card()}
<div class="card{" keep-color" if auth_watch.problems() else ""}">
  <h2>Источники</h2>
  <div class="tiles">{tiles}</div>
  <div class="row">
    <a class="btn" href="/search">Поиск</a>
  </div>
</div>
{_devices_card()}
"""


def _tokens_widget(field: str, svc: str, tokens, label: str, hint: str = "") -> str:
    """Список токенов аккаунтов: строка на аккаунт, «＋» добавляет, «−» убирает.

    Итог собирается скриптом в скрытое поле `field` через запятую (как в config.yaml).
    Рядом с токеном — имя аккаунта, которое сервис вернул по этому токену.
    """
    from .accounts import split_tokens
    toks = split_tokens(tokens)
    pool = _STATE.get(svc)
    names: list = []
    try:
        if pool is not None and hasattr(pool, "names") and pool.tokens == toks:
            names = pool.names()
    except Exception:
        names = []
    rows = []
    for i, t in enumerate(toks or [""]):
        nm = names[i] if i < len(names) else ""
        badge = f'<span class="tkname">{html.escape(nm)}</span>' if nm else ""
        try:
            if pool is not None and pool.tokens == toks and getattr(pool.client(i), "pause_message", ""):
                badge = '<span class="tkname">' + html.escape(pool.client(i).pause_message) + '</span>'
            elif pool is not None and pool.tokens == toks and getattr(pool.client(i), "profile_message", ""):
                badge = '<span class="tkname">' + html.escape(pool.client(i).profile_message) + '</span>'
            elif pool is not None and pool.tokens == toks and getattr(pool.client(i), "_account_ok", None) is False:
                badge = '<span class="tkname" style="color:var(--text)">⚠ токен не принят</span>'
        except Exception:
            pass
        rows.append(
            '<div class="tkrow">'
            f'<input class="tk" value="{html.escape(t)}" placeholder="токен аккаунта" '
            'spellcheck="false" autocomplete="off">'
            f'{badge}<button type="button" class="ghost tkdel" onclick="tkDel(this)" '
            'title="Убрать аккаунт">−</button></div>'
        )
    hint_html = f'<p class="muted" style="margin-top:6px;font-size:12px">{hint}</p>' if hint else ""
    return (
        f'<div class="tkbox">'
        f'<label>{label}</label>'
        f'<div class="tkrows">{"".join(rows)}</div>'
        f'<input type="hidden" name="{field}" value="{html.escape(",".join(toks))}">'
        '<button type="button" class="ghost" onclick="tkAdd(this)">＋ Добавить аккаунт</button>'
        + hint_html + "</div>"
    )


_TOKENS_JS = """
<style>
.tkrow{display:flex;gap:8px;align-items:center;margin:4px 0}
.tkrow input.tk{flex:1;font-family:monospace;font-size:12px}
.tkname{color:var(--muted);font-size:12px;white-space:nowrap}
.tkdel{padding:4px 12px}
</style>
<script>
function tkSync(box){
  var v=[].map.call(box.querySelectorAll('input.tk'),function(i){return i.value.trim();}).filter(Boolean);
  box.querySelector('input[type=hidden]').value=v.join(',');
}
function tkAdd(btn){
  var box=btn.closest('.tkbox'),row=document.createElement('div');
  row.className='tkrow';
  row.innerHTML='<input class="tk" placeholder="токен аккаунта" spellcheck="false" autocomplete="off">'+
    '<button type="button" class="ghost tkdel" onclick="tkDel(this)" title="Убрать аккаунт">\u2212</button>';
  box.querySelector('.tkrows').appendChild(row);
  row.querySelector('input').focus();
}
function tkDel(b){
  var box=b.closest('.tkbox'),rows=box.querySelectorAll('.tkrow');
  if(rows.length>1){b.parentNode.remove();}else{box.querySelector('input.tk').value='';}
  tkSync(box);
}
document.addEventListener('input',function(e){
  if(e.target.classList&&e.target.classList.contains('tk'))tkSync(e.target.closest('.tkbox'));
});
</script>
"""


def _settings_body(flash: str = "") -> str:
    cfg = _cfg()
    server = cfg.get("server") or {}
    radio = cfg.get("radio") or {}
    deezer = cfg.get("deezer") or {}
    dm = cfg.get("drivemusic") or {}
    ak = cfg.get("akniga") or {}
    ya = cfg.get("yandex") or {}
    zv = cfg.get("zvuk") or {}
    kion = cfg.get("kion") or {}
    pdj = cfg.get("promodj") or {}
    zy = cfg.get("zaycev") or {}
    dl_cfg = cfg.get("download") or {}
    usb_cfg = cfg.get("usb_sync") or {}
    _ud = usb_cfg.get("dirs") or []
    usb_dirs_text = _ud if isinstance(_ud, str) else "\n".join(str(x) for x in _ud if x)
    web = cfg.get("web") or {}
    _pio_v = (cfg.get("remote_control") or {}).get("pioneer_max_db")
    pio_max_db = "0" if _pio_v in (None, "") else str(_pio_v)
    _ok_vs = (cfg.get("remote_control") or {}).get("eiscp_volume_step")
    ok_vol_step = "0.5" if _ok_vs in (None, "") else str(_ok_vs)
    _ok_vu = str((cfg.get("remote_control") or {}).get("eiscp_volume_unit") or "auto")
    ok_vol_unit_opts = "".join(
        '<option value="%s"%s>%s</option>' % (k, " selected" if k == _ok_vu else "", t) for k, t in (
            ("auto", "Авто (по данным ресивера)"),
            ("0.5", "Дисплей ресивера = значение ÷ 2 (шаг 0,5)"),
            ("1", "Дисплей ресивера = значение (шаг 1)")))
    _den_v = (cfg.get("remote_control") or {}).get("denon_max_db")
    den_max_db = "0" if _den_v in (None, "") else str(_den_v)
    from .pioneer_codes import GENERATIONS as _PG
    _pio_g = str((cfg.get("remote_control") or {}).get("pioneer_generation") or "all").upper()
    pio_gen_options = '<option value="all"%s>Все поколения (FY11–FY16)</option>' % (" selected" if _pio_g not in _PG else "")
    pio_gen_options += "".join(
        '<option value="%s"%s>%s · модели %s</option>' % (k, " selected" if k == _pio_g else "", k, v["models"])
        for k, v in _PG.items())
    files = cfg.get("files") or {}
    covers = cfg.get("covers") or {}
    trace = cfg.get("trace") or {}

    roots = files.get("roots") or []
    if isinstance(roots, str):
        roots = [roots]
    roots_text = "\n".join(str(r) for r in roots if r)
    pl_folders = files.get("playlists_folder") or []
    if isinstance(pl_folders, str):
        pl_folders = [pl_folders]
    pl_folders_text = "\n".join(str(r) for r in pl_folders if r)

    try:
        import yaml as _yaml
        _ns_items = cfg.get("network_storages") or []
        ns_text = _yaml.safe_dump(_ns_items, allow_unicode=True, default_flow_style=False,
                                  sort_keys=False).rstrip() if _ns_items else ""
    except Exception:
        ns_text = ""
    _ns_mgr = getattr(_STATE.get("tree"), "netstorage", None)
    ns_status = ""
    if _ns_mgr is not None:
        for _st in _ns_mgr.all():
            ns_status += f"<div>✓ <b>{html.escape(_st.name)}</b> — {html.escape(_st.describe())}</div>"
        for _er in _ns_mgr.errors:
            ns_status += f"<div style=\"color:var(--text)\">✗ {html.escape(_er)}</div>"

    from .accounts import join_tokens
    arl = join_tokens(deezer.get("arl"))
    arl_show = arl if len(arl) < 8 else (arl[:6] + "…" + arl[-4:])
    ya_token = join_tokens(ya.get("token"))
    ya_show = ya_token if len(ya_token) < 10 else (ya_token[:6] + "…" + ya_token[-4:])
    zv_token = join_tokens(zv.get("token"))
    zv_show = zv_token if len(zv_token) < 10 else (zv_token[:6] + "…" + zv_token[-4:])

    log_level = str(cfg.get("log_level") or "info").lower()

    # кодирование на лету (FLAC / MP3) и путь к ffmpeg — вкладка «Сервер»
    import shutil as _shutil
    from . import transcode as _transcode
    _tc_cfg = server.get("transcode") if isinstance(server.get("transcode"), dict) else {}
    _tc_flac = str(_tc_cfg.get("flac")).lower() in ("1", "true", "yes", "on")
    _tc_mp3 = str(_tc_cfg.get("mp3")).lower() in ("1", "true", "yes", "on")
    _tc_flac_dev = ", ".join(_transcode.parse_devices(_tc_cfg.get("flac_devices")))
    _tc_mp3_dev = ", ".join(_transcode.parse_devices(_tc_cfg.get("mp3_devices")))
    try:
        _tc_kbps = int(_tc_cfg.get("mp3_kbps") or 320)
    except (TypeError, ValueError):
        _tc_kbps = 320
    _tc_kbps_opts = "".join(
        '<option value="%d"%s>%d kbps%s</option>' % (k, " selected" if k == _tc_kbps else "", k,
                                                    " (лучшее качество)" if k == 320 else "")
        for k in sorted({128, 160, 192, 256, 320, _tc_kbps}))
    _ffmpeg_val = _transcode.configured_ffmpeg(cfg)
    _ffmpeg_found = _transcode.resolve_ffmpeg(_ffmpeg_val)
    _ffmpeg_in_path = bool(_shutil.which("ffmpeg"))

    def _b(v, default=False):
        if isinstance(v, str):
            return v.lower() in ("1", "true", "yes", "on")
        if v is None:
            return default
        return bool(v)

    def _sel(name, value, options):
        opts = []
        for val, label in options:
            sel = " selected" if str(value) == str(val) else ""
            opts.append(
                f'<option value="{html.escape(str(val))}"{sel}>'
                f'{html.escape(label)}</option>'
            )
        return f'<select name="{name}">' + "".join(opts) + "</select>"

    def _chk(name, label, checked, hint: str = "", attrs: str = ""):
        h = (
            f'<span class="muted" style="font-size:12px;margin-left:6px">{hint}</span>'
            if hint else ""
        )
        return (
            f'<label style="display:flex;align-items:center;gap:8px;'
            f'color:var(--text);font-size:14px;margin:8px 0">'
            f'<input type="checkbox" name="{name}" value="1"'
            f'{" checked" if checked else ""} style="width:auto" {attrs}>'
            f"{html.escape(label)}{h}</label>"
        )

    _tree = _STATE.get("tree")

    return f"""
<form method="POST" action="/settings">

<details class="settings-spoiler" id="sec-server">
  <summary>Сервер</summary>
  <div class="settings-body settings-nest">
<label>Имя DLNA-сервера</label>
  <input name="name" value="{html.escape(str(server.get("name") or "DLNA-emu"))}">
  <label>Адрес прослушивания</label>
  <input name="host" value="{html.escape(str(server.get("host") or "0.0.0.0"))}"
         placeholder="0.0.0.0 — все интерфейсы">
  <label>Порт DLNA (для ресивера)</label>
  <input name="dlna_port" type="number" min="1" max="65535"
         value="{html.escape(str(server.get("port") or 8200))}">
  {_chk("web_enabled", "Включить веб-панель",
        _b(web.get("enabled"), True),
        "после выключения страница станет недоступна — вернуть только правкой config.yaml")}
  <label>Порт веб-панели</label>
  <input name="web_port" type="number" min="1" max="65535"
         value="{html.escape(str(web.get("port") or 8088))}">
  <label>IP для анонса (LAN IP роутера, пусто — автоопределение)</label>
  <input name="announce_ip" value="{html.escape(str(server.get("announce_ip") or ""))}"
         placeholder="192.168.1.1">

  <label>Путь к ffmpeg (пусто — искать в $PATH)</label>
  <input name="ffmpeg_path" id="ffmpeg-path" value="{html.escape(_ffmpeg_val)}" placeholder="/opt/bin/ffmpeg">
  <p class="muted" style="margin-top:4px;font-size:12px">
    ffmpeg нужен для <b>akniga.org</b> (главы аудиокниг) и для <b>кодирования треков на лету</b> в форматы,
    понятные ресиверу (опции ниже).
    <span class="badge {'ok' if _ffmpeg_found else 'off'}">{html.escape(('найден: ' + _ffmpeg_found) if _ffmpeg_found else 'не найден')}</span>
  </p>

  <div id="tc-err" style="display:none;color:#e5484d;font-size:13px;margin:10px 0"></div>

  {_chk("tc_flac", "Кодировать в FLAC — lossless-форматы, которые отличаются от FLAC", _tc_flac,
        attrs='onchange="tcToggle()"')}
  <p class="muted" style="margin:0 0 6px;font-size:12.5px">
    Если ваш ресивер не поддерживает форматы <b>M4A (ALAC), MP4, DSD (DSF, DFF), APE, WavPack (WV), WAV, AIFF, TTA, TAK,
    WMA Lossless</b> и FLAC внутри OGG, то эмулятор на лету сконвертирует трек в FLAC. Контейнеры m4a / mp4 / ogg / wma
    могут нести и обычное сжатое звучание (AAC, MP3, Vorbis…): эмулятор сам смотрит, что внутри, и в FLAC превращает
    только настоящий lossless — MP3 в m4a за lossless не считается.
  </p>
  <div id="tc-flac-dev" style="display:{'block' if _tc_flac else 'none'}">
    <label>Только для устройств (IP через запятую; пусто — для всех ресиверов)</label>
    <input name="tc_flac_devices" value="{html.escape(_tc_flac_dev)}" placeholder="192.168.1.50, 192.168.1.51">
  </div>

  {_chk("tc_mp3", "Кодировать в MP3 — HQ-форматы, которые отличаются от MP3", _tc_mp3,
        attrs='onchange="tcToggle()"')}
  <p class="muted" style="margin:0 0 6px;font-size:12.5px">
    Если ваш ресивер не поддерживает форматы <b>OGG (Vorbis), Opus, WMA, AAC (в том числе AAC внутри M4A / MP4),
    Musepack (MPC), MP2, AC3</b>, то эмулятор на лету сконвертирует трек в MP3 320 kbps. Если внутри m4a / mp4 лежит
    MP3 — он просто переупаковывается в MP3 без потери качества.
  </p>
  <div id="tc-mp3-dev" style="display:{'block' if _tc_mp3 else 'none'}">
    <label>Битрейт MP3</label>
    <select name="tc_mp3_kbps">{_tc_kbps_opts}</select>
    <label>Только для устройств (IP через запятую; пусто — для всех ресиверов)</label>
    <input name="tc_mp3_devices" value="{html.escape(_tc_mp3_dev)}" placeholder="192.168.1.50, 192.168.1.51">
  </div>
  <p class="muted" style="margin:8px 0 0;font-size:12px">
    Перекодированный поток идёт без перемотки. Файлы m4a / mp4 / ogg / wma на сетевых хранилищах (WebDAV / FTP)
    перед проверкой формата скачиваются во временный файл (до 300 МБ), поэтому такой трек стартует с задержкой;
    в списке папки его формат уточняется после первого проигрывания.
  </p>
  <script>
  function tcToggle(){{
    var f=document.querySelector('input[name=tc_flac]'),m=document.querySelector('input[name=tc_mp3]');
    document.getElementById('tc-flac-dev').style.display=f&&f.checked?'block':'none';
    document.getElementById('tc-mp3-dev').style.display=m&&m.checked?'block':'none';
  }}
  (function(){{
    var form=document.querySelector('form[action="/settings"]');
    if(!form)return;
    form.addEventListener('submit',function(e){{
      var f=form.querySelector('input[name=tc_flac]'),m=form.querySelector('input[name=tc_mp3]');
      var p=document.getElementById('ffmpeg-path'),err=document.getElementById('tc-err');
      if(((f&&f.checked)||(m&&m.checked))&&p&&!p.value.trim()&&!{'true' if _ffmpeg_in_path else 'false'}){{
        e.preventDefault();
        err.textContent='Ошибка — укажите путь до ffmpeg: он нужен для кодирования на лету.';
        err.style.display='block';
        var d=document.getElementById('sec-server');if(d)d.open=true;
        p.focus();err.scrollIntoView({{block:'center'}});
      }}else{{err.style.display='none';}}
    }});
  }})();
  </script>

{_chk("translit_enabled", "Писать русские названия латиницей (для ресиверов)",
        _b((cfg.get("translit") or {}).get("enabled") if isinstance(cfg.get("translit"), dict) else cfg.get("translit"), False),
        "«тринадцать карат - как дела» → «trinadcat karat - kak dela»")}
  <p class="muted" style="margin-top:4px;font-size:12px">
    Касается папок, названий треков, исполнителей и альбомов, которые видит ресивер, в том числе
    тегов внутри самих файлов и потоков (USB и стриминги: ID3 в MP3, теги FLAC и M4A) — они
    подменяются «на лету» при отдаче, файлы не меняются. В веб-панели названия остаются как есть.
    Применяется сразу; если ресивер держит старые названия в кэше — выйдите из папки и зайдите снова
    (текущий трек подхватит транслит со следующего запуска).
  </p>

<details class="settings-spoiler">
  <summary>Обложки</summary>
  <div class="settings-body">
{_chk("covers_radio", "Обложки для радиостанций",
        _b(covers.get("radio"), True),
        "логотип из m3u (tvg-logo) или значок с инициалами")}
  {_chk("covers_radio_nowplaying", "Радио: обложка играющего трека",
        _b(covers.get("radio_nowplaying"), True),
        "по ICY-названию ищется обложка (Deezer/iTunes); только для станции, которую слушают")}
  {_chk("covers_enabled", "Отдавать обложки в DLNA",
        _b(covers.get("enabled"), True))}
  {_chk("covers_dlna_profile", "DLNA-профиль для обложек",
        _b(covers.get("dlna_profile"), False),
        "добавляет dlna:profileID=\"JPEG_TN\" — нужно не всем ресиверам")}
  <label>Максимальный размер после сжатия, КБ</label>
  <input name="covers_max_kb" type="number" min="64" max="16384"
         value="{html.escape(str(covers.get("max_kb") or 2048))}">
  <label>Максимальная сторона, px (0 — без ресайза)</label>
  <input name="covers_max_px" type="number" min="0" max="4096"
         value="{html.escape(str(covers.get("max_px", 600) or 0))}">
  <label>Записей в кэше</label>
  <input name="covers_cache_items" type="number" min="4" max="512"
         value="{html.escape(str(covers.get("cache_items") or 48))}">
  </div>
</details>

<details class="settings-spoiler">
  <summary>Логи и трассировка</summary>
  <div class="settings-body">
<label>Уровень логирования</label>
  {_sel("log_level", log_level, [
      ("debug",   "DEBUG — всё, включая тела SOAP/DIDL"),
      ("info",    "INFO — обычный (рекомендуется)"),
      ("warning", "WARNING — только проблемы"),
      ("error",   "ERROR — только ошибки"),
  ])}
  {_chk("trace_enabled", "Логировать DLNA-трафик от ресиверов",
        _b(trace.get("enabled"), True),
        "логгер dlna_emu.trace: Browse / Search / Range / UA")}
  {_chk("trace_covers", "Показывать /cover/* на уровне INFO",
        _b(trace.get("covers"), False),
        "по умолчанию они идут на DEBUG, чтобы не забивать буфер")}
  </div>
</details>
  </div>
</details>




<details class="settings-spoiler">
  <summary>Удалённое управление</summary>
  <div class="settings-body">
  <details class="settings-spoiler">
    <summary>Onkyo / Integra / Pioneer (2016 и новее) — eISCP</summary>
    <div class="settings-body">
      {_chk("rc_eiscp", "Включить", _brand_on("onkyo"))}
      {_chk("rc_eiscp_sync", "Синхронизировать каталоги с ресивером", _sync_flag("sync", "onkyo"))}
      {_chk("rc_eiscp_sync_wait", "Ждать ресивер при открытии папок", _sync_flag("sync_wait", "onkyo"))}
      <label>Шаг громкости (кнопки −/+ и крутилка)</label>
      <input name="rc_eiscp_volume_step" type="number" min="0.5" max="10" step="0.5"
             value="{html.escape(ok_vol_step)}">
      <label>Шкала громкости ресивера</label>
      <select name="rc_eiscp_volume_unit">{ok_vol_unit_opts}</select>
      <p class="muted" style="font-size:12.5px;margin:6px 0">В единицах, как на дисплее ресивера; по умолчанию 0,5.
      Если громкость в эмуляторе вдвое больше, чем на дисплее ресивера, выберите «÷ 2».
      Мельче 0,5 ресивер не умеет, а у моделей с шагом 1 шаг будет не меньше 1.</p>
      <details class="settings-spoiler">
        <summary>Подробнее</summary>
        <div class="settings-body">
          <p class="muted" style="font-size:12.5px;margin:6px 0">eISCP, TCP 60128. Поиск ресивера — UDP broadcast раз в 45 с.
          Синхронизация работает, если ресивер включён и стоит на входе NET. Протокол используют Onkyo, Integra
          и Pioneer 2016 года и новее; у более старых Pioneer другой протокол — см. блок ниже.</p>
        </div>
      </details>
    </div>
  </details>
  <details class="settings-spoiler">
    <summary>WiiM — сетевой плеер</summary>
    <div class="settings-body">
      {_chk("rc_wiim", "Включить", _flag((cfg.get("remote_control") or {}).get("wiim"), True))}
      <label>IP WiiM · необязательно</label>
      <input name="rc_wiim_ip" value="{html.escape(str((cfg.get('remote_control') or {}).get('wiim_ip') or ''),quote=True)}" placeholder="Автоматический поиск">
      <p class="muted">Оставьте поле пустым для поиска по SSDP. Если плеер не найден, укажите локальный IPv4 без порта. <a href="/wiim/settings">Открыть пульт WiiM</a></p>
    </div>
  </details>
  <details class="settings-spoiler">
    <summary>Yamaha — YXC / XML</summary>
    <div class="settings-body">
      {_chk("rc_yamaha", "Включить", _brand_on("yamaha"))}
      {_chk("rc_yamaha_sync", "Синхронизировать каталоги с ресивером", _sync_flag("sync", "yamaha"))}
      {_chk("rc_yamaha_sync_wait", "Ждать ресивер при открытии папок", _sync_flag("sync_wait", "yamaha"))}
      <details class="settings-spoiler">
        <summary>Подробнее</summary>
        <div class="settings-body">
          <p class="muted" style="font-size:12.5px;margin:6px 0">YXC (MusicCast), HTTP :80 — полное управление.
          Старые модели — XML: без навигации по меню, трек через UPnP. Поиск ресивера — SSDP раз в 45 с.
          Синхронизация работает, если ресивер включён и стоит на входе SERVER.</p>
        </div>
      </details>
    </div>
  </details>
  <details class="settings-spoiler">
    <summary>Pioneer (старые, 2010–2015) — AVR IP &amp; RS-232</summary>
    <div class="settings-body">
      {_chk("rc_pioneer", "Включить", _brand_on("pioneer"))}
      <label>Предел громкости, дБ (главная зона)</label>
      <input name="rc_pioneer_max_db" type="number" min="-60" max="12" step="0.5"
             value="{html.escape(pio_max_db)}">
      <label>Поколение ресивера (списки входов и режимов)</label>
      <select name="rc_pioneer_gen">{pio_gen_options}</select>
      <p class="muted" style="font-size:12.5px;margin:6px 0"><b>Протокол:</b> Pioneer «AVR IP &amp; RS-232» — текстовые
      команды по TCP, порт 8102 (на части моделей 23), команда заканчивается CR; ресивер сам присылает
      изменения. <b>Годы:</b> актуален для сетевых ресиверов Pioneer примерно <b>2010–2015</b> — в приложении
      Pioneer iControlAV5 это поколения FY11–FY16. Модели 2016 года (FY17: VSX-831, SC-LX501/901 и новее)
      общаются по eISCP, как Onkyo, — для них включайте блок выше. Соответствие FY и лет приблизительное; более
      ранние модели 2009–2010 по сторонним описаниям тоже используют этот протокол.
      <b>Поколение</b> нужно, чтобы списки входов и режимов совпадали с вашей моделью (например, EXTENDED STEREO — код
      0112 у FY11–FY15 и 0041 у FY16); если не знаете — оставьте «Все».</p>
      <details class="settings-spoiler">
        <summary>Подробнее</summary>
        <div class="settings-body">
          <p class="muted" style="font-size:12.5px;margin:6px 0">Питание, громкость (дБ), mute, вход, режим прослушивания,
          зоны 2 и 3, дисплей, произвольная команда и <b>каталоги NET / USB самого ресивера</b>: просмотр папок
          (Media Server, Internet Radio, Favorites, USB), запуск треков, пауза, переход, повтор (протокол списков
          взят у программы AVRPioRemote). Кнопка «▶ Играть на ресивере» в каталогах эмулятора работает и для такого
          ресивера: эмулятор сам переключает вход на Media Server, находит свой сервер по имени из настроек
          («Имя сервера»), проходит по тем же папкам и запускает трек. Автоматической синхронизации экрана
          ресивера с каталогом (как у Onkyo) нет.
          Включите на ресивере «Network Standby» — иначе из режима ожидания его не включить. Ресивер принимает
          одно соединение: закройте приложение Pioneer (iControlAV) и telnet. Поиск — SSDP раз в 45 с,
          либо IP вручную на странице «Pioneer (старые)». Предел громкости защищает слух: громкость выше
          него эмулятор не выставит (по умолчанию 0 дБ).</p>
        </div>
      </details>
    </div>
  </details>
  <details class="settings-spoiler">
    <summary>Denon / Marantz — AVR control protocol (telnet)</summary>
    <div class="settings-body">
      {_chk("rc_denon", "Включить", _brand_on("denon"))}
      <label>Предел громкости, дБ (главная зона)</label>
      <input name="rc_denon_max_db" type="number" min="-60" max="18" step="0.5"
             value="{html.escape(den_max_db)}">
      <p class="muted" style="font-size:12.5px;margin:6px 0"><b>Протокол:</b> текстовый «Denon AVR control protocol» —
      команды по TCP (telnet), порт 23, команда заканчивается CR; ресивер сам присылает изменения. Подходит для
      сетевых ресиверов Denon серий AVR / AVR-X и Marantz SR / NR. <b>HEOS-API не используется</b> — только
      классическое управление и DLNA.</p>
      <details class="settings-spoiler">
        <summary>Подробнее</summary>
        <div class="settings-body">
          <p class="muted" style="font-size:12.5px;margin:6px 0">Питание (PW / ZM), громкость (дБ), mute, вход,
          режим звука, зоны 2 и 3, произвольная команда. Набор команд — как в проектах AVRControl, DenonRemote и
          Denon_AVR-Remote. Кнопка «▶ Играть на ресивере» в каталогах эмулятора включает ресивер (PWON, ZMON) и
          запускает трек по DLNA через UPnP-рендерер ресивера (AVTransport); пауза, стоп и переход — тоже через него.
          Меню самого ресивера не используется.
          Включите на ресивере «Network Standby» — иначе из режима ожидания его не включить. Ресивер принимает
          мало telnet-соединений: закройте приложение Denon (AVR Remote / HEOS) и другие telnet-клиенты. Поиск —
          SSDP раз в 45 с, либо IP вручную на странице «Denon / Marantz». Предел громкости защищает слух:
          громкость выше него эмулятор не выставит (по умолчанию 0 дБ, максимум +18 дБ).</p>
        </div>
      </details>
    </div>
  </details>
  </div>
</details>


<a class="settings-link" href="/radio"><span>Радио</span><i>›</i></a>

<details class="settings-spoiler">
  <summary>Настройка локального хранилища</summary>
  <div class="settings-body settings-nest">
    <a class="settings-link" href="/usb"><span>Локальные плейлисты</span><i>›</i></a>
    <details class="settings-spoiler">
  <summary>Локальные файлы</summary>
  <div class="settings-body">
<label>Корни (по одному пути на строку)</label>
  <textarea name="files_roots" rows="3"
            placeholder="/tmp/mnt&#10;/tmp/mnt/6EE7-47CC">{html.escape(roots_text)}</textarea>
  <p class="muted" style="margin-top:4px;font-size:12px">
    Обычно достаточно <code>/tmp/mnt</code>. Подпапки подхватываются автоматически.
  </p>
  <p class="muted" style="margin-top:8px;font-size:12px">
    Папка с плейлистами (<code>playlists_folder</code>) и создание плейлистов — в пункте
    <a href="/usb" style="color:var(--acc)">Локальные плейлисты</a> выше.
  </p>
  </div>
</details>
    <details class="settings-spoiler">
  <summary>Загрузки</summary>
  <div class="settings-body">
    <label style="margin-top:0">Папка для сохранения треков</label>
    <input name="dl_dir" value="{html.escape(str(dl_cfg.get('dir') or ''))}" placeholder="не задана — скачивание выключено">
    {_chk("dl_artist_folder", "Отдельная папка для исполнителя (для одиночных треков)", bool(dl_cfg.get('artist_folder')))}
    <label>Одновременных загрузок (1–10) — для пакетного скачивания из каталога</label>
    <input type="number" name="dl_threads" min="1" max="10" value="{int(dl_cfg.get('threads') or 3)}" style="max-width:150px">
    <details class="settings-spoiler">
      <summary>Подробнее</summary>
      <div class="settings-body">
        <p class="muted" style="font-size:12.5px;margin:6px 0">Трек: Стриминг / «Исполнитель - Трек» (с галочкой: Стриминг / Исполнитель / …).
        Альбом: Стриминг / Исполнитель / Альбом / «01. Трек». Книга: akniga.org / Автор / Книга (одним файлом или по главам, нужен ffmpeg).
        Кнопка «⬇» активна, только если папка задана. Пакетная загрузка из каталога качает несколько треков сразу,
        пропускает целые файлы и перекачивает оборванные (размеры целых файлов хранятся в скрытом .dlna_emu_dl.json в папке).</p>
      </div>
    </details>
  </div>
</details>
    <details class="settings-spoiler">
  <summary>Синхронизация</summary>
  <div class="settings-body">
    <p class="muted" style="font-size:13px;line-height:1.5;margin:6px 0 4px">
      <b style="color:var(--text)">Что это.</b> Синхронизация сопоставляет треки веб-стримингов (Deezer, Яндекс.Музыка, Звук, КИОН,
      DriveMusic, Zaycev) с вашими файлами на накопителе. Когда вы запускаете трек из стриминга, эмулятор ищет его в базе накопителя,
      и если он там есть — отдаёт ресиверу файл с накопителя вместо потока: качество и скорость как у локального файла, интернет не нужен.
      Если трека на накопителе нет — играет обычный стриминг.</p>
    <p class="muted" style="font-size:13px;line-height:1.5;margin:6px 0 4px">
      <b style="color:var(--text)">Как работает.</b> Эмулятор по расписанию обходит указанные папки и запоминает теги и размеры файлов
      (читает только изменившиеся папки). Трек считается тем же, если совпали исполнитель и название. Ресивер о подмене не знает,
      а в «Воспроизведении» видно «Играет с USB». Подробные правила сопоставления — в «Подробнее» ниже.</p>
    <p class="muted" style="font-size:13px;line-height:1.5;margin:6px 0 4px">
      <b style="color:var(--text)">Быстрый поиск.</b> Пока синхронизация включена, поиск по локальным файлам во вкладке «Воспроизведение»
      идёт по этой же базе — без обхода накопителя. Если в базе ничего не нашлось (например, файл только что добавили и база не
      обновилась), поиск работает как обычно — по папкам. Выключена синхронизация — всегда обычный поиск.</p>
  </div>
  <div class="settings-body">
    {_chk("usb_enabled", "Включить синхронизацию: играть трек с накопителя, если он там есть (вместо стриминга), и искать по локальным файлам через базу", _b(usb_cfg.get('enabled')))}
    <label>Папки для базы треков (по одной в строке; пусто — корни из «Локальных файлов»)</label>
    <textarea name="usb_dirs" rows="3" placeholder="/tmp/mnt/USB/Music">{html.escape(usb_dirs_text)}</textarea>
    <label>Как часто проверять накопитель, минут (1–1440)</label>
    <input type="number" name="usb_interval" min="1" max="1440" value="{int(usb_cfg.get('interval_min') or 15)}" style="max-width:150px">
    <div style="display:flex;gap:10px;align-items:center;margin:10px 0;flex-wrap:wrap">
      <button type="button" class="small ghost" id="usb-rescan">Проверить сейчас</button>
      <button type="button" class="small ghost" id="usb-rescan-deep">Полная сверка</button>
      <span class="muted" id="usb-status" style="font-size:12.5px">…</span>
    </div>
    <details class="settings-spoiler">
      <summary>Подробнее</summary>
      <div class="settings-body">
        <label>Полная сверка по размерам каждые N проверок (1–100)</label>
        <input type="number" name="usb_deep_every" min="1" max="100" value="{int(usb_cfg.get('deep_every') or 6)}" style="max-width:150px">
        <label>Сколько следующих треков очереди проверять заранее (0–10)</label>
        <input type="number" name="usb_prefetch" min="0" max="10" value="{int(usb_cfg.get('prefetch') if usb_cfg.get('prefetch') is not None else 3)}" style="max-width:150px">
        <p class="muted" style="font-size:12.5px;margin:6px 0">Обход идёт по папкам: у каждой хранится время изменения, число файлов и сумма их размеров в байтах.
        Теги читаются только в тех папках, где что-то изменилось (добавился, удалился или изменился файл) — так сразу видно, в какую папку добавился трек,
        и не нужно перечитывать весь накопитель. «Полная сверка» заново сравнивает размеры во всех папках.
        Трек считается тем же, если совпали исполнитель и название: feat., запятые и «&amp;» не важны, а remix / acoustic / remaster / live — это разные треки.
        Нет тегов — берётся имя файла «Исполнитель - Трек»; одно название при другом исполнителе не совпадает никогда.
        Ресивер про подмену не знает: он по-прежнему получает ссылку стриминга, а в веб-панели видно «Играет с USB».</p>
      </div>
    </details>
  </div>
</details>
  </div>
</details>


<script>
(function(){{
  function st(){{fetch('/api/usb_sync',{{cache:'no-store'}}).then(function(r){{return r.json();}}).then(function(j){{
    var e=document.getElementById('usb-status');if(!e||!j.ok)return;
    var t=(j.tracks||0)+' треков в базе, папок: '+(j.dirs||0);
    if(j.scanning)t+=' · идёт проверка…';
    else if(j.last)t+=' · проверено '+new Date(j.last*1000).toLocaleTimeString()+' ('+j.took+' с'+(j.deep?', полная сверка':'')+(j.added||j.removed?', +'+j.added+' −'+j.removed:'')+')';
    if(j.error)t+=' · ошибка: '+j.error;
    e.textContent=t;}}).catch(function(){{}});}}
  function go(deep){{return function(){{fetch('/usb_sync/rescan'+(deep?'?deep=1':''),{{method:'POST'}}).then(function(){{setTimeout(st,800);}});}};}}
  var a=document.getElementById('usb-rescan'),b=document.getElementById('usb-rescan-deep');
  if(a)a.addEventListener('click',go(false));if(b)b.addEventListener('click',go(true));
  st();setInterval(st,5000);
}})();
</script>



<details class="settings-spoiler">
  <summary>Deezer</summary>
  <div class="settings-body">
{_tokens_widget("arl", "deezer", arl, "ARL (аккаунты Deezer)",
      "Cookie <code>arl</code> с deezer.com. Несколько аккаунтов — «＋»; в config.yaml они пишутся через запятую. "
      "Имя аккаунта определяется по ARL.")}
  <label>Качество</label>
  {_sel("deezer_quality", deezer.get("quality") or "mp3_128", [
      ("mp3_128", "MP3 128 kbps"),
      ("mp3_320", "MP3 320 kbps"),
      ("flac",    "FLAC (нужен Premium)"),
  ])}
  <label>Кэш метаданных, сек</label>
  <input name="deezer_cache_sec" type="number" min="30" max="86400"
         value="{html.escape(str(deezer.get("cache_sec") or 300))}">
  <label>Блокировать CDN при частых обрывах, дней</label>
  <input name="deezer_cdn_block_days" type="number" min="0" max="365" step="any"
         value="{html.escape(str(deezer.get("cdn_block_days") if deezer.get("cdn_block_days") is not None else 3))}">
  <div class="muted" style="font-size:12px;margin:4px 0 8px">Если поток с CDN-хоста Deezer часто рвётся, эмулятор докачивает трек с другого
  CDN и блокирует проблемный хост на это число дней. 0 — не блокировать (только переключаться).</div>
  <label>«Частые обрывы»: сколько обрывов</label>
  <input name="deezer_cdn_fail_threshold" type="number" min="1" max="50"
         value="{html.escape(str(deezer.get("cdn_fail_threshold") or 3))}">
  <label>…за сколько минут</label>
  <input name="deezer_cdn_fail_window_min" type="number" min="1" max="1440"
         value="{html.escape(str(deezer.get("cdn_fail_window_min") or 10))}">
  <label>Считать подвисанием паузу в данных от CDN дольше, сек (0 — не следить)</label>
  <input name="deezer_cdn_stall_sec" type="number" min="0" max="30" step="0.05"
         value="{html.escape(str(deezer.get("cdn_stall_sec") if deezer.get("cdn_stall_sec") is not None else 0.5))}">
  <div class="muted" style="font-size:12px;margin:4px 0 8px">Ловит заикание без разрыва соединения: каждое подвисание
  идёт в счётчик хоста с весом 1/3 обрыва (3 подвисания = 1 обрыв), а при 3 подвисаниях в одном треке поток на лету
  переезжает на другой CDN. Можно ставить доли секунды (0.2–0.3), если заикание короткое.</div>
{_dz_cdn_blocked_html()}
  </div>
</details>


<details class="settings-spoiler">
  <summary>DriveMusic</summary>
  <div class="settings-body">
{_chk("dm_enabled", "Включить DriveMusic",
        _b(dm.get("enabled"), True))}
  <label>Кэш, сек</label>
  <input name="dm_cache_sec" type="number" min="30" max="86400"
         value="{html.escape(str(dm.get("cache_sec") or 300))}">
  <label>Базовый URL (зеркало; пусто = авто-выбор)</label>
  <input name="dm_base_url"
         value="{html.escape(str(dm.get("base_url") or "https://ru.drivemusic.me"))}">
  </div>
</details>


<details class="settings-spoiler">
  <summary>akniga.org (аудиокниги)</summary>
  <div class="settings-body">
{_chk("ak_enabled", "Включить akniga.org",
        _b(ak.get("enabled"), True))}
  <p class="muted" style="margin-top:8px;font-size:12px">
    Для глав нужен ffmpeg — путь к нему задаётся в <b>Настройки → Сервер</b>.
    {'<span class="badge off">ffmpeg не найден</span>' if not _ffmpeg_found else ''}
  </p>
  <label>Битрейт глав, kbps</label>
  <input name="ak_chapter_kbps" type="number" min="32" max="320"
         value="{html.escape(str(ak.get("chapter_kbps") or 128))}">
  <label>Книг на «Страницу» раздела</label>
  <input name="ak_books_per_chunk" type="number" min="10" max="5000"
         value="{html.escape(str(ak.get("section_books_per_chunk") or 500))}">
  <label>Кэш, сек</label>
  <input name="ak_cache_sec" type="number" min="30" max="86400"
         value="{html.escape(str(ak.get("cache_sec") or 600))}">
  </div>
</details>


<details class="settings-spoiler">
  <summary>Яндекс.Музыка</summary>
  <div class="settings-body">
{_tokens_widget("yandex_token", "yandex", ya_token, "OAuth-токены (аккаунты Яндекса)")}
  <p class="muted" style="margin-top:4px;font-size:12px">
    Получить:
    <a href="https://oauth.yandex.ru/authorize?response_type=token&amp;client_id=23cabbbdc6cd418abb4b39c32c41195d"
       target="_blank" style="color:var(--text)">oauth.yandex.ru</a>
    → скопировать access_token из адресной строки после входа.
  </p>
  <label>Качество</label>
  {_sel("ya_quality", ya.get("quality") or "mp3_320", [
      ("mp3_128", "MP3 128 kbps"),
      ("mp3_320", "MP3 320 kbps"),
      ("flac",    "FLAC / Lossless (нужен Plus)"),
  ])}
  <label>Режим стрима</label>
  {_sel("ya_stream_mode", ya.get("stream_mode") or "auto", [
      ("auto",     "auto — буфер с таймаутом, потом chunked"),
      ("buffered", "buffered — всегда полный буфер (для Yamaha и т.п.)"),
      ("chunked",  "chunked — без буфера, сразу поток"),
  ])}
  <label>Таймаут буфера, сек</label>
  <input name="ya_buffer_timeout" type="number" min="1" max="60" step="0.5"
         value="{html.escape(str(ya.get("buffer_timeout") or 6.0))}">
  <label>Проверка FLAC при открытии списка, сек</label>
  <input name="ya_format_probe_timeout" type="number" min="0" max="30" step="0.5"
         value="{html.escape(str(4 if server.get("format_probe_timeout") in (None, "") else server.get("format_probe_timeout")))}">
  <p class="muted" style="margin-top:4px;font-size:12px">
    Сколько ждать проверку: есть ли у треков реальный FLAC (0 — не проверять, список открывается мгновенно). Где нет — ресиверу заявляется MP3
    (иначе Yamaha и подобные пропускают такие треки). Не успели — доделается в фоне.
  </p>
  <label>Помнить результат проверки FLAC, сек</label>
  <input name="ya_format_cache_sec" type="number" min="60" max="86400"
         value="{html.escape(str(server.get("format_cache_sec") or 1800))}">
  <label>Кэш, сек</label>
  <input name="ya_cache_sec" type="number" min="30" max="86400"
         value="{html.escape(str(ya.get("cache_sec") or 300))}">
  </div>
</details>


<details class="settings-spoiler">
  <summary>Звук (zvuk.com)</summary>
  <div class="settings-body">
{_tokens_widget("zvuk_token", "zvuk", zv_token, "X-Auth-Token (аккаунты Звука)")}
  {_chk("zv_keepalive", "Поддерживать сессию",
        _b(zv.get("keepalive"), False),
        "раз в 40–80 мин (в случайное время) запрашивать профиль, чтобы токен не протухал от простоя")}
  <p class="muted" style="margin-top:4px;font-size:12px">
    Войти на <a href="https://zvuk.com" target="_blank" style="color:var(--text)">zvuk.com</a> →
    открыть <a href="https://zvuk.com/api/tiny/profile" target="_blank" style="color:var(--text)">/api/tiny/profile</a> →
    скопировать поле <code>token</code>. Нужна подписка для high/flac.
  </p>
  <label>Качество</label>
  {_sel("zv_quality", zv.get("quality") or "high", [
      ("mid",  "MP3 128 kbps (mid)"),
      ("high", "MP3 320 kbps (high)"),
      ("flac", "FLAC / Lossless"),
  ])}
  <label>Режим стрима</label>
  {_sel("zv_stream_mode", zv.get("stream_mode") or "auto", [
      ("auto",     "auto — буфер с таймаутом, потом chunked"),
      ("buffered", "buffered — всегда полный буфер"),
      ("chunked",  "chunked — без буфера"),
  ])}
  <label>Таймаут буфера, сек</label>
  <input name="zv_buffer_timeout" type="number" min="1" max="60" step="0.5"
         value="{html.escape(str(zv.get("buffer_timeout") or 6.0))}">
  <label>Кэш, сек</label>
  <input name="zv_cache_sec" type="number" min="30" max="86400"
         value="{html.escape(str(zv.get("cache_sec") or 300))}">
  </div>
</details>


<details class="settings-spoiler">
  <summary>КИОН Музыка (music.mts.ru)</summary>
  <div class="settings-body">
{_tokens_widget("kion_token", "kion", kion.get("token") or "", "OAuth-токены (аккаунты КИОН)")}
  <p class="muted" style="margin-top:4px">
    Войти на <a href="https://music.mts.ru" target="_blank" style="color:var(--text)">music.mts.ru</a> /
    <a href="https://music.kion.ru" target="_blank" style="color:var(--text)">music.kion.ru</a> →
    DevTools → Network / Local Storage, либо через документацию
    <a href="https://trudenboy.github.io/ma-provider-kion-music/" target="_blank" style="color:var(--text)">ma-provider-kion-music</a>.
    Нужна подписка для FLAC. API: music.mts.ru/ya_api · Local Storage → ya_token
  </p>
  <label>Качество</label>
  {_sel("kion_quality", kion.get("quality") or "flac", [
      ("flac", "flac (lossless)"),
      ("mp3_320", "mp3_320"),
  ])}
  </div>
</details>


<details class="settings-spoiler">
  <summary>PromoDJ</summary>
  <div class="settings-body">
{_chk("pd_enabled", "Включить PromoDJ",
        _b(pdj.get("enabled"), True))}
  <label>Кэш, сек</label>
  <input name="pd_cache_sec" type="number" min="30" max="86400"
         value="{html.escape(str(pdj.get("cache_sec") or 300))}">
  <label>Треков на «Страницу» раздела</label>
  <input name="pd_tracks_per_chunk" type="number" min="50" max="1000"
         value="{html.escape(str(pdj.get("tracks_per_chunk") or 500))}">
  <label>Режим стрима</label>
  {_sel("pd_stream_mode", pdj.get("stream_mode") or "auto", [
      ("auto", "auto — буфер с таймаутом, иначе chunked"),
      ("buffered", "buffered — всегда буфер (если размер ≤ лимита)"),
      ("chunked", "chunked — без буфера, без перемотки"),
  ])}
  <label>Таймаут буфера, сек</label>
  <input name="pd_buffer_timeout" type="number" min="1" max="60" step="0.5"
         value="{html.escape(str(pdj.get("buffer_timeout") or 6.0))}">
  <label>Лимит буфера, МБ</label>
  <input name="pd_buffer_limit_mb" type="number" min="4" max="256" step="1"
         value="{html.escape(str(pdj.get("buffer_limit_mb") or 64))}">
  <p class="muted" style="margin-top:4px;font-size:12px">
    Миксы длиннее лимита идут chunked (без перемотки). Таймаут не даёт ресиверу «зависнуть» на старте.
  </p>
  </div>
</details>


<details class="settings-spoiler">
  <summary>Zaycev.net</summary>
  <div class="settings-body">
{_chk("zy_enabled", "Включить Zaycev.net",
        _b(zy.get("enabled"), True))}
  <label>Кэш, сек</label>
  <input name="zy_cache_sec" type="number" min="30" max="86400"
         value="{html.escape(str(zy.get("cache_sec") or 300))}">
  <label>Элементов на «Страницу» (треков / подборок)</label>
  <input name="zy_tracks_per_chunk" type="number" min="20" max="1000"
         value="{html.escape(str(zy.get("tracks_per_chunk") or 100))}">
  <label>Режим стрима</label>
  {_sel("zy_stream_mode", zy.get("stream_mode") or "auto", [
      ("auto", "auto — буфер с таймаутом, иначе chunked"),
      ("buffered", "buffered — всегда буфер (если размер ≤ лимита)"),
      ("chunked", "chunked — без буфера, без перемотки"),
  ])}
  <label>Таймаут буфера, сек</label>
  <input name="zy_buffer_timeout" type="number" min="1" max="60" step="0.5"
         value="{html.escape(str(zy.get("buffer_timeout") or 6.0))}">
  <label>Лимит буфера, МБ</label>
  <input name="zy_buffer_limit_mb" type="number" min="4" max="256" step="1"
         value="{html.escape(str(zy.get("buffer_limit_mb") or 64))}">
  <p class="muted" style="margin-top:4px;font-size:12px">
    Без авторизации. Каталоги (жанры, подборки, топ, новинки) подгружаются с сайта по мере
    открытия папок. Исполнители ищутся здесь: вкладка «Поиск» → Zaycev.net → «+ В DLNA».
  </p>
  </div>
</details>





<details class="settings-spoiler">
  <summary>Сетевые хранилища (WebDAV / FTP)</summary>
  <div class="settings-body">
<label>network_storages — список в формате YAML</label>
  <textarea name="netstorage_yaml" rows="14" spellcheck="false"
            style="font-family:monospace;font-size:12px"
            placeholder="- name: Мой NAS&#10;  type: webdav&#10;  url: https://nas.local:5006/music&#10;  user: me&#10;  password: secret&#10;&#10;- name: FTP&#10;  type: ftp или ftps&#10;  host: 192.168.1.50&#10;  port: 21&#10;  path: /music&#10;  user: me&#10;  password: secret">{html.escape(ns_text)}</textarea>
  <p class="muted" style="margin-top:4px;font-size:12px">
    На ресивере: «Сетевые хранилища» → имя. Поддерживаются <code>type: webdav | ftp | ftps</code>
    (<code>type: ftp</code> или <code>type: ftps</code> — явный TLS, AUTH TLS).
    WebDAV: порт указывается в <code>url</code> (по умолчанию 443 для https / 80 для http, можно сменить:
    <code>https://nas.local:5006/music</code>).
    FTP/FTPS: порт задаётся полем <code>port</code> вручную (по умолчанию <code>21</code>, можно любое, напр. <code>2121</code>) —
    эмулятор не дописывает порт в host сам.
    Остальное: <code>host / path</code>, <code>user</code>, <code>password</code>,
    <code>verify_ssl: false</code>, <code>encoding: cp1251</code>, <code>auth: digest</code> (WebDAV),
    <code>enabled: false</code>. Аудио идёт напрямую с хранилища. Применяется сразу, без перезапуска.
  </p>
  <div style="font-size:12px;margin-top:6px">{ns_status}</div>
  </div>
</details>


<details class="settings-spoiler">
  <summary>Последние плейлисты</summary>
  <div class="settings-body">
<label>Сколько последних плейлистов помнить (для каждого стриминга и устройства)</label>
  <input name="recent_max" type="number" min="1" max="50"
         value="{html.escape(str((cfg.get("current_playlists") or {}).get("recent_max") or 10))}">
  <p class="muted" style="margin-top:4px;font-size:12px">
    Во всех стримингах на ресивере есть папка «🕘 Последние плейлисты» — плейлисты, из которых вы
    включали треки, новые сверху. По умолчанию <code>10</code>, максимум <code>50</code>.
    В отличие от «Недослушанного», список здесь не сокращается: при входе плейлист заново
    запрашивается у стриминга, и вы видите его актуальный состав.
  </p>
  </div>
</details>






<div class="card">
  <div class="row" style="justify-content:flex-start;gap:10px">
    <button type="submit">💾 Сохранить</button>
    <button type="submit" name="restart" value="1" class="ghost">
      💾 Сохранить и 🔄 Перезапустить
    </button>
    <a class="btn ghost" href="/">Отмена</a>
  </div>
  <p class="muted" style="margin-top:12px">
    Порта, токены, качество, включение/выключение площадок и уровень логов
    применяются <strong>после перезапуска</strong>.
    ARL и остальные настройки применяются сразу.
  </p>
</div>

{_TOKENS_JS}
</form>
"""


_USB_JS = r"""
(function(){
  var cfg = window.USB_CFG || {};
  var sel = [];                 // [{k:'f'|'d', p:path}]
  var cur = '';
  function $(i){return document.getElementById(i);}
  function esc(t){var d=document.createElement('div');d.textContent=t;return d.innerHTML;}
  function base(p){var a=p.replace(/[\\/]+$/,'').split(/[\\/]/);return a[a.length-1]||p;}
  function has(k,p){for(var i=0;i<sel.length;i++)if(sel[i].k===k&&sel[i].p===p)return i;return -1;}
  function toggle(k,p,on){var i=has(k,p);if(on&&i<0)sel.push({k:k,p:p});if(!on&&i>=0)sel.splice(i,1);renderSel();}
  function renderSel(){
    var box=$('usb-sel'),n=$('usb-count');
    n.textContent=sel.length;
    if(!sel.length){box.innerHTML='<p class="muted">Ничего не выбрано. Отмечайте файлы и каталоги галочками слева.</p>';}
    else{
      var h='<table><tr><th style="width:2.2em">#</th><th>Что добавить</th><th style="width:9em"></th></tr>';
      sel.forEach(function(x,i){
        h+='<tr><td>'+(i+1)+'</td><td>'+(x.k==='d'?'📁 ':'🎵 ')+'<strong>'+esc(base(x.p))+'</strong>'+
           (x.k==='d'?' <span class="muted">(все файлы внутри)</span>':'')+
           '<div class="muted" style="font-size:11px;word-break:break-all">'+esc(x.p)+'</div></td>'+
           '<td style="white-space:nowrap"><button type="button" class="small ghost" data-up="'+i+'">↑</button> '+
           '<button type="button" class="small ghost" data-dn="'+i+'">↓</button> '+
           '<button type="button" class="small ghost" data-rm="'+i+'">✕</button></td></tr>';
      });
      box.innerHTML=h+'</table>';
    }
    // синхронизировать галочки в обзоре
    var cbs=document.querySelectorAll('#usb-list input[data-k]');
    for(var j=0;j<cbs.length;j++){cbs[j].checked=has(cbs[j].getAttribute('data-k'),cbs[j].getAttribute('data-p'))>=0;}
  }
  document.addEventListener('click',function(e){
    var t=e.target;
    if(t.hasAttribute&&t.hasAttribute('data-rm')){sel.splice(+t.getAttribute('data-rm'),1);renderSel();}
    if(t.hasAttribute&&t.hasAttribute('data-up')){var i=+t.getAttribute('data-up');if(i>0){var x=sel[i];sel[i]=sel[i-1];sel[i-1]=x;renderSel();}}
    if(t.hasAttribute&&t.hasAttribute('data-dn')){var i2=+t.getAttribute('data-dn');if(i2<sel.length-1){var y=sel[i2];sel[i2]=sel[i2+1];sel[i2+1]=y;renderSel();}}
  });
  function load(path){
    var list=$('usb-list');list.innerHTML='<p class="muted">Загрузка…</p>';
    fetch('/api/usb/ls?path='+encodeURIComponent(path||''),{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
      cur=j.path||'';
      var h='';
      $('usb-path').textContent=cur||'(корни USB)';
      if(j.error){h+='<p class="muted">'+esc(j.error)+'</p>';}
      if(j.parent!==null&&j.parent!==undefined&&cur){h+='<div class="usb-row"><a href="#" data-go="'+esc(j.parent)+'">⬆ Вверх</a></div>';}
      (j.dirs||[]).forEach(function(d){
        h+='<div class="usb-row"><input type="checkbox" data-k="d" data-p="'+esc(d.path)+'" title="Добавить весь каталог"> '+
           '<a href="#" data-go="'+esc(d.path)+'">📁 '+esc(d.name)+'</a></div>';
      });
      (j.files||[]).forEach(function(f){
        h+='<div class="usb-row"><input type="checkbox" data-k="f" data-p="'+esc(f.path)+'"> 🎵 '+esc(f.name)+'</div>';
      });
      if(!(j.dirs||[]).length&&!(j.files||[]).length&&!j.error)h+='<p class="muted">Пусто</p>';
      if((j.files||[]).length)h='<div class="usb-row"><label style="margin:0"><input type="checkbox" id="usb-all"> Выбрать все файлы в этом каталоге</label></div>'+h;
      list.innerHTML=h;renderSel();
    }).catch(function(){list.innerHTML='<p class="muted">Не удалось загрузить каталог</p>';});
  }
  $('usb-list').addEventListener('click',function(e){
    var a=e.target.closest?e.target.closest('a[data-go]'):null;
    if(a){e.preventDefault();load(a.getAttribute('data-go'));}
  });
  $('usb-list').addEventListener('change',function(e){
    var t=e.target;
    if(t.id==='usb-all'){
      var cbs=document.querySelectorAll('#usb-list input[data-k=f]');
      for(var i=0;i<cbs.length;i++)toggle('f',cbs[i].getAttribute('data-p'),t.checked);
      return;
    }
    if(t.getAttribute&&t.getAttribute('data-k'))toggle(t.getAttribute('data-k'),t.getAttribute('data-p'),t.checked);
  });
  var undo=null;
  $('usb-shuffle').addEventListener('click',function(){
    if(!sel.length){return;}
    var btn=this,msg=$('usb-shuffle-msg');
    btn.disabled=true;msg.textContent='Перемешиваю…';
    var body=new URLSearchParams();
    body.set('items',sel.map(function(x){return x.k+':'+x.p;}).join('\n'));
    fetch('/usb/shuffle',{method:'POST',body:body,cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
      btn.disabled=false;
      if(j.error||!j.items){msg.textContent=j.error||'Не удалось перемешать';return;}
      undo=sel.slice();
      sel=j.items.map(function(p){return {k:'f',p:p};});
      renderSel();
      $('usb-undo').style.display='';
      msg.textContent='Готово: '+j.items.length+' треков, одинаковый исполнитель подряд: '+j.adj+', через один трек: '+j.skip+
        (j.expanded?' (каталоги раскрыты в файлы)':'')+'. Не забудьте сохранить плейлист.';
    }).catch(function(){btn.disabled=false;msg.textContent='Ошибка запроса';});
  });
  $('usb-undo').addEventListener('click',function(){
    if(!undo){return;}
    sel=undo;undo=null;renderSel();this.style.display='none';$('usb-shuffle-msg').textContent='Порядок возвращён.';
  });
  $('usb-form').addEventListener('submit',function(e){
    if(!sel.length){e.preventDefault();alert('Выберите хотя бы один файл или каталог');return;}
    $('usb-items').value=sel.map(function(x){return x.k+':'+x.p;}).join('\n');
  });
  (cfg.initial||[]).forEach(function(p){sel.push({k:'f',p:p});});
  renderSel();
  load('');
})();
"""


def _pl_conf():
    """(включены, store, папки) из config.yaml → files.playlists / files.playlists_folder."""
    from .files_lib import parse_playlist_cfg
    return parse_playlist_cfg(_cfg().get("files") or {})


def _pl_emu_dir() -> str:
    """Папка эмулятора для плейлистов: <каталог config.yaml>/playlists."""
    return os.path.join(os.path.dirname(os.path.abspath(_config_path())) or ".", "playlists")


def _pl_enabled() -> bool:
    lib = getattr(_STATE.get("tree"), "files", None)
    if lib is not None:
        return bool(getattr(lib, "pl_enabled", False))
    return _pl_conf()[0]


def _usb_body(flash: str = "", edit_pid: str = "", new: bool = False) -> str:
    tree = _STATE.get("tree")
    files = getattr(tree, "files", None) if tree is not None else None
    cfg = _cfg()
    pl_folders = (cfg.get("files") or {}).get("playlists_folder") or []
    if isinstance(pl_folders, str):
        pl_folders = [pl_folders]
    pl_folders_text = "\n".join(str(r) for r in pl_folders if r)

    pl_on, pl_store, pl_dirs = _pl_conf()
    emu_dir = _pl_emu_dir()
    folder_card = f"""
<div class="card">
  <h2>Локальные плейлисты — настройки</h2>
  <form method="POST" action="/usb/settings" id="pl-set-form">
    <label style="display:flex;gap:10px;align-items:center;margin:0 0 6px">
      <input type="checkbox" name="pl_enabled" value="1" id="pl-en" style="width:auto;flex:none"{' checked' if pl_on else ''}>
      <span><strong>Включить локальные плейлисты</strong></span>
    </label>
    <p class="muted" style="margin:0 0 10px;font-size:12.5px">По умолчанию выключено: плейлисты не показываются в каталогах и на ресивере,
      кнопка «Плейлист» в каталогах сообщает об ошибке. После включения выберите, где хранить плейлисты.</p>
    <div id="pl-opts"{'' if pl_on else ' style="display:none"'}>
      <label style="display:flex;gap:10px;align-items:flex-start;margin:8px 0">
        <input type="radio" name="pl_store" value="emulator" style="width:auto;flex:none;margin-top:3px"{' checked' if pl_store == 'emulator' else ''}>
        <span>Сохранять плейлисты в папке эмулятора<br><code>{html.escape(emu_dir)}</code></span>
      </label>
      <label style="display:flex;gap:10px;align-items:flex-start;margin:8px 0">
        <input type="radio" name="pl_store" value="folder" style="width:auto;flex:none;margin-top:3px"{' checked' if pl_store == 'folder' else ''}>
        <span>Сохранять в каталоге (путь до каталога):</span>
      </label>
      <textarea name="pl_folder" id="pl-folder" rows="2" placeholder="/tmp/mnt/6EE7-47CC/playlists"{'' if pl_store == 'folder' else ' disabled'}>{html.escape(chr(10).join(pl_dirs))}</textarea>
      <p class="muted" style="margin:4px 0 10px;font-size:12px">Пусто = искать .m3u по всем корням USB, а новые сохранять в <code>&lt;корень&gt;/playlists</code>.
        Если задано несколько путей — новые плейлисты пишутся в первый. Применяется сразу, без перезапуска.</p>
    </div>
    <button type="submit">Сохранить настройки</button>
  </form>
</div>
<script>(function(){{
  var en=document.getElementById('pl-en'),opts=document.getElementById('pl-opts'),ta=document.getElementById('pl-folder');
  function sync(){{
    opts.style.display=en.checked?'':'none';
    var f=document.querySelector('input[name=pl_store][value=folder]');
    ta.disabled=!(f&&f.checked);
  }}
  en.addEventListener('change',sync);
  var rs=document.querySelectorAll('input[name=pl_store]');for(var i=0;i<rs.length;i++)rs[i].addEventListener('change',sync);
  sync();
}})();</script>"""

    if not pl_on:
        return folder_card + """
<div class="card"><p class="muted" style="margin:0">Локальные плейлисты выключены. Включите их выше — после этого здесь появится
создание и редактирование плейлистов, а в каталогах (вкладка «Воспроизведение») — кнопка «Плейлист».</p></div>"""

    if files is None or not files.roots:
        return folder_card + """
<div class="card"><p class="muted">Корни USB не заданы. Укажите их в «Настройки → Локальные файлы»
(обычно <code>/tmp/mnt</code>), затем вернитесь сюда.</p></div>"""

    import json as _json

    # ---------- редактор ----------
    if new or edit_pid:
        pl = files.get_playlist(edit_pid) if edit_pid else None
        if edit_pid and not pl:
            return folder_card + '<div class="card"><p class="muted">Плейлист не найден. <a href="/usb">← к списку</a></p></div>'
        initial = [t.path for t in (pl.tracks if pl else [])]
        title = pl.title if pl else ""
        target = files.playlist_write_dir()
        where = pl.path if pl else (str(target) if target else "—")
        heading = f"Редактирование: {html.escape(pl.title)}" if pl else "Новый плейлист"
        return f"""
<style>
.usb-grid{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
.usb-row{{padding:6px 4px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:8px;font-size:13.5px}}
.usb-row a{{color:var(--acc);text-decoration:none;word-break:break-all}}
.usb-row input[type=checkbox]{{width:auto;flex:none}}
#usb-list{{max-height:60vh;overflow:auto}}
#usb-sel{{max-height:60vh;overflow:auto}}
@media (max-width:900px){{.usb-grid{{grid-template-columns:1fr}}}}
</style>
<form method="POST" action="/usb/save" id="usb-form">
<div class="card">
  <h2>{heading}</h2>
  <input type="hidden" name="pid" value="{html.escape(edit_pid)}">
  <input type="hidden" name="items" id="usb-items">
  <label>Название плейлиста</label>
  <input name="title" value="{html.escape(title)}" placeholder="Например: Дорога" required maxlength="80">
  <p class="muted" style="font-size:12px;margin:6px 0 0">Сохранится как <code>.m3u8</code>: <code>{html.escape(where)}</code></p>
</div>
<div class="usb-grid">
  <div class="card">
    <h2>Накопитель USB</h2>
    <p class="muted" style="font-size:12px;margin-top:0">Тут: <code id="usb-path"></code>.
      Галочка у каталога добавляет все файлы внутри (с подпапками), клик по названию — открывает его.</p>
    <div id="usb-list"></div>
  </div>
  <div class="card">
    <h2>В плейлисте (<span id="usb-count">0</span>)</h2>
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 10px">
      <button type="button" class="small ghost" id="usb-shuffle"
              title="Исполнители не повторяются подряд и через трек">🔀 Перемешать</button>
      <button type="button" class="small ghost" id="usb-undo" style="display:none">↩ Вернуть порядок</button>
      <span class="muted" id="usb-shuffle-msg" style="font-size:12px"></span>
    </div>
    <div id="usb-sel"></div>
  </div>
</div>
<div class="card" style="display:flex;gap:10px;flex-wrap:wrap">
  <button type="submit">💾 Сохранить плейлист</button>
  <a class="btn ghost" href="/usb">Отмена</a>
</div>
</form>
<script>window.USB_CFG={_json.dumps({"initial": initial}, ensure_ascii=False)};</script>
<script>{_USB_JS}</script>
"""

    # ---------- список ----------
    pls = files.discover_playlists(force=True)
    rows = []
    for pl in pls:
        rows.append(f"""
<tr>
  <td class="pl-name"><a href="/usb?edit={html.escape(pl.id)}" style="color:var(--acc)"><strong>{html.escape(pl.title)}</strong></a></td>
  <td class="pl-count" data-unit="треков">{len(pl.tracks)}</td>
  <td class="pl-path"><code title="{html.escape(pl.path, quote=True)}">{html.escape(pl.path)}</code></td>
  <td class="pl-act" style="white-space:nowrap">
    <a class="btn small ghost" href="/usb?edit={html.escape(pl.id)}">Изменить</a>
    <form method="POST" action="/usb/delete" style="display:inline"
          onsubmit="return confirm('Удалить плейлист «{html.escape(pl.title, quote=True)}»?')">
      <input type="hidden" name="pid" value="{html.escape(pl.id)}">
      <button type="submit" class="small ghost">Удалить</button>
    </form>
  </td>
</tr>""")
    table = (
        "<table class=\"pl-table\"><tr class=\"pl-head\"><th>Плейлист</th><th>Треков</th><th>Файл</th><th></th></tr>" + "".join(rows) + "</table>"
        if rows else '<p class="muted">Плейлистов пока нет — создайте первый.</p>'
    )
    return f"""
<div class="card">
  <h2>Локальные плейлисты</h2>
  <p class="muted" style="margin-top:0">На ресивере: «Локальные плейлисты». Собирайте музыку с накопителя в плейлисты —
  отмечая файлы и целые каталоги.</p>
  <p><a class="btn" href="/usb?new=1">➕ Создать плейлист</a></p>
  {table}
</div>
{folder_card}
"""


# ============================== vTuner: вкладки «Радио», поиск, избранное ==============================

def _vtuner():
    """Клиент vTuner (создаётся при первом обращении)."""
    from .vtuner_client import shared
    return shared()


def _radio_tabs(active: str) -> str:
    """Переключатель вкладок страницы «Радио»: Настройки (M3U-плейлисты и параметры) / vTuner."""
    def tab(key: str, label: str, href: str) -> str:
        return f'<a class="btn small {"" if key == active else "ghost"}" href="{href}">{label}</a>'
    return ('<div class="vt-tabs">' + tab("fav", "🔧 Настройки", "/radio")
            + tab("vtuner", "📻 vTuner", "/radio?tab=vtuner") + "</div>")


_VT_ASSETS = r"""
<style>
.vt-tabs{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 14px}
.vt-chips{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
.vt-chips a{white-space:nowrap}
.vt-chips a small{color:var(--muted);font-weight:400;margin-left:4px}
.vt-row-acts{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end}
.vt-row-acts button{white-space:nowrap}
.vt-meta{color:var(--muted);font-size:13px}
.vt-modal{position:fixed;inset:0;z-index:70;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;padding:16px}
.vt-box{background:var(--card);border:1px solid var(--line2);border-radius:14px;box-shadow:var(--shadow);
  padding:20px 22px;width:min(440px,100%);max-height:90vh;overflow:auto}
.vt-box h3{margin:0 0 4px;font-size:17px}
.vt-box .vt-name{color:var(--muted);font-size:13.5px;margin-bottom:12px;overflow-wrap:anywhere}
.vt-box label{display:block;margin:10px 0 4px}
</style>
<script>
(function(){
  if(window.__vtInit)return; window.__vtInit=1;
  var enc=encodeURIComponent;
  function toast(msg,sub,err){
    if(window.rxToast){window.rxToast('vt',msg,sub||'',err?'err':'',err?9000:5000);}
    else{alert(msg+(sub?'\n'+sub:''));}
  }
  function post(url,obj){
    var a=[];for(var k in obj){if(obj[k]!==undefined&&obj[k]!==null)a.push(enc(k)+'='+enc(obj[k]));}
    return fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},body:a.join('&')})
      .then(function(r){return r.json();});
  }
  function lsGet(k){try{return localStorage.getItem(k)||'';}catch(e){return '';}}
  function lsSet(k,v){try{localStorage.setItem(k,v);}catch(e){}}

  var modal=null,cur=null;
  function el(id){return document.getElementById(id);}
  function build(){
    modal=document.createElement('div');modal.className='vt-modal';modal.style.display='none';
    modal.innerHTML='<div class="vt-box" role="dialog" aria-modal="true">'
      +'<h3>⭐ В избранное</h3><div class="vt-name" id="vt-name"></div>'
      +'<label for="vt-pl">В какой плейлист добавить</label><select id="vt-pl"></select>'
      +'<div id="vt-new-wrap" style="display:none"><label for="vt-new">Название нового плейлиста</label>'
      +'<input id="vt-new" placeholder="Например: Jazz" maxlength="80"></div>'
      +'<div class="row" style="margin-top:16px"><button type="button" id="vt-ok">Добавить</button>'
      +'<button type="button" class="ghost" id="vt-cancel">Отмена</button></div></div>';
    document.body.appendChild(modal);
    modal.addEventListener('click',function(e){if(e.target===modal)close();});
    document.addEventListener('keydown',function(e){if(e.key==='Escape'&&modal.style.display!=='none')close();});
    el('vt-cancel').onclick=close;
    el('vt-pl').onchange=syncNew;
    el('vt-ok').onclick=submit;
    el('vt-new').addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();submit();}});
  }
  function close(){if(modal)modal.style.display='none';cur=null;}
  function syncNew(){
    var isNew=el('vt-pl').value==='__new__';
    el('vt-new-wrap').style.display=isNew?'block':'none';
    if(isNew)el('vt-new').focus();
  }
  function openFav(d){
    if(!modal)build();
    cur=d;
    el('vt-name').textContent=d.name;
    var sel=el('vt-pl');
    sel.innerHTML='<option value="">Загружаю список…</option>';
    modal.style.display='flex';
    fetch('/api/vtuner/playlists',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
      var pls=(j&&j.playlists)||[],last=lsGet('vt-last-pl'),h='';
      pls.forEach(function(p){
        h+='<option value="'+p.id.replace(/"/g,'&quot;')+'">'+p.title.replace(/&/g,'&amp;').replace(/</g,'&lt;')
          +' ('+p.count+')</option>';
      });
      h+='<option value="__new__">➕ Создать новый плейлист…</option>';
      sel.innerHTML=h;
      var has=pls.some(function(p){return p.id===last;});
      sel.value=has?last:(pls.length?pls[0].id:'__new__');
      syncNew();
    }).catch(function(){
      sel.innerHTML='<option value="__new__">➕ Создать новый плейлист…</option>';syncNew();
    });
  }
  function submit(){
    if(!cur)return;
    var v=el('vt-pl').value,body={id:cur.id,k:cur.k,name:cur.name},nt=el('vt-new').value.trim();
    if(v==='__new__'){if(!nt){el('vt-new').focus();return;}body.new_title=nt;}
    else if(v){body.pid=v;}
    else return;
    var btn=el('vt-ok');btn.disabled=true;
    toast('Добавляю…',cur.name,false);
    post('/api/vtuner/fav',body).then(function(d){
      if(d&&d.ok){if(body.pid)lsSet('vt-last-pl',body.pid);else if(d.pid)lsSet('vt-last-pl',d.pid);
        toast('⭐ '+(d.message||'Добавлено'),'',false);close();}
      else toast('Не удалось добавить',(d&&d.error)||'',true);
    }).catch(function(x){toast('Нет связи с сервером',String(x),true);})
      .then(function(){btn.disabled=false;});
  }
  function data(b){return {id:b.getAttribute('data-id'),k:b.getAttribute('data-k'),name:b.getAttribute('data-name')||''};}

  document.addEventListener('click',function(e){
    var f=e.target.closest&&e.target.closest('.vt-fav');
    if(f){e.preventDefault();openFav(data(f));return;}
    var p=e.target.closest&&e.target.closest('.vt-play');
    if(p&&!p.disabled){
      e.preventDefault();
      var d=data(p);p.disabled=true;
      toast('▶ Запускаю на ресивере…',d.name,false);
      post('/api/vtuner/play',d).then(function(r){
        if(r&&r.ok)toast('▶ '+(r.title||d.name),r.note||'',false);
        else toast('Не удалось запустить',(r&&r.error)||'',true);
      }).catch(function(x){toast('Нет связи с сервером',String(x),true);})
        .then(function(){p.disabled=false;});
    }
  });
  // фильтр категорий на вкладке vTuner
  var flt=document.getElementById('vt-filter');
  if(flt)flt.addEventListener('input',function(){
    var q=flt.value.trim().toLowerCase();
    document.querySelectorAll('#vt-cats a').forEach(function(a){
      a.style.display=(!q||a.textContent.toLowerCase().indexOf(q)>=0)?'':'none';
    });
  });
})();
</script>
"""


def _vt_actions(st) -> str:
    """Кнопки станции vTuner: ▶ Играть (только при включённом управлении ресивером) и ⭐ В избранное."""
    e = lambda x: html.escape(str(x), quote=True)
    d = f'data-id="{e(st.id)}" data-k="{e(st.k)}" data-name="{e(st.name)}"'
    play = ""
    if _eiscp_enabled():
        play = (f'<button type="button" class="small acc rx-only vt-play" {d} '
                f'title="Воспроизвести на ресивере">▶ Играть</button>')
    fav = f'<button type="button" class="small ghost vt-fav" {d} title="Добавить в плейлист избранного">⭐ В избранное</button>'
    return play + fav


def _vt_fmt(st) -> str:
    return f"{st.codec} {st.bitrate}K" if st.codec else ""


def _vtuner_body(by: str = "Format", cat: str = "", page: int = 1, sort: str = "") -> str:
    """Вкладка «vTuner» страницы «Радио»: жанры/страны/языки → список станций."""
    from . import vtuner_client as vtc
    from urllib.parse import parse_qsl as _pq
    e = html.escape
    by = by if by in dict(vtc.BROWSE_TYPES) else "Format"
    try:
        page = max(1, int(page or 1))
    except (TypeError, ValueError):
        page = 1
    modes = "".join(
        f'<a class="btn small {"" if b == by else "ghost"}" href="/radio?tab=vtuner&amp;by={b}">{e(t)}</a>'
        for b, t in vtc.BROWSE_TYPES)
    head = (
        '<div class="card"><h2>📻 vTuner</h2>'
        '<p class="muted" style="margin:0 0 10px">Каталог интернет-радио vTuner. '
        '«⭐ В избранное» добавляет станцию в один из ваших плейлистов (или в новый)'
        + ('; «▶ Играть» запускает станцию на ресивере' if _eiscp_enabled() else '')
        + '. Поиск по названию — на странице <a href="/search?site=vtuner" style="color:var(--acc)">Поиск → vTuner</a>.</p>'
        f'<div class="vt-tabs" style="margin:0">{modes}</div></div>')

    def err_card(ex: Exception) -> str:
        log.warning("vtuner: %s", ex)
        return ('<div class="card"><p class="muted">Не удалось загрузить данные vTuner: '
                f'{e(str(ex))}. Сайт бывает медленным — попробуйте ещё раз.</p></div>')

    vt = _vtuner()
    if not cat:
        try:
            cats = vt.categories(by)
        except Exception as ex:                                  # noqa: BLE001
            return _radio_tabs("vtuner") + head + err_card(ex)
        if not cats:
            return _radio_tabs("vtuner") + head + '<div class="card"><p class="muted">Список категорий пуст.</p></div>'
        chips = "".join(
            f'<a class="btn small ghost" href="/radio?tab=vtuner&amp;by={by}&amp;cat={quote(c.query, safe="")}">'
            f'{e(c.title)}<small>{c.count}</small></a>' for c in cats)
        label = dict(vtc.BROWSE_TYPES).get(by, "")
        body = (f'<div class="card"><h2>{e(label)}</h2>'
                '<input id="vt-filter" placeholder="Фильтр по названию…" style="max-width:320px">'
                f'<div class="vt-chips" id="vt-cats">{chips}</div></div>')
        return _radio_tabs("vtuner") + head + body + _VT_ASSETS

    title = dict(_pq(cat)).get("sCategory", "") or "Станции"
    try:
        res = vt.stations(cat, page, sort)
    except Exception as ex:                                      # noqa: BLE001
        return _radio_tabs("vtuner") + head + err_card(ex)

    def href(p: int, s: str = sort) -> str:
        return (f'/radio?tab=vtuner&amp;by={by}&amp;cat={quote(cat, safe="")}&amp;page={p}'
                + (f'&amp;sort={e(s)}' if s else ""))

    sorts = "".join(
        f'<a class="btn small {"" if s == sort else "ghost"}" href="{href(1, s)}">{e(t)}</a>'
        for s, t in vtc.SORTS)
    rows = []
    for st in res.stations:
        rows.append(
            f'<tr><td><strong>{e(st.name)}</strong></td>'
            f'<td class="vt-meta">{e(st.location)}</td>'
            f'<td class="vt-meta">{e(st.genre)}</td>'
            f'<td class="vt-meta" style="white-space:nowrap">{e(_vt_fmt(st))}</td>'
            f'<td><div class="vt-row-acts">{_vt_actions(st)}</div></td></tr>')
    table = ('<div style="overflow-x:auto"><table><tr><th>Станция</th><th>Место</th><th>Жанр</th><th>Формат</th><th></th></tr>'
             + "".join(rows) + '</table></div>') if rows else '<p class="muted">На этой странице станций нет.</p>'
    pages = max(res.pages, page if res.stations else 1)
    nav = []
    if page > 1:
        nav.append(f'<a class="btn ghost small" href="{href(page - 1)}">← Стр. {page - 1}</a>')
    nav.append(f'<span class="muted">Страница {page} из {pages}</span>')
    if page < pages:
        nav.append(f'<a class="btn small" href="{href(page + 1)}">Стр. {page + 1} →</a>')
    pager = '<div class="row" style="margin-top:14px;justify-content:space-between">' + "".join(nav) + '</div>'
    body = (f'<div class="card"><h2>{e(title)}</h2>'
            f'<p class="muted" style="margin:0 0 10px"><a href="/radio?tab=vtuner&amp;by={by}" style="color:var(--acc)">← все категории</a></p>'
            f'<div class="vt-tabs">{sorts}</div>{table}{pager}</div>')
    return _radio_tabs("vtuner") + head + body + _VT_ASSETS


def _search_vtuner_body(site_select: str, q: str) -> str:
    """Поиск по vTuner на странице «Поиск»: станции с кнопками ▶ Играть и ⭐ В избранное."""
    e = html.escape
    results_html = ""
    if q.strip():
        blocks = []
        found: list = []
        err = ""
        try:
            found = _vtuner().search(q)
        except Exception as ex:                                  # noqa: BLE001
            log.warning("webui vtuner search: %s", ex)
            err = str(ex)
        for st in found:
            sub = " · ".join(x for x in (st.location, st.genre, _vt_fmt(st)) if x)
            blocks.append(
                '<div class="search-card"><div>'
                f'<div class="name">📻 {e(st.name)}</div>'
                f'<div class="desc">{e(sub)}</div></div>'
                f'<div class="actions">{_vt_actions(st)}</div></div>')
        if err:
            blocks.append(f'<p class="muted">Не удалось выполнить поиск в vTuner: {e(err)}</p>')
        elif not blocks:
            blocks.append('<p class="muted">Ничего не найдено.</p>')
        results_html = (
            '<div style="margin-top:16px">'
            + (f'<p class="muted">Найдено станций: {len(found)} · источник: vTuner</p>' if found else "")
            + "".join(blocks) + "</div>")

    radio = _STATE.get("radio")
    recent = radio.vtuner_playlist() if radio is not None else None
    rec_html = ""
    if recent is not None and _eiscp_enabled():
        rec_html = ('<p class="muted" style="margin:12px 0 4px">Недавно запускали на ресивере '
                    '(Radio → vTuner → Недавние):</p><p style="margin:0">'
                    + " · ".join(e(s.name) for s in recent.stations[:10]) + "</p>")
    play_hint = (" «▶ Играть» запускает станцию на ресивере." if _eiscp_enabled() else "")
    hint_text = ("Найдите станцию в каталоге vTuner. «⭐ В избранное» добавляет её в выбранный плейлист "
                 f"(или в новый) — они лежат на вкладке <a href=\"/radio\" style=\"color:var(--acc)\">Радио → Настройки</a>.{play_hint}")
    extra_cards = ('<div class="card"><h2>📻 vTuner</h2>'
                   '<p class="muted" style="margin:0">Каталог интернет-радио. Можно также '
                   '<a href="/radio?tab=vtuner" style="color:var(--acc)">листать жанры и страны</a> на вкладке «Радио».</p>'
                   f'{rec_html}</div>')
    return f"""
<div class="card">
  <h2>🔍 Поиск</h2>
  <p class="muted" id="search-hint">{hint_text}</p>
  <form method="GET" action="/search">
    {site_select}
    <label>Что искать</label>
    <input name="q" value="{e(q)}" autofocus placeholder="например: radio paradise, jazz fm, record">
    <div class="row">
      <button type="submit">Искать</button>
      <a class="btn ghost" href="/">Отмена</a>
    </div>
  </form>
  <div id="search-results">{results_html}</div>
</div>

<div id="saved-wrap">{extra_cards}</div>
{_search_settings_card()}
<script>{_SEARCH_SITE_JS}</script>
{_VT_ASSETS}
"""


def _vt_clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "")).strip()[:200]


def _vt_playlists_data() -> dict:
    radio = _STATE.get("radio")
    if radio is None:
        return {"ok": False, "playlists": [], "error": "радио не настроено"}
    return {"ok": True, "playlists": [{"id": pl.id, "title": pl.title, "count": len(pl.stations)}
                                      for pl in radio.list_playlists()]}


def _vtuner_fav(form: dict) -> dict:
    """⭐ В избранное: получаем ссылку на поток и добавляем в существующий M3U-плейлист или в новый."""
    radio = _STATE.get("radio")
    if radio is None:
        return {"ok": False, "error": "радио не настроено"}
    name = _vt_clean_name(form.get("name") or "")
    if not name:
        return {"ok": False, "error": "не указано название станции"}
    try:
        stream = _vtuner().resolve((form.get("id") or "").strip(), (form.get("k") or "").strip())
    except Exception as ex:                                      # noqa: BLE001
        log.warning("vtuner resolve: %s", ex)
        return {"ok": False, "error": f"не удалось получить ссылку на поток: {ex}"}
    pid = (form.get("pid") or "").strip()
    new_title = (form.get("new_title") or "").strip()
    if new_title:
        ok, msg, pid = radio.ensure_playlist(new_title)
        if not ok:
            return {"ok": False, "error": msg}
    elif not pid:
        return {"ok": False, "error": "выберите плейлист"}
    logo = stream.logo if stream.logo.startswith(("http://", "https://")) and '"' not in stream.logo else ""
    ok, msg = radio.add_station(pid, name, stream.url, logo=logo)
    return {"ok": ok, "message": msg, "pid": pid} if ok else {"ok": False, "error": msg}


def _vtuner_play(form: dict) -> dict:
    """▶ Играть: запомнить станцию в «Недавние» (Radio → vTuner) и включить её на ресивере через меню NET → сервер → Radio."""
    from .radio_m3u import VTUNER_PID
    if not _eiscp_enabled():
        return {"ok": False, "error": "удалённое управление ресивером выключено"}
    radio = _STATE.get("radio")
    tree = _STATE.get("tree")
    if radio is None or tree is None:
        return {"ok": False, "error": "радио не настроено"}
    name = _vt_clean_name(form.get("name") or "")
    try:
        stream = _vtuner().resolve((form.get("id") or "").strip(), (form.get("k") or "").strip())
    except Exception as ex:                                      # noqa: BLE001
        log.warning("vtuner resolve: %s", ex)
        return {"ok": False, "error": f"не удалось получить ссылку на поток: {ex}"}
    logo = stream.logo if stream.logo.startswith(("http://", "https://")) and '"' not in stream.logo else ""
    idx = radio.vtuner_remember(name or stream.url, stream.url, logo)
    if hasattr(tree, "bump_update_id"):
        tree.bump_update_id()                       # ресивер перечитает список папки «Radio»
    return _radio_play_station(VTUNER_PID, idx)


def _radio_body(flash: str = "", view_pid: str = "") -> str:
    radio = _STATE.get("radio")
    if not radio:
        return '<div class="card"><p class="muted">Радио не инициализировано</p></div>'
    radio.maybe_reload()
    playlists = radio.list_playlists()
    folder = getattr(radio, "folder", None) or (_cfg().get("radio") or {}).get("folder") or ""

    # --- список плейлистов ---
    pl_rows = []
    for pl in playlists:
        pl_rows.append(
            f"<tr>"
            f"<td class='pl-name'><a href='/radio?pl={html.escape(pl.id)}' style='color:var(--acc)'>"
            f"{html.escape(pl.title)}</a></td>"
            f"<td class='pl-count' data-unit='станций'>{len(pl.stations)}</td>"
            f"<td class='pl-path'><code title='{html.escape(pl.path, quote=True)}'>{html.escape(pl.path)}</code></td>"
            f"</tr>"
        )
    pl_table = (
        "<table class='pl-table'><tr class='pl-head'><th>Плейлист</th><th>Станций</th><th>Файл</th></tr>"
        + "".join(pl_rows) + "</table>"
        if pl_rows
        else '<p class="muted">Нет .m3u в папке</p>'
    )

    # --- опции select для добавления ---
    opts = []
    for pl in playlists:
        sel = " selected" if pl.id == view_pid else ""
        opts.append(f'<option value="{html.escape(pl.id)}"{sel}>{html.escape(pl.title)}</option>')
    select_html = (
        "<select name='pid' required>"
        + ("".join(opts) if opts else "<option value=''>— нет плейлистов —</option>")
        + "</select>"
    )

    # --- просмотр станций выбранного плейлиста ---
    stations_block = ""
    if view_pid:
        pl = radio.get_playlist(view_pid)
        if pl:
            st_rows = []
            n_st = len(pl.stations)
            for i, st in enumerate(pl.stations):
                up_btn = ""
                down_btn = ""
                if i > 0:
                    up_btn = f"""
    <form method="POST" action="/radio/move" style="display:inline">
      <input type="hidden" name="pid" value="{html.escape(pl.id)}">
      <input type="hidden" name="index" value="{i}">
      <input type="hidden" name="new_index" value="{i}">
      <button type="submit" class="small ghost" title="Выше">↑</button>
    </form>"""
                if i < n_st - 1:
                    down_btn = f"""
    <form method="POST" action="/radio/move" style="display:inline">
      <input type="hidden" name="pid" value="{html.escape(pl.id)}">
      <input type="hidden" name="index" value="{i}">
      <input type="hidden" name="new_index" value="{i + 2}">
      <button type="submit" class="small ghost" title="Ниже">↓</button>
    </form>"""
                st_rows.append(f"""
<tr data-pid="{html.escape(pl.id)}" data-index="{i}"
    data-name="{html.escape(st.name)}" data-url="{html.escape(st.url)}">
  <td style="width:2.5em;text-align:center;font-weight:700;color:var(--acc);font-size:15px">{i + 1}</td>
  <td class="st-name" title="Двойной клик — изменить название"
      style="cursor:pointer"><strong>{i + 1}. {html.escape(st.name)}</strong></td>
  <td class="st-url" title="Двойной клик — изменить ссылку"
      style="cursor:pointer"><code style="word-break:break-all;font-size:11px">{html.escape(st.url)}</code></td>
  <td style="white-space:nowrap">
    {up_btn}{down_btn}
    <form method="POST" action="/radio/move" style="display:inline-flex;align-items:center;gap:4px;margin-left:4px">
      <input type="hidden" name="pid" value="{html.escape(pl.id)}">
      <input type="hidden" name="index" value="{i}">
      <input type="number" name="new_index" value="{i + 1}" min="1" max="{n_st}"
             style="width:3.5em;padding:4px 6px;font-size:12px" title="Новый номер (1…{n_st})">
      <button type="submit" class="small ghost" title="Переместить на номер">OK</button>
    </form>
    <form method="POST" action="/radio/remove" style="display:inline;margin-left:6px">
      <input type="hidden" name="pid" value="{html.escape(pl.id)}">
      <input type="hidden" name="index" value="{i}">
      <button type="submit" class="small ghost">Удалить</button>
    </form>
  </td>
</tr>""")
            st_table = (
                "<table><tr><th>#</th><th>Станция</th><th>URL</th><th>Порядок</th></tr>"
                + "".join(st_rows) + "</table>"
                if st_rows
                else '<p class="muted">В плейлисте нет станций</p>'
            )
            stations_block = f"""
<div class="card">
  <h2>Станции: {html.escape(pl.title)}
    <span style="font-size:12px;background:var(--ok-bg);color:var(--text);padding:2px 8px;border-radius:6px;margin-left:8px">v3-num</span>
  </h2>
  <p class="muted"><code>{html.escape(pl.path)}</code>
     · <a href="/radio" style="color:var(--acc)">← все плейлисты</a></p>
  <p class="muted" style="font-size:13px">
    В DLNA станции видны как <code>1. Название</code>, <code>2. Название</code>…
    Меняйте порядок кнопками ↑ ↓ или укажите номер и нажмите OK.
    <strong>Двойной клик</strong> по названию или URL — редактирование.
  </p>
  {st_table}
</div>
<script>
(function () {{
  function el(tag, attrs, text) {{
    var n = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {{
      if (k === 'style') n.style.cssText = attrs[k];
      else n.setAttribute(k, attrs[k]);
    }});
    if (text != null) n.textContent = text;
    return n;
  }}
  function startEdit(cell, field) {{
    var tr = cell.closest('tr');
    if (!tr || cell.querySelector('form')) return;
    var pid = tr.getAttribute('data-pid') || '';
    var idx = tr.getAttribute('data-index') || '';
    var name = tr.getAttribute('data-name') || '';
    var url = tr.getAttribute('data-url') || '';
    var form = el('form', {{method: 'POST', action: '/radio/edit',
      style: 'display:flex;gap:6px;align-items:center;margin:0;width:100%'}});
    form.appendChild(el('input', {{type: 'hidden', name: 'pid', value: pid}}));
    form.appendChild(el('input', {{type: 'hidden', name: 'index', value: idx}}));
    form.appendChild(el('input', {{type: 'hidden',
      name: field === 'name' ? 'url' : 'name',
      value: field === 'name' ? url : name}}));
    var inp = el('input', {{
      name: field, value: field === 'name' ? name : url, required: 'required',
      style: 'flex:1;min-width:10em;font-size:12px;padding:4px 8px' +
        (field === 'url' ? ';font-family:monospace' : ';font-weight:600')
    }});
    form.appendChild(inp);
    form.appendChild(el('button', {{type: 'submit', class: 'small'}}, 'OK'));
    var cancel = el('button', {{type: 'button', class: 'small ghost'}}, '✕');
    cancel.addEventListener('click', function () {{ location.reload(); }});
    form.appendChild(cancel);
    cell.textContent = '';
    cell.appendChild(form);
    inp.focus();
    inp.select();
    inp.addEventListener('keydown', function (e) {{
      if (e.key === 'Escape') location.reload();
    }});
  }}
  document.querySelectorAll('td.st-name').forEach(function (td) {{
    td.addEventListener('dblclick', function () {{ startEdit(td, 'name'); }});
  }});
  document.querySelectorAll('td.st-url').forEach(function (td) {{
    td.addEventListener('dblclick', function () {{ startEdit(td, 'url'); }});
  }});
}})();
</script>
"""

    retries_n = int(getattr(radio, "proxy_retries", 5) or 0)
    retries_hint = (
        f"При таймауте или обрыве потока эмулятор переподключается к той же станции (до {retries_n} раз подряд), "
        "ресивер этого не замечает. Если все попытки провалены — поток завершается и ресивер сам "
        "переходит к следующему."
        if retries_n > 0 else
        "Повторов нет: при таймауте поток завершается, и ресивер сразу переходит к следующему."
    )
    pop = getattr(radio, "popular", None)
    pop_min = int(getattr(pop, "min_minutes", 15) or 15)
    pop_days = int(getattr(pop, "keep_days", 30) or 30)
    pop_n = pop.count() if pop is not None else 0
    pop_on = bool(getattr(radio, "popular_enabled", True))
    pop_chk = " checked" if pop_on else ""
    return _radio_tabs("fav") + f"""
<div class="card">
  <h2>Проксирование радио</h2>
  <p class="muted" style="font-size:13px;margin:0 0 4px">
    Радио всегда идёт через эмулятор: он сам открывает поток станции (https, редиректы, «ICY»-ответы)
    и пересылает его ресиверу. HLS (.m3u8) отдаётся обычным редиректом.
  </p>
  <form method="POST" action="/radio/proxy_retries" style="margin-top:14px">
    <input type="hidden" name="view_pid" value="{html.escape(view_pid or "")}">
    <label>Повторов при таймауте/обрыве потока (0 — не повторять)</label>
    <input name="proxy_retries" type="number" min="0" max="20" value="{retries_n}">
    <p class="muted" style="font-size:12px;margin-top:6px">{retries_hint}</p>
    <div class="row" style="margin-top:10px"><button type="submit">💾 Сохранить</button></div>
  </form>
</div>
<div class="card">
  <h2>Ваше популярное радио</h2>
  <p class="muted" style="font-size:13px;margin:0 0 8px">
    В разделе Radio есть папка «⭐ Ваше популярное радио» — станции, которые вы слушаете чаще всего
    (сверху самые частые за период). Время считается, пока устройство держит поток станции.
  </p>
  <form method="POST" action="/radio/popular_enable">
    <input type="hidden" name="view_pid" value="{html.escape(view_pid or "")}">
    <label style="display:flex;align-items:flex-start;gap:10px;color:var(--text);font-size:14px;margin:0 0 10px;cursor:pointer">
      <input type="checkbox" name="popular_enabled" value="1"{pop_chk}
             style="width:auto;margin-top:3px"
             onchange="this.form.submit()">
      <span>
        <strong>Включить «Ваше популярное радио»</strong>
        <span class="muted" style="display:block;font-size:13px;margin-top:4px">
          Учитывается время, пока ресивер держит поток станции.
        </span>
      </span>
    </label>
  </form>
  <form method="POST" action="/radio/popular">
    <input type="hidden" name="view_pid" value="{html.escape(view_pid or "")}">
    <label>Добавлять станцию, если слушаете подряд дольше (минут)</label>
    <input name="popular_min_minutes" type="number" min="1" max="1440" value="{pop_min}">
    <label>Убирать станцию, если её не включали дольше (дней)</label>
    <input name="popular_keep_days" type="number" min="1" max="365" value="{pop_days}">
    <p class="muted" style="font-size:12px;margin-top:6px">
      Частота считается за те же дни. Сейчас в списке станций: <b>{pop_n}</b>.
    </p>
    <div class="row" style="margin-top:10px"><button type="submit">💾 Сохранить</button></div>
  </form>
</div>
<div class="card">
  <h2>Добавить радиостанцию</h2>
  <p class="muted">Выберите M3U-файл, укажите название и ссылку. Ссылка сохраняется без изменений.</p>
  <form method="POST" action="/radio/add">
    <label>Плейлист (файл)</label>
    {select_html}
    <label>Название станции</label>
    <input name="name" placeholder="Например: Relax FM" required>
    <label>Ссылка на поток</label>
    <input name="url" placeholder="https://example.com/stream" required>
    <div class="row">
      <button type="submit">Добавить</button>
    </div>
  </form>
</div>
<div class="card">
  <h2>Создать новый плейлист</h2>
  <form method="POST" action="/radio/create">
    <label>Название</label>
    <input name="title" placeholder="Например: Jazz" required>
    <div class="row">
      <button type="submit" class="ghost">Создать .m3u</button>
    </div>
  </form>
</div>
{stations_block}
<div class="card">
  <h2>Радио M3U (файлы)</h2>
  <p class="muted">Папка: <code>{html.escape(str(folder))}</code>
     · нажмите на название, чтобы открыть станции</p>
  <form method="POST" action="/radio/reload" style="margin-bottom:12px">
    <button type="submit" class="ghost">Перечитать папку</button>
  </form>
  {pl_table}
</div>
"""


def _dmsearch_body(flash: str = "", q: str = "") -> str:
    dm = _STATE.get("drivemusic")
    tree = _STATE.get("tree")
    if not dm or not getattr(dm, "enabled", False):
        return '<div class="card"><p class="muted">DriveMusic выключен</p></div>'

    results_html = ""
    if q.strip():
        artists = []
        try:
            artists = dm.search_artists(q, limit=20)
        except Exception as e:
            log.warning("webui dm search_artists: %s", e)
        blocks = []
        for a in artists:
            sub = a.get("subtitle") or "исполнитель"
            slug = a.get("id") or ""
            name = a.get("name") or slug
            blocks.append(f"""
<div class="search-card">
  <div>
    <div class="name">👤 {html.escape(name)}</div>
    <div class="desc">{html.escape(sub)} · <code>/artist/{html.escape(slug)}.html</code></div>
  </div>
  <div class="actions">
    <form method="POST" action="/dmsearch/save" style="display:inline">
      <input type="hidden" name="type" value="artist">
      <input type="hidden" name="artist_id" value="{html.escape(slug)}">
      <input type="hidden" name="title" value="{html.escape(name)}">
      <input type="hidden" name="query" value="{html.escape(q)}">
      <button type="submit" class="small">+ В DLNA</button>
    </form>
  </div>
</div>""")
        if not blocks:
            blocks.append('<p class="muted">Артисты не найдены. Попробуйте другое написание (например the-beatles).</p>')
        results_html = (
            '<div style="margin-top:16px">'
            f'<p class="muted">Найдено артистов: {len(artists)}</p>'
            + "".join(blocks)
            + "</div>"
        )

    saved = tree.dm_saved_searches() if (tree and hasattr(tree, "dm_saved_searches")) else []
    saved_rows = []
    for s in saved:
        saved_rows.append(f"""
<div class="search-card">
  <div>
    <div class="name">👤 {html.escape(s['title'])}</div>
    <div class="desc">Артист{(' · запрос: ' + html.escape(s['query'])) if s.get('query') else ''}</div>
  </div>
  <div class="actions">
    <form method="POST" action="/dmsearch/remove" style="display:inline">
      <input type="hidden" name="sid" value="{html.escape(s['id'])}">
      <button type="submit" class="small ghost">Удалить</button>
    </form>
  </div>
</div>""")
    if not saved_rows:
        saved_block = '<p class="muted">Пока пусто — найдите артиста и нажмите «+ В DLNA»</p>'
    else:
        saved_block = "".join(saved_rows) + """
<form method="POST" action="/dmsearch/clear" style="margin-top:8px">
  <button type="submit" class="ghost small">Очистить все</button>
</form>"""

    flash_html = f'<div class="flash">{html.escape(flash)}</div>' if flash else ""

    return f"""
{flash_html}
<div class="card">
  <h2>Поиск DriveMusic</h2>
  <p class="muted">Ищет артистов (карточки) · без авторизации · ru.drivemusic.me</p>
  <form method="GET" action="/dmsearch" class="row" style="gap:8px;flex-wrap:wrap">
    <input type="text" name="q" value="{html.escape(q)}" placeholder="имя исполнителя, напр. The Beatles"
           style="flex:1;min-width:200px;padding:8px 12px;border-radius:8px;border:1px solid var(--line2);background:var(--bg2);color:var(--text)">
    <button type="submit">Искать</button>
  </form>
  {results_html}
</div>
<div class="card">
  <h2>В DLNA · Мои поиски</h2>
  <p class="muted">Появятся в ресивере: DriveMusic → 🔍 Мои поиски</p>
  {saved_block}
</div>
"""


_SITE_LABELS = {
    "deezer": "Deezer", "drivemusic": "DriveMusic", "yandex": "Яндекс.Музыка", "zvuk": "Звук",
    "kion": "КИОН Музыка", "zaycev": "Zaycev.net", "promodj": "PromoDJ", "akniga": "akniga.org",
}


def _fav_form(site: str, stype: str, id_field: str, ident: str, title: str, query: str) -> str:
    """Кнопка «⭐ В избранное» рядом с «+ В DLNA»."""
    e = html.escape
    return (
        '<form method="POST" action="/search/favorite" style="display:inline">'
        f'<input type="hidden" name="site" value="{e(site)}">'
        f'<input type="hidden" name="type" value="{e(stype)}">'
        f'<input type="hidden" name="{e(id_field)}" value="{e(str(ident))}">'
        f'<input type="hidden" name="title" value="{e(title)}">'
        f'<input type="hidden" name="query" value="{e(query)}">'
        '<button type="submit" class="small ghost">⭐ В избранное</button></form>'
    )


def _search_settings() -> dict:
    raw = (_cfg().get("search") or {})
    v = raw.get("persist", False)
    persist = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
    try:
        show = int(raw.get("history_show", 10))
    except (TypeError, ValueError):
        show = 10
    return {"persist": persist, "history_show": max(1, min(50, show))}


def _search_settings_card() -> str:
    st = _search_settings()
    chk = " checked" if st["persist"] else ""
    return f"""
<div class="card">
  <h2>Настройки истории поиска</h2>
  <form method="POST" action="/search/settings" style="margin:0">
    <label style="display:flex;gap:8px;align-items:center;margin:0 0 10px"><input type="checkbox" name="persist" value="1"{chk} style="width:auto">
      Сохранять результаты поиска («Мои поиски») после перезагрузки</label>
    <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end">
      <div><label>Показывать в истории поиска (1–50) результатов</label>
        <input type="number" name="history_show" min="1" max="50" value="{st['history_show']}" style="max-width:140px"></div>
      <button type="submit">Сохранить</button>
    </div>
    <p class="muted" style="font-size:12.5px;margin:8px 0 0">По умолчанию выключено: история живёт до перезапуска службы.
      Показываются последние добавленные записи (и в веб-панели, и на ресивере); хранится до 50 на площадку.
      «⭐ Избранное» сохраняется всегда, до 500 записей на каждую площадку.</p>
  </form>
</div>
"""


_OPEN_SITES = {
    "deezer": "Deezer", "drivemusic": "DriveMusic", "yandex": "Яндекс.Музыка", "zvuk": "Звук",
    "kion": "КИОН Музыка", "zaycev": "Zaycev.net", "promodj": "PromoDJ",
}


def _open_href(site: str, kind: str, ident: str, title: str, q: str) -> str:
    from urllib.parse import quote
    return (f"/search/open?site={quote(site)}&type={quote(kind)}&id={quote(str(ident))}"
            f"&title={quote(title)}&q={quote(q)}")


def _open_link(site: str, kind: str, ident: str, title: str, q: str) -> str:
    """Название карточки как ссылка «провалиться внутрь» (если у карточки есть id)."""
    if not ident:
        return html.escape(title)
    return (f'<a class="open-link" href="{html.escape(_open_href(site, kind, ident, title, q))}">'
            f'{html.escape(title)}</a>')


def _fmt_dur(sec) -> str:
    try:
        sec = int(sec or 0)
    except (TypeError, ValueError):
        return ""
    return f"{sec // 60}:{sec % 60:02d}" if sec > 0 else ""


_OPEN_PER_PAGE = 50
_ALL_TRACKS_CACHE: dict = {}


def _tracks_by_albums(site: str, cl, artist_id: str, albums: list, fetch, fallback=None) -> list:
    """Все треки исполнителя: собираем по релизам (параллельно), кэш на 10 минут."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    key = (site, artist_id)
    hit = _ALL_TRACKS_CACHE.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    out, seen = [], set()

    def one(al):
        try:
            return fetch(str(al.get("id")))
        except Exception:
            return []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for lst in ex.map(one, albums[:150]):
            for tr in lst or []:
                if tr.id not in seen:
                    seen.add(tr.id)
                    out.append(tr)
    if not out and fallback:
        try:
            out = fallback() or []
        except Exception:
            out = []
    _ALL_TRACKS_CACHE[key] = (time.time(), out)
    return out


def _group_albums_from_tracks(tracks: list, albums: list, by_name: bool = False) -> None:
    grp: dict = {}
    for tr in tracks:
        name = getattr(tr, "album", "") or ""
        aid = (getattr(tr, "release_id", "") or getattr(tr, "album_id", "") or "")
        key = name if by_name else aid
        if not key:
            continue
        g = grp.setdefault(key, {"id": "" if by_name else aid, "title": name or "—", "year": "", "nb": 0})
        g["nb"] += 1
    for g in grp.values():
        g["single"] = g["nb"] == 1
        albums.append(g)


def _search_open_body(site: str, kind: str, ident: str, title: str, q: str,
                      tab: str = "", page: int = 1, alb: str = "") -> str:
    """Содержимое найденного артиста / альбома: вкладки Альбомы · Синглы · Треки, пагинация."""
    from urllib.parse import quote as _q
    site = (site or "").lower()
    kind = (kind or "artist").lower()
    e = html.escape
    back = f"/search?site={e(site)}" + (f"&amp;q={e(_q(q))}" if q else "")
    cl = _STATE.get(site)
    if site not in _OPEN_SITES or cl is None:
        return (f'<div class="card"><p class="muted">Источник «{e(site)}» недоступен.</p>'
                f'<p><a class="btn ghost" href="{back}">← К результатам</a></p></div>')
    try:
        page = max(1, int(page or 1))
    except (TypeError, ValueError):
        page = 1

    albums: list = []      # [{id,title,year,nb_tracks,single}]
    tracks: list = []
    err = ""
    try:
        if kind == "album":
            tracks = cl.get_release_tracks(ident) if site == "zvuk" else cl.get_album_tracks(ident)
        elif site in ("deezer", "yandex", "kion", "zvuk"):
            raw = cl.get_artist_albums(ident, limit=300) or []
            for al in raw:
                rt = (al.get("record_type") or "").lower()
                nb = al.get("nb_tracks") or 0
                albums.append({"id": str(al.get("id") or ""), "title": al.get("title") or "—",
                               "cover": search_art.direct_url(al, "album"),
                               "year": (al.get("release_date") or al.get("year") or "")[:4], "nb": nb,
                               "single": rt == "single" or (rt not in ("ep", "album", "compilation") and nb == 1)})
            if site == "deezer":
                fetch, fb = cl.get_album_tracks, (lambda: cl.get_artist_top_tracks(ident, limit=100))
            elif site == "zvuk":
                fetch, fb = cl.get_release_tracks, (lambda: cl.get_artist_tracks(ident, limit=1000))
            else:
                fetch, fb = cl.get_album_tracks, (lambda: cl.get_artist_tracks(ident, limit=100))
            tracks = _tracks_by_albums(site, cl, ident, albums, fetch, fb)
            if not albums:       # API не отдал список релизов — собираем из треков
                _group_albums_from_tracks(tracks, albums)
            else:                # число треков и «сингл» уточняем по реальным трекам
                cnt: dict = {}
                for tr in tracks:
                    k = getattr(tr, "release_id", "") or getattr(tr, "album_id", "") or ""
                    if k:
                        cnt[k] = cnt.get(k, 0) + 1
                for a_ in albums:
                    if not a_["nb"] and cnt.get(a_["id"]):
                        a_["nb"] = cnt[a_["id"]]
                        a_["single"] = a_["single"] or a_["nb"] == 1
        elif site in ("drivemusic", "promodj", "zaycev"):
            if site == "promodj":
                tracks = cl.get_user_tracks(ident)
            elif site == "zaycev":
                _pc, _pp, chunks = cl.list_layout("artist", ident)
                for k in range(min(chunks or 0, 6)):
                    tracks.extend(cl.get_chunk("artist", ident, k))
            else:
                tracks = cl.get_artist_tracks(ident, limit=1000)
            # у этих сайтов нет отдельных релизов; если у треков указан альбом — группируем по названию
            _group_albums_from_tracks(tracks, albums, by_name=True)
    except Exception as ex:
        log.warning("search open %s/%s/%s: %s", site, kind, ident, ex)
        err = str(ex)

    _t = _STATE.get("tree")
    if kind == "artist" and not alb and tracks and site in ("deezer", "yandex", "kion", "zvuk") \
            and hasattr(_t, "set_page_artist_tracks"):
        _t.set_page_artist_tracks(site, ident, tracks)    # ▶ на треке продолжит играть именно этот список
    if alb:
        tracks = [t for t in tracks if (getattr(t, "album", "") or "") == alb]
        tab = "tracks"
    has_alb = kind == "artist" and bool(albums)
    full_albums = [a for a in albums if not a["single"]]
    singles = [a for a in albums if a["single"]]
    if kind == "album" or not has_alb or alb:
        tab = "tracks"
    elif tab not in ("albums", "singles", "tracks"):
        tab = "albums" if full_albums else ("singles" if singles else "tracks")

    id_field = "album_id" if kind == "album" else "artist_id"
    save = (
        '<form method="POST" action="/search/save" style="display:inline">'
        f'<input type="hidden" name="site" value="{e(site)}"><input type="hidden" name="type" value="{e(kind)}">'
        f'<input type="hidden" name="{id_field}" value="{e(ident)}"><input type="hidden" name="title" value="{e(title)}">'
        f'<input type="hidden" name="query" value="{e(q)}"><button type="submit" class="small">+ В DLNA</button></form> '
        + _fav_form(site, kind, id_field, ident, title, q)
    )

    def album_link(tr) -> str:
        name = getattr(tr, "album", "") or ""
        if not name:
            return ""
        aid = getattr(tr, "release_id", "") or getattr(tr, "album_id", "") or ""
        if aid and site in ("yandex", "kion", "zvuk"):
            return _open_link(site, "album", aid, name, q)
        return e(name)

    def track_btn(tr, art: str, tit: str) -> str:
        """«+ В DLNA» для отдельного трека."""
        if site not in ("drivemusic", "zaycev", "deezer", "yandex", "kion", "zvuk") or not getattr(tr, "id", ""):
            return ""
        full = f"{art} — {tit}" if art else tit
        ret = tab_href(tab, page, alb).replace("&amp;", "&")
        f = [("site", site), ("type", "track"), ("track_id", str(tr.id)), ("title", full), ("artist", art),
             ("duration", str(getattr(tr, "duration", 0) or 0)), ("query", q), ("ret", ret),
             ("page_url", getattr(tr, "page_url", "") or ""), ("album", getattr(tr, "album", "") or ""), ("name", tit),
             ("album_id", (ident if kind == "album" else (getattr(tr, "release_id", "") or getattr(tr, "album_id", "") or "")))]
        if kind == "artist" and not alb:      # ▶ на треке со страницы артиста: дальше играет список артиста, как на странице
            f += [("list_artist_id", ident), ("list_artist_title", title)]
        return ('<form method="POST" action="/search/save" style="display:inline;margin:0">'
                + "".join(f'<input type="hidden" name="{k}" value="{e(v)}">' for k, v in f)
                + '<button type="submit" class="small" title="Добавить трек в DLNA">+ В DLNA</button></form>')

    def track_rows(items, start: int) -> str:
        rows = []
        for i, tr in enumerate(items, start + 1):
            art = (getattr(tr, "artist", "") or "").strip()
            tit = (getattr(tr, "title", "") or "").strip() or str(getattr(tr, "id", ""))
            alb = album_link(tr)
            rows.append(
                f'<div class="ex-row"><span class="ex-num">{i}</span>'
                f'{search_art.tag("track", tr, tit, art)}<div class="ex-main"><b>{e(tit)}</b>'
                f'<div class="ex-sub">{e(art)}{(" · " + alb) if alb else ""}</div></div>'
                f'<span class="ex-dur">{_fmt_dur(getattr(tr, "duration", 0))}</span>'
                f'<div class="ex-acts">{track_btn(tr, art, tit)}</div></div>'
            )
        return "".join(rows)

    def album_rows(items) -> str:
        rows = []
        for al in items:
            full = f"{title} — {al['title']}"
            meta = " · ".join(x for x in (al.get("year") or "", f'{al["nb"]} треков' if al.get("nb") else "") if x)
            if al["id"]:
                name_html = _open_link(site, "album", al["id"], al["title"], q)
                btns = (
                    '<form method="POST" action="/search/save" style="display:inline">'
                    f'<input type="hidden" name="site" value="{e(site)}"><input type="hidden" name="type" value="album">'
                    f'<input type="hidden" name="album_id" value="{e(al["id"])}"><input type="hidden" name="title" value="{e(full)}">'
                    f'<input type="hidden" name="query" value="{e(q)}"><button type="submit" class="small">+ В DLNA</button></form> '
                    + _fav_form(site, "album", "album_id", al["id"], full, q))
            else:       # релиза в каталоге нет — просто показываем треки этого альбома
                name_html = f'<a class="open-link" href="{tab_href("tracks", 1, al["title"])}">{e(al["title"])}</a>'
                btns = ""
            rows.append(
                '<div class="search-card"><div style="min-width:0">'
                f'<div class="name">{search_art.tag("album", al, al["title"], title, "💿")}{name_html}</div>'
                f'<div class="desc">{e(meta)}</div></div><div class="actions">{btns}</div></div>'
            )
        return "".join(rows)

    def tab_href(t: str, pg: int = 1, alb_: str = "") -> str:
        return (f"/search/open?site={e(_q(site))}&amp;type={e(kind)}&amp;id={e(_q(ident))}"
                f"&amp;title={e(_q(title))}&amp;q={e(_q(q))}&amp;tab={t}&amp;page={pg}"
                + (f"&amp;alb={e(_q(alb_))}" if alb_ else "")
                + (f"&amp;alb={e(_q(alb))}" if alb and not alb_ else ""))

    parts = [
        '<div class="card">'
        f'<p style="margin:0 0 12px"><a class="btn ghost small" href="{back}">← К результатам</a></p>'
        f'<h2>{"💿 Альбом" if kind == "album" else "👤 Исполнитель"} · {e(_OPEN_SITES[site])}</h2>'
        f'<div style="font-size:20px;font-weight:700;letter-spacing:-.02em;margin-bottom:12px;overflow-wrap:anywhere">{e(title)}</div>'
        f'<div class="row" style="margin-top:0">{save}</div></div>'
    ]
    if err:
        parts.append(f'<div class="card"><p class="muted">Не удалось загрузить: {e(err)}</p></div>')

    body = ""
    if alb:
        body += (f'<p class="muted" style="margin:0 0 12px">Альбом: <b>{e(alb)}</b> · '
                 f'<a href="{tab_href("albums")}">все релизы</a></p>')
    if has_alb and not alb:
        tabs = [("albums", "Альбомы", len(full_albums)), ("singles", "Синглы", len(singles)), ("tracks", "Треки", len(tracks))]
        body += '<div class="oktabs" style="margin-bottom:14px">' + "".join(
            f'<a class="btn small {"" if t == tab else "ghost"}" href="{tab_href(t)}">{n} · {c}</a>' for t, n, c in tabs
        ) + '</div>'
    if tab == "albums":
        items, rows_fn = full_albums, album_rows
    elif tab == "singles":
        items, rows_fn = singles, album_rows
    else:
        items, rows_fn = tracks, None
    total = len(items)
    pages = max(1, (total + _OPEN_PER_PAGE - 1) // _OPEN_PER_PAGE)
    page = min(page, pages)
    chunk = items[(page - 1) * _OPEN_PER_PAGE: page * _OPEN_PER_PAGE]
    if chunk:
        body += rows_fn(chunk) if rows_fn else track_rows(chunk, (page - 1) * _OPEN_PER_PAGE)
    elif not err:
        body += '<p class="muted">Здесь ничего не нашлось.</p>'
    if pages > 1:
        prev = f'<a class="btn ghost small" href="{tab_href(tab, page - 1)}">← Стр. {page - 1}</a>' if page > 1 else "<span></span>"
        nxt = f'<a class="btn small" href="{tab_href(tab, page + 1)}">Стр. {page + 1} →</a>' if page < pages else "<span></span>"
        body += (f'<div class="row" style="margin-top:14px;justify-content:space-between">{prev}'
                 f'<span class="muted">Страница {page} из {pages} · всего {total}</span>{nxt}</div>')
    if body:
        parts.append(f'<div class="card">{body}</div>')
    return "".join(parts)


def _search_open_data(site: str, kind: str, ident: str, tab: str = "", page: int = 1, alb: str = "",
                      per_page: int = 0) -> dict:
    """Содержимое найденного артиста / альбома как данные (для приложения): те же вкладки Альбомы · Синглы · Треки
    и та же пагинация, что у страницы /search/open. Треки возвращаются объектами клиента площадки."""
    site = (site or "").lower()
    kind = (kind or "artist").lower()
    cl = _STATE.get(site)
    if site not in _OPEN_SITES or cl is None:
        return {"ok": False, "error": f"источник «{site}» недоступен"}
    per_page = int(per_page or _OPEN_PER_PAGE)
    try:
        page = max(1, int(page or 1))
    except (TypeError, ValueError):
        page = 1
    albums: list = []
    tracks: list = []
    err = ""
    try:
        if kind == "album":
            tracks = cl.get_release_tracks(ident) if site == "zvuk" else cl.get_album_tracks(ident)
        elif site in ("deezer", "yandex", "kion", "zvuk"):
            raw = cl.get_artist_albums(ident, limit=300) or []
            for al in raw:
                rt = (al.get("record_type") or "").lower()
                nb = al.get("nb_tracks") or 0
                albums.append({"id": str(al.get("id") or ""), "title": al.get("title") or "—",
                               "year": (al.get("release_date") or al.get("year") or "")[:4], "nb": nb,
                               "cover": al.get("cover") or "",
                               "single": rt == "single" or (rt not in ("ep", "album", "compilation") and nb == 1)})
            if site == "deezer":
                fetch, fb = cl.get_album_tracks, (lambda: cl.get_artist_top_tracks(ident, limit=100))
            elif site == "zvuk":
                fetch, fb = cl.get_release_tracks, (lambda: cl.get_artist_tracks(ident, limit=1000))
            else:
                fetch, fb = cl.get_album_tracks, (lambda: cl.get_artist_tracks(ident, limit=100))
            tracks = _tracks_by_albums(site, cl, ident, albums, fetch, fb)
            if not albums:
                _group_albums_from_tracks(tracks, albums)
            else:
                cnt: dict = {}
                for tr in tracks:
                    k = getattr(tr, "release_id", "") or getattr(tr, "album_id", "") or ""
                    if k:
                        cnt[k] = cnt.get(k, 0) + 1
                for a_ in albums:
                    if not a_["nb"] and cnt.get(a_["id"]):
                        a_["nb"] = cnt[a_["id"]]
                        a_["single"] = a_["single"] or a_["nb"] == 1
        elif site in ("drivemusic", "promodj", "zaycev"):
            if site == "promodj":
                tracks = cl.get_user_tracks(ident)
            elif site == "zaycev":
                _pc, _pp, chunks = cl.list_layout("artist", ident)
                for k in range(min(chunks or 0, 6)):
                    tracks.extend(cl.get_chunk("artist", ident, k))
            else:
                tracks = cl.get_artist_tracks(ident, limit=1000)
            _group_albums_from_tracks(tracks, albums, by_name=True)
    except Exception as ex:   # noqa: BLE001
        log.warning("app open %s/%s/%s: %s", site, kind, ident, ex)
        err = str(ex)

    _t = _STATE.get("tree")
    if kind == "artist" and not alb and tracks and site in ("deezer", "yandex", "kion", "zvuk") \
            and hasattr(_t, "set_page_artist_tracks"):
        _t.set_page_artist_tracks(site, ident, tracks)       # ▶ на треке продолжит играть именно этот список
    if alb:
        tracks = [t for t in tracks if (getattr(t, "album", "") or "") == alb]
        tab = "tracks"
    has_alb = kind == "artist" and bool(albums)
    full_albums = [a for a in albums if not a["single"]]
    singles = [a for a in albums if a["single"]]
    if kind == "album" or not has_alb or alb:
        tab = "tracks"
    elif tab not in ("albums", "singles", "tracks"):
        tab = "albums" if full_albums else ("singles" if singles else "tracks")
    items = full_albums if tab == "albums" else singles if tab == "singles" else tracks
    total = len(items)
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)
    chunk = items[(page - 1) * per_page: page * per_page]
    return {"ok": not (err and not items), "error": err, "kind": kind, "tab": tab, "page": page, "pages": pages,
            "total": total, "has_tabs": has_alb and not alb,
            "counts": {"albums": len(full_albums), "singles": len(singles), "tracks": len(tracks)},
            "albums": chunk if tab in ("albums", "singles") else [], "tracks": chunk if tab == "tracks" else []}


# смена площадки в выпадающем списке: блок «Сохранённые в DLNA» и подсказка обновляются сразу,
# без перезагрузки страницы и без запуска поиска (старые результаты другой площадки убираем)
_SEARCH_SITE_JS = r"""
(function(){
  var sel=document.querySelector('form[action="/search"] select[name="site"]');
  if(!sel)return;
  var seq=0;
  sel.addEventListener('change',function(){
    var my=++seq,site=sel.value;
    var wrap=document.getElementById('saved-wrap');
    if(wrap)wrap.style.opacity='.5';
    fetch('/search?site='+encodeURIComponent(site),{cache:'no-store'}).then(function(r){return r.text();}).then(function(t){
      if(my!==seq)return;
      var d=new DOMParser().parseFromString(t,'text/html');
      var nw=d.getElementById('saved-wrap'),nh=d.getElementById('search-hint');
      var h=document.getElementById('search-hint'),res=document.getElementById('search-results');
      if(nw&&wrap)wrap.innerHTML=nw.innerHTML;
      if(nh&&h)h.innerHTML=nh.innerHTML;
      if(res)res.innerHTML='';
      if(wrap)wrap.style.opacity='';
      try{history.replaceState(null,'','/search?site='+encodeURIComponent(site));}catch(e){}
    }).catch(function(){if(wrap)wrap.style.opacity='';});
  });
})();
"""


from . import search_art


def _search_body(flash: str = "", q: str = "", site: str = "deezer", page: int = 1) -> str:
    deezer = _STATE.get("deezer")
    dm = _STATE.get("drivemusic")
    ya = _STATE.get("yandex")
    zv = _STATE.get("zvuk")
    ki = _STATE.get("kion")
    ak = _STATE.get("akniga")
    pdj = _STATE.get("promodj")
    zy = _STATE.get("zaycev")
    tree = _STATE.get("tree")
    site = (site or "deezer").lower()
    if site not in ("deezer", "drivemusic", "yandex", "zvuk", "kion", "akniga", "promodj", "zaycev", "vtuner"):
        site = "deezer"
    try:
        page = max(1, int(page or 1))
    except (TypeError, ValueError):
        page = 1

    # availability
    dz_ok = bool(deezer and deezer.enabled)
    dm_ok = bool(dm and dm.enabled)
    ya_ok = bool(ya and ya.enabled)
    zv_ok = bool(zv and zv.enabled)
    kion_ok = bool(ki and (getattr(ki, 'enabled', False) or (getattr(ki, 'token', '') or '').strip()))
    ak_ok = bool(ak and ak.enabled)
    pdj_ok = bool(pdj and pdj.enabled)
    zy_ok = bool(zy and zy.enabled)

    def site_opt(val: str, label: str, ok: bool) -> str:
        sel = " selected" if site == val else ""
        dis = " disabled" if not ok else ""
        note = "" if ok else " (недоступен)"
        return f'<option value="{val}"{sel}{dis}>{label}{note}</option>'

    site_select = (
        '<label>Где искать</label>'
        '<select name="site" style="max-width:280px">'
        + site_opt("deezer", "Deezer", dz_ok)
        + site_opt("drivemusic", "DriveMusic", dm_ok)
        + site_opt("yandex", "Яндекс.Музыка", ya_ok)
        + site_opt("zvuk", "Звук", zv_ok)
        + site_opt("kion", "КИОН Музыка", kion_ok)
        + site_opt("akniga", "akniga.org (аудиокниги)", ak_ok)
        + site_opt("promodj", "PromoDJ", pdj_ok)
        + site_opt("zaycev", "Zaycev.net", zy_ok)
        + site_opt("vtuner", "vTuner (интернет-радио)", _STATE.get("radio") is not None)
        + "</select>"
    )
    if site == "vtuner":
        return _search_vtuner_body(site_select, q)

    results_html = ""
    if q.strip():
        blocks = []
        artists = []
        albums = []
        zy_tail: list = []   # Zaycev: треки и пагинация — после карточек артистов
        if site == "deezer" and dz_ok:
            try:
                artists = deezer.search_artists(q, limit=15) if hasattr(deezer, "search_artists") else []
            except Exception as e:
                log.warning("webui search artists: %s", e)
            try:
                albums = deezer.search_albums(q, limit=15) if hasattr(deezer, "search_albums") else []
            except Exception as e:
                log.warning("webui search albums: %s", e)
        elif site == "drivemusic" and dm_ok:
            try:
                artists = dm.search_artists(q, limit=20) if hasattr(dm, "search_artists") else []
            except Exception as e:
                log.warning("webui dm search_artists: %s", e)

        elif site == "kion" and kion_ok:
            try:
                artists = ki.search_artists(q, limit=15) or []
            except Exception as e:
                log.warning("webui kion search_artists: %s", e)
                artists = []
            try:
                albums = ki.search_albums(q, limit=15) or []
            except Exception as e:
                log.warning("webui kion search_albums: %s", e)
                albums = []
            try:
                _ktracks = ki.search_tracks(q, limit=20) or []
            except Exception as e:
                log.warning("webui kion search_tracks: %s", e)
                _ktracks = []
            # Порядок как на сайте: исполнители → треки → альбомы
            # артисты/альбомы рендерятся ниже общим циклом; треки — после артистов
            # помечаем, что треки нужно вставить после artists
            _STATE["_kion_pending_tracks"] = _ktracks

        elif site == "yandex" and ya_ok:
            try:
                artists = ya.search_artists(q, limit=15)
            except Exception as e:
                log.warning("webui ya search_artists: %s", e)
            try:
                albums = ya.search_albums(q, limit=15)
            except Exception as e:
                log.warning("webui ya search_albums: %s", e)
        elif site == "zvuk" and zv_ok:
            try:
                artists = zv.search_artists(q, limit=15)
            except Exception as e:
                log.warning("webui zv search_artists: %s", e)
            try:
                albums = zv.search_albums(q, limit=15)
            except Exception as e:
                log.warning("webui zv search_albums: %s", e)
        elif site == "akniga" and ak_ok:
            try:
                books = ak.search_books(q, limit=40, page=page)
            except Exception as e:
                log.warning("webui akniga search: %s", e)
                books = []
            for b in books:
                sub = b.author or "аудиокнига"
                blocks.append(f"""
<div class="search-card">
  <div>
    <div class="name">📖 {html.escape(b.title)}</div>
    <div class="desc">{html.escape(sub)}</div>
  </div>
  <div class="actions">
    <form method="POST" action="/search/save" style="display:inline">
      <input type="hidden" name="site" value="akniga">
      <input type="hidden" name="type" value="book">
      <input type="hidden" name="slug" value="{html.escape(b.slug)}">
      <input type="hidden" name="title" value="{html.escape(b.title)}">
      <input type="hidden" name="query" value="{html.escape(q)}">
      <button type="submit" class="small">+ В DLNA</button>
    </form>
    <form method="POST" action="/search/favorite" style="display:inline">
      <input type="hidden" name="site" value="akniga">
      <input type="hidden" name="type" value="book">
      <input type="hidden" name="slug" value="{html.escape(b.slug)}">
      <input type="hidden" name="title" value="{html.escape(b.title)}">
      <input type="hidden" name="query" value="{html.escape(q)}">
      <button type="submit" class="small ghost">⭐ В избранное</button>
    </form>
  </div>
</div>""")
            # Пагинация akniga.org: /search/books/pageN/?q=...
            if books or page > 1:
                q_enc = quote(q)
                prev_link = (
                    f'<a class="btn ghost small" href="/search?site=akniga&amp;q={html.escape(q_enc)}&amp;page={page - 1}">← Стр. {page - 1}</a>'
                    if page > 1 else ""
                )
                next_link = (
                    f'<a class="btn small" href="/search?site=akniga&amp;q={html.escape(q_enc)}&amp;page={page + 1}">Стр. {page + 1} →</a>'
                    if books else ""
                )
                blocks.append(
                    f'<div class="row" style="margin-top:12px;justify-content:space-between">'
                    f'{prev_link}'
                    f'<span class="muted">Страница {page}</span>'
                    f'{next_link}'
                    f'</div>'
                )
        elif site == "zaycev" and zy_ok:
            # Исполнители ищем здесь (через веб-поиск) и кладём в DLNA кнопкой «+ В DLNA».
            # Треки поиска ресивер находит сам: DLNA Search → Zaycev.net.
            if page == 1:
                try:
                    artists = zy.search_artists(q, limit=20) or []
                except Exception as e:
                    log.warning("webui zaycev search_artists: %s", e)
                    artists = []
            try:
                zy_tracks, zy_pages = zy.search_tracks_page(q, page=page, limit=20)
            except Exception as e:
                log.warning("webui zaycev search_tracks: %s", e)
                zy_tracks, zy_pages = [], 0
            for tr in zy_tracks:
                label = f"{tr.artist} — {tr.title}" if tr.artist else tr.title
                dur = f"{tr.duration // 60}:{tr.duration % 60:02d}" if tr.duration else ""
                zy_tail.append(
                    '<div class="search-card"><div>'
                    f'<div class="name">{search_art.tag("track", tr, tr.title, tr.artist)}{html.escape(label)}</div>'
                    f'<div class="desc">трек{(" · " + dur) if dur else ""} · id {html.escape(tr.id)}</div>'
                    '</div><div class="actions">'
                    '<span class="muted" style="font-size:12px">DLNA → Zaycev.net</span>'
                    '</div></div>'
                )
            if zy_tracks or page > 1:
                q_enc = quote(q)
                prev_link = (
                    f'<a class="btn ghost small" href="/search?site=zaycev&amp;q={html.escape(q_enc)}&amp;page={page - 1}">← Стр. {page - 1}</a>'
                    if page > 1 else ""
                )
                next_link = (
                    f'<a class="btn small" href="/search?site=zaycev&amp;q={html.escape(q_enc)}&amp;page={page + 1}">Стр. {page + 1} →</a>'
                    if zy_tracks and (zy_pages == 0 or page < zy_pages) else ""
                )
                zy_tail.append(
                    '<div class="row" style="margin-top:12px;justify-content:space-between">'
                    f'{prev_link}'
                    f'<span class="muted">Страница {page}{(" из " + str(zy_pages)) if zy_pages else ""}</span>'
                    f'{next_link}'
                    '</div>'
                )
        elif site == "promodj" and pdj_ok:
            # Люди (DJ) — mode=user + музыка mode=audio
            users = []
            try:
                users, users_total = pdj.search_users(q, page=page)
            except Exception as e:
                log.warning("webui promodj search_users: %s", e)
                users, users_total = [], 0
            try:
                tracks, total_pages = pdj.search(q, page=page)
            except Exception as e:
                log.warning("webui promodj search: %s", e)
                tracks, total_pages = [], 0
            for u in users:
                sub = (u.styles or "") + ((" · " + u.country) if u.country else "")
                sub = sub.strip(" ·") or "DJ / артист"
                blocks.append(f"""
<div class="search-card">
  <div>
    <div class="name">{search_art.tag("artist", u, u.name, icon="👤")}{_open_link("promodj", "artist", u.slug, u.name, q)}</div>
    <div class="desc">{html.escape(sub)} · @{html.escape(u.slug)}</div>
  </div>
  <div class="actions">
    <form method="POST" action="/search/save" style="display:inline">
      <input type="hidden" name="site" value="promodj">
      <input type="hidden" name="type" value="artist">
      <input type="hidden" name="artist_id" value="{html.escape(u.slug)}">
      <input type="hidden" name="title" value="{html.escape(u.name)}">
      <input type="hidden" name="query" value="{html.escape(q)}">
      <button type="submit" class="small">+ В DLNA</button>
    </form>
    {_fav_form("promodj", "artist", "artist_id", u.slug, u.name, q)}
  </div>
</div>""")
            for tr in tracks:
                sub = tr.artist or tr.styles or "PromoDJ"
                blocks.append(f"""
<div class="search-card">
  <div>
    <div class="name">{search_art.tag("track", tr, tr.title, tr.artist)}{html.escape(tr.title)}</div>
    <div class="desc">{html.escape(sub)}</div>
  </div>
  <div class="actions">
    <span class="muted" style="font-size:12px">DLNA → PromoDJ</span>
  </div>
</div>""")
            if users or tracks or page > 1:
                q_enc = quote(q)
                prev_link = (
                    f'<a class="btn ghost small" href="/search?site=promodj&amp;q={html.escape(q_enc)}&amp;page={page - 1}">← Стр. {page - 1}</a>'
                    if page > 1 else ""
                )
                next_link = (
                    f'<a class="btn small" href="/search?site=promodj&amp;q={html.escape(q_enc)}&amp;page={page + 1}">Стр. {page + 1} →</a>'
                    if (tracks or users) and (total_pages == 0 or page < max(total_pages, 1))
                    else ""
                )
                blocks.append(
                    f'<div class="row" style="margin-top:12px;justify-content:space-between">'
                    f'{prev_link}'
                    f'<span class="muted">Страница {page}'
                    f'{(" · треков ~" + str(total_pages * 10)) if total_pages else ""}'
                    f'{(" · людей " + str(users_total)) if users_total else ""}</span>'
                    f'{next_link}'
                    f'</div>'
                )
            # сохранённые
            saved = tree.pd_saved_searches() if (tree and hasattr(tree, "pd_saved_searches")) else []
            if saved:
                blocks.append('<h3 style="margin-top:18px">Сохранённые в DLNA · PromoDJ</h3>')
                for s in saved:
                    blocks.append(f"""
<div class="search-card">
  <div>
    <div class="name">👤 {html.escape(s.get("title") or s.get("slug") or "")}</div>
    <div class="desc">@{html.escape(s.get("slug") or s.get("id") or "")}</div>
  </div>
  <div class="actions">
    <form method="POST" action="/search/remove" style="display:inline">
      <input type="hidden" name="site" value="promodj">
      <input type="hidden" name="id" value="{html.escape(s.get("id") or s.get("slug") or "")}">
      <button type="submit" class="small ghost">Удалить</button>
    </form>
  </div>
</div>""")
        else:
            blocks.append(
                f'<p class="muted">Источник «{html.escape(site)}» недоступен. '
                "Проверьте настройки (ARL / токен) и перезапустите.</p>"
            )

        if site == "zaycev" and artists:
            blocks.append('<h3 style="margin-top:6px">Исполнители</h3>')
        for a in (artists or []):
            try:
                if not isinstance(a, dict):
                    continue
                aname = str(a.get("name") or a.get("title") or "")
                n = a.get("nb_album") or a.get("nb_tracks") or 0
                sub = (f"{n} треков" if site == "zaycev" else f"{n} альбомов/треков") if n else "исполнитель"
                blocks.append(
                    '<div class="search-card"><div>'
                    f'<div class="name">{search_art.tag("artist", a, aname, icon="👤")}{_open_link(site, "artist", str(a.get("id") or ""), aname, q)}</div>'
                    f'<div class="desc">{html.escape(str(sub))}</div>'
                    '</div><div class="actions">'
                    '<form method="POST" action="/search/save" style="display:inline">'
                    f'<input type="hidden" name="site" value="{html.escape(site)}">'
                    '<input type="hidden" name="type" value="artist">'
                    f'<input type="hidden" name="artist_id" value="{html.escape(str(a.get("id") or ""))}">'
                    f'<input type="hidden" name="title" value="{html.escape(aname)}">'
                    f'<input type="hidden" name="query" value="{html.escape(q)}">'
                    '<button type="submit" class="small">+ В DLNA</button>'
                    '</form> '
                    + _fav_form(site, "artist", "artist_id", str(a.get("id") or ""), aname, q)
                    + '</div></div>'
                )
            except Exception as e:
                log.warning("webui artist card: %s", e)
        if zy_tail:
            blocks.append('<h3 style="margin-top:18px">Треки</h3>')
        blocks.extend(zy_tail)
        # КИОН: треки после артистов, до альбомов
        for tr in (_STATE.pop("_kion_pending_tracks", None) or []):
            try:
                art = (getattr(tr, "artist", None) or "").strip()
                tit = (getattr(tr, "title", None) or "").strip() or str(getattr(tr, "id", ""))
                label = f"{art} — {tit}" if art else tit
                blocks.append(
                    '<div class="search-card"><div>'
                    f'<div class="name">{search_art.tag("track", tr, tit, art)}{html.escape(str(label))}</div>'
                    f'<div class="desc">трек · id {html.escape(str(getattr(tr, "id", "")))}</div>'
                    "</div></div>"
                )
            except Exception as e:
                log.warning("webui kion track card: %s", e)
        for al in (albums or []):
            try:
                if not isinstance(al, dict):
                    continue
                title = str(al.get("title") or "")
                artist = str(al.get("artist") or "")
                nb = al.get("nb_tracks") or 0
                full = f"{artist} — {title}" if artist else title
                year = str(al.get("year") or "")
                sub = f"{nb} треков" + (f" · {artist}" if artist else "") + (f" · {year}" if year else "")
                blocks.append(
                    '<div class="search-card"><div>'
                    f'<div class="name">{search_art.tag("album", al, title, artist, "💿")}{_open_link(site, "album", str(al.get("id") or ""), full, q)}</div>'
                    f'<div class="desc">{html.escape(sub)}</div>'
                    '</div><div class="actions">'
                    '<form method="POST" action="/search/save" style="display:inline">'
                    f'<input type="hidden" name="site" value="{html.escape(site)}">'
                    '<input type="hidden" name="type" value="album">'
                    f'<input type="hidden" name="album_id" value="{html.escape(str(al.get("id") or ""))}">'
                    f'<input type="hidden" name="title" value="{html.escape(full)}">'
                    f'<input type="hidden" name="query" value="{html.escape(q)}">'
                    '<button type="submit" class="small">+ В DLNA</button>'
                    '</form> '
                    + _fav_form(site, "album", "album_id", str(al.get("id") or ""), full, q)
                    + '</div></div>'
                )
            except Exception as e:
                log.warning("webui album card: %s", e)
        if not blocks and q.strip():
            reason = getattr(_STATE.get("zvuk"), "pause_message", "") if site == "zvuk" else ""
            blocks.append('<p class="muted">' + html.escape(reason or "Ничего не найдено.") + '</p>')
        if blocks:
            results_html = (
                '<div style="margin-top:16px">'
                f'<p class="muted">Найдено: {len(artists)} артистов'
                + (f", {len(albums)} альбомов" if albums or site not in ("drivemusic", "zaycev") else "")
                + (f", треки" if site == "kion" else "")
                + f" · источник: {html.escape(site)}</p>"
                + "".join(blocks)
                + "</div>"
            )

    # saved lists for current site
    if site == "deezer":
        saved = tree.saved_searches() if (tree and hasattr(tree, "saved_searches")) else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "Deezer → 🔍 Мои поиски"
    elif site == "drivemusic":
        saved = tree.dm_saved_searches() if (tree and hasattr(tree, "dm_saved_searches")) else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "DriveMusic → 🔍 Мои поиски"
    elif site == "akniga":
        saved = tree.ak_saved_books() if (tree and hasattr(tree, "ak_saved_books")) else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "akniga.org (аудиокниги) → 🔍 Мои книги / ⭐ Избранное"
    elif site == "kion":
        saved = tree.kion_saved_searches() if tree and hasattr(tree, "kion_saved_searches") else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "КИОН Музыка → 🔍 Мои поиски"
    elif site == "yandex":
        saved = tree.ya_saved_searches() if (tree and hasattr(tree, "ya_saved_searches")) else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "Яндекс.Музыка → 🔍 Мои поиски"
    elif site == "zvuk":
        saved = tree.zv_saved_searches() if (tree and hasattr(tree, "zv_saved_searches")) else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "Звук → 🔍 Мои поиски"
    elif site == "zaycev":
        saved = tree.zy_saved_searches() if (tree and hasattr(tree, "zy_saved_searches")) else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "Zaycev.net → 🔍 Мои поиски"
    else:
        saved = tree.ya_saved_searches() if (tree and hasattr(tree, "ya_saved_searches")) else []
        remove_action = "/search/remove"
        clear_action = "/search/clear"
        folder_hint = "Яндекс.Музыка → 🔍 Мои поиски"

    def _rows_for(items, remove_path, site_val, list_kind=""):
        rows = []
        for s in items:
            icon = {"book": "📖", "artist": "👤", "track": "🎵"}.get(s.get("type"), "💿")
            kind = {"book": "Книга", "artist": "Артист", "track": "Трек"}.get(s.get("type"), "Альбом")
            rows.append(f"""
<div class="search-card">
  <div>
    <div class="name">{icon} {html.escape(s.get('title') or '')}</div>
    <div class="desc">{kind}{(' · запрос: ' + html.escape(s.get('query') or '')) if s.get('query') else ''}</div>
  </div>
  <div class="actions">
    <form method="POST" action="{remove_path}" style="display:inline">
      <input type="hidden" name="site" value="{html.escape(site_val)}">
      <input type="hidden" name="sid" value="{html.escape(s.get('id') or '')}">
      {f'<input type="hidden" name="list" value="{html.escape(list_kind)}">' if list_kind else ''}
      <button type="submit" class="small ghost">Удалить</button>
    </form>
  </div>
</div>""")
        return rows

    if site == "akniga":
        saved_rows = _rows_for(saved, "/search/remove", "akniga", "saved")
        saved_html = (
            "".join(saved_rows)
            if saved_rows
            else '<p class="muted">Пока пусто. Найди книгу и нажми «+ В DLNA».</p>'
        )
        extra_cards = f"""
<div class="card">
  <h2>🔍 Мои книги · akniga.org</h2>
  <p class="muted">Появляются на ресивере в <strong>akniga.org (аудиокниги) → 🔍 Мои книги</strong> (до перезапуска).</p>
  {saved_html}
  {('<form method="POST" action="/search/clear" style="margin-top:12px"><input type="hidden" name="site" value="akniga"><input type="hidden" name="list" value="saved"><button type="submit" class="ghost">Очистить всё</button></form>') if saved else ''}
</div>
"""
        hint_text = (
            "Выбери сайт, найди книгу, нажми «+ В DLNA» (мои книги) или «⭐ В избранное» — "
            f"появится на ресивере в <strong>{html.escape(folder_hint)}</strong>."
        )
    else:
        saved_rows = _rows_for(saved, remove_action, site)
        if not saved_rows:
            saved_html = '<p class="muted">Пока пусто. Найди что-нибудь и нажми «+ В DLNA».</p>'
        else:
            saved_html = "".join(saved_rows)
        extra_cards = f"""
<div class="card">
  <h2>Сохранённые в DLNA · {html.escape({'deezer': 'Deezer', 'drivemusic': 'DriveMusic', 'yandex': 'Яндекс.Музыка', 'kion': 'КИОН Музыка', 'zvuk': 'Звук'}.get(site, site))}</h2>
  {saved_html}
  {('<form method="POST" action="' + clear_action + '" style="margin-top:12px"><input type="hidden" name="site" value="' + html.escape(site) + '"><button type="submit" class="ghost">Очистить всё</button></form>') if saved else ''}
</div>
"""
        hint_text = (
            f"Выбери сайт, найди артиста/альбом, нажми «+ В DLNA» — "
            f"появится на ресивере в <strong>{html.escape(folder_hint)}</strong>."
        )

    return f"""
<div class="card">
  <h2>🔍 Поиск</h2>
  <p class="muted" id="search-hint">{hint_text}</p>
  <form method="GET" action="/search">
    {site_select}
    <label>Что искать</label>
    <input name="q" value="{html.escape(q)}" autofocus
           placeholder="например: aikko, pink floyd, the prodigy">
    <div class="row">
      <button type="submit">Искать</button>
      <a class="btn ghost" href="/">Отмена</a>
    </div>
  </form>
  <div id="search-results">{results_html}</div>
</div>

<div id="saved-wrap">{extra_cards}</div>
{_search_settings_card()}
<script>{_SEARCH_SITE_JS}</script>
"""


_SVC_TITLES = {
    "deezer": "Deezer", "drivemusic": "DriveMusic", "akniga": "AKniga",
    "yandex": "Яндекс Музыка", "zvuk": "Звук", "kion": "KION",
    "promodj": "PromoDJ", "zaycev": "Zaycev.net", "files": "Файлы",
}


def _cur_settings() -> dict:
    cp = _cfg().get("current_playlists") or {}

    def _int(v, d, lo, hi):
        try:
            return max(lo, min(int(v), hi))
        except (TypeError, ValueError):
            return d

    return {
        "max_idle_days": _int(cp.get("max_idle_days"), 0, 0, 3650),
        "max_folders": _int(cp.get("max_folders"), 100, 1, 1000),
    }


def _ago(ts: float) -> str:
    if not ts:
        return "—"
    d = max(0.0, time.time() - ts)
    when = time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))
    if d < 3600:
        return f"{when} ({int(d // 60)} мин. назад)"
    if d < 86400:
        return f"{when} ({int(d // 3600)} ч. назад)"
    return f"{when} ({int(d // 86400)} дн. назад)"


def _current_body(open_svcs=None) -> str:
    """Вкладка «Текущие плейлисты». open_svcs — площадки, раскрытые после действия."""
    open_svcs = set(open_svcs or ())
    st = _cur_settings()
    tree = _STATE.get("tree")
    rows = []
    try:
        rows = tree.current_overview() if tree is not None else []
    except Exception as e:
        log.warning("current overview: %s", e)

    def _split_key(key: str):
        """'yandex.a1@192.168.1.64' -> ('yandex', 1, '192.168.1.64')"""
        svc, _, ip = key.partition("@")
        acc = 0
        m = re.match(r"^(.*)\.a(\d+)$", svc)
        if m:
            svc, acc = m.group(1), int(m.group(2))
        return svc, acc, ip

    # площадка -> ключ истории (аккаунт + устройство) -> папки
    by_svc: Dict[str, Dict[str, list]] = {}
    for r in rows:
        svc = _split_key(r["key"])[0]
        by_svc.setdefault(svc, {}).setdefault(r["key"], []).append(r)

    def _group_title(key: str) -> str:
        _svc, acc, ip = _split_key(key)
        parts = []
        if acc:
            parts.append(f"аккаунт {acc + 1}")
        if ip:
            parts.append(f"устройство {ip}")
        return " · ".join(parts) or "общий список"

    sections = []
    gi = 0
    for svc in sorted(by_svc, key=lambda x: _SVC_TITLES.get(x, x).lower()):
        keys = by_svc[svc]
        n_svc = sum(len(v) for v in keys.values())
        blocks = []
        for key in sorted(keys, key=lambda k: _group_title(k).lower()):
            items = sorted(keys[key], key=lambda r: -r["updated"])
            trs = []
            for r in items:
                val = html.escape(f'{r["key"]}|{r["id"]}', quote=True)
                pos = f'{r["start"] + 1}/{r["tracks"]}' if r["start"] > 0 else f'—/{r["tracks"]}'
                trs.append(
                    f'<tr><td style="width:28px"><input type="checkbox" name="del" value="{val}" '
                    f'class="cur-row g{gi}" style="width:auto"></td>'
                    f'<td>{html.escape(r["title"])}</td>'
                    f'<td style="text-align:right;white-space:nowrap">{r["tracks"]}</td>'
                    f'<td style="text-align:right;white-space:nowrap">{pos}</td>'
                    f'<td class="muted" style="white-space:nowrap">{_ago(r["updated"])}</td></tr>'
                )
            blocks.append(
                '<div style="margin:10px 0 14px">'
                '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px">'
                f'<b style="font-size:13px">{html.escape(_group_title(key))}</b>'
                f'<span class="muted" style="font-size:12px">плейлистов: {len(items)}</span>'
                '<label style="display:flex;align-items:center;gap:6px;margin:0;font-size:12px">'
                f'<input type="checkbox" class="cur-all" data-g="g{gi}" style="width:auto">'
                'выбрать все</label></div>'
                '<div style="overflow-x:auto"><table>'
                '<tr class="muted"><th></th><th style="text-align:left">Плейлист</th>'
                '<th style="text-align:right">Треков</th><th style="text-align:right">Позиция</th>'
                '<th style="text-align:left">Играл последний раз</th></tr>'
                + "".join(trs) + '</table></div></div>'
            )
            gi += 1
        is_open = " open" if svc in open_svcs else ""
        sections.append(
            f'<details class="svc"{is_open}>'
            f'<summary>{html.escape(_SVC_TITLES.get(svc, svc))}'
            f'<span class="muted" style="font-weight:400;font-size:13px;margin-left:8px">'
            f'— плейлистов: {n_svc}</span></summary>'
            f'<div style="padding:0 4px 4px 18px">{"".join(blocks)}</div></details>'
        )

    total = len(rows)
    undo_n = 0
    try:
        undo_n = tree.deleted_backup_count() if tree is not None else 0
    except Exception:
        undo_n = 0
    undo = ""
    if undo_n:
        undo = (
            '<form method="POST" action="/current/undo" style="margin:0 0 12px;padding:10px 12px;'
            'border:1px solid var(--line2);border-radius:8px;display:flex;align-items:center;gap:12px;'
            'flex-wrap:wrap">'
            f'<span style="font-size:13px">Последнее удаление: плейлистов — <b>{undo_n}</b>.</span>'
            '<button type="submit" class="ghost small">↩ Вернуть удалённые</button></form>'
        )

    manage = (
        undo
        + '<form method="POST" action="/current/delete" id="cur-form">'
        '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px">'
        f'<span class="muted" style="font-size:13px">Всего сохранено: <b>{total}</b>. '
        'Нажмите на площадку, чтобы увидеть её плейлисты.</span>'
        '<button type="submit" id="cur-del" class="small" disabled style="margin-left:auto">'
        '🗑 Удалить отмеченные</button></div>'
        + ("".join(sections) if sections else
           '<p class="muted" style="margin-top:14px">Пока пусто. Плейлист появляется здесь, '
           'когда вы включаете из него трек на устройстве.</p>')
        + '</form>'
        '<style>'
        'details.svc{border-top:1px solid var(--line)}'
        'details.svc>summary{cursor:pointer;padding:12px 4px;font-weight:600;list-style:none}'
        'details.svc>summary::-webkit-details-marker{display:none}'
        'details.svc>summary::before{content:"▸";display:inline-block;width:18px;color:var(--muted)}'
        'details.svc[open]>summary::before{content:"▾"}'
        '</style>'
        '<script>(function(){'
        'var btn=document.getElementById("cur-del"),form=document.getElementById("cur-form");'
        'function upd(){var n=form.querySelectorAll("input.cur-row:checked").length;'
        'btn.disabled=!n;btn.textContent="🗑 Удалить отмеченные"+(n?" ("+n+")":"");}'
        'document.querySelectorAll(".cur-all").forEach(function(cb){'
        'cb.addEventListener("change",function(){document.querySelectorAll("input."+cb.dataset.g)'
        '.forEach(function(x){x.checked=cb.checked;});upd();});});'
        'form.addEventListener("change",upd);'
        'form.addEventListener("submit",function(e){'
        'var n=form.querySelectorAll("input.cur-row:checked").length;'
        'if(!n||!confirm("Удалить отмеченные плейлисты: "+n+" шт.?")){e.preventDefault();}});'
        'upd();})();</script>'
    )

    return f"""
<div class="card">
  <h2>Что запоминать</h2>
  <p class="muted" style="font-size:12px;margin:0 0 8px">
    На устройстве папка «Недослушанное» — подборки, которые вы сохранили сами: когда играет трек,
    нажмите «💾 Дослушать» под шкалой перемотки в плеере (на ресивере это папка «💾 Сохранить, чтобы продолжить»). Автоматически ничего не сохраняется.
    Эмулятор подрезает прослушанное у себя, а устройству отдаёт список как он был при старте
    плейлиста — подрезанный вариант вы увидите, когда включите другой плейлист и вернётесь в этот.
  </p>
  <form method="POST" action="/current/save">
    <label>Сколько плейлистов помнить (для каждой площадки и устройства)</label>
    <input name="cur_max_folders" type="number" min="1" max="1000" value="{st['max_folders']}">
    <p class="muted" style="font-size:12px;margin-top:4px">
      Когда набирается больше, самые старые (по последнему воспроизведению) удаляются.
    </p>

    <label>Удалять неигравшие более (дней)</label>
    <input name="cur_idle_days" type="number" min="0" max="3650" value="{st['max_idle_days']}">
    <p class="muted" style="font-size:12px;margin-top:4px">
      <code>0</code> — не удалять автоматически. Очистка выполняется при сохранении и при запуске.
    </p>

    <div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap">
      <button type="submit">💾 Сохранить</button>
      <button type="submit" class="ghost" formaction="/current/prune" formnovalidate
              onclick="return confirm('Удалить плейлисты, не игравшие дольше указанного срока?')">
        🗑 Удалить сейчас по сроку</button>
    </div>
  </form>
</div>

<div class="card">
  <h2>Сохранённые плейлисты</h2>
  {manage}
</div>
"""


def _chk_simple(name: str, label: str, checked_attr: str, hint: str = "") -> str:
    h = (f'<span class="muted" style="font-size:12px;margin-left:6px">{html.escape(hint)}</span>'
         if hint else "")
    return (
        '<label style="display:flex;align-items:center;gap:8px;color:var(--text);'
        'font-size:14px;margin:12px 0 4px">'
        f'<input type="checkbox" name="{name}" value="1"{checked_attr} style="width:auto">'
        f'{html.escape(label)}{h}</label>'
    )



def _fav_rows(site: str, favs: list, remove_action: str) -> str:
    rows = []
    for s in favs:
        t = s.get("type")
        icon = "📖" if t == "book" else ("👤" if t == "artist" else ("📂" if t == "playlist" else "💿"))
        kind = {"book": "Книга", "artist": "Артист", "playlist": "Плейлист"}.get(t, "Альбом")
        rows.append(f"""
<div class="search-card">
  <div>
    <div class="name">{icon} {html.escape(s.get('title') or '')}</div>
    <div class="desc">{kind}{(' · запрос: ' + html.escape(s.get('query') or '')) if s.get('query') else ''}</div>
  </div>
  <div class="actions">
    <form method="POST" action="{remove_action}" style="display:inline">
      <input type="hidden" name="site" value="{html.escape(site)}">
      <input type="hidden" name="list" value="favorite">
      <input type="hidden" name="sid" value="{html.escape(s.get('id') or '')}">
      <button type="submit" class="small ghost">Удалить</button>
    </form>
  </div>
</div>""")
    return "".join(rows)


def _favorites_body(flash: str = "") -> str:
    tree = _STATE.get("tree")
    sections = []
    total = 0
    order = ("akniga", "deezer", "drivemusic", "yandex", "zvuk", "kion", "zaycev", "promodj")
    for site in order:
        if site == "akniga":
            favs = tree.ak_favorites() if (tree and hasattr(tree, "ak_favorites")) else []
        else:
            favs = tree.site_favorites(site) if (tree and hasattr(tree, "site_favorites")) else []
        total += len(favs)
        if not favs and site != "akniga":
            continue
        label = _SITE_LABELS.get(site, site)
        body = _fav_rows(site, favs, "/favorites/remove") if favs else (
            '<p class="muted">Пока пусто. Найдите книгу на вкладке '
            '<a href="/search?site=akniga" style="color:var(--text)">🔍 Поиск</a> и нажмите «⭐ В избранное».</p>')
        clear = (f'<form method="POST" action="/favorites/clear" style="margin-top:12px">'
                 f'<input type="hidden" name="site" value="{site}">'
                 f'<button type="submit" class="ghost">Очистить избранное · {html.escape(label)}</button></form>') if favs else ""
        file_note = "akniga_favorites.json" if site == "akniga" else "favorites_sites.json"
        sections.append(f"""
<div class="card">
  <h2>⭐ Избранное · {html.escape(label)}</h2>
  <p class="muted">
    Хранится в <code>{file_note}</code> и переживает рестарт.
    На ресивере: <strong>{html.escape(label)} → ⭐ Избранное</strong>.
    Занято: <strong>{len(favs)}</strong> / 500.
  </p>
  {body}
  {clear}
</div>""")
    intro = ""
    if total == 0:
        intro = ('<div class="card"><p class="muted" style="margin:0">Пока ничего нет. На вкладке '
                 '<a href="/search" style="color:var(--text)">🔍 Поиск</a> рядом с «+ В DLNA» есть кнопка «⭐ В избранное» '
                 '(до 500 записей на каждую площадку).</p></div>')
    return intro + "".join(sections)


def _logs_body() -> str:
    with _LOG_LOCK:
        n_in_buf = len(_LOG_BUFFER)
    with _LOG_COUNTER_LOCK:
        total = _LOG_COUNTER
    return f"""
<div class="card">
  <h2>Консоль сервера</h2>
  <p class="muted">
    Обновление — раз в секунду. В буфере: <span id="log-bufsize">{n_in_buf}</span> из 2000,
    всего записей: <span id="log-total">{total}</span>.
  </p>
  <div class="logs-toolbar">
    <button type="button" class="ghost small" id="log-pause">Пауза</button>
    <button type="button" class="ghost small" id="log-clear">Очистить</button>
    <button type="button" class="small" id="log-download">⬇ Скачать лог</button>
    <label style="display:flex;align-items:center;gap:6px;color:var(--muted);font-size:13px;margin:0">
      <input type="checkbox" id="log-autoscroll" checked style="width:auto">
      автоскролл
    </label>
    <span class="muted" id="log-status">загрузка…</span>
  </div>
  <div class="logs" id="logs"></div>
</div>
{_log_file_card()}
<script>
(function() {{
  const box = document.getElementById('logs');
  const status = document.getElementById('log-status');
  if (!box) return;
  let lastIdx = 0, autoScroll = true, paused = false;
  function esc(s) {{ return String(s).replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c])); }}
  function appendLine(l) {{
    const div = document.createElement('div');
    div.className = 'lvl-' + (l.lvl || 'INFO');
    const t = new Date((l.t || 0) * 1000);
    const ts = t.toTimeString().slice(0, 8);
    div.innerHTML = '<span class="ts">' + ts + '</span>' +
      '<span class="name">' + esc(l.n || '') + ':</span> ' + esc(l.m || '');
    box.appendChild(div);
  }}
  document.getElementById('log-clear').addEventListener('click', async () => {{
    try {{ await fetch('/logs/clear', {{ method: 'POST' }}); }} catch (e) {{}}
    box.innerHTML = ''; lastIdx = 0; status.textContent = 'очищено';
  }});
  document.getElementById('log-download').addEventListener('click', () => {{
    window.location.href = '/logs/download';
  }});
  document.getElementById('log-pause').addEventListener('click', (e) => {{
    paused = !paused;
    e.target.textContent = paused ? 'Продолжить' : 'Пауза';
    e.target.classList.toggle('ghost', !paused);
  }});
  document.getElementById('log-autoscroll').addEventListener('change', (e) => {{ autoScroll = e.target.checked; }});
  async function poll() {{
    if (!paused) {{
      try {{
        const r = await fetch('/logs/tail?from=' + lastIdx, {{ cache: 'no-store' }});
        const data = await r.json();
        if (data.bufsize !== undefined) {{
          const el = document.getElementById('log-bufsize'); if (el) el.textContent = data.bufsize;
        }}
        if (data.total !== undefined) {{
          const el = document.getElementById('log-total'); if (el) el.textContent = data.total;
        }}
        if (data.lines && data.lines.length) {{
          for (const l of data.lines) {{ appendLine(l); lastIdx = l.i; }}
          if (autoScroll) box.scrollTop = box.scrollHeight;
          status.textContent = 'последняя запись #' + lastIdx;
        }} else {{ status.textContent = 'последняя запись #' + lastIdx; }}
      }} catch (e) {{ status.textContent = 'ошибка: ' + e; }}
    }}
    setTimeout(poll, 1000);
  }}
  poll();
}})();
</script>
"""


# ============================================================
#  Onkyo / eISCP + Content browser
# ============================================================

_OK_CSS = """
<style>
.ok-head{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;margin:0 0 4px}
.ok-head .ttl{font-weight:600}
.okrow{display:grid;grid-template-columns:170px minmax(0,1fr);gap:8px 16px;align-items:center;padding:11px 0;border-top:1px solid var(--line)}
.okrow:first-of-type{border-top:0;padding-top:2px}
.okrow>.lbl{color:var(--muted);font-size:13px}
.okctl{display:flex;gap:8px;flex-wrap:wrap;align-items:center;min-width:0}
.okctl select{width:auto;flex:1 1 220px;max-width:420px}
.okctl input[type=number]{width:96px}
.okctl input[type=text]{flex:1 1 220px;width:auto;font-family:var(--mono);font-size:13px}
.okctl input[type=range]{flex:1 1 160px;width:auto;min-width:120px;padding:0;border:0;background:none;box-shadow:none;accent-color:var(--acc)}
.okval{min-width:76px;text-align:center;font-variant-numeric:tabular-nums;font-weight:600}
.okctl button,.okpad button,.oktabs button{padding:9px 14px;min-width:44px}
.seg{display:inline-flex;border:1px solid var(--line2);border-radius:10px;overflow:hidden}
.seg button{border:0;border-radius:0;background:transparent;color:var(--text);padding:8px 16px}
.seg button.on{background:var(--acc);color:var(--acc-fg)}
.oktabs{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 14px}
.oktabs button{background:transparent;color:var(--muted);border-color:var(--line2)}
.oktabs button.on{background:var(--acc);color:var(--acc-fg);border-color:var(--acc)}
.okpane{display:none}.okpane.on{display:block}
.okpad{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;max-width:360px;margin:0 0 12px}
.okpad button{background:var(--card2);color:var(--text);border-color:var(--line2);padding:13px 6px;font-weight:500}
.okpad button.acc{background:var(--acc);color:var(--acc-fg);border-color:var(--acc);font-weight:700}
.okpad button:active{transform:scale(.96)}
.okpad.five{grid-template-columns:repeat(5,minmax(0,1fr));max-width:420px}
.okpad.two{grid-template-columns:repeat(2,minmax(0,1fr));max-width:360px}
.okpad.four{grid-template-columns:repeat(4,minmax(0,1fr));max-width:420px}
.okzone{margin-top:6px;border-top:1px solid var(--line)}
.okzone h4{margin:12px 0 0;font-size:14px}
.oklog{width:100%}.oklog td{padding:6px 8px;font-family:var(--mono);font-size:12px;word-break:break-all}
.okmsg{min-height:1.3em;margin-top:10px}
pre.okout{margin:8px 0 0;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg2);font-size:12px;
  white-space:pre-wrap;word-break:break-all;max-height:200px;overflow:auto}
.okctl select{min-width:0}
.knobw{display:inline-flex;align-items:center;gap:12px}
.knob{position:relative;width:76px;height:76px;border-radius:50%;background:var(--card2);border:2px solid var(--line2);
  box-shadow:var(--shadow);cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;flex:none;outline:none}
.knob:focus-visible{border-color:var(--text)}
.knob:active{cursor:grabbing;border-color:var(--text)}
.knob i{position:absolute;left:50%;top:5px;width:8px;height:8px;margin-left:-4px;border-radius:50%;background:var(--acc)}   /* точка у края — не заезжает на цифры */
.knob::after{content:"";position:absolute;inset:14px;border-radius:50%;border:1px dashed var(--line2)}
.knobw[hidden],#vol-btns[hidden]{display:none}
.knobx{position:relative;display:inline-block;width:76px;height:76px}
.knobv{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;pointer-events:none;font-size:14px;letter-spacing:-.02em;font-weight:700;font-variant-numeric:tabular-nums}
@media (max-width:640px){
  .okrow{grid-template-columns:minmax(0,1fr);gap:6px}
  .okctl select{width:100%;max-width:100%;flex:1 1 100%;text-overflow:ellipsis}
  .okctl input[type=text]{flex:1 1 100%}
  .okctl input[type=range]{flex:1 1 100px;min-width:0}
  .okval{min-width:60px}
  .oktabs button{flex:1 1 auto}
}
</style>
"""

_OK_JS = r"""
<script>
(function () {
  var S = __INIT__;
  var touched = {};
  function $(id) { return document.getElementById(id); }
  function touch(k) { touched[k] = Date.now(); }
  function fresh(k) { return !(touched[k] && Date.now() - touched[k] < 2500); }
  function db(v) { return (v === null || v === undefined) ? '—' : ((v > 0 ? '+' : '') + (Math.round(v * 10) / 10) + ' дБ'); }
  function txt(id, v) { var e = $(id); if (e && e.textContent !== v) e.textContent = v; }
  function setSel(id, v) {
    var e = $(id); if (!e || v === null || v === undefined || !fresh(id) || document.activeElement === e) return;
    v = String(v).toUpperCase();
    for (var i = 0; i < e.options.length; i++) if (e.options[i].value === v) { e.selectedIndex = i; return; }
    var o = document.createElement('option'); o.value = v; o.textContent = v; e.appendChild(o); e.value = v;
  }
  function setRange(id, v) {
    var e = $(id); if (!e || v === null || v === undefined || !fresh(id) || document.activeElement === e) return;
    e.value = v;
  }
  function seg(id, v) {
    var e = $(id); if (!e) return;
    var b = e.querySelectorAll('button');
    for (var i = 0; i < b.length; i++) b[i].classList.toggle('on', v !== null && v !== undefined && (b[i].getAttribute('data-v') === (v ? '1' : '0')));
  }
  function fmtVol(v, u) {   /* MVL × единица шкалы = показание на дисплее ресивера (напр. 81 → 40.5) */
    if (v === null || v === undefined) return '—';
    var x = v * (u || 1);
    return ((u || 1) % 1 ? x.toFixed(1) : String(x));
  }
  function render(d) {
    if (!d) return;
    for (var k in d) S[k] = d[k];
    var s = S, a = s.audio || s.sound || {};
    var p = $('ok-power');
    if (p) { p.textContent = s.power === true ? 'ON' : (s.power === false ? 'STANDBY' : '?'); p.className = 'badge ' + (s.power === true ? 'ok' : 'off'); }
    txt('ok-vol', fmtVol(s.volume, s.vol_unit));
    txt('ok-mute', s.mute ? 'MUTE' : 'звук вкл.');
    txt('ok-in', s.input_name || '—');
    txt('ok-lm', s.listening_name || '—');
    txt('ok-play', s.playing || '—');
    txt('ok-vol2', fmtVol(s.volume, s.vol_unit));
    txt('ok-vol3', fmtVol(s.volume, s.vol_unit));
    seg('seg-mute', s.mute === null || s.mute === undefined ? null : !!s.mute);
    setSel('sel-input', s.input); fillLm(s); setSel('sel-dimmer', s.dimmer);
    txt('ok-sleep', s.sleep ? (s.sleep + ' мин') : 'выкл.');
    var sn = s.sound || {};
    ['bass', 'treble', 'dialog', 'vocal'].forEach(function (k) {
      txt('v-' + k, (sn[k] === null || sn[k] === undefined) ? '—' : (k === 'dialog' ? String(sn[k]) : ((sn[k] > 0 ? '+' : '') + sn[k] + ' дБ')));
      setRange('r-' + k, sn[k]);
    });
    ['center', 'sub1', 'sub2'].forEach(function (k) { txt('v-' + k, db(sn[k])); });
    seg('seg-optimizer', sn.optimizer); seg('seg-cec', sn.cec);
    setSel('sel-hdmi_out', sn.hdmi_out); setSel('sel-stereo_assign', sn.stereo_assign); setSel('sel-late_night', sn.late_night);
    ['2', '3'].forEach(function (n) {
      var z = (s.zones || {})[n], b = $('zone' + n);
      if (!b) return;
      b.hidden = !z;
      if (!z) return;
      txt('z' + n + '-pw', z.power === true ? 'ON' : (z.power === false ? 'OFF' : '?'));
      txt('z' + n + '-vol', z.volume === null || z.volume === undefined ? '—' : String(z.volume));
      txt('z' + n + '-mute', z.mute ? 'MUTE' : 'звук вкл.');
      setSel('sel-z' + n, z.input);
    });
    var sf = s.sniff;
    if (sf) {
      var t = $('sn-body');
      if (t) {
        var h = '';
        sf.items.forEach(function (it) { h += '<tr><td>' + it[2] + ' с</td><td>' + it[0].replace(/&/g, '&amp;').replace(/</g, '&lt;') + '</td><td>×' + it[1] + '</td></tr>'; });
        if (t.getAttribute('data-h') !== h) { t.innerHTML = h || '<tr><td colspan="3" class="muted">пока ничего не пришло</td></tr>'; t.setAttribute('data-h', h); }
      }
      txt('sn-state', sf.running ? ('слушаю… осталось ' + sf.left + ' с') : 'не слушаю');
    }
  }
  function msg(t) { var m = $('oc-msg'); if (m) m.textContent = t || ''; }
  function fillLm(s) {
    // список режимов прослушивания «обучается»: в нём только режимы, которые ресивер уже принял
    var e = $('sel-listen'); if (!e) return;
    var items = s.lm_learned || [];
    var sig = items.map(function (i) { return i.id; }).join('|');
    if (e.getAttribute('data-sig') !== sig) {
      var h = '<option value="" disabled>' + (items.length ? '— выберите режим —' : '— нажмите MOVIE / MUSIC / GAME / THX —') + '</option>';
      e.innerHTML = h + items.map(function (i) {
        var t = document.createElement('div'); t.textContent = i.text;
        return '<option value="' + i.id + '">' + t.innerHTML + '</option>';
      }).join('');
      e.setAttribute('data-sig', sig);
    }
    if (!fresh('sel-listen') || document.activeElement === e) return;
    var cur = s.listening ? String(s.listening).toUpperCase() : '';
    e.value = items.some(function (i) { return i.id === cur; }) ? cur : '';
  }
  var pending = 0;
  window.oc = function (cmd, arg, key) {
    if (key) touch(key);
    pending++;
    return fetch('/onkyo/cmd', {method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
      body: 'cmd=' + encodeURIComponent(cmd) + '&arg=' + encodeURIComponent(arg === undefined ? '' : arg) + '&ajax=1'})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        msg(d.ok ? '' : ('Ошибка: ' + (d.error || cmd)));
        if (d.state) render(d.state); else if (d.power !== undefined) render(d);
        setTimeout(live, 700);
        return d;
      })
      .catch(function (e) { msg('Нет связи: ' + e); })
      .then(function (d) { pending--; return d; });
  };
  window.ocSel = function (el, cmd) { touch(el.id); oc(cmd, el.value, el.id); };
  window.ocLmForget = function () {
    if (confirm('Очистить список режимов этого ресивера? Он заполнится заново по мере нажатия кнопок MOVIE / MUSIC / GAME / THX.')) oc('lm_forget');
  };
  window.ocRng = function (el, cmd) { touch(el.id); oc(cmd, el.value, el.id); };
  window.ocStep = function (key, cmd, delta, lo, hi) {
    var cur = (S.sound || {})[key];
    cur = (cur === null || cur === undefined || isNaN(cur)) ? lo : Number(cur);
    var n = Math.max(lo, Math.min(hi, cur + delta));
    if (n === cur && (S.sound || {})[key] !== null && (S.sound || {})[key] !== undefined) return;
    if (!S.sound) S.sound = {};
    S.sound[key] = n; txt('v-' + key, key === 'dialog' ? String(n) : ((n > 0 ? '+' : '') + n + ' дБ'));
    oc(cmd, n);
  };
  window.ocStatus = function () { msg('Опрашиваю ресивер…'); oc('status').then(function (d) { if (d && d.ok) { render(d); msg(''); } }); };
  window.okTab = function (n) {
    var bs = document.querySelectorAll('.oktabs button'), ps = document.querySelectorAll('.okpane');
    for (var i = 0; i < bs.length; i++) bs[i].classList.toggle('on', i === n);
    for (var j = 0; j < ps.length; j++) ps[j].classList.toggle('on', j === n);
    try { localStorage.setItem('ok-tab', String(n)); } catch (e) {}
  };
  window.cecTab = function (n) {
    for (var i = 0; i < 2; i++) {
      var p = $('cec-p' + i), bt = $('cec-b' + i);
      if (p) p.style.display = (i === n) ? '' : 'none';
      if (bt) bt.className = (i === n) ? '' : 'ghost';
    }
  };
  window.okRaw = function () {
    var v = ($('raw-in') || {}).value || '', o = $('raw-out');
    if (!v.trim()) return;
    if (o) o.textContent = '…';
    oc('rawx', v.trim()).then(function (d) { if (o && d) o.textContent = d.ok ? ('> ' + v.trim().toUpperCase() + '\n' + (d.replies && d.replies.length ? d.replies.join('\n') : '(ответа нет)')) : ('Ошибка: ' + d.error); });
  };
  function live() {
    if (document.hidden) return;
    fetch('/api/onkyo/live', {cache: 'no-store'}).then(function (r) { return r.json(); }).then(function (d) { if (d && d.ok) render(d); }).catch(function () {});
  }
  /* ---- громкость: кнопки −/+ или бесконечная крутилка ---- */
  (function () {
    var btns = $('vol-btns'), kw = $('vol-knobw'), knob = $('vol-knob'), mode = $('vol-mode');
    if (!knob || !mode) return;
    var STEP = 18, rot = 0, acc = 0, queue = 0, busy = false;   // 18° = один шаг громкости
    function show(k) {
      btns.hidden = k; kw.hidden = !k;
      mode.classList.toggle('ghost', !k);
      try { localStorage.setItem('ok-volknob', k ? '1' : '0'); } catch (e) {}
    }
    mode.onclick = function () { show(kw.hidden); };
    var saved = '0'; try { saved = localStorage.getItem('ok-volknob') || '0'; } catch (e) {}
    show(saved === '1');
    function pump() {
      if (busy || !queue) return;
      var c = queue > 0 ? 'vol_up' : 'vol_down';
      queue += queue > 0 ? -1 : 1; busy = true;
      Promise.resolve(oc(c)).then(function () { busy = false; pump(); }, function () { busy = false; pump(); });
    }
    function turn(deg) {
      rot += deg; acc += deg;
      knob.style.transform = 'rotate(' + rot + 'deg)';
      while (acc >= STEP) { acc -= STEP; queue++; }
      while (acc <= -STEP) { acc += STEP; queue--; }
      if (queue > 40) queue = 40; if (queue < -40) queue = -40;
      pump();
    }
    var last = null;
    function ang(e) { var r = knob.getBoundingClientRect(); return Math.atan2(e.clientY - (r.top + r.height / 2), e.clientX - (r.left + r.width / 2)) * 180 / Math.PI; }
    knob.addEventListener('pointerdown', function (e) { last = ang(e); try { knob.setPointerCapture(e.pointerId); } catch (x) {} e.preventDefault(); });
    knob.addEventListener('pointermove', function (e) {
      if (last === null) return;
      var a = ang(e), d = a - last;
      if (d > 180) d -= 360; if (d < -180) d += 360;     // переход через ±180° — без скачка
      last = a; turn(d);
    });
    function up() { last = null; }
    knob.addEventListener('pointerup', up); knob.addEventListener('pointercancel', up);
    knob.addEventListener('wheel', function (e) { e.preventDefault(); turn(e.deltaY < 0 ? STEP : -STEP); }, {passive: false});
    knob.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowUp' || e.key === 'ArrowRight') { e.preventDefault(); turn(STEP); }
      else if (e.key === 'ArrowDown' || e.key === 'ArrowLeft') { e.preventDefault(); turn(-STEP); }
    });
  })();
  render(S);
  live();
  setInterval(live, 2000);
  setInterval(function () { if (!document.hidden && !pending) oc('status'); }, 45000);
  var t0 = 0; try { t0 = parseInt(localStorage.getItem('ok-tab') || '0', 10) || 0; } catch (e) {}
  okTab(t0);
  setTimeout(function () { oc('status'); }, 300);
})();
</script>
"""


def _onkyo_body(flash: str = "") -> str:
    from . import onkyo as _onkyo
    from .onkyo_codes import DIMMER as _DIM, INPUTS as _INP, LISTENING as _LM, HDMI_OUT as _HDO, LATE_NIGHT as _LTN
    mgr = _onkyo.manager
    recs = mgr.receivers
    active = mgr.active
    init: dict = {}
    # Не дёргаем сеть при открытии страницы — только кэш; остальное страница дочитает сама (JS)
    if active and mgr.client() and mgr.client().state.last_update:
        init = dict(mgr._state_dict(mgr.client()))

    rows = []
    for r in recs:
        sel = " selected" if active and r.key() == active.key() else ""
        rows.append(
            f'<tr{sel}><td><strong>{html.escape(r.model or "?")}</strong></td>'
            f'<td class="muted">{html.escape(r.host)}:{r.port}</td>'
            f'<td class="muted">{html.escape(r.identifier or "")}</td>'
            f'<td><form method="POST" action="/onkyo/select" style="display:inline">'
            f'<input type="hidden" name="host" value="{html.escape(r.host)}">'
            f'<input type="hidden" name="port" value="{r.port}">'
            f'<button class="btn small" type="submit">Выбрать</button></form></td></tr>'
        )
    table = (
        '<table class="tbl"><thead><tr><th>Модель</th><th>Адрес</th><th>ID</th><th></th></tr></thead>'
        f'<tbody>{"".join(rows) if rows else "<tr><td colspan=4 class=muted>Ничего не найдено — нажмите «Обнаружить»</td></tr>"}</tbody></table>'
    )

    def opts(table_: dict, with_code: bool = True) -> str:
        return "".join(f'<option value="{k}">{html.escape(v)}{(" [" + k + "]") if with_code else ""}</option>'
                       for k, v in table_.items())

    def b(cmd: str, label: str, cls: str = "", arg: str = "") -> str:
        a = f",'{arg}'" if arg else ""
        c = f' class="{cls}"' if cls else ""
        return f'<button type="button"{c} onclick="oc(\'{cmd}\'{a})">{label}</button>'

    def k(key: str, label: str, cls: str = "") -> str:
        return b("key", label, cls, key).replace("oc('key','", "oc('key','")

    def o(key: str, label: str, cls: str = "") -> str:
        return b("osd", label, cls, key)

    def t(key: str, label: str, cls: str = "") -> str:
        return b("ctv", label, cls, key)

    def d(key: str, label: str, cls: str = "") -> str:
        return b("cdv", label, cls, key)

    def row(label: str, ctl: str) -> str:
        return f'<div class="okrow"><div class="lbl">{label}</div><div class="okctl">{ctl}</div></div>'

    def segm(sid: str, cmd: str) -> str:
        return (f'<span class="seg" id="seg-{sid}"><button type="button" data-v="0" onclick="oc(\'{cmd}\',0,\'seg-{sid}\')">Выкл</button>'
                f'<button type="button" data-v="1" onclick="oc(\'{cmd}\',1,\'seg-{sid}\')">Вкл</button></span>')

    def slider(label: str, key: str, cmd: str, lo: int, hi: int) -> str:
        return row(label, f'<input type="range" id="r-{key}" min="{lo}" max="{hi}" step="1" value="0" onchange="ocRng(this,\'{cmd}\')">'
                          f'<span class="okval" id="v-{key}">—</span>')

    def step(label: str, key: str, cmd: str, lo: int, hi: int) -> str:
        return row(label, f'<button type="button" onclick="ocStep(\'{key}\',\'{cmd}\',-1,{lo},{hi})">−</button>'
                          f'<span class="okval" id="v-{key}">—</span>'
                          f'<button type="button" onclick="ocStep(\'{key}\',\'{cmd}\',1,{lo},{hi})">+</button>')

    def tone(label: str, key: str, cmd: str) -> str:
        return row(label, f'{b(cmd + "_down", "−")}<span class="okval" id="v-{key}">—</span>{b(cmd + "_up", "+")}')

    def level(label: str, key: str) -> str:
        return row(label, f'{b("level_" + key + "_down", "−")}<span class="okval" id="v-{key}">—</span>{b("level_" + key + "_up", "+")}')

    def select(label: str, sid: str, cmd: str, table_: dict, code: bool = True) -> str:
        return row(label, f'<select id="sel-{sid}" onchange="ocSel(this,\'{cmd}\')">{opts(table_, code)}</select>')

    if active:
        head = (f'<div class="ok-head"><span class="ttl">{html.escape(active.model or active.host)}</span>'
                f'<span class="muted">{html.escape(active.host)}:{active.port}</span>'
                f'<span id="ok-power" class="badge">?</span></div>'
                '<div class="muted">Vol <b id="ok-vol">—</b> · <span id="ok-mute">—</span> · вход: <b id="ok-in">—</b> · '
                'режим: <b id="ok-lm">—</b> · <span id="ok-play">—</span></div>')
    else:
        head = '<p class="muted" style="margin:0">Ресивер не выбран — найдите его кнопкой «Обнаружить» ниже или введите IP.</p>'

    vol_row = row("Громкость",
                  '<span id="vol-btns" class="okctl" style="gap:8px">' + b("vol_down", "−")
                  + '<span class="okval" id="ok-vol2">—</span>' + b("vol_up", "+") + '</span>'
                  '<span id="vol-knobw" class="knobw" hidden>'
                  '<span class="knobx"><span class="knob" id="vol-knob" role="slider" aria-label="Громкость" tabindex="0"><i></i></span>'
                  '<span class="knobv" id="ok-vol3">—</span></span>'
                  '<span class="muted" style="font-size:12px">крутите — без ограничения</span></span>'
                  '<button type="button" class="ghost" id="vol-mode" title="Кнопки / крутилка" aria-label="Переключить кнопки и крутилку">🎛</button>')
    mute_row = row("Звук", '<span class="seg" id="seg-mute">'
                   '<button type="button" data-v="0" onclick="oc(\'unmute\',\'\',\'seg-mute\')">Звук</button>'
                   '<button type="button" data-v="1" onclick="oc(\'mute\',\'\',\'seg-mute\')">Mute</button></span>')
    status_row = row("Состояние", '<button type="button" class="ghost" onclick="ocStatus()">↻ Обновить статус</button>'
                     '<span class="muted">значения обновляются сами каждые 2 с</span>')

    main_card = f"""
<div class="card">
  <h2>Onkyo / Integra / Pioneer (eISCP)</h2>
  {head}
  <div style="margin-top:12px">
  {row("Питание", b("power_on", "Включить") + b("power_off", "Выключить", "ghost"))}
  {mute_row}
  {row("Воспроизведение", b("prev", "⏮") + b("play", "▶") + b("pause", "⏸") + b("stop", "⏹") + b("next", "⏭") + b("net", "Вход NET", "ghost"))}
  {status_row}
  </div>
  <div id="oc-msg" class="muted okmsg"></div>
</div>
"""

    pad_card = f"""
<div class="card">
  <h3 style="margin:0 0 12px">Пульт</h3>
  <div class="oktabs">
    <button type="button" onclick="okTab(0)">Ресивер · NET / USB</button>
    <button type="button" onclick="okTab(1)">Экранное меню (OSD)</button>
    <button type="button" onclick="okTab(2)">TV · BD/DVD (HDMI CEC)</button>
  </div>
  <div class="okpane">
    <p class="muted" style="margin:0 0 10px">Кнопки сетевого меню и плеера ресивера (вход NET / USB, Music Server). Нажатия уходят сразу.</p>
    <div class="okpad">
      {k("TOP", "TOP MENU")}{k("MENU", "MENU")}{k("DISPLAY", "DISPLAY")}
      {k("SETUP", "SETUP")}{k("UP", "▲")}{k("RETURN", "↩ RETURN")}
      {k("LEFT", "‹")}{k("SELECT", "ENTER", "acc")}{k("RIGHT", "›")}
      {k("MEMORY", "★ MEMORY")}{k("DOWN", "▼")}{o("QUICK", "QUICK MENU")}
    </div>
    <div class="okpad five">
      {k("TRDN", "⏮")}{k("REW", "⏪")}{k("PLAY", "▶", "acc")}{k("FF", "⏩")}{k("TRUP", "⏭")}
      {k("PAUSE", "⏸")}{k("STOP", "⏹")}{k("REPEAT", "🔁")}{k("RANDOM", "🔀")}{k("P/P", "▶/⏸")}
    </div>
  </div>
  <div class="okpane">
    <p class="muted" style="margin:0 0 10px">Меню настройки ресивера на экране телевизора.</p>
    <div class="okpad">
      {o("QUICK", "QUICK")}{o("UP", "▲")}{o("HOME", "HOME")}
      {o("LEFT", "‹")}{o("ENTER", "ENTER", "acc")}{o("RIGHT", "›")}
      {o("MENU", "SETUP")}{o("DOWN", "▼")}{o("EXIT", "↩ EXIT")}
    </div>
  </div>
  <div class="okpane">
    <p class="muted" style="margin:0 0 10px">Телевизор и BD/DVD-плеер управляются через <b>HDMI CEC</b>: ресивер пересылает им кнопки.
      Нужно, чтобы на ресивере был включён HDMI CEC (блок «Звук»), а на устройстве — CEC.</p>
    <div class="okctl" style="margin-bottom:10px">
      <button type="button" class="on" id="cec-b0" onclick="cecTab(0)">TV (HDMI CEC)</button>
      <button type="button" class="ghost" id="cec-b1" onclick="cecTab(1)">BD/DVD Player (HDMI CEC)</button>
    </div>
    <div id="cec-p0">
      <div class="okpad">
        {t("POWER", "POWER")}{t("INPUT", "INPUT")}{t("DISP", "DISP")}
        {t("GUIDE", "GUIDE")}{t("UP", "▲")}{t("SETUP", "SETUP")}
        {t("LEFT", "‹")}{t("ENTER", "OK", "acc")}{t("RIGHT", "›")}
        {t("PREV", "PREV")}{t("DOWN", "▼")}{t("RETURN", "↩")}
        {t("VLDN", "VOL −")}{t("MUTE", "MUTE")}{t("VLUP", "VOL +")}
        {t("CHDN", "CH −")}{t("CLEAR", "CLEAR")}{t("CHUP", "CH +")}
      </div>
      <div class="okpad">
        {t("1", "1")}{t("2", "2")}{t("3", "3")}{t("4", "4")}{t("5", "5")}{t("6", "6")}
        {t("7", "7")}{t("8", "8")}{t("9", "9")}{t("0", "0")}{t("PWRON", "Вкл")}{t("PWROFF", "Выкл")}
      </div>
      <div class="okpad">{t("A", "A")}{t("B", "B")}{t("C", "C")}{t("D", "D")}</div>
    </div>
    <div id="cec-p1" style="display:none">
      <div class="okpad">
        {d("POWER", "POWER")}{d("TOPMENU", "TOP MENU")}{d("MENU", "MENU")}
        {d("DISP", "DISP")}{d("UP", "▲")}{d("SETUP", "SETUP")}
        {d("LEFT", "‹")}{d("ENTER", "ENTER", "acc")}{d("RIGHT", "›")}
        {d("AUDIO", "AUDIO")}{d("DOWN", "▼")}{d("RETURN", "↩")}
      </div>
      <div class="okpad five">
        {d("SKIP.R", "⏮")}{d("REW", "⏪")}{d("PLAY", "▶", "acc")}{d("FF", "⏩")}{d("SKIP.F", "⏭")}
        {d("PAUSE", "⏸")}{d("STOP", "⏹")}{d("DISC.R", "DISC −")}{d("DISC.F", "DISC +")}{d("ANGLE", "ANGLE")}
      </div>
      <p class="muted" style="margin:0;font-size:12.5px">Набор кнопок BD/DVD восстановлен по строкам приложения Onkyo и на реальном
        ресивере не проверялся: если кнопка не срабатывает — скажите, какая.</p>
    </div>
  </div>
</div>
"""

    _SAM = {"FR": "Front", "SR": "Surround"}
    sound_card = f"""
<div class="card">
  <h3 style="margin:0 0 8px">Звук</h3>
  {tone("Bass", "bass", "tone_bass")}
  {tone("Treble", "treble", "tone_treble")}
  {step("Vocal / Dialog", "vocal", "vocal", 0, 5)}
  {step("Dialog Enhancement", "dialog", "dialog", 0, 5)}
  {level("Center", "center")}
  {level("Subwoofer 1", "sub1")}
  {level("Subwoofer 2", "sub2")}
  {row("Music Optimizer", segm("optimizer", "optimizer"))}
  {select("Late Night", "late_night", "late_night", _LTN, False)}
  {select("HDMI OUT", "hdmi_out", "hdmi_out", _HDO, False)}
  {row("HDMI CEC", segm("cec", "cec"))}
  <p class="muted" style="margin:10px 0 0;font-size:12.5px">«—» — ресивер не ответил (функции нет в модели или она недоступна на текущем входе).
    Dirac Live, Stereo Assign Mode, Bluetooth-ресивер, «Сеть в режиме ожидания» и имя устройства в открытой спецификации eISCP отсутствуют —
    их коды можно выяснить через «Диагностика → Слушать ресивер».</p>
</div>
"""

    def zone(n: str) -> str:
        return (f'<div class="okzone" id="zone{n}" hidden><h4>Зона {n} <span class="muted" style="font-weight:400">'
                f'<span id="z{n}-pw">?</span> · Vol <span id="z{n}-vol">—</span> · <span id="z{n}-mute">—</span></span></h4>'
                + row("Питание", b(f"z{n}_power_on", "Вкл") + b(f"z{n}_power_off", "Выкл", "ghost"))
                + row("Громкость", b(f"z{n}_vol_down", "−") + b(f"z{n}_vol_up", "+") + b(f"z{n}_mute_toggle", "Mute", "ghost"))
                + select("Источник", f"z{n}", f"z{n}_input", _INP) + '</div>')

    sleep_row = row("Сон (таймер)",
                    '<input type="number" id="sleep-in" min="0" max="90" value="0">'
                    '<span class="muted">мин, 0 — выкл.</span>'
                    '<button type="button" onclick="oc(\'sleep\',document.getElementById(\'sleep-in\').value)">Применить</button>'
                    '<span class="muted">сейчас: <b id="ok-sleep">—</b></span>')

    lm_block = (
        row("Режимы прослушивания",
            b("lm_group", "MOVIE", "", "movie") + b("lm_group", "MUSIC", "", "music")
            + b("lm_group", "GAME", "", "game") + b("lm_group", "THX", "", "thx"))
        + row("Список режимов",
              '<select id="sel-listen" onchange="ocSel(this,\'listen\')"></select>'
              '<button type="button" class="ghost" onclick="ocLmForget()" title="Очистить список этого ресивера">Сбросить</button>')
        + select("Stereo Assign Mode", "stereo_assign", "stereo_assign", _SAM, False)
        + '<div class="muted" style="font-size:12.5px;margin:-4px 0 6px">Как в приложении Onkyo: каждое нажатие кнопки переключает '
          'на следующий режим группы. Ресивер сам не сообщает, какие режимы ему доступны, поэтому список пуст, '
          'пока вы их не пролистаете: режим, который ресивер принял, запоминается (даже после перезапуска) и '
          'потом включается из списка сразу.</div>')

    ext_card = f"""
<div class="card">
  <h3 style="margin:0 0 8px">Расширенное управление</h3>
  {select("Источник", "input", "input", _INP)}
  {lm_block}
  {select("Яркость дисплея", "dimmer", "dimmer", _DIM, False)}
  {zone("2")}{zone("3")}
</div>
"""

    diag_card = """
<div class="card">
  <h3 style="margin:0 0 8px">Диагностика</h3>
  <div class="okrow"><div class="lbl">Слушать ресивер</div><div class="okctl">
    <button type="button" onclick="oc('sniff','60')">● Слушать 60 с</button>
    <button type="button" class="ghost" onclick="oc('sniff_stop')">Стоп</button>
    <span class="muted" id="sn-state">не слушаю</span></div></div>
  <p class="muted" style="margin:4px 0 8px;font-size:12.5px">Пока слушаете — меняйте нужную настройку в официальном приложении
    (Stereo Assign Mode, Bluetooth-ресивер, network standby…). Ниже появятся команды eISCP, которые ресивер разослал в ответ.</p>
  <table class="oklog"><tbody id="sn-body"><tr><td colspan="3" class="muted">пока ничего не пришло</td></tr></tbody></table>
  <div class="okrow" style="margin-top:10px"><div class="lbl">Команда eISCP</div><div class="okctl">
    <input type="text" id="raw-in" placeholder="например SLIQSTN или NTCUP" onkeydown="if(event.key==='Enter'){okRaw()}">
    <button type="button" onclick="okRaw()">Отправить</button></div></div>
  <pre class="okout" id="raw-out">—</pre>
</div>
"""

    found_card = f"""
<div class="card">
  <h3 style="margin:0 0 8px">Ресиверы в сети</h3>
  {table}
  <div class="row" style="margin-top:14px">
    <form method="POST" action="/onkyo/discover" style="display:inline"><button class="btn" type="submit">🔍 Обнаружить в сети</button></form>
  </div>
  <form method="POST" action="/onkyo/select" class="row" style="gap:10px;align-items:flex-end">
    <div style="flex:1 1 180px;max-width:220px;min-width:0"><label style="margin-top:0">IP вручную</label><input name="host" placeholder="192.168.1.10" required></div>
    <div style="flex:0 1 110px;min-width:0"><label style="margin-top:0">Порт</label><input name="port" type="number" value="60128"></div>
    <button class="btn" type="submit">Подключить</button>
  </form>
  <p class="muted" style="margin-top:10px">Discovery: UDP broadcast на порт 60128 (ECNQSTN). Управление: TCP 60128 (eISCP).</p>
</div>
"""

    import json as _json
    init_js = _json.dumps(init, ensure_ascii=False).replace("</", "<\\/")
    return (_OK_CSS + main_card + pad_card + sound_card + ext_card + diag_card + found_card
            + _OK_JS.replace("__INIT__", init_js))


_REQ = threading.local()     # раздел ресивера, открытый в текущем запросе: "onkyo" | "yamaha" | None
_APP_UA = "DlnaEmuApp"      # приложение для Android открывает страницы панели в WebView с этим маркером в User-Agent


def _flag(v, default: bool = False) -> bool:
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def _brand_on(brand: str) -> bool:
    """Включено ли управление этой маркой (remote_control.eiscp — Onkyo, .yamaha — Yamaha, .pioneer — старые Pioneer,
    .denon — Denon / Marantz)."""
    key = {"yamaha": "yamaha", "pioneer": "pioneer", "denon": "denon"}.get(brand, "eiscp")
    return _flag((_cfg().get("remote_control") or {}).get(key))


_BRANDS = ("onkyo", "yamaha", "pioneer", "denon")


def _rx_from_qs(qs: dict) -> Optional[str]:
    """?rx=<марка> — вкладка конкретного ресивера (плеер, кнопки ▶ каталогов, нижняя панель): запрос обслуживает
    именно он, а не «ресивер по умолчанию». Раздел в пути (/yamaha/…) приоритетнее."""
    rx = str((qs.get("rx") or [""])[0] or "").strip().lower()
    return rx if rx in _BRANDS and _brand_on(rx) else None


def _eiscp_enabled() -> bool:
    """Включено ли управление ресивером вообще (любая марка). По умолчанию выключено."""
    return any(_brand_on(b) for b in _BRANDS)


def _rx_brand() -> str:
    """Какой ресивер обслуживает текущий запрос: раздел из URL (/yamaha, /onkyo), иначе единственная
    включённая марка, а если включены обе — та, чей ресивер сейчас в сети (Onkyo приоритетнее)."""
    ov = getattr(_REQ, "brand", None)
    if ov in _BRANDS and _brand_on(ov):
        return ov
    on = [b for b in _BRANDS if _brand_on(b)]
    if len(on) == 1:
        return on[0]
    for b in on:
        m = sys.modules.get("dlna_emu." + b)
        try:
            if m is not None and m.manager.is_online():
                return b
        except Exception:
            pass
    return "onkyo"


def _rx_module(brand: str):
    if brand == "pioneer":
        from . import pioneer as _m
    elif brand == "denon":
        from . import denon as _m
    elif brand == "yamaha":
        from . import yamaha as _m
    else:
        from . import onkyo as _m
    return _m


def _rx():
    """Модуль управления ресивером текущей марки (у обоих есть .manager с одним и тем же интерфейсом)."""
    return _rx_module(_rx_brand())


def _rx_page(flash: str = "") -> bytes:
    """Страница ресивера текущей марки (после discover/select/cmd)."""
    if _rx_brand() == "pioneer":
        from .pioneer_page import pioneer_body
        return _page("Pioneer (старые модели)", pioneer_body(), flash=flash, active="pioneer")
    if _rx_brand() == "denon":
        from .denon_page import denon_body
        return _page("Denon / Marantz", denon_body(), flash=flash, active="denon")
    if _rx_brand() == "yamaha":
        from .yamaha_page import yamaha_body
        return _page("Yamaha / YXC", yamaha_body(), flash=flash, active="yamaha")
    return _page("Onkyo / eISCP", _onkyo_body(), flash=flash, active="onkyo")


def _sync_flag(suffix: str, brand: str = "") -> bool:
    """Опции каталога «sync» / «sync_wait» отдельно для каждой марки (eiscp_*, yamaha_*, denon_*). По умолчанию включены."""
    b = brand or _rx_brand()
    prefix = {"yamaha": "yamaha_", "denon": "denon_"}.get(b, "eiscp_")
    return _flag((_cfg().get("remote_control") or {}).get(prefix + suffix), True)


def _eiscp_sync_wait_enabled() -> bool:
    """«Ждать ресивер»: страница каталога открывается только после того, как ресивер открыл ту же папку."""
    return _sync_flag("sync_wait")


def _eiscp_sync_enabled() -> bool:
    """«Синхронизировать каталоги с ресивером»."""
    return _sync_flag("sync")


def _eiscp_disabled_card() -> str:
    return (
        '<div class="card"><p class="muted" style="margin:0">Управление ресивером выключено. '
        'Включите его в <a href="/settings" style="color:var(--text)">Настройки → Удалённое управление</a> '
        'и нажмите «Сохранить».</p></div>'
    )


def _pioneer_apply_cfg(mgr) -> None:
    """Мягкий предел громкости старых Pioneer (дБ) из remote_control.pioneer_max_db."""
    try:
        v = (_cfg().get("remote_control") or {}).get("pioneer_max_db")
        mgr.max_db = max(-60.0, min(12.0, float(v))) if v not in (None, "") else 0.0
    except (TypeError, ValueError):
        mgr.max_db = 0.0
    from .pioneer_codes import GENERATIONS
    g = str((_cfg().get("remote_control") or {}).get("pioneer_generation") or "all").upper()
    mgr.generation = g if g in GENERATIONS else "all"


def _denon_apply_cfg(mgr) -> None:
    """Мягкий предел громкости Denon / Marantz (дБ) из remote_control.denon_max_db (0 дБ = MV80, максимум +18)."""
    try:
        v = (_cfg().get("remote_control") or {}).get("denon_max_db")
        mgr.max_db = max(-60.0, min(18.0, float(v))) if v not in (None, "") else 0.0
    except (TypeError, ValueError):
        mgr.max_db = 0.0


def _onkyo_apply_cfg() -> None:
    """Шаг громкости Onkyo из remote_control.eiscp_volume_step (по умолчанию 0,5)."""
    try:
        from . import onkyo as _ok_mod
        _rc = _cfg().get("remote_control") or {}
        _ok_mod.set_vol_step(_rc.get("eiscp_volume_step") or 0.5)
        _ok_mod.set_vol_unit(_rc.get("eiscp_volume_unit") or "auto")
    except Exception:   # noqa: BLE001
        log.debug("onkyo vol step", exc_info=True)


def _apply_remote_control() -> None:
    """Применить настройки без перезапуска: для каждой включённой марки запустить поиск ресивера,
    для выключенной (если уже запускалась) — остановить и закрыть соединение."""
    _onkyo_apply_cfg()
    for name in _BRANDS:
        on = _brand_on(name)
        if not on and "dlna_emu." + name not in sys.modules:
            continue                             # эту марку не запускали — останавливать нечего
        try:
            mgr = _rx_module(name).manager
        except Exception as e:
            log.warning("remote_control %s: %s", name, e)
            continue
        if on:
            _start_input_stats()
            mgr.announce_ip = _STATE.get("announce_ip") or ""
            if name == "pioneer":
                _pioneer_apply_cfg(mgr)
            elif name == "denon":
                _denon_apply_cfg(mgr)
            t = getattr(mgr, "_auto_thread", None)
            if t is not None and t.is_alive() and mgr._auto_stop.is_set():
                t.join(6.0)                      # предыдущий поток ещё завершается
            mgr.start_auto(interval=45.0)
        else:
            mgr.stop_auto()
            c = getattr(mgr, "_client", None)
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass


def _dedupe_title(d: dict) -> dict:
    """«Группа — Трек» в title при заполненном artist → оставить только трек (иначе группа выводится дважды)."""
    try:
        a, t = (d.get("artist") or "").strip(), (d.get("title") or "").strip()
        if a:
            m = re.match(re.escape(a) + r"\s+[—–-]\s+(.+)$", t, re.I)
            if m:
                d = dict(d, title=m.group(1))
    except Exception:   # noqa: BLE001
        pass
    return d


def _apply_input_state(d: dict) -> dict:
    """Ресивер в режиме ожидания или выбран не сетевой вход (TV, CD, HDMI …): метаданных трека нет,
    а то, что ещё лежит в кэше (название/обложка прошлого трека), показывать нельзя — показываем вход."""
    try:
        if not d or not d.get("online") or d.get("busy"):
            return d
        if d.get("power") is False:
            label = "Ресивер выключен"
        elif d.get("net_input") is False:
            label = d.get("source") or d.get("input") or "Внешний вход"
        else:
            return d
        d.update({
            "title": label, "artist": "", "album": "", "cover": "", "quality": "",
            "playing": None, "stream": True, "pos": None, "dur": None,
            "repeat": None, "shuffle": None, "other_input": True,
        })
        d.pop("cover_src", None)
        d.pop("cover_why", None)
    except Exception:
        log.debug("apply input state", exc_info=True)
    return d


def _rx_input_snapshot(name: str):
    """(host, power, код входа, название входа, сетевой ли вход) по кэшу соединения; без запросов к ресиверу
    (кроме Yamaha, у которой состояние читается по HTTP). None — ресивер не выбран / не в сети."""
    mod = sys.modules.get("dlna_emu." + name)
    mgr = getattr(mod, "manager", None) if mod is not None else None
    if mgr is None or not getattr(mgr, "active", None) or not mgr.is_online():
        return None
    c = mgr.client()
    if c is None:
        return None
    host = mgr.active.host
    if name == "yamaha":
        try:
            c.status()
        except Exception:
            pass
        st = c.state
        code = str(st.input or "")
        nm = next((i.get("text") for i in (st.inputs or []) if i.get("id") == code), "") or code
        return host, st.power, code, nm, (code.lower() in mod._NETUSB_INPUTS) if code else None
    if name == "onkyo":
        from .onkyo_codes import NET_META_INPUTS, input_name
        code = str(c.state.input or "").upper()
        return host, c.state.power, code, input_name(code), (code in NET_META_INPUTS) if code else None
    d = mgr._state_dict(c)
    code = str(d.get("input") or "")
    if name == "denon":
        from .denon_codes import NET_INPUT_NAMES
        net = (code.upper() in NET_INPUT_NAMES) if code else None
    else:
        from .pioneer_codes import NET_INPUT_CODES
        net = (code in NET_INPUT_CODES) if code else None
    return host, d.get("power"), code, d.get("input_name") or code, net


_INPUT_STATS_STARTED = False
INPUT_STATS_SEC = 10.0


def _input_stats_loop() -> None:
    """Статистика: пока ресивер включён и выбран не сетевой вход (TV, CD, …), копим время этого входа."""
    while True:
        time.sleep(INPUT_STATS_SEC)
        try:
            from . import stats as _stats
            S = _stats.get_stats()
            if S is None:
                continue
            for name in _BRANDS:
                if not _brand_on(name):
                    continue
                snap = None
                try:
                    snap = _rx_input_snapshot(name)
                except Exception:
                    log.debug("input stats %s", name, exc_info=True)
                if snap is None:
                    mod = sys.modules.get("dlna_emu." + name)
                    mgr = getattr(mod, "manager", None) if mod is not None else None
                    act = getattr(mgr, "active", None)
                    if act is not None:
                        S.input_idle(act.host)       # ресивер пропал из сети — сессию закрываем
                    continue
                host, power, code, nm, net = snap
                if power is True and net is False and code:
                    S.input_tick(host, code, nm)
                else:
                    S.input_idle(host)
        except Exception:
            log.debug("input stats loop", exc_info=True)


def _start_input_stats() -> None:
    global _INPUT_STATS_STARTED
    if _INPUT_STATS_STARTED:
        return
    _INPUT_STATS_STARTED = True
    threading.Thread(target=_input_stats_loop, name="input-stats", daemon=True).start()


def _receiver_online() -> bool:
    if not _eiscp_enabled():
        return False
    try:
        _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
        return bool(_onkyo.manager.is_online())
    except Exception:
        return False


# Реальная иерархия каталога, по которой пользователь ходит в веб-панели:
# child_id -> (parent_id, название, номер среди соседей). Нужна, чтобы найти трек
# на ресивере тем же путём (Яндекс → Каталог → Плейлист → трек), а не угадывать по id.
_BROWSE_TREE: Dict[str, tuple] = {}
_BROWSE_LOCK = threading.Lock()
_PLAY_LOCK = threading.Lock()
_BROWSE_PAGE = 120

_DIDL_NS = {
    "d": "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def _parse_didl(xml: str) -> list:
    """DIDL-Lite → [(kind, id, parentID, title, res_url)] (сущности XML уже раскодированы)."""
    import xml.etree.ElementTree as ET
    out = []
    root = ET.fromstring(xml)
    for el in root:
        kind = el.tag.rsplit("}", 1)[-1]
        if kind not in ("container", "item"):
            continue
        out.append((
            kind, el.get("id") or "", el.get("parentID") or "",
            (el.findtext("dc:title", "", _DIDL_NS) or "").strip(),
            (el.findtext("d:res", "", _DIDL_NS) or "").strip(),
        ))
    return out



def _didl_arts(xml: str) -> Dict[str, str]:
    """DIDL-Lite → {id: albumArtURI} для строк, у которых обложка есть."""
    import xml.etree.ElementTree as ET
    out: Dict[str, str] = {}
    try:
        root = ET.fromstring(xml or "<x/>")
    except ET.ParseError:
        return out
    for el in root:
        art = ""
        for ch in el:
            if ch.tag.rsplit("}", 1)[-1] == "albumArtURI":
                art = (ch.text or "").strip()
                break
        if art and el.get("id"):
            out[el.get("id")] = art
    return out


def _trail_from_parent(parent: str, title: str = "", idx=None):
    """Восстановить trail для play, если _BROWSE_TREE не знает путь.

    files:/tmp/mnt/.../EDM/Album  →  Локальные файлы / EDM / Album
    radio:xxx                     →  Radio / …
    zvuk:current:…                →  Звук / Последние плейлисты / Недослушанное / …
    yandex:current:…              →  Яндекс.Музыка / Последние плейлисты / Недослушанное / …
    """
    parent = (parent or "").strip()
    trail = []
    if parent.startswith("files:") or parent == "files":
        from urllib.parse import unquote as _uq
        rel = _uq(parent[6:]) if parent.startswith("files:") else ""      # id папки — URL-кодированный абсолютный путь
        trail = [{"title": "Локальные файлы", "index": None}]
        files_ = getattr(_STATE.get("tree"), "files", None)
        roots_ = [os.path.normpath(str(r)) for r in (getattr(files_, "roots", None) or [])]
        rel_n = os.path.normpath(rel) if rel else ""
        root_ = next((r for r in sorted(roots_, key=len, reverse=True) if rel_n == r or rel_n.startswith(r + os.sep)), "")
        if root_:
            # один корень в каталоге «сворачивается» (его содержимое лежит прямо в «Локальные файлы»), несколько — каждый виден папкой
            if len(roots_) > 1:
                trail.append({"title": os.path.basename(root_) or root_, "index": None})
            parts = [x for x in os.path.relpath(rel_n, root_).split(os.sep) if x and x != "."]
        else:
            parts = [x for x in rel_n.replace("\\", "/").split("/") if x]
        for pth in parts:
            trail.append({"title": pth, "index": None})
        return trail
    if parent.startswith("radio:") or parent == "radio":
        trail = [{"title": "Radio", "index": None}]
        rest = parent[6:] if parent.startswith("radio:") else ""
        if rest == "__popular__":
            trail.append({"title": "Ваше популярное радио", "index": None})
        elif rest == "_vtuner":
            trail.append({"title": "vTuner", "index": None})
            trail.append({"title": "Недавние", "index": None})
        elif rest:
            # radio-edm or radio:radio-edm
            name = rest.split(":")[-1].replace("-", " ")
            trail.append({"title": "Избранное", "index": None})
            trail.append({"title": name, "index": None})
        return trail
    if parent.startswith("zvuk:"):
        trail = [{"title": "Звук", "index": None}]
        rest = parent[5:]
        if rest.startswith("current"):
            trail.append({"title": "🕘 Последние плейлисты", "index": None})
            trail.append({"title": "Недослушанное", "index": None})
            # folder id after current:
            bits = rest.split(":", 1)
            if len(bits) > 1 and bits[1]:
                # Клубная_музыка_zvuk_tr_… → readable-ish
                folder = bits[1].replace("_", " ")
                folder = folder.split(" zvuk tr ")[0].split(" zvuk ")[0]
                folder = " ".join(folder.split()[:5]).strip()
                if folder:
                    trail.append({"title": folder, "index": None})
        return trail
    if parent.startswith("yandex:"):
        trail = [{"title": "Яндекс", "index": None}]
        rest = parent[7:]
        if rest.startswith("current"):
            trail.append({"title": "🕘 Последние плейлисты", "index": None})
            trail.append({"title": "Недослушанное", "index": None})
            bits = rest.split(":", 1)
            if len(bits) > 1 and bits[1]:
                folder = bits[1].replace("_", " ")
                folder = folder.split(" yandex tr ")[0].split(" yandex ")[0]
                folder = " ".join(folder.split()[:5]).strip()
                if folder:
                    trail.append({"title": folder, "index": None})
        return trail
    if parent.startswith("localpl:") or parent == "localpl":
        # USB playlists: Локальные плейлисты → <имя плейлиста>
        trail = [{"title": "Локальные плейлисты", "index": None}]
        rest = parent[8:] if parent.startswith("localpl:") else ""
        if rest:
            # music-rusrock-tilt_a93e9c26 → music-rusrock-tilt (id hash)
            name = rest.rsplit("_", 1)[0] if "_" in rest else rest
            name = name.replace("-", " ").strip()
            # try nicer title from tree if available
            try:
                tree = _STATE.get("tree")
                files = getattr(tree, "files", None) if tree else None
                if files and hasattr(files, "discover_playlists"):
                    for pl in files.discover_playlists() or []:
                        if getattr(pl, "id", None) == rest or str(getattr(pl, "id", "")).endswith(rest):
                            name = getattr(pl, "title", None) or name
                            break
            except Exception:
                pass
            if name:
                trail.append({"title": name, "index": None})
        return trail
    if parent.startswith("deezer:"):
        trail = [{"title": "Deezer", "index": None}]
        return trail
    return []


def _is_id_ancestor(cid: str, target: str) -> bool:
    """cid — это target или его «родитель по id»: …/Rock → …/Rock/Queen (разделители «:», «/» и «%2F»)."""
    # id папок файлов — URL-кодированный абсолютный путь (files:%2Ftmp%2F…), а веб-страница получает id из адресной
    # строки уже раскодированным (files:/tmp/…): сравниваем в раскодированном виде, иначе путь «неизвестен»
    from urllib.parse import unquote as _uq
    cid, target = _uq(cid), _uq(target)
    if cid == target:
        return True
    # DriveMusic uses plural IDs for the section and singular IDs for its children.
    if cid.startswith("drivemusic:"):
        from .content_ids import (DM_GENRES, DM_GENRE_PREFIX, DM_HITS, DM_HIT_PREFIX,
                                  DM_BEST, DM_BEST_PREFIX, DM_PLAYLISTS, DM_PLGROUP_PREFIX)
        group = {DM_GENRES: DM_GENRE_PREFIX, DM_HITS: DM_HIT_PREFIX,
                 DM_BEST: DM_BEST_PREFIX, DM_PLAYLISTS: DM_PLGROUP_PREFIX}.get(cid)
        if group and target.startswith(group):
            return True
    # Radio: плейлисты лежат в «Избранное», «Недавние» — в «vTuner», хотя id у них без такого префикса
    if cid == "radio:__fav__":
        return target.startswith("radio:") and not any(
            target == x or target.startswith(x + ":")
            for x in ("radio:__popular__", "radio:__vt__", "radio:__fav__", "radio:_vtuner"))
    if cid == "radio:__vt__" and target == "radio:_vtuner":
        return True
    if not target.startswith(cid):
        return False
    rest = target[len(cid):]
    return rest[0] in ":/"


def _trail_by_descent(tree, target: str):
    """Путь от корня каталога до папки target по РЕАЛЬНОМУ дереву: на каждом уровне берём дочернюю
    папку, чей id — префикс target (files:/a/b → files:/a → files:/a/b; zvuk:current:x → zvuk:current → …).
    Возвращает [{'id','title','index'}…] или None, если спуститься не удалось."""
    if not target or target == "0":
        return []
    from urllib.parse import unquote as _uq
    chain, cur = [], "0"
    tgt = _uq(target)                   # id в адресной строке раскодирован, в дереве — закодирован: сравниваем одинаково
    _browse_client_scope(tree)          # «глазами ресивера»: видны его «Текущие плейлисты» (только чтение)
    try:
        for _ in range(16):
            if _uq(cur) == tgt:
                return chain
            xml, _count, _total = tree.browse(cur, 0, 10000)
            best = None
            for i, (kind, cid, _pid, title, _res) in enumerate(_parse_didl(xml or "")):
                if kind != "container" or not cid:
                    continue
                if _is_id_ancestor(cid, target):
                    if best is None or len(cid) > len(best[1]):
                        best = (i, cid, title)
            if best is None:
                return None
            chain.append({"id": best[1], "title": best[2], "index": best[0]})
            cur = best[1]
        return chain if _uq(cur) == tgt else None
    except Exception as e:
        log.debug("trail_by_descent %s: %s", target, e)
        return None
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")


def _trail_chain(tree, parent: str, via: str = ""):
    """_trail_by_descent, а если папка не лежит «по префиксу id» (артист/альбом внутри «🔍 Мои поиски»:
    drivemusic:artist:… лежит в drivemusic:saved) — спускаемся до папки via и добавляем parent как её ребёнка."""
    chain = _trail_by_descent(tree, parent)
    if chain or not via or via == parent:
        return chain
    base = _trail_by_descent(tree, via)
    if base is None:
        return None
    _browse_client_scope(tree)
    try:
        xml, _c, _t = tree.browse(via, 0, 10000)
        rows = _parse_didl(xml or "")
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")
    for i, (kind, cid, _pid, title, _res) in enumerate(rows):
        if kind == "container" and cid == parent:
            return base + [{"id": cid, "title": title, "index": i}]
    return None


def _fill_trail_indexes(tree, trail):
    """Проставить node['index'] там, где его нет: спускаемся по РЕАЛЬНОМУ дереву каталога от корня и ищем
    папку по названию среди детей (в том же порядке, в каком их видит ресивер). Без этого ресивер с
    длинным списком (окно в 10 строк) не находит папку за пределами первого экрана."""
    if not trail or tree is None or all(n.get("index") is not None for n in trail):
        return trail

    def nt(x):
        return "".join(ch for ch in (x or "").casefold() if ch.isalnum())

    out = [dict(n) for n in trail]
    cur = "0"
    try:
        _browse_client_scope(tree)
        for n in out:
            xml, _c, _t = tree.browse(cur, 0, 10000)
            rows = _parse_didl(xml or "")
            want = nt(n.get("title"))
            pick = None
            for i, (kind, cid, _pid, title, _res) in enumerate(rows):
                if cid and nt(title) == want:
                    pick = (i, cid)
                    break
            if pick is None:
                break                       # дальше спуститься не удалось — остальные индексы останутся пустыми
            if n.get("index") is None:
                n["index"] = pick[0]
            cur = pick[1]
    except Exception as e:                  # noqa: BLE001
        log.debug("fill_trail_indexes: %s", e)
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")
    return out


def _learn_trail(chain) -> None:
    """Запомнить найденный путь в реестре иерархии (для хлебных крошек и ▶)."""
    prev = "0"
    with _BROWSE_LOCK:
        for n in chain:
            _BROWSE_TREE[n["id"]] = (prev, n["title"], n["index"])
            prev = n["id"]


def _browse_trail(object_id: str):
    """Путь от корня до object_id: ([{'id','title','index'}…], известен_ли_весь_путь)."""
    chain, cur, seen = [], object_id, set()
    with _BROWSE_LOCK:
        while cur and cur != "0" and cur not in seen:
            seen.add(cur)
            rec = _BROWSE_TREE.get(cur)
            if not rec:
                return list(reversed(chain)), False
            parent, title, idx = rec
            chain.append({"id": cur, "title": title, "index": idx})
            cur = parent
    return list(reversed(chain)), True


def _current_save_ip() -> str:
    """IP ресивера, под которым хранится «Недослушанное»: управляемый ресивер, а если удалённое
    управление выключено — последний, кто запрашивал поток с этого сервера."""
    ip = ""
    try:
        act = _rx().manager.active
        ip = (act.host if act else "") or ""
    except Exception:   # noqa: BLE001
        ip = ""
    if not ip:
        try:
            from .server import get_active_clients
            ip = next((c.get("ip") for c in get_active_clients() if c.get("ip")), "") or ""
        except Exception:   # noqa: BLE001
            ip = ""
    return ip


def _save_current_for_oid(oid: str) -> dict:
    """Кнопка «Сохранить, чтобы продолжить» (веб и приложение): заново открыть каталог oid «глазами
    ресивера» только для чтения и положить показанный список в «Недослушанное»."""
    tree = _STATE.get("tree")
    oid = (oid or "").strip()
    if tree is None or not oid:
        return {"ok": False, "error": "Нет данных каталога"}
    if not tree.current_save_allowed(oid):
        return tree.save_current_playlist(oid, "")     # вернёт понятную причину отказа
    ip = _current_save_ip()
    try:
        tree.set_request_client(ip, readonly=True)
        tree.browse(oid, 0, 10000)
        return tree.save_current_playlist(oid, ip)
    except Exception as e:   # noqa: BLE001
        log.exception("save_current_for_oid")
        return {"ok": False, "error": str(e)}
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")


def _browse_client_scope(tree):
    """Веб-каталог показывает дерево так, как его видит ресивер: с его «Текущим плейлистом»
    (история хранится по IP ресивера — без этого в веб-версии она пустая)."""
    ip = ""
    try:
        _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
        act = _onkyo.manager.active
        ip = (act.host if act else "") or ""
    except Exception:
        ip = ""
    if ip and hasattr(tree, "set_request_client"):
        tree.set_request_client(ip, readonly=True)
    return ip



def _DL_FORMATS():
    from .downloader import FORMATS
    return FORMATS


_BROWSE_DL_CSS = """
.b-sec-row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;min-height:34px}
.b-dl-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-left:auto;text-transform:none;letter-spacing:0;font-size:13px;color:var(--text2)}
.b-chk{display:none;flex:none;width:28px;align-items:center;justify-content:center;margin:0;cursor:pointer}
.b-selecting .b-chk{display:flex}
.b-chk input{width:18px;height:18px;margin:0;accent-color:var(--acc);cursor:pointer}
.b-locked .b-chk input{pointer-events:none;opacity:.45}
.b-selecting .b-track[data-dl-item] .b-title{cursor:pointer}
.b-track.b-off{opacity:.5}
.b-menu{position:relative;display:inline-block}
.b-menu-pop{position:absolute;right:0;top:calc(100% + 6px);z-index:30;min-width:250px;background:var(--card2);border:1px solid var(--line2);border-radius:12px;box-shadow:var(--shadow);padding:6px}
.b-menu-pop button{display:block;width:100%;text-align:left;background:transparent;border:0;color:var(--text);padding:9px 12px;border-radius:8px;font-size:13.5px;cursor:pointer}
.b-menu-pop button:hover{background:var(--card)}
.b-menu-pop small{display:block;color:var(--muted);font-size:11.5px;margin-top:1px}
.b-prog{margin:0 0 12px;padding:12px 14px;background:var(--card);border:1px solid var(--line);border-radius:12px}
.b-prog-top{display:flex;justify-content:space-between;gap:12px;font-size:13.5px;margin-bottom:8px}
.b-prog-bar{height:8px;border-radius:99px;background:var(--line);overflow:hidden}
.b-prog-bar>i{display:block;height:100%;width:0;background:var(--acc);transition:width .35s}
.b-prog-sub{font-size:12px;color:var(--muted);margin-top:7px;overflow-wrap:anywhere;min-height:1.3em}
.b-prog.err .b-prog-bar>i{background:#b4443c}
"""

_BROWSE_DL_JS = r"""
(function(){
  var wrap=document.getElementById('b-wrap'), bar=document.getElementById('b-dl-bar'), prog=document.getElementById('b-dl-prog');
  if(!wrap||!bar||!prog)return;
  var cfg={}; try{cfg=JSON.parse(bar.getAttribute('data-cfg'));}catch(x){return;}
  var cards=[].slice.call(wrap.querySelectorAll('.b-track[data-dl-item]'));
  var jobId=null, timer=null;
  function el(tag,cls,txt){var e=document.createElement(tag);if(cls)e.className=cls;if(txt!==undefined)e.textContent=txt;return e;}
  function boxes(){return cards.map(function(c){return c.querySelector('.b-sel');});}
  function checked(){return cards.filter(function(c){return c.querySelector('.b-sel').checked;});}
  function sync(){
    cards.forEach(function(c){c.classList.toggle('b-off',!c.querySelector('.b-sel').checked);});
    var n=checked().length, cnt=document.getElementById('b-dl-count'), q=document.getElementById('b-dl-q');
    if(cnt)cnt.textContent='Выбрано '+n+' из '+cards.length;
    if(q)q.disabled=!n;
    var all=document.getElementById('b-dl-all'); if(all)all.textContent=(n===cards.length)?'Снять все':'Выбрать все';
  }
  function setAll(v){boxes().forEach(function(b){b.checked=v;});sync();}
  function reset(){
    wrap.classList.remove('b-selecting','b-locked'); prog.style.display='none'; prog.className='b-prog'; prog.innerHTML='';
    bar.innerHTML=''; var b=el('button','small ghost','⬇ Скачать'); b.type='button'; b.id='b-dl-start'; bar.appendChild(b); b.addEventListener('click',onStart);
  }
  function enterSelect(){
    wrap.classList.add('b-selecting'); setAll(true);
    bar.innerHTML='';
    bar.appendChild(el('span','', '')).id='b-dl-count';
    var all=el('button','small ghost','Снять все'); all.type='button'; all.id='b-dl-all';
    all.addEventListener('click',function(){setAll(checked().length!==cards.length);});
    var menu=el('span','b-menu'), q=el('button','small acc','Качество ▾'); q.type='button'; q.id='b-dl-q';
    var pop=el('div','b-menu-pop'); pop.style.display='none';
    var tl=cfg.tiers||[];
    tl.forEach(function(t,i){
      var b=el('button','',t.label); b.type='button';
      if(i<tl.length-1)b.appendChild(el('small','','нет такого — возьмёт лучшее из доступных'));
      b.addEventListener('click',function(){pop.style.display='none';startDownload(t.id,t.label);});
      pop.appendChild(b);
    });
    q.addEventListener('click',function(e){e.stopPropagation();pop.style.display=pop.style.display==='none'?'block':'none';});
    document.addEventListener('click',function(){pop.style.display='none';});
    menu.appendChild(q); menu.appendChild(pop);
    var x=el('button','small ghost','✕'); x.type='button'; x.title='Отмена'; x.addEventListener('click',reset);
    bar.appendChild(all); bar.appendChild(menu); bar.appendChild(x);
    sync();
  }
  function onStart(){
    var b=document.getElementById('b-dl-start'); if(b&&b.disabled)return;
    if(cfg.paged){ location.href='/browse?id='+encodeURIComponent(cfg.folder)+'&all=1&dl=1'+(cfg.embed?'&embed=1':''); return; }
    enterSelect();
  }
  wrap.addEventListener('change',function(e){if(e.target.classList&&e.target.classList.contains('b-sel'))sync();});
  wrap.addEventListener('click',function(e){
    if(!wrap.classList.contains('b-selecting')||wrap.classList.contains('b-locked'))return;
    var t=e.target.closest&&e.target.closest('.b-track[data-dl-item] .b-title'); if(!t)return;
    var b=t.parentNode.querySelector('.b-sel'); if(b){b.checked=!b.checked;sync();}
  });
  function mb(x){return (Math.round(x/1048576*10)/10)+' МБ';}
  function render(j,label){
    var tot=j.total||0, done=j.done||0, pct=tot?Math.round(done*100/tot):0;
    prog.style.display='block'; prog.innerHTML='';
    var top=el('div','b-prog-top'), l=el('span','',''), r=el('span','',pct+'%');
    var st=j.state;
    if(st==='queued')l.textContent='⏳ В очереди…';
    else if(st==='running'){
      l.textContent='⬇ Скачано '+done+' из '+tot+(j.speed>0?' · '+(Math.round(j.speed/1048576*10)/10)+' МБ/с':'')+(j.threads>1?' · потоков: '+j.threads:'');
    }
    else if(st==='done')l.textContent='✔ Готово: обработано '+done+' из '+tot+(j.failed?' · не удалось: '+j.failed:'');
    else l.textContent='Ошибка загрузки';
    top.appendChild(l); top.appendChild(r);
    var pb=el('div','b-prog-bar'), fill=el('i'); fill.style.width=(st==='done'?100:pct)+'%'; pb.appendChild(fill);
    var sub=el('div','b-prog-sub','');
    var notes=[]; if(j.skipped)notes.push('уже скачано и целое: '+j.skipped); if(j.redl)notes.push('перекачано оборванных: '+j.redl); if(j.tagged)notes.push('теги и обложка вшиты: '+j.tagged); if(j.tagfail)notes.push('без тегов: '+j.tagfail);
    if(st==='running'||st==='queued'){
      var act=(j.active||[]); sub.textContent=(act.length?'Сейчас: '+act.join(' · '):'')+(j.bytes?(act.length?' — ':'')+mb(j.bytes)+' получено':'');
      if(notes.length){var n1=el('div','b-prog-sub',notes.join(' · ')); prog.className='b-prog'; prog.appendChild(top); prog.appendChild(pb); prog.appendChild(sub); prog.appendChild(n1); return;}
    }else if(st==='done'){
      var secs=Math.max(1,((j.finished||(Date.now()/1000))-(j.started||0)));
      var f=(j.files||[]).slice(-1)[0]||'', parts=[];
      if(j.bytes)parts.push(mb(j.bytes)+' за '+Math.round(secs)+' с (в среднем '+(Math.round(j.bytes/secs/1048576*10)/10)+' МБ/с)');
      parts=parts.concat(notes); if(f)parts.push('Папка: '+f.replace(/[\/\\][^\/\\]*$/,''));
      sub.textContent=parts.join(' · ');
    }
    else sub.textContent=j.error||'';
    prog.className='b-prog'+(st==='error'?' err':'');
    prog.appendChild(top); prog.appendChild(pb); prog.appendChild(sub);
  }
  function finish(j){
    clearInterval(timer); timer=null; jobId=null; wrap.classList.remove('b-locked');
    bar.innerHTML=''; var again=el('button','small ghost','⬇ Скачать ещё'); again.type='button';
    again.addEventListener('click',function(){reset();enterSelect();});
    var close=el('button','small ghost','Закрыть'); close.type='button'; close.addEventListener('click',reset);
    bar.appendChild(again); bar.appendChild(close);
  }
  function poll(label){
    fetch('/api/download/jobs',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){
      var j=(d.jobs||[]).filter(function(x){return x.id===jobId;})[0];
      if(!j){return;}
      render(j,label);
      if(j.state==='done'||j.state==='error')finish(j);
    }).catch(function(){});
  }
  function watch(id,label){
    jobId=id; wrap.classList.add('b-locked');
    if(timer)clearInterval(timer); timer=setInterval(function(){poll(label);},1000); poll(label);
  }
  function startDownload(tier,label){
    var items=checked().map(function(c){return JSON.parse(c.getAttribute('data-dl-item'));});
    if(!items.length)return;
    bar.innerHTML=''; bar.appendChild(el('span','','Запускаю…'));
    var body='name='+encodeURIComponent(cfg.name)+'&fmt='+encodeURIComponent(tier)+'&items='+encodeURIComponent(JSON.stringify(items));
    fetch('/download/tracks',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},body:body})
      .then(function(r){return r.json();}).then(function(d){
        if(d&&d.ok){ render({state:'queued',total:items.length,done:0},''); watch(d.job,''); }
        else{ prog.style.display='block'; prog.className='b-prog err'; prog.textContent=(d&&d.error)||'Не удалось начать загрузку'; enterSelect(); }
      }).catch(function(x){ prog.style.display='block'; prog.className='b-prog err'; prog.textContent='Нет связи с сервером'; enterSelect(); });
  }
  var st=document.getElementById('b-dl-start'); if(st)st.addEventListener('click',onStart);
  // страница открыта заново, а пакет из этого каталога ещё качается — показываем его прогресс
  fetch('/api/download/jobs',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){
    var j=(d.jobs||[]).filter(function(x){return x.kind==='tracks'&&x.ident===cfg.name&&(x.state==='running'||x.state==='queued');})[0];
    if(j){ wrap.classList.add('b-selecting'); bar.innerHTML=''; render(j,''); watch(j.id,''); }
    else if(cfg.auto&&cfg.enabled)enterSelect();
  }).catch(function(){ if(cfg.auto&&cfg.enabled)enterSelect(); });
})();
"""

def _flow_wave_parent(object_id: str) -> str:
    """Волна Deezer Flow (`deezer:flowcfg:*`) открывается кнопкой ▶ в списке волн и не показывает свой список
    слотов (он подгружается динамически). Любой прямой заход на неё показывает список волн, откуда её запускают."""
    if not (object_id or "").startswith("deezer:flowcfg:"):
        return object_id
    with _BROWSE_LOCK:
        hist = _BROWSE_TREE.get(object_id)
    return (hist[0] if hist and hist[0] else "") or "deezer:flow"


def _flow_wave_play_fields(object_id: str, cid: str, title: str, idx: int, base: str, trail: list, known: bool) -> dict:
    """Поля запуска первого слота волны — ровно те, что у ▶ на треке Flow в каталоге (механизм Flow не меняется)."""
    cfg_id = cid.split(":", 2)[-1]
    if cfg_id == "default":
        cfg_id = ""
    cfg_key = cfg_id or "default"
    wave_trail = ""
    if known or object_id in ("", "0"):
        wave_trail = json.dumps([{"title": n["title"], "index": n["index"]} for n in trail]
                                + [{"title": title, "index": idx}], ensure_ascii=False)
    return {"id": f"deezer:flowslot:{cfg_key}:0", "parent": cid, "idx": "0", "title": title,
            "url": f"{base}/stream/deezer_flow/{quote(cfg_key, safe='')}/0" if base else "", "trail": wave_trail}


def _browse_body(object_id: str = "0", flash: str = "", start: int = 0, sync: bool = False,
                 all_items: bool = False, dl_auto: bool = False, embed: bool = False, local: bool = False) -> str:
    """Каталог DLNA-emu в веб-панели + запуск трека на ресивере.
    embed=True — страница живёт во вкладке «Каталоги» страницы «Воспроизведение» (iframe): все ссылки
    и форма ▶ несут embed=1, чтобы переходы по папкам не выходили из этой вкладки."""
    def browse_id(value):
        return quote(value, safe=":")
    eq = "&amp;embed=1" if embed else ""
    if local:
        eq += "&amp;local=1"          # вкладка «Этот браузер»: ресивер не нужен, с ним не синхронизируемся
        sync = False
    tree = _STATE.get("tree")
    if tree is None:
        return '<div class="card"><p class="muted">ContentTree недоступен</p></div>'
    if not local and not _receiver_online():
        return ('<div class="card"><p class="muted" style="margin:0">Ресивер не в сети — каталоги доступны, '
                'только когда он отвечает. Включите ресивер или проверьте раздел '
                '<a href="/onkyo" target="_top" style="color:var(--text)">разделом ресивера</a>.</p></div>')

    object_id = _flow_wave_parent(object_id or "0")
    chain = None
    if object_id != "0":
        # id из адресной строки приходит раскодированным, в дереве он закодирован: берём настоящий id папки по реальному
        # дереву — иначе реестр иерархии не находит родителей и ресивер не синхронизируется с глубокими папками
        chain = _trail_by_descent(tree, object_id)
        if chain:
            _learn_trail(chain)
            object_id = chain[-1]["id"]
    start = max(0, int(start or 0))
    if all_items:                                   # режим скачивания: весь каталог одной страницей
        start = 0
    psize = 10000 if all_items else _BROWSE_PAGE
    _browse_client_scope(tree)
    try:
        items_xml, count, total = tree.browse(object_id, start, psize)
        rows = _parse_didl(items_xml or "")
        arts = _didl_arts(items_xml or "")
    except Exception as e:
        return f'<div class="card"><p class="err">Ошибка: {html.escape(str(e))}</p></div>'
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")

    base = ""
    try:
        base = (getattr(tree, "base_url", None) or "").rstrip("/")
    except Exception:
        pass
    if not base:
        cfg = _cfg()
        srv = cfg.get("server") or {}
        announce = _STATE.get("announce_ip") or srv.get("announce_ip") or ""
        port = srv.get("port") or 8200
        if announce:
            base = f"http://{announce}:{port}"

    # запоминаем иерархию (родитель, название, номер среди соседей)
    with _BROWSE_LOCK:
        for i, (_k, cid, _pid, title, _res) in enumerate(rows):
            if cid:
                _BROWSE_TREE[cid] = (object_id, title, start + i)
        if len(_BROWSE_TREE) > 20000:
            for k in list(_BROWSE_TREE)[:5000]:
                _BROWSE_TREE.pop(k, None)

    # хлебные крошки по реальной иерархии
    trail, known = _browse_trail(object_id)
    if sync and known and _eiscp_enabled() and _eiscp_sync_enabled():
        # ресивер повторяет путь веб-каталога (в фоне; открывает папку, а не запускает трек)
        try:
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            sync_trail = _fill_trail_indexes(
                tree, [{"title": n["title"], "index": n.get("index")} for n in trail])
            sync_hint = str((_cfg().get("server") or {}).get("name") or "DLNA-emu")
            if _eiscp_sync_wait_enabled():
                # страница не отдаётся, пока ресивер не откроет эту папку → пользователь не может
                # кликнуть дальше раньше времени
                _onkyo.manager.sync_browse_wait(sync_trail, sync_hint, timeout=60.0)
            else:
                _onkyo.manager.sync_browse(sync_trail, sync_hint)
        except Exception as e:
            log.debug("sync_browse: %s", e)
    if object_id in ("", "0"):
        crumbs_html = '<span class="bc-cur">Корень</span>'
    else:
        bits = [f'<a class="bc" href="/browse?id=0{eq}">Корень</a>']
        if not known:
            bits.append('<span class="bc-cur">…</span>')
        for i, node in enumerate(trail):
            if i == len(trail) - 1:
                bits.append(f'<span class="bc-cur">{html.escape(node["title"])}</span>')
            else:
                bits.append(f'<a class="bc" href="/browse?id={browse_id(node["id"])}{eq}">'
                            f'{html.escape(node["title"])}</a>')
        crumbs_html = '<span class="bc-sep">/</span>'.join(bits)

    # путь к этой папке прямо в форме ▶: работает и после перезапуска эмулятора со «старой» страницей
    import json as _json
    trail_json = _json.dumps([{"title": n["title"], "index": n["index"]} for n in trail],
                             ensure_ascii=False) if (known or object_id in ("", "0")) else ""

    local_dir = (object_id == "files" or object_id.startswith("files:")) and _fe_lib() is not None
    editable = local_dir and _fe_enabled()
    pl_chk = '<label class="pl-chk"><input type="checkbox" class="pl-sel"></label>' if local_dir else ""
    folder_cards, track_cards = [], []
    dl_sites: set = set()
    has_vt = False
    for i, (kind, cid, _pid, title, res) in enumerate(rows):
        if cid.startswith("savecur:"):
            continue          # пункт «💾 Сохранить…» — только для ресивера; индекс i сохраняем
        if kind == "container":
            card = (f'<a class="b-card b-folder" href="/browse?id={browse_id(cid)}{eq}">'
                    f'<span class="b-ico">📁</span><span class="b-title">{html.escape(title)}</span>'
                    f'<span class="b-arrow">›</span></a>')
            if cid.startswith("deezer:flowcfg:"):
                wf = _flow_wave_play_fields(object_id, cid, title, start + i, base, trail, known)
                hid = "".join(f'<input type="hidden" name="{k}" value="{html.escape(v, quote=True)}">'
                              for k, v in wf.items())
                card = (f'<form method="POST" action="/browse/play" class="b-play-form" style="margin:0">{hid}'
                        + ('<input type="hidden" name="embed" value="1">' if embed else '')
                        + f'<input type="hidden" name="start" value="{start}">'
                        f'<button type="submit" class="b-card b-folder" title="Включить волну" '
                        f'style="width:100%;text-align:left;font:inherit;cursor:pointer">'
                        f'<span class="b-ico">🌊</span><span class="b-title">{html.escape(title)}</span>'
                        f'<span class="b-arrow">▶</span></button></form>')
            if local_dir and cid.startswith("files:"):
                fe_c = '<label class="b-ed-chk"><input type="checkbox" class="fe-sel"></label>' if editable else ""
                fe_r = '<button type="button" class="fe-q" data-act="ren" title="Переименовать папку">✎</button>' if editable else ""
                card = (f'<div class="fe-row" data-cid="{html.escape(cid, quote=True)}" data-kind="dir" '
                        f'data-name="{html.escape(os.path.basename(_fe_cid_path(cid).rstrip("/")) or title, quote=True)}">'
                        f'{fe_c}{pl_chk}{card}{fe_r}</div>')
            folder_cards.append(card)
            continue
        if not res and base:
            res = f"{base}/stream/{cid.replace(':', '/', 1)}"
        dl_attr, chk = "", ""
        m_ = _STREAM_ID_RE.search(res or "")
        if m_ and m_.group(1) in _DL_FORMATS() and m_.group(1) != "akniga" and _STATE.get(m_.group(1)) is not None:
            a_, sep_, t_ = title.partition(" — ")
            if not sep_:
                a_, t_ = "", title
            dl_sites.add(m_.group(1))
            dl_attr = " data-dl-item=\"" + html.escape(json.dumps(
                {"site": m_.group(1), "id": m_.group(2), "artist": a_.strip(), "title": t_.strip(), "n": start + i + 1},
                ensure_ascii=False), quote=True) + "\""
            chk = '<label class="b-chk"><input type="checkbox" class="b-sel" checked></label>'
        art = arts.get(cid, "")
        if not art and m_ and m_.group(1) in _COVER_SITES:
            art = f"/cover/{m_.group(1)}/{m_.group(2)}"      # как server._cover_for для стриминговых площадок
        art = _dlna_cover_url(art)
        ico = (f'<img class="b-art color-img" src="{html.escape(art, quote=True)}" alt="" loading="lazy" '
               f'referrerpolicy="no-referrer" onerror="this.style.visibility=\'hidden\'">'
               if art else '<span class="b-ico">🎵</span>')
        fe_attr, fe_chk = "", ""
        if local_dir and cid.startswith("file:"):
            fe_attr = (f' data-cid="{html.escape(cid, quote=True)}" data-kind="file" '
                       f'data-name="{html.escape(os.path.basename(_fe_cid_path(cid)) or title, quote=True)}"')
            fe_chk = pl_chk + ('<label class="b-ed-chk"><input type="checkbox" class="fe-sel"></label>'
                               '<button type="button" class="fe-q" data-act="tags" title="Теги этого файла">✎</button>'
                               if editable else "")
        # станция из каталога vTuner (/stream/vt/<id>/<k>?n=<имя>) — кнопка ⭐ «В избранное» (окно выбора плейлиста)
        fav_btn = ""
        mv_ = re.search(r"/stream/vt/(\d{1,9})/([0-9a-fA-F]{16,128})(?:\?n=([^&#]*))?", res or "")
        if mv_:
            from urllib.parse import unquote as _unq
            vt_name = (_unq(mv_.group(3) or "") or re.sub(r"\s*·\s*\d+k$", "", title)).strip()
            fav_btn = (f'<button type="button" class="b-fav vt-fav" title="В избранное" data-id="{mv_.group(1)}" '
                       f'data-k="{mv_.group(2)}" data-name="{html.escape(vt_name, quote=True)}">⭐</button>')
            has_vt = True
        track_cards.append(
            f'<div class="b-card b-track"{dl_attr}{fe_attr}>{fe_chk}{chk}{ico}'
            f'<span class="b-title">{html.escape(title)}</span>{fav_btn}'
            f'<form method="POST" action="/browse/play" class="b-play-form">'
            f'<input type="hidden" name="id" value="{html.escape(cid, quote=True)}">'
            + ('<input type="hidden" name="embed" value="1">' if embed else '') +
            f'<input type="hidden" name="parent" value="{html.escape(object_id, quote=True)}">'
            f'<input type="hidden" name="idx" value="{start + i}">'
            f'<input type="hidden" name="start" value="{start}">'
            f'<input type="hidden" name="trail" value="{html.escape(trail_json, quote=True)}">'
            f'<input type="hidden" name="title" value="{html.escape(title, quote=True)}">'
            f'<input type="hidden" name="url" value="{html.escape(res, quote=True)}">'
            f'<button class="b-play" type="submit" title="Играть на ресивере">▶</button></form></div>'
        )

    back_html = ""
    if object_id not in ("", "0"):
        if len(trail) >= 2:
            par_id, par_title = trail[-2]["id"], trail[-2]["title"]
        else:
            par_id, par_title = "0", "Корень"
            hist = _BROWSE_TREE.get(object_id)
            if hist and not (known and len(trail) < 2) and hist[0] not in ("", "0"):
                par_id, par_title = hist[0], (_BROWSE_TREE.get(hist[0]) or ("", "выше"))[1]
        back_html = (f'<a class="b-card b-back" href="/browse?id={browse_id(par_id)}{eq}">'
                     f'<span class="b-ico">↩</span><span class="b-title">Назад</span>'
                     f'<span class="b-sub">{html.escape(par_title)}</span></a>')
    folders_html = f'<div class="b-grid">{"".join(folder_cards)}</div>' if folder_cards else ""
    tracks_html = f'<div class="b-list">{"".join(track_cards)}</div>' if track_cards else ""
    empty = ""
    if not folder_cards and not track_cards:
        empty = '<p class="muted" style="padding:20px 0">Пусто</p>'

        if object_id.startswith("zvuk:") and getattr(_STATE.get("zvuk"), "pause_message", ""):
            empty = '<p class="muted">' + html.escape(_STATE["zvuk"].pause_message) + '</p>'
        if object_id.startswith("akniga:book:") and not start:
            slug = quote(object_id.split(":", 2)[2], safe="")
            empty = (f'<p class="muted">{_AK_UNAVAILABLE}</p>'
                     f'<a class="btn ghost" rel="noopener noreferrer" target="_blank" '
                     f'href="https://akniga.org/{slug}">Открыть на Akniga</a>')

    # ⬇ скачивание выбранных треков каталога (кнопка справа от заголовка «Треки»)
    dl_bar = ""
    if dl_sites:
        from .downloader import TIER_LABELS, tiers_for
        tier_ids = [t for t in ("flac", "mp3_320", "mp3_128") if any(t in tiers_for(x) for x in dl_sites)]
        cfg_ = {"name": (trail[-1]["title"] if trail else "Каталог"), "folder": object_id, "enabled": _dl_enabled(),
                "paged": total > _BROWSE_PAGE and not all_items, "embed": embed, "auto": bool(dl_auto and all_items or dl_auto and total <= _BROWSE_PAGE),
                "tiers": [{"id": t, "label": TIER_LABELS[t]} for t in tier_ids]}
        dl_bar = ('<div class="b-dl-bar" id="b-dl-bar" data-cfg="' + html.escape(json.dumps(cfg_, ensure_ascii=False), quote=True) + '">'
                  '<button type="button" class="small ghost" id="b-dl-start"'
                  + ('' if cfg_["enabled"] else ' disabled title="Укажите папку в Настройки → Загрузки"')
                  + '>⬇ Скачать</button></div>')

    pager = ""
    if total > _BROWSE_PAGE and not all_items:
        oid_q = browse_id(object_id)
        prev_l = (f'<a class="btn ghost" href="/browse?id={oid_q}&amp;start={max(0, start - _BROWSE_PAGE)}{eq}">‹ Назад</a>'
                  if start > 0 else "")
        next_l = (f'<a class="btn ghost" href="/browse?id={oid_q}&amp;start={start + _BROWSE_PAGE}{eq}">Дальше ›</a>'
                  if start + _BROWSE_PAGE < total else "")
        pager = f'<div style="display:flex;gap:10px;margin:14px 0 0">{prev_l}{next_l}</div>'

    return f"""
<style>
.b-wrap{{max-width:720px;margin:0 auto}}
.b-crumbs{{font-size:13px;color:var(--muted);margin:0 0 14px;line-height:1.5;word-break:break-word}}
.b-crumbs .bc{{color:var(--text2);text-decoration:none}}
.b-crumbs .bc:hover{{color:var(--acc);text-decoration:underline}}
.b-crumbs .bc-cur{{color:var(--text);font-weight:600}}
.b-crumbs .bc-sep{{margin:0 6px;opacity:.4}}
.b-meta{{font-size:12px;color:var(--muted);margin:0 0 16px}}
.b-grid{{display:grid;grid-template-columns:1fr;gap:8px;margin-bottom:16px}}
@media(min-width:520px){{.b-grid{{grid-template-columns:1fr 1fr}}}}
.b-card{{display:flex;align-items:center;gap:12px;padding:12px 14px;background:var(--card);border:1px solid var(--line);border-radius:12px;text-decoration:none;color:var(--text);transition:background .15s,border-color .15s}}
.b-card:hover{{background:var(--card2);border-color:var(--line2)}}
.b-folder .b-title{{flex:1;font-weight:600;font-size:14px;line-height:1.3}}
.b-folder .b-arrow{{color:var(--muted);font-size:18px}}
.b-list{{display:flex;flex-direction:column;gap:6px}}
.b-track .b-title{{flex:1;font-size:14px;line-height:1.35;word-break:break-word}}
.b-ico{{font-size:18px;flex:none;width:28px;text-align:center}}
.b-art{{width:46px;height:46px;border-radius:8px;object-fit:cover;background:var(--card2);flex:none}}
.b-track{{padding:8px 14px}}
.b-play-form{{margin:0;flex:none}}
.b-fav{{flex:none;width:36px;height:36px;border-radius:50%;border:1px solid var(--line2);background:transparent;color:var(--muted);font-size:15px;line-height:1;padding:0;cursor:pointer;display:flex;align-items:center;justify-content:center}}
.b-fav:hover{{color:var(--text);background:var(--card2)}}
.b-play{{width:42px;height:42px;border-radius:50%;border:none;background:var(--acc);color:var(--acc-fg);font-size:14px;cursor:pointer;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 8px rgba(0,0,0,.25)}}
.b-play:active{{transform:scale(.94)}}
.b-sec{{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin:18px 0 8px}}
.b-back{{margin:0 0 4px}}
.b-back .b-title{{flex:1;font-weight:600;font-size:14px}}
.b-back .b-sub{{font-size:12px;color:var(--muted);max-width:50%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
</style>
<div class="card b-wrap keep-color" id="b-wrap" data-oid="{html.escape(object_id, quote=True)}" data-start="{start}">
  {_FE_HTML if editable else ''}
  {_PL_HTML if local_dir else ''}
  {'' if embed else '<div class="b-crumbs">' + crumbs_html + '</div>'}
  <p class="b-meta">{start + 1 if count else 0}–{start + count} из {total}{' · показан весь каталог' if all_items and total > _BROWSE_PAGE else ''}</p>
  {back_html}
  {('<div class="b-sec">Папки</div>' + folders_html) if folder_cards else ''}
  {('<div class="b-sec b-sec-row"><span>Треки</span>' + dl_bar + '</div><div class="b-prog" id="b-dl-prog" style="display:none"></div>' + tracks_html) if track_cards else ''}
  {empty}{pager}
</div>
<style>{_BROWSE_DL_CSS}</style>
<script>{_BROWSE_DL_JS}</script>
{_VT_ASSETS if has_vt else ''}
{('<style>' + _FE_CSS + '</style><script>' + _FE_JS + '</script>') if editable else ''}
{('<style>' + _PL_CSS + '</style><script>window.PL_CFG={"enabled":' + ('true' if _pl_enabled() else 'false') + '};</script><script>' + _PL_JS + '</script>') if local_dir else ''}
"""



# ============================================================
#  «Каталоги» на странице плеера: путь к папке играющего трека, поиск и запуск локальных файлов
# ============================================================

def _queue_path_for_host(host: str) -> dict:
    """Путь «Корень → … → папка» трека, который играет ресивер: для мини-меню «Каталоги» и строки «Назад»."""
    try:
        from .server import get_active_clients
        from urllib.parse import quote as _q
        tree = _STATE.get("tree")
        if not host or tree is None:
            return {"ok": False}
        cl = next((c for c in get_active_clients() if c.get("ip") == host), None)
        if not cl:
            return {"ok": False}
        svc = cl.get("service") or ""
        fid = ""
        src, list_title = "", ""
        if svc in ("usb", "local", "file", "files") and cl.get("path"):
            fid = "files:" + _q(os.path.dirname(str(cl["path"])), safe="")
        elif cl.get("track_id") and svc not in ("radio", "net", ""):
            q = tree.peek_queue(svc, cl["track_id"], host, limit=1, include_current=True)
            fid = str((q or {}).get("fid") or "")
            src, list_title = tree.playing_source(svc, cl["track_id"], host)
        if not fid and not src:
            return {"ok": False}
        chain = None
        if src:                       # стриминг: путь к плейлисту / альбому, откуда запустили
            chain = tree.chain_of(src) or _trail_by_descent(tree, src)
        if not chain and fid:
            chain = tree.chain_of(fid) or _trail_by_descent(tree, fid)
        if not chain and src:         # глубину не восстановить — хотя бы площадка и сам список
            base = _trail_by_descent(tree, src.split(":", 1)[0]) or []
            chain = base + [{"id": src, "title": list_title or "Плейлист"}]
        if not chain:
            return {"ok": False}
        return {"ok": True, "folder": chain[-1]["id"],
                "can_save_current": bool(tree.current_save_allowed(chain[-1]["id"])),
                "chain": [{"id": n["id"], "title": n["title"]} for n in chain]}
    except Exception as e:   # noqa: BLE001
        log.debug("queue path: %s", e, exc_info=True)
        return {"ok": False}


def _queue_save_for_host(host: str) -> dict:
    """Кнопка «💾 Дослушать» в плеере: сохранить в «Недослушанное» тот список, из которого
    ресивер играет трек СЕЙЧАС (берём прямо список очереди, а не id папки: у играющего трека папка —
    служебная «…:current:…», из неё сохранять запрещено). Flow, волны, радио и файлы — отказ."""
    try:
        from .server import get_active_clients
        tree = _STATE.get("tree")
        if not host or tree is None:
            return {"ok": False, "error": "Нет данных каталога"}
        cl = next((c for c in get_active_clients() if c.get("ip") == host), None)
        svc = (cl or {}).get("service") or ""
        tid = (cl or {}).get("track_id") or ""
        if not cl or not tid:
            return {"ok": False, "error": "Сейчас ничего не играет"}
        if svc in ("radio", "net", "usb", "local", "file", "files", "vtuner", ""):
            return {"ok": False, "error": "Из этого источника сохранять нельзя"}
        if re.search(r"deezer_flow|yandex-wave|flow|wave", str(cl.get("path") or "") + " " + str(tid), re.I):
            return {"ok": False, "error": "Flow и волны сохранять нельзя"}
        match = tree._oid_matcher(svc, tid)
        key = tree._current_key(svc, host)
        for everywhere in (False, True):
            for title, tracks, fid in tree._queue_lists(svc, host, everywhere):
                hit = next((t for t in tracks if match(t)), None)
                if hit is None:
                    continue
                oids = " ".join(str(t.get("oid") or "") for t in tracks[:50])
                if re.search(r":flow|:wave|flowslot", oids):
                    return {"ok": False, "error": "Flow и волны сохранять нельзя"}
                if not tracks:
                    continue
                return tree._save_list(key, {"title": title, "tracks": list(tracks), "src": fid or ""},
                                       fid or "", host, hit.get("oid") or "")
        return {"ok": False, "error": "Не нашёл список играющего трека — запустите его из «Каталогов»"}
    except Exception as e:   # noqa: BLE001
        log.exception("queue_save_for_host")
        return {"ok": False, "error": str(e)}


_FS_IDX: Dict[str, Any] = {"t": 0.0, "key": None, "rows": []}
_FS_LOCK = threading.Lock()
_FS_MAX = 300000


def _fs_norm(s: str) -> str:
    return (s or "").lower().replace("ё", "е")


def _fs_rows(lib):
    """Индекс аудиофайлов локальных папок: (путь, имя без расширения, путь относительно корня) в нижнем регистре; кэш 90 с."""
    from .files_lib import AUDIO_EXT
    roots = [str(r) for r in (getattr(lib, "roots", None) or [])]
    now = time.time()
    with _FS_LOCK:
        if _FS_IDX["key"] == roots and now - _FS_IDX["t"] < 90 and _FS_IDX["rows"]:
            return _FS_IDX["rows"]
        rows = []
        for r in roots:
            for dp, dns, fns in os.walk(r):
                dns[:] = [d for d in dns if not d.startswith(".")]
                for fn in fns:
                    stem, ext = os.path.splitext(fn)
                    if fn.startswith(".") or ext.lower() not in AUDIO_EXT:
                        continue
                    fp = os.path.join(dp, fn)
                    rows.append((fp, _fs_norm(stem), _fs_norm(os.path.relpath(fp, r))))
                    if len(rows) >= _FS_MAX:
                        break
                if len(rows) >= _FS_MAX:
                    break
        _FS_IDX.update(t=now, key=roots, rows=rows)
        return rows


def _usb_files_search(toks: list, limit: int):
    """Поиск по базе «Синхронизации» (Настройки → Настройка локального хранилища), если она включена и заполнена:
    без обхода накопителя и без чтения тегов. None — база выключена / пуста / ничего не нашла: тогда ищем как обычно."""
    from urllib.parse import quote as _q
    usb = _STATE.get("usb")
    try:
        if usb is None or not usb.enabled():
            return None
        hits, total = usb.search(toks, limit * 3)
    except Exception:   # noqa: BLE001
        log.debug("usb search", exc_info=True)
        return None
    roots = _fe_roots()
    out = []
    for h in hits:
        fp = h.get("path") or ""
        cid = "file:" + _q(fp, safe="")
        # база могла устареть (файл удалили / перенесли) или лежать вне папок «Локальных файлов» — такие пропускаем
        if not os.path.isfile(fp) or _fe_resolve(cid, roots) is None:
            continue
        stem = os.path.splitext(os.path.basename(fp))[0]
        out.append({"id": cid, "title": h.get("t") or stem, "artist": h.get("a") or "", "album": h.get("al") or "",
                    "folder": os.path.basename(os.path.dirname(fp))})
        if len(out) >= limit:
            break
    if not out:
        return None
    return {"ok": True, "tracks": out, "total": max(total, len(out)), "via": "usb"}


def _api_files_search(q: str, limit: int = 50) -> dict:
    """Поиск только по локальным файлам: все слова запроса — в имени файла или пути папок. Теги берём лишь для найденного.
    Если включена «Синхронизация» (база треков накопителя) — сначала ищем в ней; не нашли — обычный обход папок
    (на случай, если база ещё не обновилась)."""
    from urllib.parse import quote as _q
    lib = _fe_lib()
    if lib is None:
        return {"ok": False, "error": "локальные файлы не подключены"}
    toks = [t for t in re.split(r"\s+", _fs_norm(q).strip()) if t]
    if not toks:
        return {"ok": True, "tracks": []}
    fast = _usb_files_search(toks, limit)
    if fast is not None:
        return fast
    hits = []
    for fp, stem, rel in _fs_rows(lib):
        if all(t in rel for t in toks):
            hits.append((0 if all(t in stem for t in toks) else 1, len(stem), fp))
    hits.sort()
    out = []
    from . import tagger as _tg
    for _s, _l, fp in hits[:limit]:
        tags = {}
        try:
            tags = _tg.read_tags(fp) or {}
        except Exception:   # noqa: BLE001
            tags = {}
        stem = os.path.splitext(os.path.basename(fp))[0]
        out.append({"id": "file:" + _q(fp, safe=""), "title": (tags.get("title") or stem),
                    "artist": tags.get("artist") or "", "album": tags.get("album") or "",
                    "folder": os.path.basename(os.path.dirname(fp))})
    return {"ok": True, "tracks": out, "total": len(hits), "via": "scan"}


def _files_play(cid: str) -> dict:
    """Запустить найденный локальный файл на ресивере — тем же путём, что ▶ в каталоге (UPnP, затем меню NET)."""
    from urllib.parse import quote as _q, unquote as _uq
    tree, lib = _STATE.get("tree"), _fe_lib()
    if tree is None or lib is None:
        return {"ok": False, "error": "каталог недоступен"}
    roots = _fe_roots()
    real = _fe_resolve(cid or "", roots)
    if not real or not os.path.isfile(real):
        return {"ok": False, "error": "файл не найден"}
    raw = _fe_cid_path(cid)
    pdir = os.path.dirname(raw)
    rr = [r for r in (getattr(lib, "roots", None) or []) if os.path.isdir(str(r))]
    parent = ("files" if len(rr) == 1 and os.path.realpath(str(rr[0])) == os.path.realpath(pdir)
              else "files:" + _q(pdir, safe=""))
    _browse_client_scope(tree)
    try:
        xml, _c, _t = tree.browse(parent, 0, 10000)
        rows = _parse_didl(xml or "")
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")
    want = _uq(cid)
    idx, title, url = None, os.path.basename(raw), ""
    for i, (kind, rcid, _pid, rtitle, res) in enumerate(rows):
        if kind != "container" and _uq(rcid or "") == want:
            idx, title, url = i, (rtitle or title), (res or "")
            break
    if idx is None:
        return {"ok": False, "error": "файл не найден в каталоге (обновился список папки?)"}
    if not url:
        base = (getattr(tree, "base_url", None) or "").rstrip("/")
        if not base:
            srv = _cfg().get("server") or {}
            ann = _STATE.get("announce_ip") or srv.get("announce_ip") or ""
            base = f"http://{ann}:{srv.get('port') or 8200}" if ann else ""
        if base:
            url = f"{base}/stream/{cid.replace(':', '/', 1)}"
    mgr = _rx().manager
    if not mgr.is_online():
        return {"ok": False, "error": "ресивер не в сети"}
    if not _PLAY_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "ресивер ещё выполняет предыдущую команду — подождите несколько секунд"}
    try:
        res = _play_on_receiver(mgr, parent, title, url, idx, "")
    finally:
        _PLAY_LOCK.release()
    return {"ok": bool(res.get("ok")), "error": "" if res.get("ok") else str(res.get("error") or "не удалось запустить")}


# ============================================================
#  Редактирование локальных файлов во вкладке «Каталоги» (✎): теги, переименование, удаление
# ============================================================

_FE_LIMIT_READ = 300          # сколько файлов показывать в окне «Теги» (чтение заголовков)
_FE_LIMIT_WRITE = 3000        # сколько файлов правим за один раз


def _fe_lib():
    return getattr(_STATE.get("tree"), "files", None)


def _fe_enabled() -> bool:
    """config.yaml → files.edit: false выключает кнопку ✎ и все /api/files/*. По умолчанию включено."""
    f = _cfg().get("files")
    v = f.get("edit", True) if isinstance(f, dict) else True
    return str(v).strip().lower() not in ("0", "false", "no", "off", "")


def _fe_roots():
    lib = _fe_lib()
    out = []
    for r in (getattr(lib, "roots", None) or []):
        try:
            out.append(os.path.realpath(str(r)))
        except OSError:
            continue
    return out


def _fe_cid_path(cid: str) -> str:
    from urllib.parse import unquote as _uq
    if cid.startswith("files:"):
        return _uq(cid[6:])
    if cid.startswith("file:"):
        return _uq(cid[5:])
    return ""


def _fe_resolve(cid: str, roots):
    """cid каталога/трека → путь. None — вне настроенных папок, сам корень или не существует."""
    raw = _fe_cid_path(cid or "")
    if not raw or not os.path.isabs(raw):
        return None
    parent = os.path.realpath(os.path.dirname(raw.rstrip("/")))
    real = os.path.join(parent, os.path.basename(raw.rstrip("/")))
    for r in roots:
        if parent == r or parent.startswith(r + os.sep):         # внутри корня (сам корень править нельзя)
            if os.path.lexists(real):
                return real
    return None


def _fe_natkey(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def _fe_inside(p: str, roots) -> bool:
    """Настоящий путь файла (после симлинков) лежит внутри одной из папок эмулятора."""
    if not roots:
        return True
    rp = os.path.realpath(p)
    return any(rp == r or rp.startswith(r + os.sep) for r in roots)


def _fe_expand(paths, limit: int, roots=()):
    """Файлы и папки → список аудиофайлов (папки обходятся рекурсивно, в натуральном порядке имён)."""
    from .files_lib import AUDIO_EXT
    out, seen = [], set()
    for p in paths:
        if os.path.isdir(p) and not os.path.islink(p):
            for dp, dns, fns in os.walk(p):
                dns[:] = sorted((d for d in dns if not d.startswith(".")), key=_fe_natkey)
                for fn in sorted(fns, key=_fe_natkey):
                    fp = os.path.join(dp, fn)
                    if (not fn.startswith(".") and os.path.splitext(fn)[1].lower() in AUDIO_EXT and fp not in seen
                            and _fe_inside(fp, roots)):
                        seen.add(fp)
                        out.append(fp)
                        if len(out) >= limit:
                            return out
        elif (os.path.isfile(p) and os.path.splitext(p)[1].lower() in AUDIO_EXT and p not in seen
              and _fe_inside(p, roots)):
            seen.add(p)
            out.append(p)
            if len(out) >= limit:
                return out
    return out


def _fe_unique(path: str, taken=()) -> str:
    if not os.path.lexists(path) and path not in taken:
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.lexists(f"{base} ({n}){ext}") or f"{base} ({n}){ext}" in taken:
        n += 1
    return f"{base} ({n}){ext}"


def _fe_items(form, roots):
    import json as _j
    try:
        cids = _j.loads(form.get("items") or "[]")
    except ValueError:
        cids = []
    paths, bad = [], 0
    for c in cids if isinstance(cids, list) else []:
        p = _fe_resolve(str(c), roots)
        if p is None:
            bad += 1
        elif p not in paths:
            paths.append(p)
    return paths, bad


def _pl_api(path: str, form: dict) -> dict:
    """/api/pl/{list,get,save}: режим «Плейлист» в каталогах (локальные файлы) — создание и правка плейлистов."""
    import json as _j
    lib = _fe_lib()
    if lib is None:
        return {"ok": False, "error": "папки локальных файлов не настроены"}
    if not getattr(lib, "pl_enabled", False):
        return {"ok": False, "disabled": True, "error": "Включите в настройках локальные плейлисты!"}
    op = path[len("/api/pl/"):]
    if op == "list":
        pls = lib.discover_playlists(force=True)
        return {"ok": True, "playlists": [{"id": p.id, "title": p.title, "count": len(p.tracks)} for p in pls]}
    if op == "get":
        pl = lib.get_playlist((form.get("pid") or "").strip())
        if not pl:
            return {"ok": False, "error": "Плейлист не найден"}
        return {"ok": True, "id": pl.id, "title": pl.title,
                "tracks": [{"p": t.path, "name": t.name} for t in pl.tracks]}
    if op == "save":
        try:
            raw = _j.loads(form.get("items") or "[]")
        except ValueError:
            raw = []
        items = []
        for it in (raw if isinstance(raw, list) else []):
            if isinstance(it, dict) and it.get("k") in ("f", "d") and it.get("p"):
                items.append(f'{it["k"]}:{it["p"]}')
        pl, err = lib.save_playlist(form.get("title") or "", items, pid=(form.get("pid") or "").strip())
        if err:
            return {"ok": False, "error": err}
        try:
            _STATE["tree"].bump_update_id()
        except Exception:   # noqa: BLE001
            pass
        return {"ok": True, "id": pl.id, "title": pl.title, "count": len(pl.tracks)}
    return {"ok": False, "error": "неизвестный метод"}


def _fe_handle(path: str, form: dict) -> dict:
    import json as _j
    from . import tagedit
    if not _fe_enabled() or _fe_lib() is None:
        return {"ok": False, "error": "редактирование файлов выключено (config.yaml → files.edit) или папки не настроены"}
    roots = _fe_roots()
    paths, bad = _fe_items(form, roots)
    if not paths:
        return {"ok": False, "error": "ничего не выбрано или пути вне папок эмулятора"}
    op = path[len("/api/files/"):]

    if op == "stat":
        nf = nd = na = 0
        from .files_lib import AUDIO_EXT
        for p in paths:
            if os.path.isdir(p) and not os.path.islink(p):
                nd += 1
                for _dp, dns, fns in os.walk(p):
                    nd += len(dns)
                    nf += len(fns)
                    na += sum(1 for f in fns if os.path.splitext(f)[1].lower() in AUDIO_EXT)
            else:
                nf += 1
                na += 1 if os.path.splitext(p)[1].lower() in AUDIO_EXT else 0
        return {"ok": True, "files": nf, "dirs": nd, "audio": na, "items": len(paths)}

    if op == "delete":
        import shutil
        done_f = done_d = 0
        failed = []
        for p in paths:
            try:
                if any(r == p or r.startswith(p + os.sep) for r in roots):      # папка, внутри которой лежит корень
                    raise OSError("внутри лежит корневая папка эмулятора")
                if os.path.islink(p) or os.path.isfile(p):
                    os.unlink(p)
                    done_f += 1
                elif os.path.isdir(p):
                    shutil.rmtree(p)
                    done_d += 1
                log.warning("files: удалено %s", p)
            except OSError as e:
                failed.append({"name": os.path.basename(p), "error": str(e)})
        return {"ok": not failed, "files": done_f, "dirs": done_d, "failed": failed}

    if op == "rename":
        dry = form.get("dry") == "1"
        pattern = (form.get("pattern") or "").strip()
        res, failed = [], []
        if not pattern:                                                         # одно имя (файл или папка)
            if len(paths) != 1:
                return {"ok": False, "error": "для переименования одним именем выберите один элемент"}
            p = paths[0]
            new = tagedit.clean_filename(form.get("name") or "")
            if not new:
                return {"ok": False, "error": "пустое имя"}
            if os.path.isfile(p) and os.path.splitext(new)[1].lower() != os.path.splitext(p)[1].lower():
                new += os.path.splitext(p)[1]
            target = os.path.join(os.path.dirname(p), new)
            if os.path.lexists(target) and not (os.path.normcase(target) == os.path.normcase(p) or
                                                (os.path.exists(target) and os.path.samefile(target, p))):
                return {"ok": False, "error": f"«{new}» уже существует"}
            plan = [(p, target)]
        else:                                                                    # по тегам, много файлов
            files = [x for x in paths if os.path.isfile(x)]
            plan, taken = [], set()
            for p in files[:_FE_LIMIT_WRITE]:
                try:
                    flds = tagedit.read_fields(p)
                except tagedit.TagEditError as e:
                    failed.append({"name": os.path.basename(p), "error": str(e)})
                    continue
                stem = tagedit.clean_filename(tagedit.format_pattern(pattern, flds))
                if not stem:
                    failed.append({"name": os.path.basename(p), "error": "по шаблону получилось пустое имя (нет тегов?)"})
                    continue
                tgt = os.path.join(os.path.dirname(p), stem + os.path.splitext(p)[1])
                if tgt != p:
                    tgt = _fe_unique(tgt, taken)
                taken.add(tgt)
                plan.append((p, tgt))
        if dry:
            return {"ok": True, "preview": [{"old": os.path.basename(a), "new": os.path.basename(b)} for a, b in plan[:40]],
                    "total": len(plan), "failed": failed[:10]}
        for a, b in plan:
            if a == b:
                continue
            try:
                os.rename(a, b)
                res.append({"old": os.path.basename(a), "new": os.path.basename(b)})
                log.info("files: %s → %s", a, b)
            except OSError as e:
                failed.append({"name": os.path.basename(a), "error": str(e)})
        return {"ok": not failed, "renamed": len(res), "failed": failed}

    files = _fe_expand(paths, _FE_LIMIT_READ if op == "tags/get" else _FE_LIMIT_WRITE, roots)

    if op == "tags/get":
        from urllib.parse import quote as _uq_
        rows, unsupported, common = [], 0, {}
        for p in files:
            try:
                d = tagedit.read_fields(p)
            except tagedit.TagEditError as e:
                rows.append({"name": os.path.basename(p), "error": str(e)})
                continue
            if not d.get("_format"):
                unsupported += 1
                continue
            rows.append({"name": os.path.basename(p), "fields": {k: d[k] for k in tagedit.FIELDS}, "cover": bool(d.get("_cover")),
                         "path": p})
        ok_rows = [r for r in rows if "fields" in r]
        for k in tagedit.FIELDS:
            vals = {r["fields"][k] for r in ok_rows}
            common[k] = (next(iter(vals)) if len(vals) == 1 else None) if ok_rows else ""
        return {"ok": True, "count": len(files), "readable": len(ok_rows), "unsupported": unsupported,
                "errors": [r for r in rows if "error" in r][:10], "common": common,
                "labels": tagedit.FIELD_LABELS, "fields": tagedit.FIELDS,
                "names": [r["name"] for r in ok_rows][:6], "truncated": len(files) >= _FE_LIMIT_READ,
                "cover": any(r.get("cover") for r in ok_rows),
                "cover_cid": next(("file:" + _uq_(r["path"], safe="") for r in ok_rows if r.get("cover")), "")}

    if op == "tags/set":
        try:
            changes = _j.loads(form.get("changes") or "{}")
        except ValueError:
            changes = {}
        changes = {k: str(v) for k, v in (changes.items() if isinstance(changes, dict) else []) if k in tagedit.FIELDS}
        pat = (form.get("fromname") or "").strip()
        numbering = form.get("number") == "1"
        try:
            start = int(form.get("number_start") or 1)
        except ValueError:
            start = 1
        with_total = form.get("number_total") == "1"
        cover_op = (form.get("cover") or "").strip()       # "" — не трогать, "delete" — удалить, "set" — заменить (cover_data)
        cover_bytes = None
        if cover_op == "set":
            import base64 as _b64
            try:
                cover_bytes = _b64.b64decode(form.get("cover_data") or "", validate=False)
            except Exception:   # noqa: BLE001
                cover_bytes = b""
            if not cover_bytes or len(cover_bytes) > 8 * 1024 * 1024:
                return {"ok": False, "error": "обложка не получена или больше 8 МБ"}
            try:
                tagedit._img_mime(cover_bytes)
            except tagedit.TagEditError as e:
                return {"ok": False, "error": str(e)}
        elif cover_op == "delete":
            cover_bytes = b""
        done, skipped, failed, n = 0, 0, [], 0
        sup = [p for p in files if tagedit.detect(p)]
        for p in files:
            if not tagedit.detect(p):
                skipped += 1
                continue
            flds: dict = {}
            if pat:
                flds.update(tagedit.parse_pattern(pat, os.path.splitext(os.path.basename(p))[0]))
            flds.update(changes)
            if numbering:
                flds["track"] = str(start + n) + (f"/{len(sup)}" if with_total else "")
            n += 1
            if cover_bytes is not None:
                if cover_bytes == b"" and not flds and not tagedit.read_fields(p).get("_cover"):
                    continue                                   # обложки и так нет, больше ничего не меняем — файл не трогаем
                flds["_cover"] = cover_bytes
            if not flds:
                continue
            try:
                tagedit.write_fields(p, flds)
                done += 1
            except (tagedit.TagEditError, OSError) as e:
                failed.append({"name": os.path.basename(p), "error": str(e)})
        log.info("files: теги записаны в %d файл(ов), ошибок %d", done, len(failed))
        if cover_bytes is not None:
            try:
                cv = getattr(_STATE.get("tree"), "covers_svc", None)
                if cv is not None:
                    cv.invalidate()                            # DLNA не должен отдавать старую обложку из кэша
            except Exception:   # noqa: BLE001
                log.debug("covers invalidate", exc_info=True)
        return {"ok": not failed, "done": done, "skipped": skipped, "failed": failed[:10], "nfailed": len(failed)}

    return {"ok": False, "error": "неизвестная операция"}


def _fe_origin_ok(handler) -> bool:
    """Запросы, меняющие файлы, принимаем только со страницы самого эмулятора (защита от чужих сайтов в браузере)."""
    from urllib.parse import urlparse as _up
    host = (handler.headers.get("Host") or "").strip().lower()
    for h in ("Origin", "Referer"):
        v = handler.headers.get(h)
        if v:
            return _up(v).netloc.lower() == host
    return True



_PL_HTML = """
<div class="pl-start" id="pl-start"><button type="button" class="pl-btn" id="pl-btn" title="Создать или изменить локальный плейлист">&#127925; Плейлист</button></div>
<div class="pl-top" id="pl-bar" hidden>
  <span class="pl-title">&#127925; <b id="pl-name"></b> &middot; <span id="pl-cnt">0</span></span>
  <button type="button" id="pl-all">Все</button><button type="button" id="pl-none">Снять</button>
  <button type="button" id="pl-ord" title="Порядок треков, название">&#8597; Порядок</button>
  <button type="button" id="pl-save" class="pl-primary" title="Сохранить плейлист">&#10003; Сохранить</button>
  <button type="button" id="pl-cancel" title="Отменить">&#10005;</button>
</div>
<div class="pl-modal" id="pl-modal" hidden><div class="pl-box" id="pl-box" role="dialog" aria-modal="true"></div></div>
"""

_PL_CSS = """
.pl-start{display:flex;margin:0 0 8px}
body.embed .pl-start,body.pl-on .pl-start{display:none}
.pl-btn{font:inherit;font-size:13px;padding:7px 12px;border-radius:10px;border:1px solid var(--line2);background:transparent;color:var(--text);cursor:pointer;white-space:nowrap}
.pl-btn:hover{background:var(--card2)}
.fe-top .pl-btn{height:36px;padding:0 12px}
body.pl-on .fe-top{display:none!important}
.pl-top{position:sticky;top:0;z-index:21;display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 0;margin:-4px 0 8px;background:var(--bg);font-size:12.5px;color:var(--muted)}
.pl-top[hidden]{display:none}
.pl-title{flex:1 1 100%;color:var(--text);font-size:13.5px;word-break:break-word}
.pl-top button,.pl-box button{font:inherit;font-size:12.5px;padding:6px 11px;border-radius:9px;border:1px solid var(--line2);background:transparent;color:var(--text);cursor:pointer}
.pl-top button:hover,.pl-box button:hover{background:var(--card2)}
.pl-top button.pl-primary,.pl-box button.pl-primary{background:var(--acc);color:var(--acc-fg);border-color:var(--acc)}
body.pl-frame #pl-save{display:none}
.pl-chk{display:none;align-items:center;flex:none;padding:0 2px;cursor:pointer}
.pl-on .pl-chk{display:flex}
.pl-chk input{width:18px;height:18px;margin:0;cursor:pointer}
.fe-row{display:flex;align-items:stretch;gap:8px}
.fe-row>a{flex:1;min-width:0}
.pl-on .b-track{cursor:pointer}
.pl-on .b-track.pl-picked,.pl-on .fe-row.pl-picked>a{border-color:var(--acc);background:var(--card2)}
.pl-modal{position:fixed;inset:0;z-index:100;display:flex;justify-content:center;padding:14px;background:rgba(0,0,0,.55);overflow-y:auto;overscroll-behavior:contain}
.pl-modal[hidden]{display:none}
.pl-box{width:min(560px,100%);flex:none;margin:auto;box-sizing:border-box;background:var(--card);border:1px solid var(--line2);border-radius:14px;padding:16px 18px;box-shadow:0 20px 60px rgba(0,0,0,.6)}
.pl-box h3{margin:0 0 4px;font-size:16px}
.pl-sub{font-size:12.5px;color:var(--muted);margin:2px 0 10px}
.pl-sec{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin:16px 0 6px}
.pl-box input[type=text]{width:100%;box-sizing:border-box;padding:8px 10px;border-radius:9px;border:1px solid var(--line2);background:var(--bg);color:var(--text);font:inherit;font-size:14px}
.pl-act{display:flex;justify-content:flex-end;gap:8px;margin-top:12px;flex-wrap:wrap}
.pl-msg{margin:8px 0 0;font-size:12.5px;color:var(--muted)}
.pl-msg.err{color:#e5827f}
.pl-ex-row{display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--line)}
.pl-ex-t{flex:1;min-width:0;word-break:break-word;font-size:13.5px}
.pl-ex-t small{color:var(--muted);margin-left:6px}
.pl-ord-list{max-height:52vh;overflow:auto;border:1px solid var(--line);border-radius:10px;margin-top:10px}
.pl-ord-row{display:flex;align-items:center;gap:8px;padding:6px 8px;border-bottom:1px solid var(--line)}
.pl-ord-row:last-child{border-bottom:none}
.pl-ord-n{flex:none;width:2.2em;text-align:right;color:var(--muted);font-size:12px}
.pl-ord-t{flex:1;min-width:0;font-size:13px;word-break:break-word}
.pl-ord-t small{display:block;color:var(--muted);font-size:11px;word-break:break-all}
.pl-ord-b{display:flex;gap:4px;flex:none}
.pl-ord-b button{padding:4px 8px!important;min-width:30px}
.pl-toast{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:130;max-width:92vw;padding:10px 16px;border-radius:12px;background:var(--card2);border:1px solid var(--line2);font-size:13.5px;box-shadow:0 10px 30px rgba(0,0,0,.45)}
.pl-toast.err{border-color:#c0504d}
.pl-box [hidden],.pl-top [hidden]{display:none!important}
"""

_PL_JS = r"""
(function(){
'use strict';
var $=function(i){return document.getElementById(i);};
var body=document.body,CFG=window.PL_CFG||{},KEY='pl-draft',D=null;
var inFrame=false;try{inFrame=window.parent!==window;}catch(e){inFrame=true;}
if(inFrame)body.classList.add('pl-frame');
var pmodal=$('pl-modal'),pbox=$('pl-box');
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function post(url,data){var b=[],k;for(k in data)b.push(encodeURIComponent(k)+'='+encodeURIComponent(data[k]));
  return fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:b.join('&')}).then(function(r){return r.json();});}
function toast(t,err){var d=document.createElement('div');d.className='pl-toast'+(err?' err':'');d.textContent=t;document.body.appendChild(d);setTimeout(function(){d.remove();},err?6000:3500);}
function base(p){var a=String(p).replace(/[\\/]+$/,'').split(/[\\/]/);return a[a.length-1]||p;}
function pathOf(cid){try{return decodeURIComponent(String(cid).replace(/^files?:/,''));}catch(e){return String(cid).replace(/^files?:/,'');}}
function loadD(){try{D=JSON.parse(sessionStorage.getItem(KEY)||'null');}catch(e){D=null;}}
function saveD(){try{if(D)sessionStorage.setItem(KEY,JSON.stringify(D));else sessionStorage.removeItem(KEY);}catch(e){}}
function idx(k,p){if(!D)return -1;for(var i=0;i<D.items.length;i++)if(D.items[i].k===k&&D.items[i].p===p)return i;return -1;}
function rowsEls(){return Array.prototype.slice.call(document.querySelectorAll('[data-cid]'));}
function rowKP(r){return {k:r.getAttribute('data-kind')==='dir'?'d':'f',p:pathOf(r.getAttribute('data-cid')),n:r.getAttribute('data-name')||''};}
function isOn(){return !!D&&body.classList.contains('pl-on');}
function notify(){try{if(inFrame)parent.postMessage('pl-state',location.origin);}catch(e){}}
function sync(){
  rowsEls().forEach(function(r){var c=r.querySelector('.pl-sel');if(!c)return;var kp=rowKP(r);c.checked=!!D&&idx(kp.k,kp.p)>=0;r.classList.toggle('pl-picked',c.checked);});
  $('pl-cnt').textContent=D?D.items.length:0;$('pl-name').textContent=D?D.name:'';
  var b=$('pl-btn');if(b)b.innerHTML=isOn()?'&#10003; Сохранить':'&#127925; Плейлист';
  notify();   /* страница плеера обновляет кнопку: «✓ Сохранить (N)» */
}
function setOn(on){
  body.classList.toggle('pl-on',on);$('pl-bar').hidden=!on;
  if(on&&window.feSet){try{window.feSet(false);}catch(e){}}
  sync();
}
function end(){D=null;saveD();setOn(false);}
function dlg(html){pbox.innerHTML=html;pmodal.hidden=false;pmodal.scrollTop=0;}
function closeDlg(){pmodal.hidden=true;pbox.innerHTML='';}
function touch(){return window.matchMedia&&window.matchMedia('(pointer:coarse)').matches;}   /* на телефоне фокус сразу открывает клавиатуру и сжимает окно */
function pmsg(t,err){var m=pbox.querySelector('.pl-msg');if(m){m.className='pl-msg'+(err?' err':'');m.textContent=t;}}
pmodal.addEventListener('mousedown',function(e){if(e.target===pmodal)closeDlg();});
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&!pmodal.hidden)closeDlg();});

/* ---------- старт: название нового или выбор существующего ---------- */
function startDialog(){
  dlg('<h3>&#127925; Плейлист</h3><p class="pl-sub">Введите название — затем отметьте папки и файлы галочками (можно переходить по каталогам) и нажмите &#10003;.</p>'
    +'<input type="text" id="pl-new" maxlength="80" placeholder="Название плейлиста, например: Дорога" autocomplete="off">'
    +'<div class="pl-msg"></div><div class="pl-act"><button type="button" id="pl-x">Отмена</button><button type="button" class="pl-primary" id="pl-ok">Создать</button></div>'
    +'<div class="pl-sec" id="pl-ex-h" hidden>Изменить существующий</div><div id="pl-ex"></div>');
  var inp=$('pl-new');if(!touch())inp.focus();
  $('pl-x').onclick=closeDlg;
  function create(){
    var n=inp.value.trim();if(!n){pmsg('Введите название плейлиста',true);return;}
    D={name:n,pid:'',items:[]};saveD();closeDlg();setOn(true);
  }
  $('pl-ok').onclick=create;
  inp.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();create();}});
  fetch('/api/pl/list',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    if(!j||!j.ok||!j.playlists||!j.playlists.length)return;
    $('pl-ex-h').hidden=false;
    $('pl-ex').innerHTML=j.playlists.map(function(p){
      return '<div class="pl-ex-row"><span class="pl-ex-t">'+esc(p.title)+'<small>'+p.count+' тр.</small></span><button type="button" data-pid="'+esc(p.id)+'">Изменить</button></div>';
    }).join('');
  }).catch(function(){});
  $('pl-ex').onclick=function(e){
    var b=e.target.closest&&e.target.closest('button[data-pid]');if(!b)return;
    b.disabled=true;pmsg('Загружаю плейлист…');
    post('/api/pl/get',{pid:b.getAttribute('data-pid')}).then(function(j){
      if(!j||!j.ok){b.disabled=false;pmsg((j&&j.error)||'Не удалось открыть плейлист',true);return;}
      D={name:j.title,pid:j.id,items:(j.tracks||[]).map(function(t){return {k:'f',p:t.p,n:t.name};})};
      saveD();closeDlg();setOn(true);orderDialog();
    }).catch(function(){b.disabled=false;pmsg('Нет связи с сервером',true);});
  };
}

/* ---------- порядок треков и название ---------- */
var undo=null;
function renderOrder(keep){
  var lst=pbox.querySelector('.pl-ord-list'),top=lst?lst.scrollTop:0;
  var h=D.items.map(function(x,i){
    return '<div class="pl-ord-row"><span class="pl-ord-n">'+(i+1)+'</span><span class="pl-ord-t">'+(x.k==='d'?'&#128193; ':'&#127925; ')+esc(x.n||base(x.p))
      +(x.k==='d'?' <small>все файлы внутри</small>':'')+'<small>'+esc(x.p)+'</small></span>'
      +'<span class="pl-ord-b"><button type="button" data-a="top" data-i="'+i+'" title="В начало">&#10514;</button>'
      +'<button type="button" data-a="up" data-i="'+i+'" title="Выше">&#8593;</button>'
      +'<button type="button" data-a="dn" data-i="'+i+'" title="Ниже">&#8595;</button>'
      +'<button type="button" data-a="bot" data-i="'+i+'" title="В конец">&#10515;</button>'
      +'<button type="button" data-a="rm" data-i="'+i+'" title="Убрать">&#10005;</button></span></div>';
  }).join('');
  var el=pbox.querySelector('.pl-ord-list');
  el.innerHTML=h||'<p class="pl-msg" style="padding:10px">Пока ничего не выбрано — отметьте папки и файлы в каталогах.</p>';
  el.scrollTop=keep?top:0;
  pbox.querySelector('#pl-ord-cnt').textContent=D.items.length;
}
function orderDialog(){
  if(!D)return;
  dlg('<h3>Порядок и название</h3><p class="pl-sub">В плейлисте: <b id="pl-ord-cnt">0</b>. Папки добавляют все файлы внутри (по порядку имён).</p>'
    +'<input type="text" id="pl-ord-name" maxlength="80" value="'+esc(D.name)+'">'
    +'<div class="pl-act" style="justify-content:flex-start"><button type="button" id="pl-sh">&#128256; Перемешать</button><button type="button" id="pl-un" hidden>&#8617; Вернуть порядок</button></div>'
    +'<div class="pl-msg"></div><div class="pl-ord-list"></div>'
    +'<div class="pl-act"><button type="button" class="pl-primary" id="pl-done">Готово</button></div>');
  renderOrder(false);undo=null;
  $('pl-ord-name').oninput=function(){D.name=this.value;saveD();sync();};
  $('pl-done').onclick=function(){if(!D.name.trim()){pmsg('Введите название плейлиста',true);return;}closeDlg();sync();notify();};
  $('pl-sh').onclick=function(){
    if(!D.items.length)return;var btn=this;btn.disabled=true;pmsg('Перемешиваю…');
    post('/usb/shuffle',{items:D.items.map(function(x){return x.k+':'+x.p;}).join('\n')}).then(function(j){
      btn.disabled=false;
      if(!j||j.error||!j.items){pmsg((j&&j.error)||'Не удалось перемешать',true);return;}
      undo=D.items.slice();D.items=j.items.map(function(p){return {k:'f',p:p,n:base(p)};});
      saveD();renderOrder(false);sync();$('pl-un').hidden=false;
      pmsg('Перемешано: '+j.items.length+' треков'+(j.expanded?' (папки раскрыты в файлы)':'')+'. Не забудьте сохранить плейлист.');
    }).catch(function(){btn.disabled=false;pmsg('Нет связи с сервером',true);});
  };
  $('pl-un').onclick=function(){if(!undo)return;D.items=undo;undo=null;saveD();renderOrder(false);sync();this.hidden=true;pmsg('Порядок возвращён.');};
}
pbox.addEventListener('click',function(e){
  var b=e.target.closest&&e.target.closest('button[data-a]');if(!b||!D)return;
  var a=b.getAttribute('data-a'),i=+b.getAttribute('data-i'),it=D.items,x;
  if(isNaN(i)||i<0||i>=it.length)return;
  if(a==='rm')it.splice(i,1);
  else if(a==='up'&&i>0){x=it[i];it[i]=it[i-1];it[i-1]=x;}
  else if(a==='dn'&&i<it.length-1){x=it[i];it[i]=it[i+1];it[i+1]=x;}
  else if(a==='top'&&i>0){x=it.splice(i,1)[0];it.unshift(x);}
  else if(a==='bot'&&i<it.length-1){x=it.splice(i,1)[0];it.push(x);}
  saveD();renderOrder(true);sync();
});

/* ---------- сохранение / отмена ---------- */
function save(){
  if(!D)return;
  if(!D.name.trim()){orderDialog();return;}
  if(!D.items.length){toast('Выберите хотя бы один файл или каталог',true);return;}
  var s=$('pl-save');if(s)s.disabled=true;
  post('/api/pl/save',{title:D.name,pid:D.pid||'',items:JSON.stringify(D.items.map(function(x){return {k:x.k,p:x.p};}))}).then(function(j){
    if(s)s.disabled=false;
    if(j&&j.ok){toast('Плейлист «'+j.title+'» сохранён: '+j.count+' треков');end();}
    else toast((j&&j.error)||'Не удалось сохранить плейлист',true);
  }).catch(function(){if(s)s.disabled=false;toast('Нет связи с сервером',true);});
}
function cancel(){
  if(!D||!D.items.length){end();return;}
  dlg('<h3>Отменить плейлист?</h3><p class="pl-sub">Выбранное ('+D.items.length+') будет сброшено, плейлист не сохранится.</p>'
    +'<div class="pl-act"><button type="button" id="pl-keep">Продолжить</button><button type="button" class="pl-primary" id="pl-drop">Сбросить</button></div>');
  $('pl-keep').onclick=closeDlg;$('pl-drop').onclick=function(){closeDlg();end();};
}

/* ---------- выбор галочками ---------- */
document.addEventListener('change',function(e){
  var t=e.target;if(!t.classList||!t.classList.contains('pl-sel')||!D)return;
  var r=t.closest('[data-cid]');if(!r)return;var kp=rowKP(r),i=idx(kp.k,kp.p);
  if(t.checked&&i<0)D.items.push(kp);if(!t.checked&&i>=0)D.items.splice(i,1);
  saveD();sync();
});
document.addEventListener('click',function(e){   /* клик по строке трека ставит/снимает галочку (▶ работает как обычно) */
  if(!isOn())return;
  var row=e.target.closest&&e.target.closest('.b-track[data-cid]');
  if(!row||e.target.closest('a,button,input,label,form'))return;
  var c=row.querySelector('.pl-sel');if(c){c.checked=!c.checked;c.dispatchEvent(new Event('change',{bubbles:true}));}
});
function bulk(on){rowsEls().forEach(function(r){var c=r.querySelector('.pl-sel');if(c&&c.checked!==on){c.checked=on;c.dispatchEvent(new Event('change',{bubbles:true}));}});}
$('pl-all').onclick=function(){bulk(true);};
$('pl-none').onclick=function(){bulk(false);};
$('pl-ord').onclick=orderDialog;
$('pl-save').onclick=save;
$('pl-cancel').onclick=cancel;

/* ---------- вход ---------- */
function click(){   /* кнопка «Плейлист»: старт; в режиме плейлиста ту же кнопку заменяет «✓ Сохранить» */
  if(!CFG.enabled){toast('Включите в настройках локальные плейлисты!',true);return;}
  if(isOn())save();else startDialog();
}
var btn=$('pl-btn');
if(btn){
  btn.onclick=click;
  var ft=$('fe-top'),pen=$('fe-pen');
  if(ft&&pen&&!body.classList.contains('embed')){ft.insertBefore(btn,pen);$('pl-start').style.display='none';}   /* между «Каталоги» и ✎ */
}
window.plState=function(){return {local:true,enabled:!!CFG.enabled,on:isOn(),n:D?D.items.length:0,name:D?D.name:''};};
window.plClick=click;window.plSave=save;window.plCancel=cancel;window.plOrder=orderDialog;
loadD();
if(D&&CFG.enabled)setOn(true);else if(D){D=null;saveD();}
else sync();
})();
"""


_FE_CSS = """
.fe-top{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:8px 0;margin:-4px 0 8px;background:var(--bg)}
.fe-pen{width:36px;height:36px;border-radius:10px;border:1px solid var(--line2);background:transparent;color:var(--text);font-size:16px;cursor:pointer;line-height:1;padding:0}
.fe-pen:hover,.fe-on .fe-pen{background:var(--card2)}
.fe-tools{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12.5px;color:var(--muted)}
.fe-tools[hidden]{display:none}
.fe-tools button,.fe-box button{font:inherit;font-size:12.5px;padding:6px 11px;border-radius:9px;border:1px solid var(--line2);background:transparent;color:var(--text);cursor:pointer}
.fe-tools button:hover:not(:disabled),.fe-box button:hover:not(:disabled){background:var(--card2)}
.fe-tools button:disabled,.fe-box button:disabled{opacity:.4;cursor:default}
.fe-tools .fe-danger,.fe-box .fe-danger{border-color:#c0504d;color:#e5827f}
.fe-q{display:none;flex:none;align-items:center;justify-content:center;width:32px;border-radius:9px;border:1px solid var(--line2);background:transparent;color:var(--text);cursor:pointer;padding:0;font-size:14px}
.fe-q:hover{background:var(--card2)}
.fe-on .fe-q{display:flex}
body.embed .fe-top{display:none}
body.embed.fe-on .fe-top{display:flex}
.b-ed-chk{display:none;align-items:center;flex:none;padding:0 2px;cursor:pointer}
.fe-on .b-ed-chk{display:flex}
.b-ed-chk input{width:18px;height:18px;margin:0;cursor:pointer}
.fe-row{display:flex;align-items:stretch;gap:8px}
.fe-row>a{flex:1;min-width:0}
.fe-on .b-track{cursor:pointer}
.fe-on .b-track.fe-picked,.fe-on .fe-row.fe-picked>a{border-color:var(--acc);background:var(--card2)}
.fe-modal{position:fixed;inset:0;z-index:100;display:flex;justify-content:center;padding:14px;background:rgba(0,0,0,.55);overflow-y:auto;overscroll-behavior:contain}
.fe-modal[hidden]{display:none}
.fe-box{width:min(520px,100%);flex:none;margin:auto;box-sizing:border-box;background:var(--card);border:1px solid var(--line2);border-radius:14px;padding:16px 18px;box-shadow:0 20px 60px rgba(0,0,0,.6)}
.fe-box h3{margin:0 0 4px;font-size:16px}
.fe-box .fe-sub{font-size:12px;color:var(--muted);margin:0 0 12px;word-break:break-word}
.fe-box label.fe-f{display:block;font-size:12px;color:var(--muted);margin:8px 0 3px}
.fe-box input[type=text],.fe-box input[type=number]{width:100%;box-sizing:border-box;padding:8px 10px;border-radius:9px;border:1px solid var(--line2);background:var(--bg);color:var(--text);font:inherit;font-size:14px}
.fe-box .fe-grid{display:grid;grid-template-columns:1fr 1fr;gap:0 10px}
.fe-box .fe-grid .fe-wide{grid-column:1/-1}
.fe-box .fe-opt{display:flex;align-items:center;gap:8px;margin:10px 0 0;font-size:13px;color:var(--text)}
.fe-box .fe-opt input[type=text],.fe-box .fe-opt input[type=number]{width:auto;flex:1;min-width:0}
.fe-box .fe-act{display:flex;justify-content:flex-end;gap:8px;margin-top:16px}
.fe-box .fe-msg{margin:10px 0 0;font-size:12.5px;color:var(--muted);white-space:pre-wrap;word-break:break-word}
.fe-box .fe-msg.err{color:#e5827f}
.fe-box .fe-prev{margin-top:8px;max-height:180px;overflow:auto;font-size:12px;color:var(--muted);border:1px solid var(--line);border-radius:9px;padding:6px 9px}
.fe-box .fe-prev div{padding:2px 0;word-break:break-word}
.fe-box .fe-prev b{color:var(--text);font-weight:500}
.fe-box .fe-spin{display:inline-block;width:13px;height:13px;border:2px solid var(--line2);border-top-color:var(--text);border-radius:50%;animation:fespin .8s linear infinite;vertical-align:-2px;margin-right:6px}
@keyframes fespin{to{transform:rotate(360deg)}}
.fe-toast{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:120;padding:10px 16px;border-radius:12px;background:var(--card2);border:1px solid var(--line2);font-size:13.5px;box-shadow:0 10px 30px rgba(0,0,0,.45)}
.fe-toast.err{border-color:#c0504d}
.fe-box [hidden]{display:none!important}
.fe-cover{display:flex;gap:12px;align-items:flex-start;margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
.fe-cov-img{width:84px;height:84px;flex:none;border-radius:10px;background:var(--bg);border:1px solid var(--line2);overflow:hidden;display:flex;align-items:center;justify-content:center;font-size:12px;color:var(--muted)}
.fe-cov-img img{width:100%;height:100%;object-fit:cover;display:block}
.fe-cov-side{min-width:0;flex:1}
.fe-cov-st{font-size:12.5px;color:var(--muted);margin:4px 0 8px}
.fe-cov-btns{display:flex;gap:6px;flex-wrap:wrap}
.fe-crop-box{width:min(620px,100%)}
.fe-ar{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px}
.fe-ar button.on{background:var(--card2);border-color:var(--acc)}
.fe-stage-w{display:flex;justify-content:center}
.fe-stage{position:relative;overflow:hidden;background:#000;touch-action:none;user-select:none;-webkit-user-select:none}
.fe-stage img{display:block;pointer-events:none}
.fe-rect{position:absolute;box-shadow:0 0 0 9999px rgba(0,0,0,.6);outline:2px solid #fff;cursor:move;touch-action:none;box-sizing:border-box}
.fe-rect i{position:absolute;width:20px;height:20px;background:#fff;border:2px solid #000;box-sizing:border-box;border-radius:4px;touch-action:none}
.fe-rect i[data-c=tl]{left:-10px;top:-10px;cursor:nwse-resize}
.fe-rect i[data-c=tr]{right:-10px;top:-10px;cursor:nesw-resize}
.fe-rect i[data-c=bl]{left:-10px;bottom:-10px;cursor:nesw-resize}
.fe-rect i[data-c=br]{right:-10px;bottom:-10px;cursor:nwse-resize}
.fe-ci{margin:8px 0 0;font-size:12.5px;color:var(--muted);text-align:center}
"""

# Логотип: облако-стриминг поверх «DLNA-сервера» — эмулятор подменяет DLNA-источник онлайн-стримингом
_LOGO_SVG = '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><defs><linearGradient id="dgi" x1="112" y1="102" x2="400" y2="300" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#3DF2C8"/><stop offset="1" stop-color="#5B8CFF"/></linearGradient></defs><rect width="512" height="512" rx="112" fill="#15171D"/><rect x="96" y="276" width="320" height="126" rx="30" fill="#3A3F4E"/><rect x="226" y="334" width="138" height="18" rx="9" fill="#262A36"/><circle cx="142" cy="343" r="10" fill="#3DF2C8"/><circle cx="178" cy="343" r="10" fill="#6B7280"/><rect x="96" y="174" width="320" height="142" rx="71" fill="#15171D"/><circle cx="200" cy="196" r="76" fill="#15171D"/><circle cx="298" cy="178" r="92" fill="#15171D"/><rect x="112" y="190" width="288" height="110" rx="55" fill="url(#dgi)"/><circle cx="200" cy="196" r="60" fill="url(#dgi)"/><circle cx="298" cy="178" r="76" fill="url(#dgi)"/><polygon points="230,176 230,246 292,211" fill="#15171D" stroke="#15171D" stroke-width="12" stroke-linejoin="round"/></svg>'
_LOGO_FAVICON = 'data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20viewBox%3D%220%200%20512%20512%22%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22dgf%22%20x1%3D%22112%22%20y1%3D%22102%22%20x2%3D%22400%22%20y2%3D%22300%22%20gradientUnits%3D%22userSpaceOnUse%22%3E%3Cstop%20offset%3D%220%22%20stop-color%3D%22%233DF2C8%22%2F%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%235B8CFF%22%2F%3E%3C%2FlinearGradient%3E%3C%2Fdefs%3E%3Crect%20width%3D%22512%22%20height%3D%22512%22%20rx%3D%22112%22%20fill%3D%22%2315171D%22%2F%3E%3Crect%20x%3D%2296%22%20y%3D%22276%22%20width%3D%22320%22%20height%3D%22126%22%20rx%3D%2230%22%20fill%3D%22%233A3F4E%22%2F%3E%3Crect%20x%3D%22226%22%20y%3D%22334%22%20width%3D%22138%22%20height%3D%2218%22%20rx%3D%229%22%20fill%3D%22%23262A36%22%2F%3E%3Ccircle%20cx%3D%22142%22%20cy%3D%22343%22%20r%3D%2210%22%20fill%3D%22%233DF2C8%22%2F%3E%3Ccircle%20cx%3D%22178%22%20cy%3D%22343%22%20r%3D%2210%22%20fill%3D%22%236B7280%22%2F%3E%3Crect%20x%3D%2296%22%20y%3D%22174%22%20width%3D%22320%22%20height%3D%22142%22%20rx%3D%2271%22%20fill%3D%22%2315171D%22%2F%3E%3Ccircle%20cx%3D%22200%22%20cy%3D%22196%22%20r%3D%2276%22%20fill%3D%22%2315171D%22%2F%3E%3Ccircle%20cx%3D%22298%22%20cy%3D%22178%22%20r%3D%2292%22%20fill%3D%22%2315171D%22%2F%3E%3Crect%20x%3D%22112%22%20y%3D%22190%22%20width%3D%22288%22%20height%3D%22110%22%20rx%3D%2255%22%20fill%3D%22url%28%23dgf%29%22%2F%3E%3Ccircle%20cx%3D%22200%22%20cy%3D%22196%22%20r%3D%2260%22%20fill%3D%22url%28%23dgf%29%22%2F%3E%3Ccircle%20cx%3D%22298%22%20cy%3D%22178%22%20r%3D%2276%22%20fill%3D%22url%28%23dgf%29%22%2F%3E%3Cpolygon%20points%3D%22230%2C176%20230%2C246%20292%2C211%22%20fill%3D%22%2315171D%22%20stroke%3D%22%2315171D%22%20stroke-width%3D%2212%22%20stroke-linejoin%3D%22round%22%2F%3E%3C%2Fsvg%3E'


_FE_HTML = """
<div class="fe-top" id="fe-top">
  <button type="button" class="fe-pen" id="fe-pen" title="Редактировать: теги, переименование, удаление" aria-label="Редактировать">&#9998;</button>
  <div class="fe-tools" id="fe-tools" hidden>
    <span id="fe-cnt">Выбрано: 0</span>
    <button type="button" id="fe-all">Все</button><button type="button" id="fe-none">Снять</button>
    <button type="button" id="fe-tags" disabled title="Редактировать теги выбранных файлов (папки — все файлы внутри)">&#127991; Теги</button>
    <button type="button" id="fe-ren" disabled title="Переименовать">&#9998; Имя</button>
    <button type="button" id="fe-del" class="fe-danger" disabled title="Удалить выбранное с накопителя">&#128465; Удалить</button>
  </div>
</div>
<div class="fe-modal" id="fe-modal" hidden><div class="fe-box" id="fe-box" role="dialog" aria-modal="true"></div></div>
<div class="fe-modal" id="fe-crop-m" hidden style="z-index:110"><div class="fe-box fe-crop-box" id="fe-crop-box" role="dialog" aria-modal="true"></div></div>
"""

_FE_JS = r"""
(function(){
'use strict';
var $=function(i){return document.getElementById(i);};
var body=document.body,modal=$('fe-modal'),box=$('fe-box');
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function post(url,data){var b=[],k;for(k in data)b.push(encodeURIComponent(k)+'='+encodeURIComponent(data[k]));
  return fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:b.join('&')}).then(function(r){return r.json();});}
function toast(t,err){var d=document.createElement('div');d.className='fe-toast'+(err?' err':'');d.textContent=t;document.body.appendChild(d);setTimeout(function(){d.remove();},err?6000:3200);}
function reload(){   /* не location.reload(): страница могла прийти ответом на POST (▶) — Firefox спросил бы «повторить отправку» и запустил трек заново */
  try{parent.postMessage('rx-loading',location.origin);}catch(e){}
  var wr=$('b-wrap'),oid=wr&&wr.getAttribute('data-oid');
  if(oid){location.replace('/browse?id='+encodeURIComponent(oid)+'&start='+(wr.getAttribute('data-start')||0)+(body.classList.contains('embed')?'&embed=1':''));}
  else location.replace(location.pathname+location.search);
}
function rows(){return Array.prototype.slice.call(document.querySelectorAll('[data-cid]'));}
function picked(){return rows().filter(function(r){var c=r.querySelector('.fe-sel');return c&&c.checked;});}
function items(){return JSON.stringify(picked().map(function(r){return r.getAttribute('data-cid');}));}
function upd(){
  var p=picked(),n=p.length,onlyFiles=p.every(function(r){return r.getAttribute('data-kind')==='file';});
  $('fe-cnt').textContent='Выбрано: '+n;
  $('fe-tags').disabled=!n;$('fe-del').disabled=!n;
  $('fe-ren').disabled=!(n===1||(n>1&&onlyFiles));
  rows().forEach(function(r){var c=r.querySelector('.fe-sel');r.classList.toggle('fe-picked',!!(c&&c.checked));});
}
function setEdit(on){
  if(on&&body.classList.contains('pl-on'))return;   /* идёт создание плейлиста */
  body.classList.toggle('fe-on',on);$('fe-tools').hidden=!on;
  try{sessionStorage.setItem('fe-on',on?'1':'');}catch(e){}
  if(!on){rows().forEach(function(r){var c=r.querySelector('.fe-sel');if(c)c.checked=false;});}
  upd();
}
$('fe-pen').onclick=function(){setEdit(!body.classList.contains('fe-on'));};
$('fe-all').onclick=function(){rows().forEach(function(r){var c=r.querySelector('.fe-sel');if(c)c.checked=true;});upd();};
$('fe-none').onclick=function(){rows().forEach(function(r){var c=r.querySelector('.fe-sel');if(c)c.checked=false;});upd();};
document.addEventListener('change',function(e){if(e.target.classList&&e.target.classList.contains('fe-sel'))upd();});
document.addEventListener('click',function(e){   /* в режиме правки клик по строке трека ставит/снимает галочку (▶ работает как обычно) */
  if(!body.classList.contains('fe-on'))return;
  var row=e.target.closest&&e.target.closest('.b-track[data-cid]');
  if(!row||e.target.closest('a,button,input,label,form'))return;
  var c=row.querySelector('.fe-sel');if(c){c.checked=!c.checked;upd();}
});
function openBox(html){box.innerHTML=html;modal.hidden=false;modal.scrollTop=0;var f=box.querySelector('input[type=text],input[type=number]');
  var touch=window.matchMedia&&window.matchMedia('(pointer:coarse)').matches;   /* на телефоне фокус сразу открывает клавиатуру и сжимает окно */
  if(f&&!touch){f.focus();if(f.select)f.select();}}
function closeBox(){modal.hidden=true;box.innerHTML='';}
modal.addEventListener('mousedown',function(e){if(e.target===modal)closeBox();});
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&!modal.hidden)closeBox();});
function msg(t,err){var m=box.querySelector('.fe-msg');if(!m)return;m.className='fe-msg'+(err?' err':'');m.innerHTML=t;}
function busy(on,t){var b=box.querySelectorAll('button');Array.prototype.forEach.call(b,function(x){x.disabled=on;});if(on)msg('<span class="fe-spin"></span>'+esc(t||'Подождите…'));}
function errList(f){return (f||[]).map(function(x){return '• '+esc(x.name)+': '+esc(x.error);}).join('<br>');}
function sub(){var p=picked();return p.length===1?esc(p[0].getAttribute('data-name')):'Выбрано элементов: '+p.length;}

/* ---------- удаление ---------- */
$('fe-del').onclick=function(){
  var it=items();
  openBox('<h3>Удалить?</h3><p class="fe-sub">'+sub()+'</p><div class="fe-msg"><span class="fe-spin"></span>Считаю…</div><div class="fe-act"><button type="button" id="fe-x">Отмена</button><button type="button" class="fe-danger" id="fe-go" disabled>Удалить</button></div>');
  $('fe-x').onclick=closeBox;
  post('/api/files/stat',{items:it}).then(function(j){
    if(!j||!j.ok){msg(esc((j&&j.error)||'ошибка'),true);return;}
    var t='Будет безвозвратно удалено с накопителя: файлов — '+j.files+(j.dirs?', папок — '+j.dirs+' (вместе со всем содержимым)':'')+'.';
    msg(esc(t));$('fe-go').disabled=false;
    $('fe-go').onclick=function(){busy(true,'Удаляю…');
      post('/api/files/delete',{items:it}).then(function(r){
        if(r&&r.ok){closeBox();toast('Удалено: файлов — '+r.files+', папок — '+r.dirs);setTimeout(reload,600);}
        else{busy(false);$('fe-go').disabled=true;msg(((r&&r.failed&&r.failed.length)?'Не удалось удалить:<br>'+errList(r.failed):esc((r&&r.error)||'ошибка')),true);}
      }).catch(function(){busy(false);msg('Нет связи с сервером',true);});};
  }).catch(function(){msg('Нет связи с сервером',true);});
};

/* ---------- переименование ---------- */
$('fe-ren').onclick=function(){
  var p=picked(),it=items();
  if(p.length===1){
    var nm=p[0].getAttribute('data-name');
    openBox('<h3>Переименовать</h3><p class="fe-sub">'+(p[0].getAttribute('data-kind')==='dir'?'Папка':'Файл')+'</p><input type="text" id="fe-nm" value="'+esc(nm)+'"><div class="fe-msg"></div><div class="fe-act"><button type="button" id="fe-x">Отмена</button><button type="button" id="fe-go">Переименовать</button></div>');
    $('fe-x').onclick=closeBox;
    var go=function(){busy(true,'Переименовываю…');
      post('/api/files/rename',{items:it,name:$('fe-nm').value}).then(function(r){
        if(r&&r.ok){closeBox();toast('Переименовано');setTimeout(reload,500);}
        else{busy(false);msg(esc((r&&r.error)||errList(r&&r.failed)||'ошибка'),true);}
      }).catch(function(){busy(false);msg('Нет связи с сервером',true);});};
    $('fe-go').onclick=go;$('fe-nm').onkeydown=function(e){if(e.key==='Enter')go();};
    return;
  }
  openBox('<h3>Переименовать по тегам</h3><p class="fe-sub">Файлов: '+p.length+'. Шаблон: %artist% %title% %album% %track% %year% %genre% %disc% %albumartist%</p><input type="text" id="fe-pt" value="%track% - %title%"><div class="fe-prev" id="fe-pv">…</div><div class="fe-msg"></div><div class="fe-act"><button type="button" id="fe-x">Отмена</button><button type="button" id="fe-go">Переименовать</button></div>');
  $('fe-x').onclick=closeBox;
  var tm=null,prev=function(){
    post('/api/files/rename',{items:it,pattern:$('fe-pt').value,dry:'1'}).then(function(r){
      var pv=$('fe-pv');if(!pv)return;
      if(!r||!r.ok){pv.textContent=(r&&r.error)||'ошибка';return;}
      pv.innerHTML=r.preview.map(function(x){return '<div>'+esc(x.old)+' → <b>'+esc(x.new)+'</b></div>';}).join('')+(r.total>r.preview.length?'<div>… и ещё '+(r.total-r.preview.length)+'</div>':'')+(r.failed&&r.failed.length?'<div class="fe-msg err">'+errList(r.failed)+'</div>':'');
    });};
  $('fe-pt').oninput=function(){clearTimeout(tm);tm=setTimeout(prev,350);};prev();
  $('fe-go').onclick=function(){busy(true,'Переименовываю…');
    post('/api/files/rename',{items:it,pattern:$('fe-pt').value}).then(function(r){
      if(r&&r.ok){closeBox();toast('Переименовано файлов: '+r.renamed);setTimeout(reload,500);}
      else{busy(false);msg('Переименовано: '+((r&&r.renamed)||0)+'.<br>'+(r&&r.failed&&r.failed.length?errList(r.failed):esc((r&&r.error)||'ошибка')),true);}
    }).catch(function(){busy(false);msg('Нет связи с сервером',true);});};
};

/* ---------- теги ---------- */

/* ---- обложка в окне «Теги»: загрузка файла через браузер, изменение разрешения, удаление ---- */
var RS_PRESETS=[['Как есть',0],['1400',1400],['1000',1000],['800',800],['600',600],['500',500],['300',300]];
function clampN(v,a,b){return Math.max(a,Math.min(b,v));}
/* изменение разрешения обложки с сохранением пропорций (без кадрирования) */
function openCrop(src,done){
  var m=$('fe-crop-m'),cb=$('fe-crop-box'),img=src.img,iw=img.naturalWidth,ih=img.naturalHeight;
  var h='<h3>Обложка: размер</h3><p class="fe-sub">Исходная картинка: '+iw+' × '+ih+' px. Пропорции сохраняются — выберите длинную сторону или введите ширину/высоту.</p><div class="fe-ar" id="fe-ar">';
  RS_PRESETS.forEach(function(a,i){h+='<button type="button" data-i="'+i+'">'+esc(a[0]==='Как есть'?a[0]:a[0]+' px')+'</button>';});
  h+='</div><div class="fe-stage-w"><img class="color-img" alt="" id="fe-simg" style="max-width:100%;max-height:'+Math.max(160,Math.min(window.innerHeight-380,360))+'px;border-radius:8px;border:1px solid var(--line2)"></div>'
    +'<div class="fe-ci" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px">'
    +'<label>Ширина <input type="number" id="fe-w" min="16" max="'+iw+'" style="width:84px"></label> × '
    +'<label>Высота <input type="number" id="fe-h" min="16" max="'+ih+'" style="width:84px"></label> px'
    +'<label style="margin-left:auto">Качество JPEG <input type="number" id="fe-q" min="50" max="100" value="92" style="width:60px"></label></div>'
    +'<div class="fe-ci" id="fe-ci" style="margin-top:6px"></div><div class="fe-act"><button type="button" id="fe-c-x">Отмена</button><button type="button" id="fe-c-ok">Готово</button></div>';
  cb.innerHTML=h;m.hidden=false;$('fe-simg').src=src.url;
  var W=iw,H=ih,act=0,ratio=iw/ih;
  function info(){
    $('fe-w').value=W;$('fe-h').value=H;
    var txt='Результат: '+W+' × '+H+' px';
    if(W<iw)txt+=' ('+Math.round(W*100/iw)+'% от оригинала)';
    $('fe-ci').textContent=txt;
    Array.prototype.forEach.call($('fe-ar').querySelectorAll('button'),function(b){b.classList.toggle('on',+b.getAttribute('data-i')===act);});
  }
  function byLong(L){                       /* длинная сторона = L (не увеличиваем сверх оригинала) */
    if(!L||L>=Math.max(iw,ih)){W=iw;H=ih;return;}
    if(iw>=ih){W=L;H=Math.max(1,Math.round(L/ratio));}else{H=L;W=Math.max(1,Math.round(L*ratio));}
  }
  $('fe-ar').onclick=function(e){var b=e.target.closest('button');if(!b)return;act=+b.getAttribute('data-i');byLong(RS_PRESETS[act][1]);info();};
  $('fe-w').oninput=function(){var v=clampN(parseInt(this.value,10)||0,1,iw);if(!v)return;W=v;H=Math.max(1,Math.round(v/ratio));act=-1;
    $('fe-h').value=H;$('fe-ci').textContent='Результат: '+W+' × '+H+' px';Array.prototype.forEach.call($('fe-ar').querySelectorAll('button'),function(b){b.classList.remove('on');});};
  $('fe-h').oninput=function(){var v=clampN(parseInt(this.value,10)||0,1,ih);if(!v)return;H=v;W=Math.max(1,Math.round(v*ratio));act=-1;
    $('fe-w').value=W;$('fe-ci').textContent='Результат: '+W+' × '+H+' px';Array.prototype.forEach.call($('fe-ar').querySelectorAll('button'),function(b){b.classList.remove('on');});};
  function close(){m.hidden=true;cb.innerHTML='';}
  $('fe-c-x').onclick=close;
  $('fe-c-ok').onclick=function(){
    var url,b64,q=clampN((parseInt($('fe-q').value,10)||92)/100,0.5,1);
    if(W>=iw&&H>=ih&&/^image\/(jpeg|png)$/.test(src.type)){url=src.url;}      /* размер не менялся — как есть, без потери качества */
    else{
      var cv=document.createElement('canvas');cv.width=W;cv.height=H;
      var cx=cv.getContext('2d');cx.fillStyle='#fff';cx.fillRect(0,0,W,H);cx.imageSmoothingQuality='high';
      /* большое уменьшение — по шагам (в 2 раза), иначе картинка получается рваной */
      var cur=img,cw=iw,ch=ih;
      while(cw/2>W&&ch/2>H){
        var t=document.createElement('canvas');t.width=Math.round(cw/2);t.height=Math.round(ch/2);
        var tc=t.getContext('2d');tc.imageSmoothingQuality='high';tc.drawImage(cur,0,0,t.width,t.height);cur=t;cw=t.width;ch=t.height;
      }
      cx.drawImage(cur,0,0,cw,ch,0,0,W,H);url=cv.toDataURL('image/jpeg',q);
    }
    b64=url.split(',')[1]||'';
    if(!b64||b64.length>10*1024*1024){toast('Не получилось подготовить обложку (слишком большая?)',true);return;}
    close();done({url:url,b64:b64});
  };
  byLong(1400);act=(Math.max(iw,ih)>1400)?1:0;info();     /* по умолчанию — не больше 1400 px, как было */
}
function coverEditor(j){
  var multi=j.readable>1,st={op:'',b64:'',url:'',src:null};
  function render(){
    var im=$('fe-cov-img'),tx=$('fe-cov-st'),ed=$('fe-cov-ed'),dl=$('fe-cov-del');
    if(st.op==='set'){
      im.innerHTML='<img class="color-img" alt="" src="'+st.url+'">';
      tx.textContent='Новая обложка — запишется при нажатии «Сохранить»'+(multi?' во все файлы':'');ed.hidden=!st.src;dl.hidden=false;dl.textContent='Убрать новую';
    }else if(st.op==='delete'){
      im.textContent='нет';tx.textContent='Будет удалена при нажатии «Сохранить»'+(multi?' из всех файлов':'');ed.hidden=true;dl.hidden=false;dl.textContent='Отменить удаление';
    }else if(j.cover&&j.cover_cid){
      im.innerHTML='<img class="color-img" alt="" src="/api/files/cover?cid='+encodeURIComponent(j.cover_cid)+'&t='+Date.now()+'">';
      tx.textContent=multi?'Есть у части или у всех выбранных файлов':'Вшитая обложка';ed.hidden=true;dl.hidden=false;dl.textContent='Удалить обложку';
    }else{
      im.textContent='нет';tx.textContent='Обложки нет';ed.hidden=true;dl.hidden=true;
    }
  }
  function got(r){st.op='set';st.b64=r.b64;st.url=r.url;render();}
  $('fe-cov-up').onclick=function(){$('fe-cov-file').click();};
  $('fe-cov-file').onchange=function(){
    var f=this.files&&this.files[0];this.value='';
    if(!f)return;
    if(f.type.indexOf('image/')!==0){toast('Нужен файл-картинка (JPEG, PNG, WebP…)',true);return;}
    if(f.size>30*1024*1024){toast('Картинка больше 30 МБ',true);return;}
    var fr=new FileReader();
    fr.onload=function(){
      var im=new Image();
      im.onload=function(){st.src={img:im,url:fr.result,type:f.type};openCrop(st.src,got);};
      im.onerror=function(){toast('Не удалось открыть картинку этого формата',true);};
      im.src=fr.result;
    };
    fr.onerror=function(){toast('Не удалось прочитать файл',true);};
    fr.readAsDataURL(f);
  };
  $('fe-cov-ed').onclick=function(){if(st.src)openCrop(st.src,got);};
  $('fe-cov-del').onclick=function(){st.op=(st.op===''?'delete':'');render();};
  render();
  return {get:function(){return {op:st.op,b64:st.b64};}};
}
$('fe-tags').onclick=function(){
  var it=items();
  openBox('<h3>Теги</h3><p class="fe-sub">'+sub()+'</p><div class="fe-msg"><span class="fe-spin"></span>Читаю теги…</div><div class="fe-act"><button type="button" id="fe-x">Закрыть</button></div>');
  $('fe-x').onclick=closeBox;
  post('/api/files/tags/get',{items:it}).then(function(j){
    if(!j||!j.ok){msg(esc((j&&j.error)||'ошибка'),true);return;}
    if(!j.readable){msg('В выбранном нет файлов с поддерживаемыми тегами (MP3, FLAC, M4A)'+(j.unsupported?' — пропущено: '+j.unsupported:'')+'.',true);return;}
    var multi=j.readable>1,h='<h3>Теги</h3><p class="fe-sub">'+(multi?'Файлов: '+j.readable+(j.truncated?' (показаны первые '+j.count+')':''):esc(j.names[0]))+(j.unsupported?' · без поддержки тегов: '+j.unsupported:'')+(multi?'<br>Пустые поля «‹разные›» не изменятся, пока вы их не заполните.':'')+'</p><div class="fe-grid">';
    j.fields.forEach(function(k){
      var v=j.common[k],mixed=(v===null);
      h+='<div'+((k==='comment'||k==='title'||k==='albumartist')?' class="fe-wide"':'')+'><label class="fe-f" for="fe-t-'+k+'">'+esc(j.labels[k])+'</label><input type="text" data-k="'+k+'" id="fe-t-'+k+'" value="'+esc(mixed?'':v)+'"'+(mixed?' placeholder="‹разные›"':'')+'></div>';
    });
    h+='</div>';
    h+='<div class="fe-cover"><div class="fe-cov-img" id="fe-cov-img"></div><div class="fe-cov-side"><label class="fe-f" style="margin:0">Обложка</label><div class="fe-cov-st" id="fe-cov-st"></div>'
      +'<div class="fe-cov-btns"><button type="button" id="fe-cov-up">Загрузить…</button><button type="button" id="fe-cov-ed" hidden>Изменить размер</button><button type="button" id="fe-cov-del" class="fe-danger"></button></div></div>'
      +'<input type="file" id="fe-cov-file" accept="image/*" hidden></div>';
    if(multi){
      h+='<label class="fe-opt"><input type="checkbox" id="fe-num"> Пронумеровать треки по порядку, начиная с <input type="number" id="fe-ns" value="1" min="0" style="max-width:70px"></label>'
        +'<label class="fe-opt"><input type="checkbox" id="fe-nt"> добавить общее число («3/12»)</label>';
    }
    h+='<label class="fe-opt"><input type="checkbox" id="fe-fn"> Заполнить из имени файла: <input type="text" id="fe-fp" value="%artist% - %title%"></label>'
      +'<div class="fe-msg"></div><div class="fe-act"><button type="button" id="fe-x">Отмена</button><button type="button" id="fe-go">Сохранить</button></div>';
    box.innerHTML=h;
    $('fe-x').onclick=closeBox;
    var changed={},cov=coverEditor(j);
    Array.prototype.forEach.call(box.querySelectorAll('input[data-k]'),function(inp){inp.addEventListener('input',function(){changed[inp.getAttribute('data-k')]=inp.value;});});
    $('fe-go').onclick=function(){
      var d={items:it,changes:JSON.stringify(changed)};
      if($('fe-fn').checked)d.fromname=$('fe-fp').value;
      if($('fe-num')&&$('fe-num').checked){d.number='1';d.number_start=$('fe-ns').value||'1';if($('fe-nt').checked)d.number_total='1';}
      var co=cov.get();
      if(co.op==='delete')d.cover='delete';else if(co.op==='set'){d.cover='set';d.cover_data=co.b64;}
      if(!Object.keys(changed).length&&!d.fromname&&!d.number&&!d.cover){msg('Ничего не изменено');return;}
      busy(true,d.cover==='set'?'Записываю теги и обложку…':'Записываю теги…');
      post('/api/files/tags/set',d).then(function(r){
        if(r&&r.ok){closeBox();toast('Теги записаны: '+r.done+(r.skipped?' (пропущено без поддержки: '+r.skipped+')':''));if(d.cover)setTimeout(reload,700);}
        else{busy(false);msg(esc('Записано: '+((r&&r.done)||0)+(r&&r.nfailed?', ошибок: '+r.nfailed:''))+'<br>'+(r&&r.failed&&r.failed.length?errList(r.failed):esc((r&&r.error)||'ошибка')),true);}
      }).catch(function(){busy(false);msg('Нет связи с сервером',true);});
    };
  }).catch(function(){msg('Нет связи с сервером',true);});
};
document.addEventListener('click',function(e){   /* быстрый ✎ на строке: папка — переименовать, трек — теги */
  var q=e.target.closest&&e.target.closest('.fe-q');if(!q)return;
  var row=q.closest('[data-cid]');if(!row)return;
  rows().forEach(function(r){var c=r.querySelector('.fe-sel');if(c)c.checked=(r===row);});upd();
  (q.getAttribute('data-act')==='ren'?$('fe-ren'):$('fe-tags')).click();
});
window.feSet=function(on){setEdit(!!on);};   /* управляет страница «Воспроизведение» (кнопка «Редактировать») */
window.feState=function(){return {editable:true,on:body.classList.contains('fe-on')};};
try{if(sessionStorage.getItem('fe-on')==='1')setEdit(true);}catch(e){}
})();
"""


# ============================================================
#  Handler
# ============================================================

class WebUIHandler(BaseHTTPRequestHandler):
    server_version = "DLNA-emu-web/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        try:
            path = urlparse(self.path).path
        except Exception:
            path = ""
        if path in ("/logs/tail", "/logs/clear"):
            return
        log.debug("%s - " + fmt, self.address_string(), *args)

    def _send_html(self, body: bytes, code: int = 200):
        try:
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_skin_css(self, skin_id: str):
        """CSS скина (встроенная папка или <папка конфига>/skins/…); ETag — правки подхватываются сразу."""
        import hashlib
        from . import skins
        sid = skins.clean_id(skin_id)
        css = skins.get_css(sid, _config_path()) if sid else None
        if css is None:
            self._send_html(b"skin not found", 404)
            return
        body = css.encode("utf-8")
        etag = '"%s"' % hashlib.md5(body).hexdigest()
        try:
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/css; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_skin_asset(self, rest: str):
        """Картинка/шрифт из папки скина: /skins/<id>/<путь внутри папки>."""
        from . import skins
        sid, _, rel = rest.partition("/")
        got = skins.get_asset(sid, rel, _config_path())
        if got is None:
            self._send_html(b"not found", 404)
            return
        body, mime = got
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=3600")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_json(self, obj, code: int = 200):
        import json as _json
        body = _json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_download(self, filename: str, body: bytes, mime: str = "text/plain; charset=utf-8"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, location: str):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        _REQ.app_embed = _APP_UA in (self.headers.get("User-Agent") or "")
        _REQ.skin = _skin_from_request(self)
        if path.startswith("/skins/"):
            rest = unquote(path[len("/skins/"):])
            if rest.endswith(".css") and "/" not in rest:
                self._send_skin_css(rest[:-len(".css")])
            else:
                self._send_skin_asset(rest)
            return
        if path.startswith("/app/v1/"):
            from . import appapi
            if appapi.handle(self, "GET", path, qs):
                return
        wrx=(qs.get("rx") or [""])[0]
        if path=="/wiim" and not wrx.startswith("dlna-"):
            path,wrx="/player","wiim"
        if wrx=="wiim" or re.fullmatch(r"wiim-[0-9.]{7,15}",wrx):
            from . import wiim_page,appapi
            if path=="/player":
                self._send_html(wiim_page.player(wrx,qs))
                return
            if path=="/api/nowplaying":
                self._send_json(wiim_page.snapshot(wrx))
                return
            if path in ("/api/queue","/api/queue/path","/api/queue/browse"):
                dev=wiim_page.targets().get(wrx)
                self._send_json(appapi.hub_for("dlna-"+dev["ip"]).queue_data()
                                if dev and path=="/api/queue" else {"ok":False,"chain":[]})
                return
            if path=="/browse":
                qs["local"]=["1"]
        if path == "/api/wiim/browse":
            from . import appapi
            try:
                offset = int((qs.get("start") or ["0"])[0])
            except ValueError:
                offset = 0
            self._send_json(appapi._browse((qs.get("id") or ["0"])[0], offset, True))
            return
        if path in ("/wiim", "/wiim/settings", "/api/wiim/live"):
            from . import wiim_page
            if path in ("/wiim","/wiim/settings"):
                self._send_html(_page("WiiM · Настройки", wiim_page.body(), active="player:wiim"))
            else:
                self._send_json(wiim_page.live((qs.get("rx") or [""])[0]))
            return
        if path == "/api/local/stream":             # «Этот браузер»: поток трека через порт панели
            from . import local_play
            local_play.stream_proxy(self, (qs.get("p") or [""])[0])
            return
        if path == "/api/local/info":
            from . import local_play
            p_ = (qs.get("p") or [""])[0]
            info_ = local_play.stream_info(p_)
            m_ = _STREAM_ID_RE.search(p_)
            info_["formats"] = _dl_sites().get(m_.group(1), []) if m_ else []
            self._send_json(info_)
            return
        if path == "/api/local/cover":
            from . import appapi
            appapi._cover_proxy(self, qs)
            return
        _REQ.brand = ("yamaha" if path.startswith(("/yamaha", "/api/yamaha")) else
                      "pioneer" if path.startswith(("/pioneer", "/api/pioneer")) else
                      "denon" if path.startswith(("/denon", "/api/denon")) else
                      "onkyo" if path.startswith(("/onkyo", "/api/onkyo")) else None) or _rx_from_qs(qs)
        if path in ("/api/pioneer/live", "/api/pioneer/status"):
            path = path.replace("/pioneer/", "/onkyo/")
            if not _brand_on("pioneer"):
                self._send_json({"ok": False, "online": False, "disabled": True})
                return
        if path in ("/api/denon/live", "/api/denon/status"):
            path = path.replace("/denon/", "/onkyo/")
            if not _brand_on("denon"):
                self._send_json({"ok": False, "online": False, "disabled": True})
                return
        if path in ("/api/yamaha/live", "/api/yamaha/status"):
            path = path.replace("/yamaha/", "/onkyo/")           # те же ручки, менеджер выбирается по разделу
            if not _brand_on("yamaha"):
                self._send_json({"ok": False, "online": False, "disabled": True})
                return

        if path == "/api/now":
            try:
                from .server import get_active_clients
                clients = get_active_clients()
            except Exception:
                clients = []
            for c in clients:
                cov = c.get("cover") or ""
                if cov and not cov.startswith("http"):
                    c["cover"] = _dlna_cover_url(cov)
                if c.get("service") == "radio":
                    # что сейчас играет на станции (ICY из проксируемого потока)
                    try:
                        from . import radio_proxy
                        _, pid, idx = str(c.get("track_id") or "").split(":", 2)
                        stn = _STATE["radio"].get_station(pid, int(idx))
                        live = radio_proxy.live_title(stn.url) if stn else None
                        if live:
                            c["track"] = live
                        if stn:
                            c["station"] = stn.name
                    except Exception:
                        pass
            from . import auth_watch
            self._send_json({"now": time.time(), "clients": clients,
                             "auth_banner": auth_watch.banner_html(live=False), "dz_badge": _dz_badge()})
            return
        if path == "/api/usb_sync":
            u = _STATE.get("usb")
            self._send_json({"ok": True, **u.status()} if u is not None else {"ok": False})
            return
        if path == "/api/download/jobs":
            self._send_json({"enabled": _dl_enabled(), "dir": str((_cfg().get("download") or {}).get("dir") or ""),
                             "jobs": _dl_mgr().snapshot()})
            return
        if path in ("/api/radio/now", "/api/radio/stations"):
            if not _eiscp_enabled():
                self._send_json({"ok": False, "reason": "удалённое управление выключено"})
                return
            h_ = (qs.get("host") or [""])[0]
            self._send_json(_radio_now_data(h_) if path == "/api/radio/now" else _radio_stations_data(h_))
            return
        if path == "/api/radio/vt":
            self._send_json(_radio_vt_data((qs.get("by") or ["Format"])[0], (qs.get("path") or [""])[0]))
            return
        if path == "/api/art":
            from . import search_art
            url = search_art.resolve((qs.get("kind") or [""])[0], (qs.get("name") or [""])[0],
                                     (qs.get("artist") or [""])[0],
                                     clients=(_STATE.get("yandex"), _STATE.get("zvuk")))
            self.send_response(302 if url else 404)
            if url:
                self.send_header("Location", url)
            self.send_header("Cache-Control", "max-age=86400" if url else "max-age=120")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/crumbs":
            self._send_json(_api_crumbs((qs.get("id") or [""])[0], (qs.get("track") or [""])[0],
                                        self.client_address[0]))
            return
        if path == "/api/search/tracks":
            self._send_json(_api_search_tracks((qs.get("site") or [""])[0], (qs.get("q") or [""])[0]))
            return
        if path == "/api/radio/history":
            self._send_json(_radio_history_data())
            return
        if path == "/stats":
            try:
                yr = int((qs.get("year") or ["0"])[0])
            except (TypeError, ValueError):
                yr = 0
            self._send_html(_page("Статистика", _stats_body(year=yr, month=(qs.get("month") or [""])[0]), active="stats"))
            return
        if path == "/radio-history":
            self._send_html(_page("Ротация радио", _radiohist_body(), active="radiohist"))
            return
        if path in ("/", "/status"):
            self._send_html(_page("Статус", _status_body(), active="status"))
            return
        if path == "/player":
            if not _eiscp_enabled():
                self._send_html(_page("Воспроизведение", _eiscp_disabled_card(), active="settings"))
                return
            _on = [b for b in _BRANDS if _brand_on(b)]
            if not _REQ.brand and len(_on) > 1:
                # несколько ресиверов — у каждого своя вкладка; старые закладки /player ведут на «основной»
                _q = "&".join(f"{k}={quote(v[0], safe='')}" for k, v in qs.items() if v)
                self.send_response(302)
                self.send_header("Location", "/player?rx=" + _rx_brand() + ("&" + _q if _q else ""))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            _brand_now = _REQ.brand or _rx_brand()
            from .player_page import PLAYER_BODY
            _dl_cfg = json.dumps({"enabled": _dl_enabled(), "sites": _dl_sites()}, ensure_ascii=False).replace("</", "<\\/")
            # ?cat=<query каталога> — открыть вкладку «Каталоги» сразу на нужной папке (старые закладки /browse)
            _cat = (qs.get("cat") or [""])[0]
            _cat_init = json.dumps(_cat, ensure_ascii=False).replace("</", "<\\/")
            _np0 = json.dumps(_np_snapshot(), ensure_ascii=False).replace("</", "<\\/")
            _rx_js = json.dumps(_brand_now)
            self._send_html(_page(_rx_label(_brand_now),
                                  f"<script>window.PAGE_RX={_rx_js};"
                                  f"try{{localStorage.setItem('dlna-out','rx:'+window.PAGE_RX);}}catch(e){{}}</script>" +
                                  PLAYER_BODY.replace("__DL_CFG__", _dl_cfg).replace("__CAT_INIT__", _cat_init)
                                  .replace("__NP_INIT__", _np0).replace("__RX_SETTINGS__", "/" + _brand_now),
                                  active="player:" + _brand_now))
            return
        if path == "/listen":
            from .local_web import LISTEN_BODY
            self._send_html(_page("Этот браузер", LISTEN_BODY, active="listen"))
            return
        if path == "/api/auth":
            from . import auth_watch
            auth_watch.poke()
            self._send_json({"problems": auth_watch.problems()})
            return
        if path == "/api/lyrics":
            q = lambda k: (qs.get(k) or [""])[0]
            try:
                dur = float(q("duration") or 0)
            except ValueError:
                dur = 0.0
            from . import lyrics as _lyrics
            self._send_json(_lyrics.get_lyrics(q("artist"), q("title"), q("album"), dur, refresh=q("refresh") == "1"))
            return
        if path == "/api/queue":
            self._send_json(_queue_for_host((qs.get("host") or [""])[0]) if _eiscp_enabled()
                            else {"ok": False, "reason": "удалённое управление выключено"})
            return
        if path == "/api/queue/path":
            self._send_json(_queue_path_for_host((qs.get("host") or [""])[0]) if _eiscp_enabled()
                            else {"ok": False})
            return
        if path == "/api/files/cover":
            real = _fe_resolve((qs.get("cid") or [""])[0], _fe_roots()) if (_fe_enabled() and _fe_lib() is not None) else None
            data = None
            if real and os.path.isfile(real):
                from . import tagedit as _te
                try:
                    data = _te.read_cover(real)
                except Exception:   # noqa: BLE001
                    data = None
            if not data:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            from .covers import sniff_mime as _sm
            self.send_response(200)
            self.send_header("Content-Type", _sm(data) or "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/files/search":
            try:
                self._send_json(_api_files_search((qs.get("q") or [""])[0]))
            except Exception as e:   # noqa: BLE001
                log.exception("files search")
                self._send_json({"ok": False, "error": str(e)})
            return
        if path == "/api/queue/browse":
            self._send_json(_queue_browse((qs.get("host") or [""])[0], (qs.get("dir") or [""])[0])
                            if _eiscp_enabled()
                            else {"ok": False, "reason": "удалённое управление выключено"})
            return
        if path in ("/onkyo", "/yamaha", "/pioneer", "/denon"):
            if not _brand_on({"/yamaha": "yamaha", "/pioneer": "pioneer", "/denon": "denon"}.get(path, "onkyo")):
                self._send_html(_page("Ресивер", _eiscp_disabled_card(), active="settings"))
                return
            self._send_html(_rx_page())
            return
        if path == "/browse" and not _eiscp_enabled() and (qs.get("local") or [""])[0] != "1":
            self._send_html(_page("Каталоги", _eiscp_disabled_card(), active="settings",
                                  embed=(qs.get("embed") or [""])[0] == "1"))
            return
        if path in ("/api/onkyo/status", "/api/onkyo/live", "/api/nowplaying") and not (
                _brand_on(_REQ.brand) if _REQ.brand else _eiscp_enabled()):
            self._send_json({"ok": False, "online": False, "disabled": True})
            return
        if path == "/browse" and (qs.get("embed") or [""])[0] != "1":
            # отдельной вкладки «Каталоги» больше нет: старые ссылки ведут в «Воспроизведение» → «Каталоги»
            _cq = urlencode({k: v[0] for k, v in qs.items() if k in ("id", "start", "all", "dl") and v})
            self.send_response(302)
            self.send_header("Location", "/player?cat=" + quote(_cq, safe=""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/browse":
            oid = (qs.get("id") or ["0"])[0]
            try:
                st_ = int((qs.get("start") or ["0"])[0])
            except ValueError:
                st_ = 0
            all_ = (qs.get("all") or [""])[0] == "1"
            dl_ = (qs.get("dl") or [""])[0] == "1"
            lo_ = (qs.get("local") or [""])[0] == "1"
            self._send_html(_page("Каталоги", _browse_body(oid, start=st_, sync=not all_ and not lo_, all_items=all_,
                                                           dl_auto=dl_, embed=True, local=lo_),
                                  active="player", embed=True))
            return
        if path == "/api/onkyo/status":
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            self._send_json(_untranslit(_onkyo.manager.cmd("status")))
            return
        if path == "/api/onkyo/live":
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            self._send_json(_untranslit(_onkyo.manager.live_state()))
            return
        if path == "/api/nowplaying":
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            # сначала вернуть русские названия, потом сверять с сервером обложку/год: сверка идёт по названию,
            # и транслит («Kino») с оригиналом («Кино») не совпадал — обложка сервера терялась
            _np = _enrich_now_year(_enrich_now_cover(_dedupe_title(_untranslit(_apply_input_state(_onkyo.manager.now_playing())))))
            _np_remember(_np)
            self._send_json(_np)
            return
        if path == "/settings":
            self._send_html(_page("Настройки", _settings_body(), active="settings"))
            return
        if path == "/usb":
            self._send_html(_page(
                "Локальные плейлисты",
                _usb_body(edit_pid=(qs.get("edit") or [""])[0], new=bool(qs.get("new"))),
                active="settings",
            ))
            return
        if path == "/api/pl/list":
            self._send_json(_pl_api(path, {}))
            return
        if path == "/api/usb/ls":
            tree = _STATE.get("tree")
            files = getattr(tree, "files", None) if tree is not None else None
            if files is None:
                self._send_json({"path": "", "parent": None, "dirs": [], "files": [], "error": "USB не настроен"})
            else:
                self._send_json(files.browse((qs.get("path") or [""])[0]))
            return
        if path == "/api/vtuner/playlists":
            self._send_json(_vt_playlists_data())
            return
        if path == "/api/vtuner/debug":
            # сырой ответ страницы станции — если сайт vTuner поменял вёрстку и ссылка на поток не находится
            try:
                self._send_json(_vtuner().debug_play_page((qs.get("id") or [""])[0], (qs.get("k") or [""])[0]))
            except Exception as ex:   # noqa: BLE001
                self._send_json({"ok": False, "error": str(ex)})
            return
        if path == "/radio":
            view_pid = (qs.get("pl") or [""])[0]
            if (qs.get("tab") or [""])[0] == "vtuner":
                try:
                    body = _vtuner_body(by=(qs.get("by") or ["Format"])[0], cat=(qs.get("cat") or [""])[0],
                                        page=(qs.get("page") or ["1"])[0], sort=(qs.get("sort") or [""])[0])
                except Exception as ex:   # noqa: BLE001
                    log.exception("vtuner tab")
                    body = (_radio_tabs("vtuner") + '<div class="card"><h2>Ошибка</h2>'
                            f'<p class="muted">{html.escape(str(ex))}</p></div>')
                self._send_html(_page("Радио · vTuner", body, active="settings"))
                return
            self._send_html(_page("Радио", _radio_body(view_pid=view_pid), active="settings"))
            return
        if path == "/search" and (qs.get("pick") or [""])[0]:
            self._send_html(_page("Поиск", _search_pick_body((qs.get("q") or [""])[0]), active="search"))
            return
        if path == "/search/open":
            g = lambda k: (qs.get(k) or [""])[0]
            try:
                body = _search_open_body(g("site"), g("type"), g("id"), g("title") or "—", g("q"), g("tab"), g("page") or 1, g("alb"))
            except Exception as e:
                log.exception("search open failed")
                body = f'<div class="card"><p class="muted">Ошибка: {html.escape(str(e))}</p></div>'
            self._send_html(_page(g("title") or "Каталог", body, active="search"))
            return
        if path == "/search":
            q = (qs.get("q") or [""])[0]
            site = (qs.get("site") or ["deezer"])[0]
            try:
                page = int((qs.get("page") or ["1"])[0])
            except (TypeError, ValueError):
                page = 1
            try:
                body = _search_body(q=q, site=site, page=page)
            except Exception as e:
                log.exception("search page failed site=%s q=%r", site, q)
                body = (
                    f'<div class="card"><h2>Ошибка поиска</h2>'
                    f'<p class="muted">{html.escape(str(e))}</p>'
                    f'<p><a href="/search?site={html.escape(site)}">Назад</a></p></div>'
                )
            self._send_html(_page("Поиск", body, active="search"))
            return
        if path == "/current":
            self._send_html(_page("Текущие плейлисты", _current_body(), active="current"))
            return
        if path == "/favorites":
            self._send_html(_page(
                "Избранное",
                _favorites_body(),
                active="favorites",
            ))
            return
        if path == "/dmsearch":
            # совместимость: редирект на единый поиск
            q = (qs.get("q") or [""])[0]
            self._redirect(f"/search?site=drivemusic&q={quote(q)}" if q else "/search?site=drivemusic")
            return
        if path in ("/logs", "/console"):
            self._send_html(_page("Консоль", _logs_body(), active="logs"))
            return

        if path == "/download/file":
            from . import appapi
            appapi._dl_file(self, qs)
            return

        if path == "/logs/download":
            with _LOG_LOCK:
                lines = list(_LOG_BUFFER)
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            out = []
            for e in lines:
                t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["t"]))
                out.append(f"{t} [{e['lvl']}] {e['n']}: {e['m']}")
            body = ("\n".join(out) + "\n").encode("utf-8")
            self._send_download(f"dlna-emu-{ts}.log", body)
            return

        if path == "/logs/tail":
            try:
                from_idx = int((qs.get("from") or ["0"])[0])
            except ValueError:
                from_idx = 0
            with _LOG_LOCK:
                lines = [e for e in _LOG_BUFFER if e["i"] > from_idx]
                bufsize = len(_LOG_BUFFER)
            with _LOG_COUNTER_LOCK:
                total = _LOG_COUNTER
            self._send_json({"lines": lines, "bufsize": bufsize, "total": total})
            return

        self._send_html(_page("404", "<div class='card'><p>Не найдено</p></div>"), 404)

    def do_POST(self):
        path = urlparse(self.path).path
        _REQ.app_embed = _APP_UA in (self.headers.get("User-Agent") or "")
        _REQ.skin = _skin_from_request(self)
        _REQ.brand = ("yamaha" if path.startswith("/yamaha/") else "pioneer" if path.startswith("/pioneer/")
                      else "denon" if path.startswith("/denon/")
                      else "onkyo" if path.startswith("/onkyo/") else None) \
            or _rx_from_qs(parse_qs(urlparse(self.path).query))
        if path.startswith("/yamaha/"):
            path = "/onkyo/" + path[len("/yamaha/"):]            # те же ручки, менеджер выбирается по разделу
        elif path.startswith("/pioneer/"):
            path = "/onkyo/" + path[len("/pioneer/"):]
        elif path.startswith("/denon/"):
            path = "/onkyo/" + path[len("/denon/"):]
        elif path.startswith("/rx/"):
            path = "/onkyo/" + path[len("/rx/"):]                # без привязки к марке (плеер): ресивер в сети
        if _REQ.brand and not _brand_on(_REQ.brand):
            self._send_json({"ok": False, "error": "управление этой маркой выключено"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
        if path.startswith("/app/v1/"):
            from . import appapi
            if appapi.handle(self, "POST", path, parse_qs(urlparse(self.path).query), raw):
                return
        form = {k: (v[0] if v else "") for k, v in parse_qs(raw, keep_blank_values=True).items()}

        original=urlparse(self.path)
        wrx=(parse_qs(original.query).get("rx") or [""])[0]
        if (wrx=="wiim" or wrx.startswith("wiim-")) and original.path in (
                "/rx/cmd","/api/queue/play","/api/queue/save","/browse/play","/search/play",
                "/api/files/play","/api/radio/play","/api/vtuner/play"):
            from . import wiim_page
            result=wiim_page.playback(wrx,original.path,form)
            if original.path=="/browse/play" and form.get("embed")=="1" and "application/json" not in self.headers.get("Accept",""):
                msg=("▶ "+str(result.get("title") or "")) if result.get("ok") else result.get("error","Ошибка")
                st=form.get("start","0")
                self._send_html(_page("Каталоги",_browse_body(form.get("parent") or "0",start=int(st) if st.isdigit() else 0,
                                  embed=True,local=True),flash=msg,embed=True))
            else:
                self._send_json(result)
            return
        if path == "/wiim/remote":
            if self.headers.get("X-DLNA-Remote") != "1":
                self._send_json({"ok":False},403)
            else:
                from . import wiim_remote
                self._send_json(wiim_remote.handle(form))
            return
        if path == "/wiim/cmd":
            from . import wiim_page
            if self.headers.get("X-DLNA-Remote") != "1":
                self._send_json({"ok":False},403)
            else:
                self._send_json(wiim_page.command(form))
            return
        if path == "/api/local/resolve":           # «Этот браузер»: очередь для кнопки ▶ без ресивера
            from . import local_play
            self._send_json(local_play.resolve_web(form.pop("what", ""), form))
            return
        if path == "/api/files/play":
            if not _eiscp_enabled():
                self._send_json({"ok": False, "error": "удалённое управление выключено"})
                return
            try:
                if form.get("search_tracks"):
                    self._send_json(_search_play(dict(form,site="files",type="track",track_id=form.get("cid"))))
                else:self._send_json(_files_play(form.get("cid") or ""))
            except Exception as e:   # noqa: BLE001
                log.exception("files play")
                self._send_json({"ok": False, "error": str(e)})
            return
        if path in ("/api/pl/get", "/api/pl/save"):
            if not _fe_origin_ok(self):
                self._send_json({"ok": False, "error": "запрос отклонён (чужой источник)"}, 403)
                return
            try:
                self._send_json(_pl_api(path, form))
            except Exception as e:   # noqa: BLE001
                log.exception("pl api")
                self._send_json({"ok": False, "error": str(e)})
            return
        if path.startswith("/api/files/"):
            if not _fe_origin_ok(self):
                self._send_json({"ok": False, "error": "запрос отклонён (чужой источник)"}, 403)
                return
            try:
                self._send_json(_fe_handle(path, form))
            except Exception as e:   # noqa: BLE001
                log.exception("files edit")
                self._send_json({"ok": False, "error": str(e)})
            return
        if path == "/api/vtuner/fav":
            try:
                self._send_json(_vtuner_fav(form))
            except Exception as e:   # noqa: BLE001
                log.exception("vtuner/fav")
                self._send_json({"ok": False, "error": str(e)})
            return
        if path == "/api/vtuner/play":
            try:
                self._send_json(_vtuner_play(form))
            except Exception as e:   # noqa: BLE001
                log.exception("vtuner/play")
                self._send_json({"ok": False, "error": str(e)})
            return
        if path == "/api/radio/play":
            if not _eiscp_enabled():
                self._send_json({"ok": False, "error": "удалённое управление выключено"})
                return
            try:
                self._send_json(_radio_play_station(form.get("pid") or "", int(form.get("idx") or -1)))
            except Exception as e:   # noqa: BLE001
                log.exception("radio/play")
                self._send_json({"ok": False, "error": str(e)})
            return
        if path == "/api/queue/play":
            if not _eiscp_enabled():
                self._send_json({"ok": False, "error": "удалённое управление выключено"})
                return
            try:
                self._send_json(_play_net_track(form.get("key") or ""))
            except Exception as e:   # noqa: BLE001
                log.exception("queue/play")
                self._send_json({"ok": False, "error": str(e)})
            return

        if (path.startswith("/onkyo/") or path == "/browse/play") and not (
                _brand_on(_REQ.brand) if _REQ.brand else _eiscp_enabled()):
            if form.get("ajax"):
                self._send_json({"ok": False, "error": "удалённое управление выключено"})
            else:
                self._send_html(_page("Удалённое управление", _eiscp_disabled_card(),
                                      flash="Ошибка: удалённое управление выключено", active="settings"))
            return

        # ---- Onkyo eISCP ----
        if path == "/onkyo/discover":
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            try:
                ann = _STATE.get("announce_ip") or ""
                _onkyo.manager.announce_ip = ann
                recs = _onkyo.manager.discover(timeout=4.0, announce_ip=ann)
                err = _onkyo.manager.last_error
                if recs:
                    flash = f"Найдено ресиверов: {len(recs)}"
                else:
                    flash = (
                        "Ресиверы не найдены (broadcast не дошёл). "
                        "Введите IP вручную. "
                        f"announce_ip={ann or '?'}"
                    )
                    if err:
                        flash += f" ({err})"
            except Exception as e:
                flash = f"Ошибка discovery: {e}"
            self._send_html(_rx_page(flash))
            return

        if path == "/onkyo/select":
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            host = (form.get("host") or "").strip()
            _dport = {"yamaha": 80, "pioneer": 8102, "denon": 23}.get(_rx_brand(), 60128)
            try:
                port = int(form.get("port") or _dport)
            except ValueError:
                port = _dport
            _onkyo.manager.announce_ip = _STATE.get("announce_ip") or ""
            if host:
                _onkyo.manager.select(host, port)
                # quick non-blocking connect test
                r = _onkyo.manager.cmd("status")
                if r.get("ok"):
                    flash = f"Выбран {host}:{port} · power={r.get('power')} vol={r.get('volume')}"
                else:
                    flash = f"Выбран {host}:{port} · {r.get('error') or 'нет ответа на status'}"
            else:
                flash = "Укажите IP"
            self._send_html(_rx_page(flash))
            return

        if path == "/onkyo/cmd":
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            cmd = (form.get("cmd") or "").strip()
            arg = (form.get("arg") or "").strip()
            res = _receiver_command(_onkyo.manager, cmd, arg)
            if form.get("ajax") or (self.headers.get("Accept") or "").find("application/json") >= 0:
                self._send_json(res if isinstance(res, dict) else {"ok": bool(res)})
                return
            if res.get("ok"):
                flash = f"OK: {cmd}" + (f" → {res.get('response')}" if res.get("response") else "")
            else:
                flash = f"Ошибка: {res.get('error') or cmd}"
            self._send_html(_rx_page(flash))
            return

        if path == "/browse/play":
            _onkyo = _rx()   # onkyo или yamaha — по remote_control.brand
            tid = form.get("id") or ""
            title = form.get("title") or tid
            url = (form.get("url") or "").strip()
            parent = form.get("parent") or "0"
            try:
                idx = int(form.get("idx"))
            except (TypeError, ValueError):
                idx = None
            try:
                start = int(form.get("start") or 0)
            except ValueError:
                start = 0
            mgr = _onkyo.manager
            flash = ""
            if not mgr.is_online():
                flash = "Ошибка: ресивер не в сети"
            elif not _PLAY_LOCK.acquire(blocking=False):
                flash = "Ресивер ещё выполняет предыдущую команду — подождите несколько секунд"
            else:
                try:
                    log.info("browse/play title=%r parent=%s idx=%s url=%s host=%s", title, parent, idx,
                             url[:160], mgr.active.host if mgr.active else None)
                    res = _play_on_receiver(mgr, parent, title, url, idx, form.get("trail") or "")
                    flash = f"▶ {title}" if res.get("ok") else f"Не удалось запустить: {res.get('error') or res}"
                    if not res.get("ok"):
                        log.warning("play failed: %s", flash)
                finally:
                    _PLAY_LOCK.release()
            emb = form.get("embed") == "1"
            self._send_html(_page("Каталоги", _browse_body(parent, flash=flash, start=start, embed=emb),
                                  flash=flash, active="player", embed=emb))
            return

        if path == "/current/delete":
            tree = _STATE.get("tree")
            multi = parse_qs(raw, keep_blank_values=True)
            n = 0
            touched = set()
            names = []
            if tree is not None:
                # Удаляем СТРОГО отмеченное: пары (ключ истории, id плейлиста)
                items = []
                for v in multi.get("del") or []:
                    key, _, fid = v.partition("|")
                    if key and fid:
                        items.append((key, fid))
                if items:
                    titles = {(r["key"], r["id"]): r["title"] for r in tree.current_overview()}
                    names = [titles.get(i, "?") for i in items]
                    n = tree.delete_current_folders(items)
                    for key, _fid in items:
                        touched.add(re.sub(r"\.a\d+$", "", key.partition("@")[0]))
            if n:
                shown = ", ".join(f"«{x}»" for x in names[:3]) + ("…" if len(names) > 3 else "")
                flash = f"Удалено плейлистов: {n} — {shown}"
            else:
                flash = "Ничего не выбрано"
            self._send_html(_page(
                "Текущие плейлисты", _current_body(open_svcs=touched),
                flash=flash, active="current",
            ))
            return

        if path == "/current/undo":
            tree = _STATE.get("tree")
            n = tree.restore_last_deleted() if tree is not None else 0
            self._send_html(_page(
                "Текущие плейлисты", _current_body(),
                flash=(f"Возвращено плейлистов: {n}" if n else "Нечего возвращать"),
                active="current",
            ))
            return

        if path == "/browse/save_current":
            self._send_json(_save_current_for_oid(form.get("id") or ""))
            return

        if path == "/api/queue/save":
            self._send_json(_queue_save_for_host(form.get("host") or "") if _eiscp_enabled()
                            else {"ok": False, "error": "Удалённое управление выключено"})
            return

        if path == "/current/save":
            tree = _STATE.get("tree")
            cfg = _cfg()

            def _ci(name, default, lo, hi):
                try:
                    v = int(form.get(name) or default)
                except (TypeError, ValueError):
                    v = default
                return max(lo, min(v, hi))

            cp = cfg.setdefault("current_playlists", {})
            cp["max_folders"] = _ci("cur_max_folders", 100, 1, 1000)
            cp.pop("skip_artist_repeats", None)      # старые правила автосохранения больше не нужны
            cp.pop("skip_same_album", None)
            cp["max_idle_days"] = _ci("cur_idle_days", 0, 0, 3650)
            msg = "Сохранено"
            try:
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
            except Exception as e:
                log.warning("save current_playlists: %s", e)
                msg = f"Не удалось записать config.yaml: {e}"
            if tree is not None:
                try:
                    cut = tree.configure_current(max_folders=cp["max_folders"])
                    pr = tree.prune_current_playlists(cp["max_idle_days"]) if cp["max_idle_days"] > 0 else 0
                    if cut or pr:
                        msg += f". Удалено: по лимиту {cut}, по сроку {pr}"
                except Exception as e:
                    log.warning("apply current settings: %s", e)
            self._send_html(_page("Текущие плейлисты", _current_body(), flash=msg, active="current"))
            return

        if path == "/current/prune":
            tree = _STATE.get("tree")
            cfg = _cfg()
            try:
                days = int(form.get("cur_idle_days") or
                           ((cfg.get("current_playlists") or {}).get("max_idle_days")) or 0)
            except (TypeError, ValueError):
                days = 0
            n = 0
            if days > 0 and tree is not None and hasattr(tree, "prune_current_playlists"):
                n = tree.prune_current_playlists(days)
            try:
                cfg.setdefault("current_playlists", {})
                cfg["current_playlists"]["max_idle_days"] = max(0, int(days))
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
            except Exception as e:
                log.warning("save current_playlists: %s", e)
            self._send_html(_page(
                "Текущие плейлисты", _current_body(),
                flash=(f"Удалено плейлистов: {n} (срок {days} дн.)"
                       if days > 0 else "Укажите число дней больше 0"),
                active="current",
            ))
            return

        if path == "/restart":
            port = int(((_cfg().get("web") or {}).get("port")) or 8088)
            self._send_html(_page("Перезапуск", _restarting_body(port), active="status"))
            try:
                self.wfile.flush()
            except Exception:
                pass
            restart_service()
            return

        if path in ("/service/logmax", "/service/logclear"):
            msg = ""
            if path == "/service/logclear":
                n = _log_clear()
                msg = f"Лог очищен ({n} файл.)" if n else "Нет лог-файла, который можно очистить"
            else:
                cfg = _cfg()
                try:
                    v = float(str(form.get("log_max_mb", "")).replace(",", "."))
                except ValueError:
                    v = LOG_MAX_MB_DEFAULT
                v = max(0.0, min(LOG_MAX_MB_LIMIT, v))
                cfg["log_max_mb"] = round(v, 2)
                msg = (f"Автоочистка лога: больше {_fmt_mb(v)} МБ" if v > 0 else "Автоочистка лога выключена")
                try:
                    _save_yaml(cfg, _config_path())
                    _STATE["cfg"] = cfg
                except Exception as e:
                    msg = f"Ошибка сохранения: {e}"
                else:
                    try:
                        _log_autoclean_once()
                    except Exception:  # noqa: BLE001
                        pass
            self._send_html(_page("Консоль", _logs_body(), flash=msg, active="logs"))
            return

        if path in ("/stats/settings", "/stats/playlist", "/stats/clear"):
            from . import stats as _st
            S = _st.get_stats()
            if path == "/stats/clear":
                if S is not None:
                    S.clear()
                self._send_html(_page("Статистика", _stats_body(), flash="Статистика сброшена", active="stats"))
                return
            cfg = _cfg()
            cur = _st.clean_settings(cfg.get("stats"))
            cur.update({
                "enabled": bool(form.get("enabled")),
                "top_artists": form.get("top_artists", cur["top_artists"]),
                "top_tracks": form.get("top_tracks", cur["top_tracks"]),
                "min_sec": form.get("min_sec", cur["min_sec"]),
                "max_mb": form.get("max_mb", cur["max_mb"]),
                "auto_playlist": bool(form.get("auto_playlist")),
                "auto_title": form.get("auto_title", cur["auto_title"]),
                "auto_max": form.get("auto_max", cur["auto_max"]),
                "auto_hours": form.get("auto_hours", cur["auto_hours"]),
            })
            clean = _st.clean_settings(cur)
            cfg["stats"] = {**(cfg.get("stats") or {}), **clean}
            msg = "Настройки статистики сохранены"
            try:
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
            except Exception as e:
                msg = f"Ошибка сохранения: {e}"
            if S is not None:
                S._set_cache = (0.0, {})
                try:
                    n_del = S.prune_if_needed()
                    if n_del:
                        msg += f"; удалено старых месяцев: {n_del}"
                except Exception:  # noqa: BLE001
                    pass
            if path == "/stats/playlist" and S is not None:
                tree = _STATE.get("tree")
                files = getattr(tree, "files", None) if tree is not None else None
                if files is None:
                    msg = "Ошибка: USB не настроен (корни USB в настройках)"
                elif S.run_auto_async(files, clean):
                    msg = "Сборка плейлиста запущена в фоне — обновите страницу через несколько секунд"
                else:
                    msg = "Плейлист уже собирается — подождите"
            self._send_html(_page("Статистика", _stats_body(), flash=msg, active="stats"))
            return

        if path == "/stats/exclude":
            from . import stats as _st
            cfg = _cfg()
            cur = _st.clean_settings(cfg.get("stats"))
            cur["exclude_dirs"] = form.get("exclude_dirs", "")
            clean = _st.clean_settings(cur)
            cfg["stats"] = {**(cfg.get("stats") or {}), **clean}
            msg = f"Исключённых папок: {len(clean['exclude_dirs'])}"
            try:
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
            except Exception as e:
                msg = f"Ошибка сохранения: {e}"
            S0 = _st.get_stats()
            if S0 is not None:
                S0._set_cache = (0.0, {})
            self._send_html(_page("Статистика", _stats_body(), flash=msg, active="stats"))
            return

        if path in ("/radio-history/settings", "/radio-history/clear"):
            from . import stats as _st
            if path == "/radio-history/clear":
                rh = _st.get_radio_history()
                if rh is not None:
                    rh.clear()
                self._send_html(_page("Ротация радио", _radiohist_body(), flash="Ротация радио очищена", active="radiohist"))
                return
            cfg = _cfg()
            cur = _st.clean_settings(cfg.get("stats"))
            cur["radio_stations"] = form.get("radio_stations", cur["radio_stations"])
            cur["radio_tracks"] = form.get("radio_tracks", cur["radio_tracks"])
            clean = _st.clean_settings(cur)
            cfg["stats"] = {**(cfg.get("stats") or {}), **clean}
            msg = "Настройки сохранены"
            try:
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
            except Exception as e:
                msg = f"Ошибка сохранения: {e}"
            self._send_html(_page("Ротация радио", _radiohist_body(), flash=msg, active="radiohist"))
            return

        if path == "/usb/settings":
            cfg = _cfg()
            f_ = cfg.setdefault("files", {})
            en_ = bool(form.get("pl_enabled"))
            store_ = form.get("pl_store") if form.get("pl_store") in ("emulator", "folder") else "emulator"
            folders_ = [ln.strip() for ln in (form.get("pl_folder") or "").replace(",", "\n").splitlines() if ln.strip()]
            msg = "Настройки локальных плейлистов сохранены"
            if store_ == "folder":
                f_["playlists_folder"] = folders_
            pc_ = f_.get("playlists") if isinstance(f_.get("playlists"), dict) else {}
            pc_["enabled"] = en_
            pc_["store"] = store_
            f_["playlists"] = pc_
            try:
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
                tree = _STATE.get("tree")
                lib = getattr(tree, "files", None) if tree is not None else None
                if lib is not None:
                    from .files_lib import parse_playlist_cfg
                    en2, st2, dirs2 = parse_playlist_cfg(f_)
                    lib.configure_playlists(en2, st2, _pl_emu_dir(), dirs2)
                    try:
                        tree.bump_update_id()
                    except Exception:   # noqa: BLE001
                        pass
                else:
                    msg += " (перезапустите службу, чтобы применить)"
            except Exception as e:      # noqa: BLE001
                msg = f"Ошибка сохранения: {e}"
            self._send_html(_page("Локальные плейлисты", _usb_body(), flash=msg, active="settings"))
            return

        if path == "/usb/folder":
            cfg = _cfg()
            cfg.setdefault("files", {})
            pl_raw = form.get("files_playlists_folder") or ""
            cfg["files"]["playlists_folder"] = [
                ln.strip() for ln in pl_raw.replace(",", "\n").splitlines() if ln.strip()
            ]
            msg = "Папка плейлистов сохранена"
            try:
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
                tree = _STATE.get("tree")
                if tree is not None and getattr(tree, "files", None) is not None:
                    tree.files.set_playlist_folders(cfg["files"]["playlists_folder"])
            except Exception as e:
                msg = f"Ошибка сохранения: {e}"
            self._send_html(_page("Локальные плейлисты", _usb_body(), flash=msg, active="settings"))
            return

        if path == "/usb/shuffle":
            tree = _STATE.get("tree")
            files = getattr(tree, "files", None) if tree is not None else None
            if files is None:
                self._send_json({"error": "USB не настроен"})
                return
            items = [ln.strip() for ln in (form.get("items") or "").splitlines() if ln.strip()]
            expanded = any(it.startswith("d:") for it in items)
            paths = files.expand_items(items)
            if not paths:
                self._send_json({"error": "Нет аудиофайлов для перемешивания"})
                return
            try:
                import os as _os
                from .shuffle import artists_for_tracks, repeat_stats, smart_shuffle
                pairs = [(_os.path.splitext(_os.path.basename(p))[0], p) for p in paths]
                artists = artists_for_tracks(pairs)
                order = smart_shuffle(artists)
                adj, skip = repeat_stats(artists, order)
            except Exception as e:
                log.warning("usb shuffle: %s", e)
                self._send_json({"error": f"Ошибка перемешивания: {e}"})
                return
            self._send_json({
                "items": [paths[i] for i in order],
                "adj": adj, "skip": skip, "expanded": expanded,
            })
            return

        if path == "/usb/save":
            tree = _STATE.get("tree")
            files = getattr(tree, "files", None) if tree is not None else None
            if files is None:
                self._send_html(_page("Локальные плейлисты", _usb_body(), flash="Ошибка: USB не настроен", active="settings"))
                return
            items = [ln.strip() for ln in (form.get("items") or "").splitlines() if ln.strip()]
            pl, err = files.save_playlist(form.get("title") or "", items, pid=(form.get("pid") or "").strip())
            if err:
                self._send_html(_page(
                    "Локальные плейлисты",
                    _usb_body(edit_pid=(form.get("pid") or "").strip(), new=not form.get("pid")),
                    flash=f"Ошибка: {err}", active="settings",
                ))
                return
            try:
                tree.bump_update_id()
            except Exception:
                pass
            self._send_html(_page(
                "Локальные плейлисты", _usb_body(),
                flash=f"Плейлист «{pl.title}» сохранён: {len(pl.tracks)} треков", active="settings",
            ))
            return

        if path == "/usb/delete":
            tree = _STATE.get("tree")
            files = getattr(tree, "files", None) if tree is not None else None
            err = files.delete_playlist((form.get("pid") or "").strip()) if files is not None else "USB не настроен"
            if not err:
                try:
                    tree.bump_update_id()
                except Exception:
                    pass
            self._send_html(_page(
                "Локальные плейлисты", _usb_body(),
                flash=(f"Ошибка: {err}" if err else "Плейлист удалён"), active="settings",
            ))
            return

        if path == "/usb_sync/rescan":
            u = _STATE.get("usb")
            if u is not None:
                u.kick(deep=(parse_qs(urlparse(self.path).query).get("deep") or [""])[0] == "1")
            self._send_json({"ok": u is not None})
            return

        if path == "/radio/reload":
            radio = _STATE.get("radio")
            if radio:
                radio.reload()
            self._redirect("/radio")
            return

        if path == "/radio/add":
            radio = _STATE.get("radio")
            pid = (form.get("pid") or "").strip()
            name = (form.get("name") or "").strip()
            url = (form.get("url") or "").strip()
            if radio and hasattr(radio, "add_station"):
                ok, msg = radio.add_station(pid, name, url)
            else:
                ok, msg = False, "Радио не инициализировано"
            self._send_html(_page("Радио", _radio_body(view_pid=pid), flash=msg, active="settings"))
            return

        if path == "/radio/remove":
            radio = _STATE.get("radio")
            pid = (form.get("pid") or "").strip()
            try:
                idx = int(form.get("index") or -1)
            except (TypeError, ValueError):
                idx = -1
            if radio and hasattr(radio, "remove_station"):
                ok, msg = radio.remove_station(pid, idx)
            else:
                ok, msg = False, "Радио не инициализировано"
            self._send_html(_page("Радио", _radio_body(view_pid=pid), flash=msg, active="settings"))
            return

        if path == "/radio/edit":
            radio = _STATE.get("radio")
            pid = (form.get("pid") or "").strip()
            name = (form.get("name") or "").strip()
            url = (form.get("url") or "").strip()
            try:
                idx = int(form.get("index") or -1)
            except (TypeError, ValueError):
                idx = -1
            if radio and hasattr(radio, "edit_station"):
                ok, msg = radio.edit_station(pid, idx, name, url)
            else:
                ok, msg = False, "Радио не инициализировано"
            self._send_html(_page("Радио", _radio_body(view_pid=pid), flash=msg, active="settings"))
            return

        if path == "/radio/move":
            radio = _STATE.get("radio")
            pid = (form.get("pid") or "").strip()
            try:
                idx = int(form.get("index") or -1)
            except (TypeError, ValueError):
                idx = -1
            try:
                new_idx = int(form.get("new_index") or -1)
            except (TypeError, ValueError):
                new_idx = -1
            # new_index в форме — 1-based (номер, который видит пользователь)
            if new_idx >= 1:
                new_idx = new_idx - 1
            if radio and hasattr(radio, "move_station"):
                ok, msg = radio.move_station(pid, idx, new_idx)
            else:
                ok, msg = False, "Радио не инициализировано"
            self._send_html(_page("Радио", _radio_body(view_pid=pid), flash=msg, active="settings"))
            return

        if path == "/radio/create":
            radio = _STATE.get("radio")
            title = (form.get("title") or "").strip()
            if radio and hasattr(radio, "create_playlist"):
                ok, msg = radio.create_playlist(title)
            else:
                ok, msg = False, "Радио не инициализировано"
            self._send_html(_page("Радио", _radio_body(), flash=msg, active="settings"))
            return

        if path == "/radio/proxy_retries":
            from .radio_m3u import clamp_proxy_retries
            radio = _STATE.get("radio")
            view_pid = (form.get("view_pid") or "").strip()
            n = clamp_proxy_retries(form.get("proxy_retries"), default=5)
            if radio:
                radio.proxy_retries = n
            cfg = _cfg()
            if "radio" not in cfg or not isinstance(cfg.get("radio"), dict):
                cfg["radio"] = {}
            cfg["radio"]["proxy_retries"] = n
            msg = f"Сохранено: повторов при обрыве потока — {n}" if n else "Сохранено: повторы выключены"
            try:
                _save_yaml(cfg, _config_path())
            except Exception as e:
                log.warning("save radio proxy_retries: %s", e)
                msg = f"Не удалось записать config.yaml: {e}"
            self._send_html(_page("Радио", _radio_body(view_pid=view_pid), flash=msg, active="settings"))
            return

        if path == "/radio/popular_enable":
            radio = _STATE.get("radio")
            view_pid = (form.get("view_pid") or "").strip()
            want = (form.get("popular_enabled") or "").strip() in ("1", "on", "true", "yes")
            if radio is None or getattr(radio, "popular", None) is None:
                msg = "Популярное радио не инициализировано"
            else:
                radio.popular_enabled = want
                cfg = _cfg()
                if "radio" not in cfg or not isinstance(cfg.get("radio"), dict):
                    cfg["radio"] = {}
                cfg["radio"]["popular_enabled"] = want
                try:
                    _save_yaml(cfg, _config_path())
                except Exception as e:
                    log.warning("save popular_enabled: %s", e)
                msg = "«Ваше популярное радио» включено" if want else "«Ваше популярное радио» выключено"
            self._send_html(_page("Радио", _radio_body(view_pid=view_pid), flash=msg, active="settings"))
            return

        if path == "/radio/popular":
            radio = _STATE.get("radio")
            view_pid = (form.get("view_pid") or "").strip()

            def _pi(name, default, lo, hi):
                try:
                    v = int(form.get(name) or default)
                except (TypeError, ValueError):
                    v = default
                return max(lo, min(v, hi))

            mins = _pi("popular_min_minutes", 15, 1, 1440)
            days = _pi("popular_keep_days", 30, 1, 365)
            cfg = _cfg()
            if "radio" not in cfg or not isinstance(cfg.get("radio"), dict):
                cfg["radio"] = {}
            cfg["radio"]["popular_min_minutes"] = mins
            cfg["radio"]["popular_keep_days"] = days
            msg = f"Сохранено: от {mins} мин подряд, убирать через {days} дн."
            try:
                _save_yaml(cfg, _config_path())
            except Exception as e:
                log.warning("save radio popular: %s", e)
                msg = f"Не удалось записать config.yaml: {e}"
            pop = getattr(radio, "popular", None) if radio else None
            if pop is not None:
                pop.configure(min_minutes=mins, keep_days=days)
            self._send_html(_page("Радио", _radio_body(view_pid=view_pid), flash=msg, active="settings"))
            return

        if path == "/logs/clear":
            global _LOG_COUNTER
            with _LOG_LOCK:
                _LOG_BUFFER.clear()
            with _LOG_COUNTER_LOCK:
                _LOG_COUNTER = 0
            self._send_json({"ok": True})
            return

        if path == "/ssdp/announce":
            ssdp = _STATE.get("ssdp")
            if ssdp and hasattr(ssdp, "_notify"):
                for _ in range(5):
                    ssdp._notify()
                flash = "SSDP NOTIFY отправлен 5 раз"
            else:
                flash = "SSDP недоступен"
            self._send_html(_page(
                "Статус",
                _status_body() + f'<div class="flash">{html.escape(flash)}</div>',
                active="status",
            ))
            return

        if path == "/search/save":
            tree = _STATE.get("tree")
            site = (form.get("site") or "deezer").lower()
            added = _search_save_item(tree, site, form)
            if tree and hasattr(tree, "save_search_history"):
                tree.save_search_history()
            ret = form.get("ret") or ""
            if ret.startswith("/search/open?"):      # трек добавлен со страницы исполнителя — остаёмся на ней
                rq = parse_qs(urlparse(ret).query)
                g = lambda k: (rq.get(k) or [""])[0]
                try:
                    body = _search_open_body(g("site"), g("type"), g("id"), g("title") or "—", g("q"),
                                             g("tab"), g("page") or 1, g("alb"))
                except Exception as e:
                    body = f'<div class="card"><p class="muted">Ошибка: {html.escape(str(e))}</p></div>'
                self._send_html(_page(g("title") or "Каталог", body, flash=added or "", active="search"))
                return
            self._send_html(_page(
                "Поиск",
                _search_body(q=form.get("query") or "", site=site),
                flash=added or "",
                active="search",
            ))
            return

        if path == "/search/play":
            self._send_json(_search_play(form))
            return

        if path == "/download/tracks":
            import json as _json
            try:
                raw_items = _json.loads(form.get("items") or "[]")
            except ValueError:
                raw_items = []
            items_ = []
            for it in raw_items if isinstance(raw_items, list) else []:
                if isinstance(it, dict) and it.get("site") and it.get("id"):
                    try:
                        n_ = int(it.get("n") or 0)
                    except (TypeError, ValueError):
                        n_ = 0
                    items_.append({"site": str(it["site"]).lower(), "id": str(it["id"]), "artist": str(it.get("artist") or ""),
                                   "title": str(it.get("title") or ""), "page_url": "", "n": n_})
            self._send_json(_dl_mgr().enqueue("tracks", "", "", form.get("fmt") or "flac",
                                              title=(form.get("name") or "Каталог").strip(), items=items_))
            return

        if path == "/download":
            kind, site_ = form.get("kind") or "track", (form.get("site") or "").lower()
            items = None
            title_ = form.get("title") or ""
            if kind == "playlist":
                tree_ = _STATE.get("tree")
                pl = tree_.playlist_of_track(site_, form.get("id") or "", form.get("ip") or "") if tree_ else {}
                items = _playlist_items(site_, pl.get("tracks") or [])
                title_ = pl.get("title") or title_ or "Плейлист"
                if not items:
                    self._send_json({"ok": False, "error": "не нашёл плейлист, в котором играет этот трек"})
                    return
            self._send_json(_dl_mgr().enqueue(
                kind, site_, form.get("id") or "", form.get("fmt") or "",
                form.get("artist") or "", title_, form.get("album") or "", form.get("page_url") or "", items=items))
            return

        if path == "/search/favorite":
            tree = _STATE.get("tree")
            site = (form.get("site") or "akniga").lower()
            added = None
            if tree:
                stype = form.get("type") or ""
                title = form.get("title") or ""
                query = form.get("query") or ""
                label = _SITE_LABELS.get(site, site)
                if site == "akniga":
                    if stype == "book" and hasattr(tree, "add_ak_favorite"):
                        status = tree.add_ak_favorite(form.get("slug") or "", title, query)
                    else:
                        status = "empty"
                elif hasattr(tree, "add_site_favorite"):
                    ident = form.get("artist_id") or form.get("album_id") or form.get("playlist_id") or ""
                    status = tree.add_site_favorite(site, stype, ident, title, query)
                else:
                    status = "empty"
                if status == "ok":
                    added = f"«{title}» добавлено в избранное → {label} → ⭐ Избранное"
                elif status == "exists":
                    added = f"«{title}» уже в избранном"
                elif status == "limit":
                    added = f"Достигнут лимит избранного для площадки «{label}»: 500"
                else:
                    added = "Не удалось добавить в избранное"
            self._send_html(_page(
                "Поиск",
                _search_body(q=form.get("query") or "", site=site),
                flash=added or "",
                active="search",
            ))
            return

        if path == "/search/settings":
            cfg = _cfg()
            try:
                show = int(form.get("history_show", "10"))
            except ValueError:
                show = 10
            new = {"persist": bool(form.get("persist")), "history_show": max(1, min(50, show))}
            was = _search_settings()["persist"]
            cfg["search"] = {**(cfg.get("search") or {}), **new}
            msg = "Настройки поиска сохранены"
            try:
                _save_yaml(cfg, _config_path())
                _STATE["cfg"] = cfg
            except Exception as e:
                msg = f"Ошибка сохранения: {e}"
            tree = _STATE.get("tree")
            if tree is not None:
                if new["persist"]:
                    tree.save_search_history()
                elif was:
                    tree.delete_search_history_file()
            self._send_html(_page("Поиск", _search_body(q="", site=(form.get("site") or "deezer")),
                                  flash=msg, active="search"))
            return

        if path == "/search/remove":
            tree = _STATE.get("tree")
            site = (form.get("site") or "deezer").lower()
            list_kind = (form.get("list") or "").lower()
            if tree and list_kind == "favorite" and site != "akniga" and hasattr(tree, "remove_site_favorite"):
                tree.remove_site_favorite(site, form.get("sid") or "")
            elif tree:
                if site == "drivemusic" and hasattr(tree, "remove_dm_saved"):
                    tree.remove_dm_saved(form.get("sid") or "")
                elif site == "akniga":
                    if list_kind == "favorite" and hasattr(tree, "remove_ak_favorite"):
                        tree.remove_ak_favorite(form.get("sid") or "")
                    elif hasattr(tree, "remove_ak_saved"):
                        tree.remove_ak_saved(form.get("sid") or "")
                elif site == "kion" and hasattr(tree, "remove_kion_saved"):
                    tree.remove_kion_saved(form.get("sid") or form.get("id") or "")
                elif site == "yandex" and hasattr(tree, "remove_ya_saved"):
                    tree.remove_ya_saved(form.get("sid") or "")
                elif site == "zvuk" and hasattr(tree, "remove_zv_saved"):
                    tree.remove_zv_saved(form.get("sid") or "")
                elif site == "zaycev" and hasattr(tree, "remove_zy_saved"):
                    tree.remove_zy_saved(form.get("sid") or form.get("id") or "")
                elif site == "promodj" and hasattr(tree, "remove_pd_saved"):
                    tree.remove_pd_saved(form.get("id") or form.get("sid") or "")
                elif hasattr(tree, "remove_saved"):
                    tree.remove_saved(form.get("sid") or "")
            if tree and hasattr(tree, "save_search_history"):
                tree.save_search_history()
            self._send_html(_page(
                "Поиск", _search_body(q="", site=site), active="search",
            ))
            return

        if path == "/search/clear":
            tree = _STATE.get("tree")
            site = (form.get("site") or "deezer").lower()
            list_kind = (form.get("list") or "").lower()
            if tree and list_kind == "favorite" and site != "akniga" and hasattr(tree, "clear_site_favorites"):
                tree.clear_site_favorites(site)
            elif tree:
                if site == "drivemusic" and hasattr(tree, "clear_dm_saved"):
                    tree.clear_dm_saved()
                elif site == "akniga":
                    if list_kind == "favorite" and hasattr(tree, "clear_ak_favorites"):
                        tree.clear_ak_favorites()
                    elif hasattr(tree, "clear_ak_saved"):
                        tree.clear_ak_saved()
                elif site == "kion" and hasattr(tree, "clear_kion_saved"):
                    tree.clear_kion_saved()
                elif site == "yandex" and hasattr(tree, "clear_ya_saved"):
                    tree.clear_ya_saved()
                elif site == "zvuk" and hasattr(tree, "clear_zv_saved"):
                    tree.clear_zv_saved()
                elif site == "zaycev" and hasattr(tree, "clear_zy_saved"):
                    tree.clear_zy_saved()
                elif hasattr(tree, "clear_saved"):
                    tree.clear_saved()
            if tree and hasattr(tree, "save_search_history"):
                tree.save_search_history()
            self._send_html(_page(
                "Поиск", _search_body(q="", site=site), active="search",
            ))
            return

        if path == "/favorites/remove":
            tree = _STATE.get("tree")
            site = (form.get("site") or "akniga").lower()
            if tree:
                if site == "akniga" and hasattr(tree, "remove_ak_favorite"):
                    tree.remove_ak_favorite(form.get("sid") or "")
                elif hasattr(tree, "remove_site_favorite"):
                    tree.remove_site_favorite(site, form.get("sid") or "")
            self._send_html(_page(
                "Избранное",
                _favorites_body(),
                flash="Удалено из избранного",
                active="favorites",
            ))
            return

        if path == "/favorites/clear":
            tree = _STATE.get("tree")
            site = (form.get("site") or "akniga").lower()
            if tree:
                if site == "akniga" and hasattr(tree, "clear_ak_favorites"):
                    tree.clear_ak_favorites()
                elif hasattr(tree, "clear_site_favorites"):
                    tree.clear_site_favorites(site)
            self._send_html(_page(
                "Избранное",
                _favorites_body(),
                flash="Избранное очищено",
                active="favorites",
            ))
            return

        if path in ("/dmsearch/save", "/dmsearch/remove", "/dmsearch/clear"):
            self._redirect("/search?site=drivemusic")
            return

        if path == "/settings":
            cfg = _cfg()
            # network_storages: проверяем YAML ДО любых изменений конфига
            ns_items = None
            if form.get("netstorage_yaml") is not None:
                try:
                    import yaml as _yaml
                    raw_ns = form.get("netstorage_yaml") or ""
                    ns_items = _yaml.safe_load(raw_ns) if raw_ns.strip() else []
                    if isinstance(ns_items, dict):
                        ns_items = [ns_items]
                    if not isinstance(ns_items, list) or not all(isinstance(x, dict) for x in ns_items):
                        raise ValueError("ожидается список записей (- name: ...)")
                except Exception as e:
                    self._send_html(_page(
                        "Настройки", _settings_body(),
                        flash=f"Сетевые хранилища: ошибка в YAML — {e}. Настройки НЕ сохранены.",
                        active="settings",
                    ))
                    return
            # кодирование на лету: проверяем ДО любых изменений конфига
            from . import transcode as _transcode
            _on = lambda k: str(form.get(k) or "").lower() in ("1", "true", "yes", "on")
            _tc_err = _transcode.check_settings(_on("tc_flac"), _on("tc_mp3"), form.get("ffmpeg_path") or "")
            if not _tc_err:
                import ipaddress as _ipa
                for _k in ("tc_flac_devices", "tc_mp3_devices"):
                    for _ip in _transcode.parse_devices(form.get(_k)):
                        try:
                            _ipa.ip_address(_ip)
                        except ValueError:
                            _tc_err = f"Некорректный IP-адрес устройства: «{_ip}»."
                            break
                    if _tc_err:
                        break
            if _tc_err:
                self._send_html(_page(
                    "Настройки", _settings_body(),
                    flash=f"Ошибка — {_tc_err[0].lower() + _tc_err[1:]} Настройки НЕ сохранены.",
                    active="settings",
                ))
                return
            for sec in ("server", "radio", "deezer", "drivemusic", "akniga",
                        "yandex", "kion", "promodj", "zaycev", "web", "files", "covers", "trace",
                        "current_playlists", "remote_control"):
                cfg.setdefault(sec, {})

            def _b(name: str) -> bool:
                v = form.get(name)
                return bool(v) and v not in ("0", "false", "no", "off", "")

            def _i(name: str, default: int, lo: int, hi: int) -> int:
                try:
                    v = int(form.get(name) or default)
                except (TypeError, ValueError):
                    v = default
                return max(lo, min(v, hi))

            def _f(name: str, default: float, lo: float, hi: float) -> float:
                try:
                    v = float(form.get(name) or default)
                except (TypeError, ValueError):
                    v = default
                return max(lo, min(v, hi))

            def _s(name: str, default: str = "") -> str:
                v = form.get(name)
                return (v if v is not None else default).strip()

            # --- общие ---
            lvl = _s("log_level", "info").lower()
            if lvl not in ("debug", "info", "warning", "error"):
                lvl = "info"
            cfg["log_level"] = lvl

            cfg["trace"]["enabled"] = _b("trace_enabled")
            cfg["trace"]["covers"] = _b("trace_covers")

            # --- сервер / веб ---
            cfg["server"]["name"] = _s("name", "DLNA-emu") or "DLNA-emu"
            cfg["server"]["host"] = _s("host", "0.0.0.0") or "0.0.0.0"
            cfg["server"]["port"] = _i("dlna_port", 8200, 1, 65535)
            cfg["server"]["announce_ip"] = _s("announce_ip")
            cfg["server"]["ffmpeg"] = _s("ffmpeg_path")
            _old_tc = cfg["server"].get("transcode") if isinstance(cfg["server"].get("transcode"), dict) else {}
            cfg["server"]["transcode"] = {
                "flac": _b("tc_flac"),
                "flac_devices": _transcode.parse_devices(form.get("tc_flac_devices")),
                "mp3": _b("tc_mp3"),
                "mp3_devices": _transcode.parse_devices(form.get("tc_mp3_devices")),
                "mp3_kbps": _i("tc_mp3_kbps", 320, 96, 320),
            }

            cfg["remote_control"]["eiscp"] = _b("rc_eiscp")
            cfg["remote_control"].pop("brand", None)
            cfg["remote_control"]["eiscp_sync"] = _b("rc_eiscp_sync")
            cfg["remote_control"]["eiscp_sync_wait"] = _b("rc_eiscp_sync_wait")
            try:
                from . import onkyo as _ok_mod
                cfg["remote_control"]["eiscp_volume_unit"] = _ok_mod.set_vol_unit(form.get("rc_eiscp_volume_unit"))
                cfg["remote_control"]["eiscp_volume_step"] = _ok_mod.set_vol_step(form.get("rc_eiscp_volume_step") or "0.5")
            except Exception:   # noqa: BLE001
                cfg["remote_control"]["eiscp_volume_step"] = 0.5
            if "rc_wiim_ip" in form:
                cfg["remote_control"]["wiim"] = _b("rc_wiim")
                cfg["remote_control"]["wiim_ip"] = form["rc_wiim_ip"].strip()
            cfg["remote_control"]["yamaha"] = _b("rc_yamaha")
            cfg["remote_control"]["yamaha_sync"] = _b("rc_yamaha_sync")
            cfg["remote_control"]["yamaha_sync_wait"] = _b("rc_yamaha_sync_wait")
            cfg["remote_control"]["pioneer"] = _b("rc_pioneer")
            from .pioneer_codes import GENERATIONS as _PG
            _g = (form.get("rc_pioneer_gen") or "all").upper()
            cfg["remote_control"]["pioneer_generation"] = _g if _g in _PG else "all"
            try:
                cfg["remote_control"]["pioneer_max_db"] = max(-60.0, min(12.0, float(
                    (form.get("rc_pioneer_max_db") or "0").replace(",", "."))))
            except ValueError:
                cfg["remote_control"]["pioneer_max_db"] = 0.0
            cfg["remote_control"]["denon"] = _b("rc_denon")
            cfg["remote_control"]["denon_sync"] = _b("rc_denon_sync")
            cfg["remote_control"]["denon_sync_wait"] = _b("rc_denon_sync_wait")
            try:
                cfg["remote_control"]["denon_max_db"] = max(-60.0, min(18.0, float(
                    (form.get("rc_denon_max_db") or "0").replace(",", "."))))
            except ValueError:
                cfg["remote_control"]["denon_max_db"] = 0.0

            # --- загрузки ---
            _dl_dir = (form.get("dl_dir") or "").strip()
            if _dl_dir:
                try:
                    os.makedirs(_dl_dir, exist_ok=True)
                    if not os.access(_dl_dir, os.W_OK):
                        raise OSError("нет прав на запись")
                except Exception as _e:
                    _dl_err = f"Папка загрузок «{_dl_dir}» недоступна: {_e}"
                    _dl_dir = str((cfg.get("download") or {}).get("dir") or "")
            cfg["download"] = {"dir": _dl_dir, "artist_folder": _b("dl_artist_folder"),
                               "threads": _i("dl_threads", 3, 1, 10)}

            cfg["usb_sync"] = {
                "enabled": _b("usb_enabled"),
                "dirs": [ln.strip() for ln in (form.get("usb_dirs") or "").replace(",", "\n").splitlines() if ln.strip()],
                "interval_min": _i("usb_interval", 15, 1, 1440),
                "deep_every": _i("usb_deep_every", 6, 1, 100),
                "prefetch": _i("usb_prefetch", 3, 0, 10),
            }

            cfg["web"]["enabled"] = _b("web_enabled")
            cfg["web"]["port"] = _i("web_port", 8088, 1, 65535)

            # --- радио ---
            pass  # папка радио фиксирована (radio рядом с эмулятором)

            # --- deezer (ARL — только если непустой) ---
            from .accounts import join_tokens
            # Токены приходят через запятую («,»), поле всегда есть в форме;
            # пустое значение = аккаунтов нет (сервис выключается).
            if form.get("arl") is not None:
                cfg["deezer"]["arl"] = join_tokens(form.get("arl"))
            cfg["deezer"]["quality"] = _s("deezer_quality", "mp3_128") or "mp3_128"
            cfg["deezer"]["cache_sec"] = _i("deezer_cache_sec", 300, 30, 86400)
            cfg["deezer"]["cdn_block_days"] = _f("deezer_cdn_block_days", 3.0, 0.0, 365.0)
            cfg["deezer"]["cdn_fail_threshold"] = _i("deezer_cdn_fail_threshold", 3, 1, 50)
            cfg["deezer"]["cdn_fail_window_min"] = _i("deezer_cdn_fail_window_min", 10, 1, 1440)
            _st = form.get("deezer_cdn_stall_sec")
            cfg["deezer"]["cdn_stall_sec"] = _f("deezer_cdn_stall_sec", 0.5, 0.0, 30.0) if (_st or "").strip() != "" else 0.5

            # --- drivemusic ---
            cfg["drivemusic"]["enabled"] = _b("dm_enabled")
            cfg["drivemusic"]["cache_sec"] = _i("dm_cache_sec", 300, 30, 86400)
            cfg["drivemusic"]["base_url"] = (
                _s("dm_base_url", "https://ru.drivemusic.me")
                or "https://ru.drivemusic.me"
            )

            # --- akniga ---
            cfg["akniga"]["enabled"] = _b("ak_enabled")
            cfg["akniga"].pop("ffmpeg", None)         # путь к ffmpeg теперь общий: server.ffmpeg
            cfg["akniga"]["chapter_kbps"] = _i("ak_chapter_kbps", 128, 32, 320)
            cfg["akniga"]["section_books_per_chunk"] = _i("ak_books_per_chunk", 500, 10, 5000)
            cfg["akniga"]["cache_sec"] = _i("ak_cache_sec", 600, 30, 86400)


            # --- kion ---
            if form.get("kion_token") is not None:
                cfg.setdefault("kion", {})["token"] = join_tokens(form.get("kion_token"))
            kq = (form.get("kion_quality") or "").strip()
            if kq:
                cfg.setdefault("kion", {})["quality"] = kq

            # --- yandex (токен — только если непустой) ---
            cfg.setdefault("yandex", {})
            if form.get("yandex_token") is not None:
                cfg["yandex"]["token"] = join_tokens(form.get("yandex_token"))
            cfg["yandex"]["quality"] = _s("ya_quality", "mp3_320") or "mp3_320"
            cfg["yandex"]["stream_mode"] = _s("ya_stream_mode", "auto") or "auto"
            cfg["yandex"]["buffer_timeout"] = _f("ya_buffer_timeout", 6.0, 1.0, 60.0)
            cfg["yandex"]["cache_sec"] = _i("ya_cache_sec", 300, 30, 86400)
            cfg["server"]["format_probe_timeout"] = _f("ya_format_probe_timeout", 4.0, 0.0, 30.0)
            cfg["server"]["format_cache_sec"] = _i("ya_format_cache_sec", 1800, 60, 86400)

            cfg.setdefault("zvuk", {})
            if form.get("zvuk_token") is not None:
                cfg["zvuk"]["token"] = join_tokens(form.get("zvuk_token"))
            cfg["zvuk"]["keepalive"] = _b("zv_keepalive")
            cfg["zvuk"]["quality"] = _s("zv_quality", "high") or "high"
            cfg["zvuk"]["stream_mode"] = _s("zv_stream_mode", "auto") or "auto"
            cfg["zvuk"]["buffer_timeout"] = _f("zv_buffer_timeout", 6.0, 1.0, 60.0)
            cfg["zvuk"]["cache_sec"] = _i("zv_cache_sec", 300, 30, 86400)

            # --- promodj ---
            cfg.setdefault("promodj", {})
            cfg["promodj"]["enabled"] = _b("pd_enabled")
            cfg["promodj"]["cache_sec"] = _i("pd_cache_sec", 300, 30, 86400)
            cfg["promodj"]["tracks_per_chunk"] = _i("pd_tracks_per_chunk", 500, 50, 1000)
            cfg["promodj"]["stream_mode"] = _s("pd_stream_mode", "auto") or "auto"
            cfg["promodj"]["buffer_timeout"] = _f("pd_buffer_timeout", 6.0, 1.0, 60.0)
            cfg["promodj"]["buffer_limit_mb"] = _f("pd_buffer_limit_mb", 64.0, 4.0, 256.0)

            # --- zaycev ---
            cfg.setdefault("zaycev", {})
            cfg["zaycev"]["enabled"] = _b("zy_enabled")
            cfg["zaycev"]["cache_sec"] = _i("zy_cache_sec", 300, 30, 86400)
            cfg["zaycev"]["tracks_per_chunk"] = _i("zy_tracks_per_chunk", 100, 20, 1000)
            cfg["zaycev"]["stream_mode"] = _s("zy_stream_mode", "auto") or "auto"
            cfg["zaycev"]["buffer_timeout"] = _f("zy_buffer_timeout", 6.0, 1.0, 60.0)
            cfg["zaycev"]["buffer_limit_mb"] = _f("zy_buffer_limit_mb", 64.0, 4.0, 256.0)

            # --- files ---
            roots_raw = form.get("files_roots") or ""
            roots = [ln.strip() for ln in roots_raw.replace(",", "\n").splitlines() if ln.strip()]
            cfg["files"]["roots"] = roots
            # playlists_folder теперь правится в разделе «Локальные плейлисты»;
            # из этой формы трогаем только если поле пришло (старые вкладки)
            if form.get("files_playlists_folder") is not None:
                pl_raw = form.get("files_playlists_folder") or ""
                cfg["files"]["playlists_folder"] = [
                    ln.strip() for ln in pl_raw.replace(",", "\n").splitlines() if ln.strip()
                ]

            # --- network_storages ---
            if ns_items is not None:
                cfg["network_storages"] = ns_items

            # --- covers ---
            cfg["covers"]["enabled"] = _b("covers_enabled")
            cfg["covers"]["radio"] = _b("covers_radio")
            cfg["covers"]["radio_nowplaying"] = _b("covers_radio_nowplaying")
            cfg["covers"]["dlna_profile"] = _b("covers_dlna_profile")
            cfg["covers"]["max_kb"] = _i("covers_max_kb", 2048, 64, 16384)
            cfg["covers"]["max_px"] = _i("covers_max_px", 600, 0, 4096)
            cfg["covers"]["cache_items"] = _i("covers_cache_items", 48, 4, 512)

            # --- последние плейлисты / транслит ---
            cfg["current_playlists"]["recent_max"] = _i("recent_max", 10, 1, 50)
            cfg["translit"] = {"enabled": _b("translit_enabled")}

            path_cfg = _config_path()
            try:
                _save_yaml(cfg, path_cfg)
                _STATE["cfg"] = cfg

                # --- что можно применить «на лету», без перезапуска ---
                _usb = _STATE.get("usb")
                if _usb is not None:
                    _usb.kick()                             # новые папки / интервал — применить сразу
                tree = _STATE.get("tree")
                if tree is not None:
                    tree.set_format_probe(
                        4.0 if cfg["server"].get("format_probe_timeout") in (None, "") else cfg["server"].get("format_probe_timeout"),
                        cfg["server"].get("format_cache_sec") or 1800,
                    )
                if tree is not None and getattr(tree, "files", None) is not None:
                    tree.files.set_playlist_folders(cfg["files"].get("playlists_folder") or [])

                ns_mgr = getattr(tree, "netstorage", None) if tree is not None else None
                if ns_mgr is not None and ns_items is not None:
                    ns_errs = ns_mgr.reload(cfg.get("network_storages") or [])
                    if ns_errs:
                        log.warning("network_storages: %s", "; ".join(ns_errs))

                radio = _STATE.get("radio")
                if radio:
                    from .radio_m3u import resolve_radio_folder
                    radio.folder = resolve_radio_folder(cfg["radio"].get("folder") or "")
                    radio.reload_on_browse = bool(cfg["radio"].get("reload_on_browse", True))
                    if "proxy_retries" in (cfg.get("radio") or {}):
                        from .radio_m3u import clamp_proxy_retries
                        radio.proxy_retries = clamp_proxy_retries(cfg["radio"].get("proxy_retries"))
                    if getattr(radio, "popular", None) is not None:
                        _pe = (cfg.get("radio") or {}).get("popular_enabled")
                        if isinstance(_pe, str):
                            _pe = _pe.lower() in ("1", "true", "yes", "on")
                        radio.popular_enabled = True if _pe is None else bool(_pe)
                        radio.popular.configure(
                            min_minutes=cfg["radio"].get("popular_min_minutes", 15),
                            keep_days=cfg["radio"].get("popular_keep_days", 30),
                        )
                    radio.reload()

                # Deezer CDN: пороги / срок блокировки — сразу; «снять блокировки» — по галке
                try:
                    from .deezer_cdn import get_cdn_health
                    _cdn = get_cdn_health()
                    _cdn.configure(
                        block_days=cfg["deezer"].get("cdn_block_days"),
                        fail_threshold=cfg["deezer"].get("cdn_fail_threshold"),
                        fail_window_min=cfg["deezer"].get("cdn_fail_window_min"),
                        stall_sec=cfg["deezer"].get("cdn_stall_sec"),
                    )
                    if _b("deezer_cdn_unblock"):
                        _cdn.unblock()
                except Exception as e:
                    log.warning("deezer cdn apply: %s", e)

                # Мультиаккаунты: применяем списки токенов без перезапуска.
                # Клиенты с прежним токеном сохраняются (сессии, кэш), новые — логинятся.
                for _svc, _sec, _key in (
                    ("deezer", "deezer", "arl"), ("yandex", "yandex", "token"),
                    ("zvuk", "zvuk", "token"), ("kion", "kion", "token"),
                ):
                    _pool = _STATE.get(_svc)
                    if _pool is not None and hasattr(_pool, "set_tokens"):
                        try:
                            _pool.set_tokens((cfg.get(_sec) or {}).get(_key))
                        except Exception as e:
                            log.warning("%s accounts apply: %s", _svc, e)
                try:                      # новый токен — сразу перепроверить и убрать плашку
                    from . import auth_watch
                    auth_watch.poke(0)
                except Exception:         # noqa: BLE001
                    log.debug("auth poke", exc_info=True)
                _zk = _STATE.get("zvuk")
                if _zk is not None and hasattr(_zk, "set_keepalive"):
                    _zk.set_keepalive(bool(cfg["zvuk"]["keepalive"]))
                _kp = _STATE.get("kion")
                if _kp is not None and hasattr(_kp, "set_all") and (cfg.get("kion") or {}).get("quality"):
                    _kp.set_all(quality=str(cfg["kion"]["quality"]).lower())
                _tr = _STATE.get("tree")
                _cv = getattr(_tr, "covers_svc", None)
                if _tr is not None:
                    _tr.radio_covers = bool(cfg["covers"]["radio"])
                if _cv is not None:
                    _cv.radio_nowplaying = bool(cfg["covers"]["radio_nowplaying"])
                try:
                    from . import translit as _tlit
                    _tl_changed = _tlit.is_enabled() != bool(cfg["translit"]["enabled"])
                    _tlit.set_enabled(bool(cfg["translit"]["enabled"]))
                    if _tr is not None and hasattr(_tr, "configure_recent"):
                        _tr.configure_recent(max_folders=cfg["current_playlists"]["recent_max"])
                    if _tl_changed and _tr is not None:
                        _tr.bump_update_id()      # ресиверы перечитают названия
                except Exception as e:
                    log.warning("recent/translit apply: %s", e)

                # живые флаги enabled у клиентов-источников
                dm_cli = _STATE.get("drivemusic")
                if dm_cli is not None:
                    dm_cli.enabled = bool(cfg["drivemusic"]["enabled"])
                ak_cli = _STATE.get("akniga")
                if ak_cli is not None:
                    ak_cli.enabled = bool(cfg["akniga"]["enabled"])
                    ak_cli._ffmpeg = _transcode.resolve_ffmpeg(_transcode.configured_ffmpeg(cfg))
                _transcode.configure(cfg)
                pdj_cli = _STATE.get("promodj")
                if pdj_cli is not None:
                    pdj_cli.enabled = bool(cfg["promodj"]["enabled"])
                zy_cli = _STATE.get("zaycev")
                if zy_cli is not None:
                    zy_cli.enabled = bool(cfg["zaycev"]["enabled"])
                # Trace-флаги применяем в самом server-модуле (module-level dict)
                try:
                    from . import server as _srv
                    _srv._TRACE_CFG["enabled"] = bool(cfg["trace"]["enabled"])
                    _srv._TRACE_CFG["covers"] = bool(cfg["trace"]["covers"])
                except Exception:
                    pass

                _apply_remote_control()

                flash = "Сохранено в " + path_cfg
                if locals().get("_dl_err"):
                    flash += " · " + _dl_err
                saved_ok = True
            except Exception as e:
                flash = f"Ошибка записи: {e}"
                saved_ok = False

            if saved_ok and form.get("restart"):
                self._send_html(_page(
                    "Перезапуск", _restarting_body(int(cfg["web"]["port"])),
                    active="settings",
                ))
                try:
                    self.wfile.flush()
                except Exception:
                    pass
                restart_service()
                return

            self._send_html(_page(
                "Настройки", _settings_body(), flash=flash, active="settings",
            ))
            return

        self._redirect("/")


class _QuietHTTPServer(ThreadingHTTPServer):
    """Обрыв соединения клиентом (закрыл вкладку, приложение отменило загрузку обложки/файла) — не ошибка службы:
    стандартный handle_error печатал на каждый такой обрыв длинный Traceback в лог."""

    def handle_error(self, request, client_address):   # noqa: D401
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            log.debug("web: клиент %s оборвал соединение (%s)", client_address[0] if client_address else "?", exc)
            return
        super().handle_error(request, client_address)


def start_webui(host: str, port: int) -> ThreadingHTTPServer:
    httpd = _QuietHTTPServer((host, port), WebUIHandler)
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
    t.start()
    threading.Thread(target=_log_autoclean_loop, name="log-autoclean", daemon=True).start()
    any_on = False
    _onkyo_apply_cfg()
    for name in _BRANDS:
        if not _brand_on(name):
            continue
        any_on = True
        try:
            mgr = _rx_module(name).manager
            mgr.announce_ip = _STATE.get("announce_ip") or ""
            if name == "pioneer":
                _pioneer_apply_cfg(mgr)
            elif name == "denon":
                _denon_apply_cfg(mgr)
            try:
                mgr.state_dir = os.path.dirname(os.path.abspath(_config_path())) or "."
            except Exception:
                pass
            mgr.start_auto(interval=45.0)
        except Exception as e:
            log.warning("%s auto-discovery: %s", name, e)
    if any_on:
        _start_input_stats()
    if not any_on:
        log.info("Удалённое управление ресивером выключено — поиск ресивера не запускается")
    log.info("Web UI at http://%s:%s", host if host != "0.0.0.0" else "0.0.0.0", port)
    return httpd
