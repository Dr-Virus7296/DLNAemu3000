"""Генератор скинов: веб-панель (dlna_emu/skins/<id>/) и приложение (dlna_emu/mobile_skins/<id>/).
Интерфейс не меняется — только оформление. Запуск: python3 gen_skins.py <путь к dlna_emu>"""
import json
import os
import sys

PKG = sys.argv[1]

# Общий каркас веб-скина: всё держится на переменных --sk-*; § → html[data-skin="<id>"]
BASE = r"""
/* ---------- основа ---------- */
/* панель по умолчанию монохромная (фильтр grayscale) — у цветного скина цвета живые */
§ img:not(.dev-art):not(.color-img){filter:none}
§ main>*:not(.keep-color){filter:none}
§ .keep-color h2,§ .keep-color p,§ .keep-color .dev-meta,§ .keep-color .dev-title,§ .keep-color .dev-art-ph{filter:none}
§ body{font-family:var(--sans);background:var(--sk-body);background-attachment:fixed}
§ ::selection{background:var(--sk-sel);color:var(--sk-sel-fg)}
§ a{color:var(--sk-link)}
§ hr{border-color:var(--line)}
§ img{border-radius:var(--sk-r-img)}
/* ---------- боковая панель ---------- */
§ .side{background:var(--sk-side);border-right:var(--sk-side-border);box-shadow:var(--sk-side-shadow)}
§ .brand{background:var(--sk-head);border-radius:var(--sk-r-head);box-shadow:var(--sk-head-shadow);padding:8px 10px}
§ .bname{color:var(--sk-head-fg);font-family:var(--sk-title-font)}
§ .bsub{color:var(--sk-head-sub)}
§ .navgrp{color:var(--sk-navgrp)}
§ .side a.nav{color:var(--sk-nav-fg);border-radius:var(--sk-r)}
§ .side a.nav:hover{background:var(--sk-nav-hover);color:var(--sk-nav-hover-fg)}
§ .side a.nav.active{background:var(--sk-nav-on);color:var(--sk-nav-on-fg);box-shadow:var(--sk-nav-on-shadow)}
§ .srv{background:var(--sk-card2);border:var(--sk-card-border);border-radius:var(--sk-r-card)}
/* ---------- шапка (телефон) ---------- */
§ .topbar{background:var(--sk-head);box-shadow:var(--sk-head-shadow)}
§ .topbar .t{color:var(--sk-head-fg);font-family:var(--sk-title-font)}
/* ---------- заголовок страницы ---------- */
§ .eyebrow{color:var(--sk-eyebrow)}
§ .pagehead h1{font-family:var(--sk-title-font);color:var(--sk-h1);text-shadow:var(--sk-h1-shadow);letter-spacing:var(--sk-h1-ls)}
/* ---------- карточки ---------- */
§ .card,§ .stat,§ details.settings-spoiler,§ .rx-toast,§ .rsf-box,§ .npg-toast{background:var(--sk-card);border:var(--sk-card-border);
  border-radius:var(--sk-r-card);box-shadow:var(--sk-card-shadow)}
§ .card h2{color:var(--sk-h2);font-family:var(--sk-title-font)}
§ details.settings-spoiler>summary,§ .settings-link{background:var(--sk-head);color:var(--sk-head-fg);border-radius:var(--sk-r-head)}
§ .stat-v{color:var(--sk-stat);font-family:var(--sk-stat-font);text-shadow:var(--sk-stat-shadow)}
§ .tile,§ .search-card{background:var(--sk-card2);border:var(--sk-card-border);border-radius:var(--sk-r-card)}
§ .tile:hover,§ .search-card:hover{background:var(--sk-nav-hover)}
/* ---------- поля и кнопки ---------- */
§ input,§ select,§ textarea{background:var(--sk-input);color:var(--sk-input-fg);border:var(--sk-input-border);border-radius:var(--sk-r);font-family:var(--sans)}
§ input[type=range]{background:transparent;border:0;accent-color:var(--acc)}
§ input[type=checkbox],§ input[type=radio]{accent-color:var(--acc)}
§ button,§ .btn,§ .icon-btn,§ .qhead .qbtn{background:var(--sk-btn);color:var(--sk-btn-fg);border:var(--sk-btn-border);border-radius:var(--sk-r-btn);
  box-shadow:var(--sk-btn-shadow);text-shadow:var(--sk-btn-ts);font-family:var(--sans)}
§ button:hover,§ .btn:hover,§ .icon-btn:hover{filter:brightness(1.07);opacity:1}
§ button:active,§ .btn:active{filter:brightness(.93)}
§ button.ghost,§ .btn.ghost{background:var(--sk-ghost);color:var(--sk-ghost-fg);border:var(--sk-ghost-border);text-shadow:none}
§ .seg{border-radius:var(--sk-r-btn)}
§ .seg button.on,§ .npg-tabs button.on,§ .out-pick button.on{background:var(--sk-on);color:var(--sk-on-fg);border-color:transparent}
§ .badge{border-radius:var(--sk-r)}
§ .flash{background:var(--sk-card2);border-radius:var(--sk-r-card);border-left:3px solid var(--acc)}
/* ---------- таблицы, списки ---------- */
§ table{background:var(--sk-card2);border-radius:var(--sk-r-card)}
§ th{background:var(--sk-th);color:var(--sk-th-fg)}
§ tbody tr:hover td{background:var(--sk-nav-hover)}
§ .qi.cur,§ .ex-row a:hover{background:var(--sk-sel)}
§ .qi.cur .qn{color:var(--sk-sel-fg)}
§ .logs,§ code{background:var(--sk-code);color:var(--sk-code-fg);border-radius:var(--sk-r)}
§ .bar{background:var(--sk-input);border-radius:var(--sk-r)}
§ .bar>i,§ .ycol>i{background:var(--sk-meter)}
/* ---------- плеер ---------- */
§ .player,§ #lp-bar{background:var(--sk-player);border-top:var(--sk-player-border);box-shadow:var(--sk-player-shadow)}
§ .np-title{color:var(--sk-np);font-family:var(--sk-np-font);text-shadow:var(--sk-np-shadow)}
§ .np-art,§ .np-tile,§ .npg-cover,§ .npg-art,§ .dev-art,§ #lp-bar .lp-art{border-radius:var(--sk-r-img)}
§ .npg-title{font-family:var(--sk-title-font);color:var(--sk-np-big);text-shadow:var(--sk-np-shadow)}
§ .npg-prog{color:var(--sk-np)}
§ .npg-b{background:var(--sk-btn);color:var(--sk-btn-fg);border:var(--sk-btn-border);border-radius:var(--sk-r-round);box-shadow:var(--sk-btn-shadow)}
§ .npg-b.big{background:var(--sk-big);color:var(--sk-big-fg);border:var(--sk-btn-border);border-radius:var(--sk-r-round);box-shadow:var(--sk-btn-shadow)}
§ .npg-tabs{background:var(--sk-card2);border-radius:var(--sk-r-card) var(--sk-r-card) 0 0}
§ .npg-panel,§ .qlist,§ .lyr,§ .ab{background:var(--sk-card)}
§ .ln.on{color:var(--sk-np)}
§ body.embed{background:var(--sk-body)}
/* ---------- всплывающие меню: сплошной фон (поверх списка не просвечивает), пункты — строки, а не кнопки ---------- */
§ .qmenu,§ .npg-sleep-menu{background:var(--bg);border:var(--sk-card-border);border-radius:var(--sk-r-card);
  box-shadow:0 12px 32px rgba(0,0,0,.45);backdrop-filter:none;-webkit-backdrop-filter:none}
§ .qmi{background:transparent;color:var(--text);border:0;box-shadow:none;text-shadow:none;border-radius:var(--sk-r);filter:none;clip-path:none}
§ .qmi:hover,§ .qmi:focus-visible{background:var(--sk-nav-hover);color:var(--sk-nav-hover-fg);filter:none;transform:none}
§ .qmi small{color:var(--muted)}
"""

SKINS = []


def skin(id_, name, desc, web_vars, web_extra, mobile, preview):
    SKINS.append((id_, name, desc, web_vars, web_extra, mobile, preview))


# ======================================================================== Windows XP (Luna)
skin("winxp", "Windows XP", "В стиле Windows XP «Luna»: синие заголовки окон, зелёная кнопка «Пуск», бежевые окна, Tahoma",
     {
         "--bg": "#ece9d8", "--bg2": "#ffffff", "--card": "#ffffff", "--card2": "#f6f4ec", "--line": "#c8c4b0", "--line2": "#7f9db9",
         "--text": "#000000", "--text2": "#222222", "--muted": "#5a5a5a", "--acc": "#316ac5", "--acc-fg": "#ffffff",
         "--acc-soft": "rgba(49,106,197,.15)", "--shadow": "0 2px 6px rgba(0,0,0,.25)",
         "--sans": 'Tahoma,"Segoe UI",Verdana,Arial,sans-serif', "--mono": '"Lucida Console","Courier New",monospace',
         "color-scheme": "light",
         "--sk-body": "linear-gradient(#5a7edc 0,#3d63cf 160px,#ece9d8 160px)", "--sk-sel": "#316ac5", "--sk-sel-fg": "#fff",
         "--sk-link": "#0b4bc0", "--sk-r": "3px", "--sk-r-btn": "3px", "--sk-r-card": "8px 8px 3px 3px", "--sk-r-head": "7px 7px 0 0",
         "--sk-r-img": "2px", "--sk-r-round": "50%",
         "--sk-side": "linear-gradient(#7ba2e7,#6375d6)", "--sk-side-border": "0", "--sk-side-shadow": "inset -1px 0 0 #a9bff0",
         "--sk-head": "linear-gradient(#0997ff 0%,#0053ee 8%,#0050ee 40%,#06f 88%,#06f 93%,#005bff 95%,#003dd7 96%,#003dd7)",
         "--sk-head-fg": "#ffffff", "--sk-head-sub": "#d6e4ff", "--sk-head-shadow": "0 1px 2px rgba(0,0,0,.35)",
         "--sk-title-font": '"Trebuchet MS",Tahoma,sans-serif', "--sk-navgrp": "#e9efff", "--sk-nav-fg": "#ffffff",
         "--sk-nav-hover": "rgba(255,255,255,.22)", "--sk-nav-hover-fg": "#fff", "--sk-nav-on": "#ffffff", "--sk-nav-on-fg": "#0b3c9e",
         "--sk-nav-on-shadow": "0 1px 2px rgba(0,0,0,.25)", "--sk-eyebrow": "#dfe8ff", "--sk-h1": "#ffffff",
         "--sk-h1-shadow": "1px 1px 0 #0a246a", "--sk-h1-ls": "0", "--sk-card": "#ece9d8",
         "--sk-card-border": "1px solid #0831d9", "--sk-card-shadow": "0 3px 8px rgba(0,0,0,.3)", "--sk-card2": "#ffffff",
         "--sk-h2": "#0b3c9e", "--sk-stat": "#0b3c9e", "--sk-stat-font": "var(--sans)", "--sk-stat-shadow": "none",
         "--sk-input": "#ffffff", "--sk-input-fg": "#000", "--sk-input-border": "1px solid #7f9db9",
         "--sk-btn": "linear-gradient(#fff,#ecebe6 86%,#d6d0c5)", "--sk-btn-fg": "#000", "--sk-btn-border": "1px solid #003c74",
         "--sk-btn-shadow": "inset 0 -1px 0 #c3c0b4", "--sk-btn-ts": "none",
         "--sk-ghost": "linear-gradient(#fff,#f3f2ee)", "--sk-ghost-fg": "#000", "--sk-ghost-border": "1px solid #8a9bb3",
         "--sk-on": "linear-gradient(#5dbd4c,#3c9a2c 50%,#2f8a22)", "--sk-on-fg": "#fff",
         "--sk-th": "linear-gradient(#fff,#ebeadb)", "--sk-th-fg": "#000", "--sk-code": "#ffffff", "--sk-code-fg": "#000",
         "--sk-meter": "repeating-linear-gradient(90deg,#3fbf3f 0 8px,transparent 8px 10px)",
         "--sk-player": "linear-gradient(#3168d5 0,#4993e6 6%,#2157d7 18%,#2663e0 90%,#1941a5)", "--sk-player-border": "1px solid #0c3aa6",
         "--sk-player-shadow": "none", "--sk-np": "#ffffff", "--sk-np-font": "var(--sans)", "--sk-np-shadow": "1px 1px 0 #0a246a",
         "--sk-np-big": "#0b3c9e", "--sk-big": "radial-gradient(circle at 40% 30%,#7fd96e,#3c9a2c 60%,#2a7a1f)", "--sk-big-fg": "#fff",
     },
     r"""
§ .card h2{background:linear-gradient(#0997ff,#0053ee 10%,#0050ee 45%,#06f 90%,#003dd7);color:#fff;margin:-14px -16px 12px;
  padding:6px 12px;border-radius:7px 7px 0 0;text-shadow:1px 1px 0 #0a246a;font-size:13px;font-weight:700}
§ .card{padding-top:14px;overflow:hidden}
§ .np-sub,§ .np-src{color:#d6e4ff}
§ .player button,§ #lp-bar button{border-radius:3px}
§ #lp-bar .lp-t,§ #lp-bar .lp-row,§ #lp-bar .lp-s{color:#fff}
§ .pagehead{padding:4px 0}
""",
     {"light": True, "radius": 0.45, "bevel": False, "lcdTitles": False, "uppercase": False,
      "colors": {"bg": "#ece9d8", "nav": "#245edb", "card": "#ffffff", "card2": "#f4f2e8", "stroke": "#7f9db9",
                 "text": "#000000", "dim": "#4f4f4f", "accent": "#316ac5", "accentDark": "#c9d9f5", "onAccent": "#ffffff",
                 "hi": "#ffffff", "lo": "#8a8a7a",
                 "chrome": ["#3d8bf5", "#2a6fe6", "#245edb", "#1d4fbf", "#1941a5"], "onChrome": "#ffffff",
                 "bgGradient": ["#dfe8f7", "#ece9d8", "#ece9d8"]}},
     "#316ac5")

# ======================================================================== Windows Vista (Aero)
skin("vista", "Windows Vista", "В стиле Windows Vista «Aero»: тёмное стекло, глянцевые кнопки, бирюзовое свечение",
     {
         "--bg": "#06121a", "--bg2": "#000", "--card": "rgba(18,34,46,.72)", "--card2": "rgba(26,48,64,.7)", "--line": "rgba(255,255,255,.12)",
         "--line2": "rgba(255,255,255,.22)", "--text": "#eaf6ff", "--text2": "#cfe4f2", "--muted": "#93b2c6", "--acc": "#4cc2ff",
         "--acc-fg": "#001522", "--acc-soft": "rgba(76,194,255,.16)", "--shadow": "0 10px 30px rgba(0,0,0,.55)",
         "--sans": '"Segoe UI",Frutiger,"Frutiger Linotype","Helvetica Neue",Arial,sans-serif', "--mono": "Consolas,monospace",
         "color-scheme": "dark",
         "--sk-body": "radial-gradient(ellipse at 20% 0%,#1d5b7a 0,transparent 55%),radial-gradient(ellipse at 90% 100%,#0f3d2e 0,transparent 50%),linear-gradient(#0b2433,#03080c)",
         "--sk-sel": "rgba(76,194,255,.35)", "--sk-sel-fg": "#fff", "--sk-link": "#7fd4ff",
         "--sk-r": "4px", "--sk-r-btn": "4px", "--sk-r-card": "8px", "--sk-r-head": "6px", "--sk-r-img": "4px", "--sk-r-round": "50%",
         "--sk-side": "linear-gradient(rgba(20,40,54,.85),rgba(6,16,22,.9))", "--sk-side-border": "1px solid rgba(255,255,255,.12)",
         "--sk-side-shadow": "inset -1px 0 0 rgba(255,255,255,.06)",
         "--sk-head": "linear-gradient(rgba(255,255,255,.22),rgba(255,255,255,.06) 50%,rgba(0,0,0,.25) 51%,rgba(0,0,0,.1))",
         "--sk-head-fg": "#ffffff", "--sk-head-sub": "#9fd8ff", "--sk-head-shadow": "inset 0 1px 0 rgba(255,255,255,.35),0 1px 0 rgba(0,0,0,.5)",
         "--sk-title-font": "var(--sans)", "--sk-navgrp": "#7fa6bd", "--sk-nav-fg": "#d6ecfa",
         "--sk-nav-hover": "rgba(76,194,255,.12)", "--sk-nav-hover-fg": "#fff",
         "--sk-nav-on": "linear-gradient(rgba(140,220,255,.45),rgba(76,194,255,.2) 50%,rgba(20,120,180,.35) 51%,rgba(76,194,255,.25))",
         "--sk-nav-on-fg": "#fff", "--sk-nav-on-shadow": "inset 0 0 0 1px rgba(160,230,255,.55),0 0 12px rgba(76,194,255,.35)",
         "--sk-eyebrow": "#7fa6bd", "--sk-h1": "#ffffff", "--sk-h1-shadow": "0 0 14px rgba(76,194,255,.55)", "--sk-h1-ls": "0",
         "--sk-card": "linear-gradient(rgba(40,70,90,.55),rgba(10,24,34,.75))", "--sk-card-border": "1px solid rgba(255,255,255,.18)",
         "--sk-card-shadow": "inset 0 1px 0 rgba(255,255,255,.18),0 10px 30px rgba(0,0,0,.5)", "--sk-card2": "rgba(255,255,255,.05)",
         "--sk-h2": "#ffffff", "--sk-stat": "#bfeaff", "--sk-stat-font": "var(--sans)", "--sk-stat-shadow": "0 0 10px rgba(76,194,255,.6)",
         "--sk-input": "rgba(0,0,0,.35)", "--sk-input-fg": "#eaf6ff", "--sk-input-border": "1px solid rgba(255,255,255,.22)",
         "--sk-btn": "linear-gradient(#6c8ea2,#3b5a6d 49%,#1f3a4b 50%,#2d5266)", "--sk-btn-fg": "#fff",
         "--sk-btn-border": "1px solid rgba(0,0,0,.6)", "--sk-btn-shadow": "inset 0 1px 0 rgba(255,255,255,.45),0 0 0 1px rgba(255,255,255,.08)",
         "--sk-btn-ts": "0 1px 1px rgba(0,0,0,.6)",
         "--sk-ghost": "linear-gradient(rgba(255,255,255,.14),rgba(255,255,255,.04) 50%,rgba(0,0,0,.15) 51%,rgba(255,255,255,.05))",
         "--sk-ghost-fg": "#eaf6ff", "--sk-ghost-border": "1px solid rgba(255,255,255,.22)",
         "--sk-on": "linear-gradient(#9fe3ff,#4cc2ff 49%,#1e8fd0 50%,#45b8f0)", "--sk-on-fg": "#001522",
         "--sk-th": "rgba(255,255,255,.08)", "--sk-th-fg": "#bfdcee", "--sk-code": "rgba(0,0,0,.45)", "--sk-code-fg": "#bfeaff",
         "--sk-meter": "linear-gradient(#9fe3ff,#2aa7e8)",
         "--sk-player": "linear-gradient(rgba(60,90,110,.75),rgba(10,22,30,.92) 50%,rgba(0,0,0,.95) 51%,rgba(10,20,26,.95))",
         "--sk-player-border": "1px solid rgba(255,255,255,.25)", "--sk-player-shadow": "0 -6px 24px rgba(0,0,0,.5)",
         "--sk-np": "#ffffff", "--sk-np-font": "var(--sans)", "--sk-np-shadow": "0 0 10px rgba(76,194,255,.6)", "--sk-np-big": "#ffffff",
         "--sk-big": "radial-gradient(circle at 50% 30%,#bff0ff,#2aa7e8 55%,#0a5a8a)", "--sk-big-fg": "#fff",
     },
     r"""
§ .card,§ .side,§ .player,§ #lp-bar,§ .topbar{backdrop-filter:blur(14px) saturate(1.3);-webkit-backdrop-filter:blur(14px) saturate(1.3)}
§ .npg-b.big{box-shadow:0 0 18px rgba(76,194,255,.55),inset 0 2px 0 rgba(255,255,255,.6)}
""",
     {"radius": 0.6, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#07121a", "nav": "#0e2230", "card": "#13283a", "card2": "#1b3a50", "stroke": "#3c6b85",
                 "text": "#eaf6ff", "dim": "#9fb9c9", "accent": "#4cc2ff", "accentDark": "#12455e", "onAccent": "#001522",
                 "hi": "#8fb9cf", "lo": "#02070a",
                 "chrome": ["#7ea2b6", "#4c6e82", "#24414f", "#183242", "#2c5568"], "onChrome": "#ffffff",
                 "bgGradient": ["#14435c", "#0a2230", "#020608"]}},
     "#4cc2ff")

# ======================================================================== AIMP
skin("aimp", "AIMP", "В стиле плеера AIMP: графитовый, оранжевый акцент, строгие плоские формы",
     {
         "--bg": "#1c1d20", "--bg2": "#141517", "--card": "#26272b", "--card2": "#2e2f34", "--line": "#38393e", "--line2": "#45464c",
         "--text": "#ececec", "--text2": "#cfcfd2", "--muted": "#9a9a9f", "--acc": "#ff8a00", "--acc-fg": "#1a1000",
         "--acc-soft": "rgba(255,138,0,.14)", "--shadow": "0 6px 18px rgba(0,0,0,.45)",
         "--sans": '"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif', "--mono": "Consolas,monospace", "color-scheme": "dark",
         "--sk-body": "#1c1d20", "--sk-sel": "#ff8a00", "--sk-sel-fg": "#1a1000", "--sk-link": "#ffad4d",
         "--sk-r": "3px", "--sk-r-btn": "3px", "--sk-r-card": "4px", "--sk-r-head": "4px", "--sk-r-img": "3px", "--sk-r-round": "50%",
         "--sk-side": "#17181a", "--sk-side-border": "1px solid #2b2c30", "--sk-side-shadow": "none",
         "--sk-head": "linear-gradient(#323338,#26272b)", "--sk-head-fg": "#ffffff", "--sk-head-sub": "#ff8a00",
         "--sk-head-shadow": "0 1px 0 #111", "--sk-title-font": "var(--sans)", "--sk-navgrp": "#76767c", "--sk-nav-fg": "#d4d4d8",
         "--sk-nav-hover": "#2a2b2f", "--sk-nav-hover-fg": "#fff", "--sk-nav-on": "#2e2f34", "--sk-nav-on-fg": "#ff8a00",
         "--sk-nav-on-shadow": "inset 3px 0 0 #ff8a00", "--sk-eyebrow": "#ff8a00", "--sk-h1": "#ffffff", "--sk-h1-shadow": "none",
         "--sk-h1-ls": "0", "--sk-card": "#26272b", "--sk-card-border": "1px solid #34353a", "--sk-card-shadow": "0 4px 14px rgba(0,0,0,.35)",
         "--sk-card2": "#2e2f34", "--sk-h2": "#ffffff", "--sk-stat": "#ff8a00", "--sk-stat-font": "var(--sans)", "--sk-stat-shadow": "none",
         "--sk-input": "#18191b", "--sk-input-fg": "#ececec", "--sk-input-border": "1px solid #3d3e44",
         "--sk-btn": "linear-gradient(#3a3b40,#2e2f34)", "--sk-btn-fg": "#ececec", "--sk-btn-border": "1px solid #45464c",
         "--sk-btn-shadow": "none", "--sk-btn-ts": "none", "--sk-ghost": "transparent", "--sk-ghost-fg": "#d4d4d8",
         "--sk-ghost-border": "1px solid #3d3e44", "--sk-on": "#ff8a00", "--sk-on-fg": "#1a1000",
         "--sk-th": "#2e2f34", "--sk-th-fg": "#9a9a9f", "--sk-code": "#141517", "--sk-code-fg": "#ffb25e",
         "--sk-meter": "linear-gradient(90deg,#ff6a00,#ffb000)", "--sk-player": "linear-gradient(#2a2b2f,#1e1f22)",
         "--sk-player-border": "1px solid #3a3b40", "--sk-player-shadow": "none", "--sk-np": "#ffffff", "--sk-np-font": "var(--sans)",
         "--sk-np-shadow": "none", "--sk-np-big": "#ffffff", "--sk-big": "#ff8a00", "--sk-big-fg": "#1a1000",
     },
     r"""
§ button:hover,§ .btn:hover{border-color:#ff8a00}
§ .npg-bar i,§ #lp-bar input[type=range]{accent-color:#ff8a00}
""",
     {"radius": 0.3, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#1c1d20", "nav": "#17181a", "card": "#26272b", "card2": "#303136", "stroke": "#3a3b40",
                 "text": "#ececec", "dim": "#9a9a9f", "accent": "#ff8a00", "accentDark": "#4a2c08", "onAccent": "#1a1000"}},
     "#ff8a00")

# ======================================================================== jetAudio
skin("jetaudio", "jetAudio", "В стиле jetAudio: тёмный металл, серебристые клавиши, голубой LCD-дисплей",
     {
         "--bg": "#0d1119", "--bg2": "#05070b", "--card": "#1a2130", "--card2": "#222b3d", "--line": "#2f3a4f", "--line2": "#4a5568",
         "--text": "#e3e9f3", "--text2": "#c3cddd", "--muted": "#8e9ab0", "--acc": "#45c8ff", "--acc-fg": "#001827",
         "--acc-soft": "rgba(69,200,255,.14)", "--shadow": "0 8px 22px rgba(0,0,0,.55)",
         "--sans": '"Segoe UI",Tahoma,Arial,sans-serif', "--mono": '"Lucida Console",Consolas,monospace', "color-scheme": "dark",
         "--sk-body": "radial-gradient(ellipse at 50% -20%,#26324a,transparent 60%),linear-gradient(#141a26,#07090e)",
         "--sk-sel": "#1f6a92", "--sk-sel-fg": "#e9f8ff", "--sk-link": "#7fd8ff",
         "--sk-r": "4px", "--sk-r-btn": "5px", "--sk-r-card": "7px", "--sk-r-head": "6px", "--sk-r-img": "4px", "--sk-r-round": "50%",
         "--sk-side": "linear-gradient(90deg,#141a26,#1b2333)", "--sk-side-border": "1px solid #000", "--sk-side-shadow": "inset -1px 0 0 #3a465c",
         "--sk-head": "linear-gradient(#e4e7ec,#b9bfc8 45%,#8e96a2 55%,#aab1bb)", "--sk-head-fg": "#111821", "--sk-head-sub": "#1f6a92",
         "--sk-head-shadow": "inset 0 1px 0 #fff,0 1px 0 #000", "--sk-title-font": "var(--sans)", "--sk-navgrp": "#6f7d96",
         "--sk-nav-fg": "#c9d3e3", "--sk-nav-hover": "rgba(69,200,255,.1)", "--sk-nav-hover-fg": "#fff",
         "--sk-nav-on": "#02131c", "--sk-nav-on-fg": "#5ad7ff", "--sk-nav-on-shadow": "inset 0 0 0 1px #1f6a92,0 0 8px rgba(69,200,255,.35)",
         "--sk-eyebrow": "#6f7d96", "--sk-h1": "#5ad7ff", "--sk-h1-shadow": "0 0 8px rgba(90,215,255,.65)", "--sk-h1-ls": ".04em",
         "--sk-card": "linear-gradient(#232c3e,#161c28)", "--sk-card-border": "1px solid #4a5568",
         "--sk-card-shadow": "inset 0 1px 0 #3d4a62,0 0 0 1px #000,0 8px 20px rgba(0,0,0,.5)", "--sk-card2": "#02131c",
         "--sk-h2": "#dfe6f0", "--sk-stat": "#5ad7ff", "--sk-stat-font": "var(--mono)", "--sk-stat-shadow": "0 0 8px rgba(90,215,255,.6)",
         "--sk-input": "#02131c", "--sk-input-fg": "#7fe0ff", "--sk-input-border": "1px solid #1f3d52",
         "--sk-btn": "linear-gradient(#eef1f5,#c4cad3 45%,#9aa2ae 55%,#b7bec8)", "--sk-btn-fg": "#111821",
         "--sk-btn-border": "1px solid #2b3240", "--sk-btn-shadow": "inset 0 1px 0 #fff", "--sk-btn-ts": "0 1px 0 rgba(255,255,255,.6)",
         "--sk-ghost": "linear-gradient(#2c364a,#1d2433)", "--sk-ghost-fg": "#c9d3e3", "--sk-ghost-border": "1px solid #4a5568",
         "--sk-on": "#02131c", "--sk-on-fg": "#5ad7ff", "--sk-th": "#1c2434", "--sk-th-fg": "#8e9ab0", "--sk-code": "#02131c",
         "--sk-code-fg": "#5ad7ff", "--sk-meter": "linear-gradient(90deg,#1f8fc4,#5ad7ff)",
         "--sk-player": "linear-gradient(#2a3346,#151b27 60%,#0c1018)", "--sk-player-border": "1px solid #4a5568",
         "--sk-player-shadow": "inset 0 1px 0 #48566e", "--sk-np": "#5ad7ff", "--sk-np-font": "var(--mono)",
         "--sk-np-shadow": "0 0 6px rgba(90,215,255,.6)", "--sk-np-big": "#5ad7ff",
         "--sk-big": "radial-gradient(circle at 40% 30%,#ffffff,#c4cad3 45%,#7d8794)", "--sk-big-fg": "#111821",
     },
     r"""
§ .np-main,§ .npg-prog{background:#02131c;border:1px solid #1f3d52;border-radius:4px;padding:3px 8px}
§ .pagehead h1{background:#02131c;border:1px solid #1f3d52;border-radius:6px;padding:4px 14px;display:inline-block;font-family:var(--mono)}
""",
     {"radius": 0.45, "bevel": True, "lcdTitles": True, "glow": True,
      "colors": {"bg": "#0d1119", "nav": "#1a2130", "card": "#1c2230", "card2": "#262e40", "stroke": "#4a5568",
                 "text": "#e3e9f3", "dim": "#8e9ab0", "accent": "#45c8ff", "accentDark": "#123a52", "onAccent": "#001827",
                 "lcd": "#5ad7ff", "lcdDim": "#3a9cc4", "lcdBg": "#02131c", "hi": "#c9d0da", "lo": "#05070b",
                 "chrome": ["#eef1f5", "#c4cad3", "#9aa2ae", "#b7bec8"], "onChrome": "#111821",
                 "bgGradient": ["#1d263a", "#10141e", "#07090e"]}},
     "#45c8ff")

# ======================================================================== Apple
skin("apple", "Apple", "В стиле Apple: светлый, воздушный, системный шрифт, синие акценты, мягкие тени и скругления",
     {
         "--bg": "#f5f5f7", "--bg2": "#ffffff", "--card": "#ffffff", "--card2": "#f5f5f7", "--line": "#e5e5ea", "--line2": "#d2d2d7",
         "--text": "#1d1d1f", "--text2": "#3a3a3c", "--muted": "#6e6e73", "--acc": "#0071e3", "--acc-fg": "#ffffff",
         "--acc-soft": "rgba(0,113,227,.1)", "--shadow": "0 4px 20px rgba(0,0,0,.08)",
         "--sans": '-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",Helvetica,Arial,sans-serif',
         "--mono": '"SF Mono",Menlo,monospace', "color-scheme": "light",
         "--sk-body": "#f5f5f7", "--sk-sel": "#0071e3", "--sk-sel-fg": "#fff", "--sk-link": "#0066cc",
         "--sk-r": "10px", "--sk-r-btn": "980px", "--sk-r-card": "18px", "--sk-r-head": "14px", "--sk-r-img": "12px", "--sk-r-round": "50%",
         "--sk-side": "rgba(246,246,248,.85)", "--sk-side-border": "1px solid #e5e5ea", "--sk-side-shadow": "none",
         "--sk-head": "rgba(255,255,255,.8)", "--sk-head-fg": "#1d1d1f", "--sk-head-sub": "#6e6e73",
         "--sk-head-shadow": "0 1px 0 rgba(0,0,0,.06)", "--sk-title-font": '-apple-system,BlinkMacSystemFont,"SF Pro Display","Helvetica Neue",sans-serif',
         "--sk-navgrp": "#8e8e93", "--sk-nav-fg": "#1d1d1f", "--sk-nav-hover": "rgba(0,0,0,.05)", "--sk-nav-hover-fg": "#1d1d1f",
         "--sk-nav-on": "#0071e3", "--sk-nav-on-fg": "#ffffff", "--sk-nav-on-shadow": "none", "--sk-eyebrow": "#6e6e73",
         "--sk-h1": "#1d1d1f", "--sk-h1-shadow": "none", "--sk-h1-ls": "-.02em", "--sk-card": "#ffffff", "--sk-card-border": "0",
         "--sk-card-shadow": "0 2px 12px rgba(0,0,0,.06)", "--sk-card2": "#f5f5f7", "--sk-h2": "#1d1d1f", "--sk-stat": "#1d1d1f",
         "--sk-stat-font": "var(--sk-title-font)", "--sk-stat-shadow": "none", "--sk-input": "#ffffff", "--sk-input-fg": "#1d1d1f",
         "--sk-input-border": "1px solid #d2d2d7", "--sk-btn": "#0071e3", "--sk-btn-fg": "#ffffff", "--sk-btn-border": "0",
         "--sk-btn-shadow": "none", "--sk-btn-ts": "none", "--sk-ghost": "rgba(0,0,0,.05)", "--sk-ghost-fg": "#0066cc",
         "--sk-ghost-border": "0", "--sk-on": "#ffffff", "--sk-on-fg": "#1d1d1f", "--sk-th": "#f5f5f7", "--sk-th-fg": "#6e6e73",
         "--sk-code": "#f5f5f7", "--sk-code-fg": "#1d1d1f", "--sk-meter": "#0071e3",
         "--sk-player": "rgba(255,255,255,.82)", "--sk-player-border": "1px solid #e5e5ea", "--sk-player-shadow": "0 -2px 20px rgba(0,0,0,.05)",
         "--sk-np": "#1d1d1f", "--sk-np-font": "var(--sans)", "--sk-np-shadow": "none", "--sk-np-big": "#1d1d1f",
         "--sk-big": "#1d1d1f", "--sk-big-fg": "#ffffff",
     },
     r"""
§ .side,§ .player,§ #lp-bar,§ .topbar{backdrop-filter:saturate(1.8) blur(20px);-webkit-backdrop-filter:saturate(1.8) blur(20px)}
§ .pagehead h1{font-size:34px;font-weight:700}
§ .seg{background:rgba(0,0,0,.06);padding:2px}
§ .seg button.on{box-shadow:0 1px 4px rgba(0,0,0,.12)}
§ .npg-b{background:transparent;color:#1d1d1f;border:0;box-shadow:none}
""",
     {"light": True, "radius": 1.25, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#f5f5f7", "nav": "#fbfbfd", "card": "#ffffff", "card2": "#f0f0f3", "stroke": "#e1e1e6",
                 "text": "#1d1d1f", "dim": "#6e6e73", "accent": "#0071e3", "accentDark": "#e3efff", "onAccent": "#ffffff"}},
     "#0071e3")

# ======================================================================== Матрица
skin("matrix", "Матрица", "Зелёный код на чёрном: моноширинный шрифт, свечение, строки терминала",
     {
         "--bg": "#000", "--bg2": "#000", "--card": "#020a03", "--card2": "#031206", "--line": "#0b3d16", "--line2": "#11632a",
         "--text": "#00ff41", "--text2": "#00d936", "--muted": "#00992a", "--acc": "#00ff41", "--acc-fg": "#000",
         "--acc-soft": "rgba(0,255,65,.12)", "--shadow": "0 0 18px rgba(0,255,65,.12)",
         "--sans": '"Courier New",Consolas,"Lucida Console",monospace', "--mono": '"Courier New",Consolas,monospace', "color-scheme": "dark",
         "--sk-body": "repeating-linear-gradient(0deg,rgba(0,255,65,.035) 0 1px,transparent 1px 3px),radial-gradient(ellipse at 50% 0,#021a08,#000 70%)",
         "--sk-sel": "#00ff41", "--sk-sel-fg": "#000", "--sk-link": "#7dff9e",
         "--sk-r": "0", "--sk-r-btn": "0", "--sk-r-card": "0", "--sk-r-head": "0", "--sk-r-img": "0", "--sk-r-round": "0",
         "--sk-side": "#000", "--sk-side-border": "1px solid #0b3d16", "--sk-side-shadow": "none",
         "--sk-head": "#000", "--sk-head-fg": "#00ff41", "--sk-head-sub": "#00992a", "--sk-head-shadow": "0 1px 0 #0b3d16",
         "--sk-title-font": "var(--mono)", "--sk-navgrp": "#007a20", "--sk-nav-fg": "#00d936",
         "--sk-nav-hover": "rgba(0,255,65,.08)", "--sk-nav-hover-fg": "#9dffb5", "--sk-nav-on": "#00ff41", "--sk-nav-on-fg": "#000",
         "--sk-nav-on-shadow": "0 0 12px rgba(0,255,65,.6)", "--sk-eyebrow": "#007a20", "--sk-h1": "#00ff41",
         "--sk-h1-shadow": "0 0 8px rgba(0,255,65,.8),0 0 22px rgba(0,255,65,.35)", "--sk-h1-ls": ".08em",
         "--sk-card": "rgba(0,12,3,.88)", "--sk-card-border": "1px solid #0f5a22", "--sk-card-shadow": "0 0 14px rgba(0,255,65,.08)",
         "--sk-card2": "#000", "--sk-h2": "#7dff9e", "--sk-stat": "#00ff41", "--sk-stat-font": "var(--mono)",
         "--sk-stat-shadow": "0 0 8px rgba(0,255,65,.7)", "--sk-input": "#000", "--sk-input-fg": "#00ff41",
         "--sk-input-border": "1px solid #11632a", "--sk-btn": "transparent", "--sk-btn-fg": "#00ff41",
         "--sk-btn-border": "1px solid #00ff41", "--sk-btn-shadow": "0 0 6px rgba(0,255,65,.25)", "--sk-btn-ts": "0 0 6px rgba(0,255,65,.8)",
         "--sk-ghost": "transparent", "--sk-ghost-fg": "#00d936", "--sk-ghost-border": "1px dashed #11632a",
         "--sk-on": "#00ff41", "--sk-on-fg": "#000", "--sk-th": "#000", "--sk-th-fg": "#00992a", "--sk-code": "#000",
         "--sk-code-fg": "#00ff41", "--sk-meter": "repeating-linear-gradient(90deg,#00ff41 0 6px,transparent 6px 8px)",
         "--sk-player": "#000", "--sk-player-border": "1px solid #11632a", "--sk-player-shadow": "0 -4px 18px rgba(0,255,65,.12)",
         "--sk-np": "#00ff41", "--sk-np-font": "var(--mono)", "--sk-np-shadow": "0 0 6px rgba(0,255,65,.8)", "--sk-np-big": "#00ff41",
         "--sk-big": "#00ff41", "--sk-big-fg": "#000",
     },
     r"""
§ body{text-shadow:0 0 2px rgba(0,255,65,.35)}
§ button:hover,§ .btn:hover{background:#00ff41;color:#000;text-shadow:none;filter:none}
§ .pagehead h1::after{content:"_";animation:mxblink 1s steps(1) infinite}
@keyframes mxblink{50%{opacity:0}}
§ .card h2::before{content:"> ";color:#00992a}
§ img:not(.dev-art):not(.color-img){filter:grayscale(1) sepia(1) hue-rotate(70deg) saturate(4) brightness(.85)}
""",
     {"radius": 0, "bevel": False, "lcdTitles": True, "glow": True, "uppercase": True,
      "fonts": {"sans": "monospace", "mono": "monospace"},
      "colors": {"bg": "#000000", "nav": "#020a03", "card": "#031006", "card2": "#062008", "stroke": "#0f5f1f",
                 "text": "#00ff41", "dim": "#00a82b", "accent": "#00ff41", "accentDark": "#003b10", "onAccent": "#000000",
                 "lcd": "#00ff41", "lcdDim": "#00a82b", "lcdBg": "#000000", "hi": "#0f5f1f", "lo": "#000000",
                 "groove": ["#0b5f1f", "#000000"], "bgGradient": ["#021a08", "#000000", "#000000"]}},
     "#00ff41")

# ======================================================================== Губка Боб (подводный мир)
skin("bikini", "Губка Боб", "Подводный мир в духе Губки Боба: морская синева, на фоне песчаное дно, водоросли, кораллы, рыбки и поднимающиеся пузыри; жёлтые «губчатые» карточки, коричневые кнопки, красный акцент",
     {
         "--bg": "#2b9be0", "--bg2": "#1c75bc", "--card": "#fff36b", "--card2": "#fff9b8", "--line": "#d8b94a", "--line2": "#8d6e3f",
         "--text": "#3e2a10", "--text2": "#5a3e1a", "--muted": "#7a5a2e", "--acc": "#e53935", "--acc-fg": "#ffffff",
         "--acc-soft": "rgba(229,57,53,.15)", "--shadow": "0 6px 0 rgba(0,40,90,.25)",
         "--sans": '"Comic Sans MS","Comic Neue","Chalkboard SE","Trebuchet MS",sans-serif', "--mono": '"Courier New",monospace',
         "color-scheme": "light",
         "--sk-body": "url(@skin/assets/sea.svg) center bottom/cover no-repeat,radial-gradient(circle at 12% 30%,rgba(255,255,255,.35) 0 6px,transparent 7px),radial-gradient(circle at 80% 18%,rgba(255,255,255,.3) 0 9px,transparent 10px),radial-gradient(circle at 65% 70%,rgba(255,255,255,.25) 0 5px,transparent 6px),radial-gradient(circle at 30% 85%,rgba(255,255,255,.3) 0 8px,transparent 9px),linear-gradient(#6fd0ff,#2b9be0 45%,#1565c0)",
         "--sk-sel": "#ff8fb1", "--sk-sel-fg": "#3e2a10", "--sk-link": "#c62828",
         "--sk-r": "12px", "--sk-r-btn": "999px", "--sk-r-card": "22px", "--sk-r-head": "18px", "--sk-r-img": "16px", "--sk-r-round": "50%",
         "--sk-side": "linear-gradient(#1565c0,#0d3f86)", "--sk-side-border": "0", "--sk-side-shadow": "inset -6px 0 0 rgba(255,255,255,.08)",
         "--sk-head": "#8d5524", "--sk-head-fg": "#ffffff", "--sk-head-sub": "#ffe082", "--sk-head-shadow": "0 4px 0 #5d3615",
         "--sk-title-font": "var(--sans)", "--sk-navgrp": "#9fd8ff", "--sk-nav-fg": "#ffffff", "--sk-nav-hover": "rgba(255,255,255,.15)",
         "--sk-nav-hover-fg": "#fff", "--sk-nav-on": "#ff8fb1", "--sk-nav-on-fg": "#3e2a10", "--sk-nav-on-shadow": "0 3px 0 #c85a80",
         "--sk-eyebrow": "#e3f6ff", "--sk-h1": "#fff36b", "--sk-h1-shadow": "3px 3px 0 #8d5524,-1px -1px 0 #8d5524", "--sk-h1-ls": ".01em",
         "--sk-card": "radial-gradient(circle at 20% 30%,#e8cf3f 0 7px,transparent 8px) 0 0/90px 70px,radial-gradient(circle at 70% 65%,#e8cf3f 0 5px,transparent 6px) 0 0/90px 70px,radial-gradient(circle at 45% 15%,#efd955 0 4px,transparent 5px) 0 0/60px 50px,#fff36b",
         "--sk-card-border": "3px solid #8d6e3f", "--sk-card-shadow": "0 6px 0 rgba(0,40,90,.3)", "--sk-card2": "#fff9b8",
         "--sk-h2": "#8d5524", "--sk-stat": "#c62828", "--sk-stat-font": "var(--sans)", "--sk-stat-shadow": "none",
         "--sk-input": "#ffffff", "--sk-input-fg": "#3e2a10", "--sk-input-border": "2px solid #8d6e3f",
         "--sk-btn": "linear-gradient(#a0662e,#8d5524)", "--sk-btn-fg": "#ffffff", "--sk-btn-border": "2px solid #5d3615",
         "--sk-btn-shadow": "0 3px 0 #5d3615", "--sk-btn-ts": "none", "--sk-ghost": "#ffffff", "--sk-ghost-fg": "#3e2a10",
         "--sk-ghost-border": "2px solid #8d6e3f", "--sk-on": "#e53935", "--sk-on-fg": "#ffffff", "--sk-th": "#ffe94d", "--sk-th-fg": "#5a3e1a",
         "--sk-code": "#fffde7", "--sk-code-fg": "#3e2a10", "--sk-meter": "linear-gradient(90deg,#e53935,#ff8fb1)",
         "--sk-player": "linear-gradient(#ffffff,#f1f1f1 70%,#8d5524 70%,#8d5524)", "--sk-player-border": "3px solid #5d3615",
         "--sk-player-shadow": "none", "--sk-np": "#3e2a10", "--sk-np-font": "var(--sans)", "--sk-np-shadow": "none", "--sk-np-big": "#3e2a10",
         "--sk-big": "#e53935", "--sk-big-fg": "#ffffff",
     },
     r"""
§ .side a.nav,§ .navgrp{text-shadow:0 1px 0 rgba(0,0,0,.25)}
§ .card h2{font-size:15px}
§ #lp-bar .lp-t,§ .np-title{font-weight:700}
""",
     {"light": True, "radius": 1.5, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#8fd8ff", "nav": "#8d5524", "card": "#fff36b", "card2": "#fff9b8", "stroke": "#8d6e3f",
                 "text": "#3e2a10", "dim": "#6d4c2a", "accent": "#e53935", "accentDark": "#ffd54f", "onAccent": "#ffffff",
                 "hi": "#ffffff", "lo": "#5d3615",
                 "chrome": ["#a0662e", "#8d5524", "#74431b"], "onChrome": "#ffffff",
                 "bgGradient": ["#b3e8ff", "#6fd0ff", "#3aa8ea"]}},
     "#fff36b")

# ======================================================================== Назад в будущее
skin("bttf", "Назад в будущее", "В духе «Назад в будущее»: ночь 80-х, неоновая сетка, огненно-оранжевые заголовки, нержавеющая сталь и табло «временных цепей»",
     {
         "--bg": "#0a0612", "--bg2": "#000", "--card": "#17181d", "--card2": "#0c0c10", "--line": "#33363e", "--line2": "#6b7079",
         "--text": "#f2f2f2", "--text2": "#d6d6da", "--muted": "#a0a4ad", "--acc": "#ff7a00", "--acc-fg": "#000",
         "--acc-soft": "rgba(255,122,0,.14)", "--shadow": "0 10px 26px rgba(0,0,0,.6)",
         "--sans": '"Helvetica Neue",Arial,sans-serif', "--mono": '"Courier New",Consolas,monospace', "color-scheme": "dark",
         "--sk-body": "linear-gradient(transparent 62%,rgba(255,0,140,.18) 62%),repeating-linear-gradient(90deg,transparent 0 79px,rgba(255,60,160,.22) 79px 80px),linear-gradient(#1a0b2e,#0b0612 60%,#000)",
         "--sk-sel": "#ff7a00", "--sk-sel-fg": "#000", "--sk-link": "#ffb000",
         "--sk-r": "3px", "--sk-r-btn": "3px", "--sk-r-card": "5px", "--sk-r-head": "4px", "--sk-r-img": "3px", "--sk-r-round": "4px",
         "--sk-side": "linear-gradient(90deg,#101116,#1b1d23)", "--sk-side-border": "1px solid #000", "--sk-side-shadow": "inset -1px 0 0 #6b7079",
         "--sk-head": "linear-gradient(#d5d8de,#9aa0aa 48%,#6b717b 52%,#8c929c)", "--sk-head-fg": "#111111", "--sk-head-sub": "#7a2d00",
         "--sk-head-shadow": "inset 0 1px 0 #fff,0 1px 0 #000", "--sk-title-font": '"Impact","Arial Black",sans-serif',
         "--sk-navgrp": "#ff4fa3", "--sk-nav-fg": "#e4e4e8", "--sk-nav-hover": "rgba(255,122,0,.12)", "--sk-nav-hover-fg": "#ffb000",
         "--sk-nav-on": "#050505", "--sk-nav-on-fg": "#ffb000", "--sk-nav-on-shadow": "inset 0 0 0 1px #ff7a00,0 0 10px rgba(255,122,0,.4)",
         "--sk-eyebrow": "#ff4fa3", "--sk-h1": "#ffb000", "--sk-h1-shadow": "none", "--sk-h1-ls": ".02em",
         "--sk-card": "linear-gradient(#22242b,#15161b)", "--sk-card-border": "1px solid #6b7079",
         "--sk-card-shadow": "inset 0 1px 0 #3c3f47,0 0 0 1px #000,0 10px 24px rgba(0,0,0,.55)", "--sk-card2": "#050505",
         "--sk-h2": "#ffb000", "--sk-stat": "#ff3b30", "--sk-stat-font": "var(--mono)", "--sk-stat-shadow": "0 0 8px rgba(255,59,48,.7)",
         "--sk-input": "#050505", "--sk-input-fg": "#ffb000", "--sk-input-border": "1px solid #4a4d55",
         "--sk-btn": "linear-gradient(#d5d8de,#9aa0aa 48%,#6b717b 52%,#8c929c)", "--sk-btn-fg": "#111", "--sk-btn-border": "1px solid #000",
         "--sk-btn-shadow": "inset 0 1px 0 #fff", "--sk-btn-ts": "0 1px 0 rgba(255,255,255,.5)",
         "--sk-ghost": "linear-gradient(#2a2c33,#1b1d23)", "--sk-ghost-fg": "#e4e4e8", "--sk-ghost-border": "1px solid #6b7079",
         "--sk-on": "#050505", "--sk-on-fg": "#39ff14", "--sk-th": "#0c0c10", "--sk-th-fg": "#ffb000", "--sk-code": "#050505",
         "--sk-code-fg": "#39ff14", "--sk-meter": "linear-gradient(90deg,#ff1e00,#ff7a00,#ffe000)",
         "--sk-player": "linear-gradient(#2a2c33,#15161b 60%,#0b0b0e)", "--sk-player-border": "2px solid #ff7a00",
         "--sk-player-shadow": "0 -4px 20px rgba(255,122,0,.25)", "--sk-np": "#39ff14", "--sk-np-font": "var(--mono)",
         "--sk-np-shadow": "0 0 6px rgba(57,255,20,.7)", "--sk-np-big": "#ffb000",
         "--sk-big": "radial-gradient(circle at 50% 35%,#ffe000,#ff7a00 55%,#c41e00)", "--sk-big-fg": "#000",
     },
     r"""
§ .pagehead h1{background:linear-gradient(#fff6a0 0%,#ffd000 30%,#ff7a00 60%,#ff1e00 100%);-webkit-background-clip:text;background-clip:text;
  color:transparent;font-style:italic;text-transform:uppercase;filter:drop-shadow(2px 2px 0 #4a1100) drop-shadow(0 0 10px rgba(255,90,0,.45))}
§ .stat-v,§ .np-main{background:#050505;border:1px solid #4a4d55;border-radius:3px;padding:2px 8px}
§ .npg-title{text-transform:uppercase;font-style:italic}
§ .npg-prog{background:#050505;color:#ff3b30;text-shadow:0 0 6px rgba(255,59,48,.7);border:1px solid #4a4d55;border-radius:3px;padding:2px 8px}
""",
     {"radius": 0.3, "bevel": True, "lcdTitles": True, "glow": True, "uppercase": True,
      "colors": {"bg": "#0b0612", "nav": "#17181d", "card": "#17181d", "card2": "#22242b", "stroke": "#6b7079",
                 "text": "#f2f2f2", "dim": "#a0a4ad", "accent": "#ff7a00", "accentDark": "#3d1d00", "onAccent": "#000000",
                 "lcd": "#39ff14", "lcdDim": "#ffb000", "lcdBg": "#050505", "hi": "#c4c8cf", "lo": "#000000",
                 "chrome": ["#d5d8de", "#9aa0aa", "#6b717b", "#8c929c"], "onChrome": "#111111",
                 "bgGradient": ["#2a0f45", "#120820", "#000000"]}},
     "#ff7a00")



# ------------------------------------------------------------------------ вторая волна: от тёмной основы
def _base(id_):
    return dict(next(x for x in SKINS if x[0] == id_)[3])


# ======================================================================== Неон
v = _base("aimp")
v.update({
    "--bg": "#06050b", "--bg2": "#000", "--card": "#0f0d19", "--card2": "#151226", "--line": "#2a2346", "--line2": "#3c3166",
    "--text": "#f3ecff", "--text2": "#d9cdf5", "--muted": "#9a8fc0", "--acc": "#ff2bd6", "--acc-fg": "#12000e",
    "--acc-soft": "rgba(255,43,214,.15)", "--shadow": "0 0 24px rgba(255,43,214,.15)",
    "--sans": '"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif',
    "--sk-body": "radial-gradient(ellipse at 15% 10%,rgba(255,43,214,.18),transparent 45%),radial-gradient(ellipse at 85% 90%,rgba(0,240,255,.16),transparent 45%),#06050b",
    "--sk-sel": "#ff2bd6", "--sk-sel-fg": "#12000e", "--sk-link": "#00f0ff",
    "--sk-r": "8px", "--sk-r-btn": "10px", "--sk-r-card": "14px", "--sk-r-head": "12px", "--sk-r-img": "10px",
    "--sk-side": "#07060d", "--sk-side-border": "1px solid #2a2346", "--sk-side-shadow": "inset -1px 0 0 rgba(255,43,214,.25)",
    "--sk-head": "#0b0a14", "--sk-head-fg": "#ff7ae6", "--sk-head-sub": "#00f0ff",
    "--sk-head-shadow": "0 0 0 1px #ff2bd6,0 0 14px rgba(255,43,214,.45)",
    "--sk-navgrp": "#6f63a3", "--sk-nav-fg": "#d9cdf5", "--sk-nav-hover": "rgba(0,240,255,.08)", "--sk-nav-hover-fg": "#00f0ff",
    "--sk-nav-on": "transparent", "--sk-nav-on-fg": "#ff7ae6", "--sk-nav-on-shadow": "inset 0 0 0 1px #ff2bd6,0 0 12px rgba(255,43,214,.5)",
    "--sk-eyebrow": "#00f0ff", "--sk-h1": "#fff0fc",
    "--sk-h1-shadow": "0 0 4px #fff,0 0 12px #ff2bd6,0 0 26px #ff2bd6,0 0 44px rgba(255,43,214,.6)", "--sk-h1-ls": ".03em",
    "--sk-card": "#0d0b17", "--sk-card-border": "1px solid rgba(0,240,255,.55)",
    "--sk-card-shadow": "0 0 12px rgba(0,240,255,.25),inset 0 0 18px rgba(0,240,255,.06)", "--sk-card2": "#100e1d",
    "--sk-h2": "#00f0ff", "--sk-stat": "#ff7ae6", "--sk-stat-shadow": "0 0 10px rgba(255,43,214,.8)",
    "--sk-input": "#07060d", "--sk-input-fg": "#f3ecff", "--sk-input-border": "1px solid #3c3166",
    "--sk-btn": "transparent", "--sk-btn-fg": "#ff7ae6", "--sk-btn-border": "1px solid #ff2bd6",
    "--sk-btn-shadow": "0 0 10px rgba(255,43,214,.45),inset 0 0 8px rgba(255,43,214,.2)", "--sk-btn-ts": "0 0 6px rgba(255,43,214,.9)",
    "--sk-ghost": "transparent", "--sk-ghost-fg": "#00f0ff", "--sk-ghost-border": "1px solid rgba(0,240,255,.6)",
    "--sk-on": "#ff2bd6", "--sk-on-fg": "#12000e", "--sk-th": "#100e1d", "--sk-th-fg": "#00f0ff", "--sk-code": "#07060d",
    "--sk-code-fg": "#00f0ff", "--sk-meter": "linear-gradient(90deg,#00f0ff,#ff2bd6)",
    "--sk-player": "#07060d", "--sk-player-border": "1px solid #ff2bd6", "--sk-player-shadow": "0 -2px 18px rgba(255,43,214,.35)",
    "--sk-np": "#00f0ff", "--sk-np-shadow": "0 0 8px rgba(0,240,255,.9)", "--sk-np-big": "#fff0fc",
    "--sk-big": "radial-gradient(circle,#ff7ae6,#ff2bd6 60%,#a0007f)", "--sk-big-fg": "#12000e",
})
skin("neon", "Неон", "Неоновые вывески в ночи: розовое и голубое свечение на чёрном",
     v, r"""
§ button:hover,§ .btn:hover{background:rgba(255,43,214,.15);filter:none}
§ .npg-b.big{box-shadow:0 0 22px rgba(255,43,214,.8)}
§ .npg-title{text-shadow:0 0 10px #ff2bd6,0 0 24px rgba(255,43,214,.6)}
""",
     {"radius": 0.9, "bevel": False, "lcdTitles": True, "glow": True,
      "colors": {"bg": "#06050b", "nav": "#0b0a14", "card": "#0f0d19", "card2": "#171430", "stroke": "#00b8c8",
                 "text": "#f3ecff", "dim": "#9a8fc0", "accent": "#ff2bd6", "accentDark": "#3a0a33", "onAccent": "#12000e",
                 "lcd": "#00f0ff", "lcdDim": "#ff7ae6", "lcdBg": "#05040a",
                 "bgGradient": ["#1d0a2a", "#08060f", "#04121a"]}},
     "#ff2bd6")

# ======================================================================== Киберпанк
v = _base("aimp")
v.update({
    "--bg": "#0a0a0f", "--bg2": "#000", "--card": "#12121a", "--card2": "#191924", "--line": "#2a2a38", "--line2": "#fcee0a",
    "--text": "#e8f6ff", "--text2": "#c6dbe8", "--muted": "#7f93a3", "--acc": "#fcee0a", "--acc-fg": "#000",
    "--acc-soft": "rgba(252,238,10,.12)", "--shadow": "0 8px 24px rgba(0,0,0,.6)",
    "--sans": '"Rajdhani","Orbitron","Segoe UI",Arial,sans-serif', "--mono": '"Share Tech Mono",Consolas,monospace',
    "--sk-body": "repeating-linear-gradient(0deg,rgba(0,240,255,.04) 0 1px,transparent 1px 4px),linear-gradient(135deg,#0a0a0f 0,#120a14 60%,#1a0710)",
    "--sk-sel": "#fcee0a", "--sk-sel-fg": "#000", "--sk-link": "#00f0ff",
    "--sk-r": "0", "--sk-r-btn": "0", "--sk-r-card": "0", "--sk-r-head": "0", "--sk-r-img": "0", "--sk-r-round": "0",
    "--sk-side": "#08080c", "--sk-side-border": "2px solid #fcee0a", "--sk-side-shadow": "none",
    "--sk-head": "#fcee0a", "--sk-head-fg": "#000", "--sk-head-sub": "#7a0018", "--sk-head-shadow": "4px 4px 0 #ff003c",
    "--sk-title-font": '"Orbitron","Rajdhani","Arial Black",sans-serif', "--sk-navgrp": "#ff003c", "--sk-nav-fg": "#c6dbe8",
    "--sk-nav-hover": "rgba(0,240,255,.08)", "--sk-nav-hover-fg": "#00f0ff", "--sk-nav-on": "#fcee0a", "--sk-nav-on-fg": "#000",
    "--sk-nav-on-shadow": "3px 3px 0 #ff003c", "--sk-eyebrow": "#ff003c", "--sk-h1": "#fcee0a",
    "--sk-h1-shadow": "2px 0 0 #ff003c,-2px 0 0 #00f0ff", "--sk-h1-ls": ".06em",
    "--sk-card": "#111118", "--sk-card-border": "1px solid #2f2f3f", "--sk-card-shadow": "inset 3px 0 0 #fcee0a,0 8px 22px rgba(0,0,0,.55)",
    "--sk-card2": "#0c0c12", "--sk-h2": "#fcee0a", "--sk-stat": "#00f0ff", "--sk-stat-font": "var(--mono)",
    "--sk-stat-shadow": "0 0 8px rgba(0,240,255,.7)", "--sk-input": "#07070b", "--sk-input-fg": "#00f0ff",
    "--sk-input-border": "1px solid #00f0ff", "--sk-btn": "#fcee0a", "--sk-btn-fg": "#000", "--sk-btn-border": "0",
    "--sk-btn-shadow": "3px 3px 0 #ff003c", "--sk-btn-ts": "none", "--sk-ghost": "transparent", "--sk-ghost-fg": "#00f0ff",
    "--sk-ghost-border": "1px solid #00f0ff", "--sk-on": "#ff003c", "--sk-on-fg": "#fff", "--sk-th": "#0c0c12", "--sk-th-fg": "#fcee0a",
    "--sk-code": "#07070b", "--sk-code-fg": "#fcee0a", "--sk-meter": "repeating-linear-gradient(90deg,#fcee0a 0 10px,#0a0a0f 10px 12px)",
    "--sk-player": "#08080c", "--sk-player-border": "2px solid #fcee0a", "--sk-player-shadow": "0 -3px 0 #ff003c",
    "--sk-np": "#00f0ff", "--sk-np-font": "var(--mono)", "--sk-np-shadow": "0 0 6px rgba(0,240,255,.8)", "--sk-np-big": "#fcee0a",
    "--sk-big": "#fcee0a", "--sk-big-fg": "#000",
})
skin("cyber", "Киберпанк", "Кислотно-жёлтый, неоновый голубой и алый на тёмном: срезанные углы, «глитч» заголовков, табло терминала",
     v, r"""
§ .card,§ .stat,§ button,§ .btn{clip-path:polygon(0 0,calc(100% - 12px) 0,100% 12px,100% 100%,12px 100%,0 calc(100% - 12px))}
§ button.small,§ .btn.small,§ .player button,§ #lp-bar button{clip-path:none}
§ .pagehead h1,§ .card h2,§ .bname,§ .side a.nav{text-transform:uppercase}
§ .pagehead h1{animation:cyglitch 4s steps(1) infinite}
@keyframes cyglitch{0%,92%,100%{text-shadow:2px 0 0 #ff003c,-2px 0 0 #00f0ff}94%{text-shadow:-4px 0 0 #ff003c,4px 0 0 #00f0ff;transform:translateX(2px)}96%{text-shadow:3px 2px 0 #ff003c,-3px -2px 0 #00f0ff;transform:translateX(-2px)}}
""",
     {"radius": 0, "bevel": False, "lcdTitles": True, "glow": True, "uppercase": True,
      "colors": {"bg": "#0a0a0f", "nav": "#08080c", "card": "#12121a", "card2": "#1b1b26", "stroke": "#fcee0a",
                 "text": "#e8f6ff", "dim": "#7f93a3", "accent": "#fcee0a", "accentDark": "#3a1020", "onAccent": "#000000",
                 "lcd": "#00f0ff", "lcdDim": "#ff003c", "lcdBg": "#050508", "hi": "#fcee0a", "lo": "#ff003c",
                 "groove": ["#fcee0a", "#0a0a0f"], "bgGradient": ["#0a0a0f", "#120a14", "#1f0712"]}},
     "#fcee0a")

# ======================================================================== Синтвейв
v = _base("aimp")
v.update({
    "--bg": "#1a0638", "--bg2": "#0d0220", "--card": "rgba(36,10,70,.78)", "--card2": "rgba(20,4,44,.85)", "--line": "#4b1f7a",
    "--line2": "#ff6ad5", "--text": "#fbeaff", "--text2": "#e6c8ff", "--muted": "#b48fd9", "--acc": "#ff6ad5", "--acc-fg": "#1a0030",
    "--acc-soft": "rgba(255,106,213,.15)", "--shadow": "0 10px 30px rgba(10,0,30,.6)",
    "--sans": '"Montserrat","Segoe UI",Arial,sans-serif',
    "--sk-body": "linear-gradient(transparent 58%,#2a0b4f 58%),repeating-linear-gradient(0deg,transparent 0 38px,rgba(38,247,253,.35) 38px 40px),repeating-linear-gradient(90deg,transparent 0 78px,rgba(38,247,253,.35) 78px 80px),radial-gradient(circle at 50% 58%,#ffd36a 0,#ff6ad5 9%,transparent 22%),linear-gradient(#12002b,#3a0a5e 45%,#8a1f7a 58%,#12002b 58%)",
    "--sk-sel": "#ff6ad5", "--sk-sel-fg": "#1a0030", "--sk-link": "#26f7fd",
    "--sk-r": "6px", "--sk-r-btn": "6px", "--sk-r-card": "10px", "--sk-r-head": "8px", "--sk-r-img": "8px",
    "--sk-side": "linear-gradient(#1a0638,#0d0220)", "--sk-side-border": "1px solid #4b1f7a", "--sk-side-shadow": "inset -1px 0 0 rgba(255,106,213,.35)",
    "--sk-head": "linear-gradient(90deg,#ff6ad5,#c774e8 50%,#26f7fd)", "--sk-head-fg": "#1a0030", "--sk-head-sub": "#3a0a5e",
    "--sk-head-shadow": "0 0 16px rgba(255,106,213,.5)", "--sk-title-font": '"Monoton","Montserrat","Arial Black",sans-serif',
    "--sk-navgrp": "#26f7fd", "--sk-nav-fg": "#f2d9ff", "--sk-nav-hover": "rgba(255,106,213,.12)", "--sk-nav-hover-fg": "#fff",
    "--sk-nav-on": "linear-gradient(90deg,rgba(255,106,213,.45),rgba(38,247,253,.25))", "--sk-nav-on-fg": "#fff",
    "--sk-nav-on-shadow": "inset 0 0 0 1px #ff6ad5", "--sk-eyebrow": "#26f7fd", "--sk-h1": "#ffd36a",
    "--sk-h1-shadow": "none", "--sk-h1-ls": ".04em",
    "--sk-card": "linear-gradient(rgba(58,10,94,.82),rgba(18,0,43,.88))", "--sk-card-border": "1px solid rgba(255,106,213,.6)",
    "--sk-card-shadow": "0 0 18px rgba(255,106,213,.25)", "--sk-card2": "rgba(18,0,43,.8)", "--sk-h2": "#26f7fd",
    "--sk-stat": "#ffd36a", "--sk-stat-shadow": "0 0 10px rgba(255,140,90,.7)", "--sk-input": "rgba(13,2,32,.9)",
    "--sk-input-fg": "#fbeaff", "--sk-input-border": "1px solid #7a3fb0",
    "--sk-btn": "linear-gradient(90deg,#ff6ad5,#c774e8)", "--sk-btn-fg": "#1a0030", "--sk-btn-border": "0",
    "--sk-btn-shadow": "0 0 12px rgba(255,106,213,.55)", "--sk-btn-ts": "none", "--sk-ghost": "transparent",
    "--sk-ghost-fg": "#26f7fd", "--sk-ghost-border": "1px solid #26f7fd", "--sk-on": "#26f7fd", "--sk-on-fg": "#1a0030",
    "--sk-th": "rgba(255,106,213,.15)", "--sk-th-fg": "#ffd36a", "--sk-code": "rgba(13,2,32,.9)", "--sk-code-fg": "#26f7fd",
    "--sk-meter": "linear-gradient(90deg,#26f7fd,#ff6ad5,#ffd36a)",
    "--sk-player": "linear-gradient(#2a0b4f,#12002b)", "--sk-player-border": "1px solid #ff6ad5",
    "--sk-player-shadow": "0 -4px 20px rgba(255,106,213,.35)", "--sk-np": "#26f7fd", "--sk-np-shadow": "0 0 8px rgba(38,247,253,.8)",
    "--sk-np-big": "#ffd36a", "--sk-big": "linear-gradient(#ffd36a,#ff6ad5)", "--sk-big-fg": "#1a0030",
})
skin("synthwave", "Синтвейв", "Ретрофутуризм 80-х: закатное солнце, неоновая сетка до горизонта, розово-бирюзовые градиенты",
     v, r"""
§ .pagehead h1{background:linear-gradient(#ffe7a3 0%,#ffd36a 35%,#ff6ad5 70%,#c774e8);-webkit-background-clip:text;background-clip:text;
  color:transparent;font-style:italic;text-transform:uppercase;filter:drop-shadow(0 0 10px rgba(255,106,213,.55))}
§ .card,§ .side,§ .player,§ #lp-bar{backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px)}
""",
     {"radius": 0.7, "bevel": False, "lcdTitles": True, "glow": True,
      "colors": {"bg": "#1a0638", "nav": "#14042c", "card": "#2a0b4f", "card2": "#3a1266", "stroke": "#ff6ad5",
                 "text": "#fbeaff", "dim": "#c9a5ea", "accent": "#ff6ad5", "accentDark": "#4b1f7a", "onAccent": "#1a0030",
                 "lcd": "#26f7fd", "lcdDim": "#ffd36a", "lcdBg": "#0d0220",
                 "chrome": ["#ff8ae0", "#ff6ad5", "#c774e8", "#7a3fd0"], "onChrome": "#1a0030",
                 "bgGradient": ["#12002b", "#3a0a5e", "#8a1f7a"]}},
     "#ff6ad5")

# ======================================================================== Ржавчина и металл
v = _base("aimp")
v.update({
    "--bg": "#1b1511", "--bg2": "#100c09", "--card": "#2a2522", "--card2": "#221d1a", "--line": "#3d332c", "--line2": "#6e5d50",
    "--text": "#ece4da", "--text2": "#d4c8bb", "--muted": "#a39383", "--acc": "#d2691e", "--acc-fg": "#140800",
    "--acc-soft": "rgba(210,105,30,.15)", "--shadow": "0 8px 22px rgba(0,0,0,.6)",
    "--sans": '"Trebuchet MS","Segoe UI",Arial,sans-serif',
    "--sk-body": "radial-gradient(ellipse at 20% 30%,rgba(160,70,20,.35),transparent 40%),radial-gradient(ellipse at 75% 60%,rgba(120,50,15,.4),transparent 45%),radial-gradient(circle at 50% 90%,rgba(90,40,10,.5),transparent 40%),repeating-linear-gradient(115deg,rgba(255,255,255,.015) 0 2px,transparent 2px 6px),#1b1511",
    "--sk-sel": "#d2691e", "--sk-sel-fg": "#140800", "--sk-link": "#e8954f",
    "--sk-r": "2px", "--sk-r-btn": "2px", "--sk-r-card": "3px", "--sk-r-head": "2px", "--sk-r-img": "2px", "--sk-r-round": "50%",
    "--sk-side": "linear-gradient(90deg,#2b2420,#3a312b)", "--sk-side-border": "2px solid #0f0b08", "--sk-side-shadow": "inset -1px 0 0 #6e5d50",
    "--sk-head": "linear-gradient(#a7a39e,#7b766f 48%,#5c5650 52%,#77716a)", "--sk-head-fg": "#1a1410", "--sk-head-sub": "#7a2f05",
    "--sk-head-shadow": "inset 0 1px 0 #d8d4ce,0 2px 0 #0f0b08", "--sk-title-font": '"Impact","Arial Black",sans-serif',
    "--sk-navgrp": "#b5652a", "--sk-nav-fg": "#e1d6ca", "--sk-nav-hover": "rgba(210,105,30,.12)", "--sk-nav-hover-fg": "#ffb27a",
    "--sk-nav-on": "linear-gradient(#8a3b12,#6a2c0c)", "--sk-nav-on-fg": "#ffe2c8", "--sk-nav-on-shadow": "inset 0 1px 0 #c0612b,0 0 0 1px #0f0b08",
    "--sk-eyebrow": "#b5652a", "--sk-h1": "#e8954f", "--sk-h1-shadow": "2px 2px 0 #0f0b08", "--sk-h1-ls": ".05em",
    "--sk-card": "radial-gradient(circle at 10px 10px,#8f8a84 0 3px,#3a3531 3.5px,transparent 4px),radial-gradient(circle at calc(100% - 10px) 10px,#8f8a84 0 3px,#3a3531 3.5px,transparent 4px),radial-gradient(circle at 10px calc(100% - 10px),#8f8a84 0 3px,#3a3531 3.5px,transparent 4px),radial-gradient(circle at calc(100% - 10px) calc(100% - 10px),#8f8a84 0 3px,#3a3531 3.5px,transparent 4px),radial-gradient(ellipse at 85% 20%,rgba(170,80,25,.35),transparent 35%),repeating-linear-gradient(90deg,rgba(255,255,255,.03) 0 1px,transparent 1px 3px),linear-gradient(#3a3531,#26221f)",
    "--sk-card-border": "1px solid #0f0b08", "--sk-card-shadow": "inset 0 1px 0 #5d554e,0 6px 18px rgba(0,0,0,.55)", "--sk-card2": "#1a1512",
    "--sk-h2": "#e8954f", "--sk-stat": "#ffb27a", "--sk-stat-font": "var(--mono)", "--sk-stat-shadow": "0 0 6px rgba(255,140,60,.5)",
    "--sk-input": "#140f0c", "--sk-input-fg": "#ece4da", "--sk-input-border": "1px solid #5a4a3e",
    "--sk-btn": "linear-gradient(#a7a39e,#7b766f 48%,#5c5650 52%,#77716a)", "--sk-btn-fg": "#1a1410", "--sk-btn-border": "1px solid #0f0b08",
    "--sk-btn-shadow": "inset 0 1px 0 #d8d4ce", "--sk-btn-ts": "0 1px 0 rgba(255,255,255,.35)",
    "--sk-ghost": "linear-gradient(#8a3b12,#5e270a)", "--sk-ghost-fg": "#ffe2c8", "--sk-ghost-border": "1px solid #0f0b08",
    "--sk-on": "#d2691e", "--sk-on-fg": "#140800", "--sk-th": "#2a2420", "--sk-th-fg": "#e8954f", "--sk-code": "#140f0c",
    "--sk-code-fg": "#ffb27a", "--sk-meter": "linear-gradient(90deg,#7a2f05,#d2691e,#ffb27a)",
    "--sk-player": "linear-gradient(#4a443f,#2b2622 55%,#1d1916)", "--sk-player-border": "2px solid #0f0b08",
    "--sk-player-shadow": "inset 0 1px 0 #6b635c", "--sk-np": "#ffb27a", "--sk-np-font": "var(--mono)",
    "--sk-np-shadow": "0 0 4px rgba(255,140,60,.5)", "--sk-np-big": "#e8954f",
    "--sk-big": "radial-gradient(circle at 40% 30%,#e8954f,#a54a14 60%,#5e270a)", "--sk-big-fg": "#140800",
})
skin("rust", "Ржавчина и металл", "Индустриальный стиль: ржавые подтёки, клёпаные стальные пластины, шлифованный металл, оранжево-коричневая окалина",
     v, r"""
§ .card{padding:18px 22px}
§ .pagehead h1,§ .card h2{text-transform:uppercase}
""",
     {"radius": 0.15, "bevel": True, "lcdTitles": False, "uppercase": True,
      "colors": {"bg": "#1b1511", "nav": "#2b2420", "card": "#2c2724", "card2": "#3a3430", "stroke": "#5a4a3e",
                 "text": "#ece4da", "dim": "#a39383", "accent": "#d2691e", "accentDark": "#5e270a", "onAccent": "#140800",
                 "hi": "#8f8a84", "lo": "#0f0b08",
                 "chrome": ["#b4b0aa", "#8a857e", "#5c5650", "#77716a"], "onChrome": "#1a1410",
                 "groove": ["#7a2f05", "#2b2420"], "bgGradient": ["#3a2014", "#1f1712", "#120d0a"]}},
     "#d2691e")

# ======================================================================== Рок и металл
v = _base("aimp")
v.update({
    "--bg": "#070707", "--bg2": "#000", "--card": "#121212", "--card2": "#0b0b0b", "--line": "#2a1a1a", "--line2": "#5a1010",
    "--text": "#eeeeee", "--text2": "#cfcfcf", "--muted": "#8f8f8f", "--acc": "#e01010", "--acc-fg": "#ffffff",
    "--acc-soft": "rgba(224,16,16,.15)", "--shadow": "0 10px 26px rgba(0,0,0,.7)",
    "--sans": '"Arial Narrow","Helvetica Neue",Arial,sans-serif',
    "--sk-body": "radial-gradient(ellipse at 50% -10%,rgba(160,0,0,.35),transparent 55%),repeating-linear-gradient(45deg,rgba(255,255,255,.012) 0 2px,transparent 2px 7px),#070707",
    "--sk-sel": "#e01010", "--sk-sel-fg": "#fff", "--sk-link": "#ff4a4a",
    "--sk-r": "0", "--sk-r-btn": "0", "--sk-r-card": "0", "--sk-r-head": "0", "--sk-r-img": "0", "--sk-r-round": "0",
    "--sk-side": "#050505", "--sk-side-border": "2px solid #2a0000", "--sk-side-shadow": "inset -1px 0 0 #5a1010",
    "--sk-head": "linear-gradient(#f2f2f2,#9c9c9c 45%,#4a4a4a 52%,#8a8a8a)", "--sk-head-fg": "#0a0a0a", "--sk-head-sub": "#8a0000",
    "--sk-head-shadow": "0 2px 0 #8a0000", "--sk-title-font": '"Metal Mania","UnifrakturCook","Impact","Arial Black",sans-serif',
    "--sk-navgrp": "#a00000", "--sk-nav-fg": "#d8d8d8", "--sk-nav-hover": "rgba(224,16,16,.12)", "--sk-nav-hover-fg": "#ff4a4a",
    "--sk-nav-on": "linear-gradient(#b00000,#6a0000)", "--sk-nav-on-fg": "#ffffff", "--sk-nav-on-shadow": "inset 0 1px 0 #ff3a3a",
    "--sk-eyebrow": "#a00000", "--sk-h1": "#e8e8e8", "--sk-h1-shadow": "none", "--sk-h1-ls": ".04em",
    "--sk-card": "linear-gradient(#161616,#0c0c0c)", "--sk-card-border": "1px solid #3a0d0d",
    "--sk-card-shadow": "inset 0 2px 0 #8a0000,0 10px 24px rgba(0,0,0,.65)", "--sk-card2": "#0a0a0a", "--sk-h2": "#ff2a2a",
    "--sk-stat": "#e8e8e8", "--sk-stat-font": "var(--sk-title-font)", "--sk-stat-shadow": "0 0 10px rgba(224,16,16,.6)",
    "--sk-input": "#050505", "--sk-input-fg": "#eeeeee", "--sk-input-border": "1px solid #4a1414",
    "--sk-btn": "linear-gradient(#e01010,#9a0000)", "--sk-btn-fg": "#fff", "--sk-btn-border": "1px solid #000",
    "--sk-btn-shadow": "inset 0 1px 0 #ff5a5a,0 2px 0 #000", "--sk-btn-ts": "0 1px 0 #000",
    "--sk-ghost": "linear-gradient(#3a3a3a,#1a1a1a)", "--sk-ghost-fg": "#e8e8e8", "--sk-ghost-border": "1px solid #000",
    "--sk-on": "#e01010", "--sk-on-fg": "#fff", "--sk-th": "#0f0f0f", "--sk-th-fg": "#ff2a2a", "--sk-code": "#050505",
    "--sk-code-fg": "#ff4a4a", "--sk-meter": "linear-gradient(90deg,#5a0000,#e01010,#ff7a3a)",
    "--sk-player": "linear-gradient(#1c1c1c,#080808)", "--sk-player-border": "2px solid #8a0000",
    "--sk-player-shadow": "0 -6px 20px rgba(160,0,0,.25)", "--sk-np": "#e8e8e8", "--sk-np-shadow": "0 0 6px rgba(224,16,16,.7)",
    "--sk-np-big": "#e8e8e8", "--sk-big": "radial-gradient(circle at 40% 30%,#ff4a4a,#c00000 55%,#5a0000)", "--sk-big-fg": "#fff",
})
skin("rock", "Рок и металл", "Чёрный, кроваво-красный и хром: тяжёлые заголовки, стальные надписи, концертное зарево",
     v, r"""
§ .pagehead h1{background:linear-gradient(#ffffff 0%,#c8c8c8 40%,#5a5a5a 52%,#e0e0e0 70%,#8a8a8a);-webkit-background-clip:text;background-clip:text;
  color:transparent;text-transform:uppercase;font-size:40px;filter:drop-shadow(0 2px 0 #8a0000) drop-shadow(0 0 14px rgba(224,16,16,.5))}
§ .card h2,§ .bname,§ button{text-transform:uppercase;letter-spacing:.06em}
""",
     {"radius": 0, "bevel": True, "lcdTitles": False, "uppercase": True,
      "colors": {"bg": "#070707", "nav": "#101010", "card": "#141414", "card2": "#1e1e1e", "stroke": "#5a1010",
                 "text": "#eeeeee", "dim": "#9a9a9a", "accent": "#e01010", "accentDark": "#4a0000", "onAccent": "#ffffff",
                 "hi": "#6a6a6a", "lo": "#000000",
                 "chrome": ["#e6e6e6", "#9c9c9c", "#4a4a4a", "#7a7a7a"], "onChrome": "#0a0a0a",
                 "groove": ["#8a0000", "#070707"], "bgGradient": ["#2a0000", "#0c0505", "#050505"]}},
     "#e01010")



# ------------------------------------------------------------------------ третья волна
ASSETS = {}   # id → {путь: содержимое} — файлы скина (анимированные фоны)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_assets  # noqa: E402

# Матрица: анимированный дождь из цифр на фоне (SVG с CSS-анимацией, первым слоем фона)
for i, x in enumerate(SKINS):
    if x[0] == "matrix":
        mv = dict(x[3])
        mv["--sk-body"] = "url(@skin/assets/rain.svg) 0 0/1200px 900px repeat," + mv["--sk-body"]
        SKINS[i] = (x[0], x[1], x[2] + "; на фоне — анимированный дождь из цифр", mv, x[4], x[5], x[6])
ASSETS["matrix"] = {"assets/rain.svg": gen_assets.matrix_rain()}
ASSETS["space"] = {"assets/sky.svg": gen_assets.space_sky()}
ASSETS["bikini"] = {"assets/sea.svg": gen_assets.underwater()}


def _light(**kw):
    v = _base("apple")
    v.update(kw)
    return v


def _dark(**kw):
    v = _base("aimp")
    v.update(kw)
    return v


# ======================================================================== Глассморфизм
skin("glass", "Глассморфизм", "Матовое стекло: полупрозрачные размытые панели поверх мягких приглушённых цветовых пятен",
     _dark(**{
         "--bg": "#2e3854", "--card": "rgba(255,255,255,.12)", "--card2": "rgba(255,255,255,.08)", "--line": "rgba(255,255,255,.18)",
         "--line2": "rgba(255,255,255,.3)", "--text": "#f4f5fa", "--text2": "#e6e8f0", "--muted": "#bfc4d6", "--acc": "#ffffff",
         "--acc-fg": "#33405e", "--acc-soft": "rgba(255,255,255,.18)", "--sans": '"Inter","Segoe UI",Roboto,Arial,sans-serif',
         "--sk-body": "radial-gradient(circle at 15% 20%,rgba(214,150,178,.55) 0,transparent 34%),radial-gradient(circle at 85% 15%,rgba(132,184,196,.5) 0,transparent 32%),radial-gradient(circle at 70% 85%,rgba(150,136,200,.55) 0,transparent 36%),radial-gradient(circle at 20% 85%,rgba(214,180,140,.45) 0,transparent 30%),linear-gradient(135deg,#3a4566,#26304a)",
         "--sk-sel": "rgba(255,255,255,.35)", "--sk-sel-fg": "#fff", "--sk-link": "#ffffff",
         "--sk-r": "12px", "--sk-r-btn": "14px", "--sk-r-card": "22px", "--sk-r-head": "16px", "--sk-r-img": "14px",
         "--sk-side": "rgba(255,255,255,.1)", "--sk-side-border": "1px solid rgba(255,255,255,.25)", "--sk-side-shadow": "none",
         "--sk-head": "rgba(255,255,255,.16)", "--sk-head-fg": "#fff", "--sk-head-sub": "#e6e8ff", "--sk-head-shadow": "inset 0 0 0 1px rgba(255,255,255,.3)",
         "--sk-navgrp": "#d9dcff", "--sk-nav-fg": "#ffffff", "--sk-nav-hover": "rgba(255,255,255,.12)", "--sk-nav-hover-fg": "#fff",
         "--sk-nav-on": "rgba(255,255,255,.25)", "--sk-nav-on-fg": "#fff", "--sk-nav-on-shadow": "inset 0 0 0 1px rgba(255,255,255,.45)",
         "--sk-eyebrow": "#e6e8ff", "--sk-h1": "#ffffff", "--sk-h1-shadow": "0 2px 18px rgba(40,10,90,.35)",
         "--sk-card": "rgba(255,255,255,.13)", "--sk-card-border": "1px solid rgba(255,255,255,.32)",
         "--sk-card-shadow": "0 8px 32px rgba(20,10,60,.3),inset 0 1px 0 rgba(255,255,255,.4)", "--sk-card2": "rgba(255,255,255,.1)",
         "--sk-h2": "#ffffff", "--sk-stat": "#ffffff", "--sk-stat-shadow": "none", "--sk-input": "rgba(255,255,255,.14)",
         "--sk-input-fg": "#fff", "--sk-input-border": "1px solid rgba(255,255,255,.35)", "--sk-btn": "rgba(255,255,255,.85)",
         "--sk-btn-fg": "#33405e", "--sk-btn-border": "1px solid rgba(255,255,255,.9)", "--sk-btn-shadow": "0 4px 14px rgba(20,10,60,.25)",
         "--sk-ghost": "rgba(255,255,255,.14)", "--sk-ghost-fg": "#fff", "--sk-ghost-border": "1px solid rgba(255,255,255,.4)",
         "--sk-on": "rgba(255,255,255,.9)", "--sk-on-fg": "#33405e", "--sk-th": "rgba(255,255,255,.12)", "--sk-th-fg": "#eef0ff",
         "--sk-code": "rgba(0,0,0,.2)", "--sk-code-fg": "#fff", "--sk-meter": "linear-gradient(90deg,#8fbcc8,#c9a0bb)",
         "--sk-player": "rgba(255,255,255,.14)", "--sk-player-border": "1px solid rgba(255,255,255,.3)", "--sk-player-shadow": "0 -6px 24px rgba(20,10,60,.25)",
         "--sk-np": "#ffffff", "--sk-np-shadow": "none", "--sk-np-big": "#ffffff", "--sk-big": "rgba(255,255,255,.9)", "--sk-big-fg": "#33405e",
     }), r"""
§ .card,§ .stat,§ .side,§ .player,§ #lp-bar,§ .topbar,§ details.settings-spoiler,§ .rx-toast{backdrop-filter:blur(18px) saturate(1.5);-webkit-backdrop-filter:blur(18px) saturate(1.5)}
""",
     {"radius": 1.4, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#3a4566", "nav": "#33ffffff", "card": "#29ffffff", "card2": "#38ffffff", "stroke": "#59ffffff",
                 "text": "#f4f5fa", "dim": "#c9cddc", "accent": "#ffffff", "accentDark": "#4dffffff", "onAccent": "#33405e",
                 "bgGradient": ["#8a7a9e", "#5d6a8e", "#46557a", "#5f8290"]}},
     "#9a8cc4")

# ======================================================================== Неоморфизм
skin("neumorph", "Неоморфизм", "Мягкий пластик: кнопки и карточки «выдавлены» из фона мягкими светлыми и тёмными тенями",
     _light(**{
         "--bg": "#e0e5ec", "--card": "#e0e5ec", "--card2": "#e0e5ec", "--line": "#cfd6e0", "--line2": "#b8c2d0",
         "--text": "#3d4a5c", "--text2": "#4d5a6c", "--muted": "#7b8798", "--acc": "#6d5dfc", "--acc-fg": "#ffffff",
         "--acc-soft": "rgba(109,93,252,.12)", "--sans": '"Nunito","Segoe UI",Roboto,Arial,sans-serif',
         "--sk-body": "#e0e5ec", "--sk-sel": "#6d5dfc", "--sk-sel-fg": "#fff", "--sk-link": "#6d5dfc",
         "--sk-r": "12px", "--sk-r-btn": "14px", "--sk-r-card": "22px", "--sk-r-head": "16px", "--sk-r-img": "14px",
         "--sk-side": "#e0e5ec", "--sk-side-border": "0", "--sk-side-shadow": "6px 0 16px #c2c8d0",
         "--sk-head": "#e0e5ec", "--sk-head-fg": "#3d4a5c", "--sk-head-sub": "#6d5dfc", "--sk-head-shadow": "6px 6px 12px #b8bec7,-6px -6px 12px #ffffff",
         "--sk-navgrp": "#8a95a5", "--sk-nav-fg": "#4d5a6c", "--sk-nav-hover": "transparent", "--sk-nav-hover-fg": "#6d5dfc",
         "--sk-nav-on": "#e0e5ec", "--sk-nav-on-fg": "#6d5dfc", "--sk-nav-on-shadow": "inset 4px 4px 8px #b8bec7,inset -4px -4px 8px #ffffff",
         "--sk-eyebrow": "#8a95a5", "--sk-h1": "#3d4a5c", "--sk-h1-shadow": "2px 2px 3px #b8bec7,-2px -2px 3px #ffffff",
         "--sk-card": "#e0e5ec", "--sk-card-border": "0", "--sk-card-shadow": "9px 9px 18px #b8bec7,-9px -9px 18px #ffffff",
         "--sk-card2": "#e0e5ec", "--sk-h2": "#3d4a5c", "--sk-stat": "#6d5dfc", "--sk-input": "#e0e5ec", "--sk-input-fg": "#3d4a5c",
         "--sk-input-border": "0", "--sk-btn": "#e0e5ec", "--sk-btn-fg": "#6d5dfc", "--sk-btn-border": "0",
         "--sk-btn-shadow": "5px 5px 10px #b8bec7,-5px -5px 10px #ffffff", "--sk-ghost": "#e0e5ec", "--sk-ghost-fg": "#4d5a6c",
         "--sk-ghost-border": "0", "--sk-on": "#6d5dfc", "--sk-on-fg": "#fff", "--sk-th": "#e0e5ec", "--sk-th-fg": "#7b8798",
         "--sk-code": "#e0e5ec", "--sk-code-fg": "#3d4a5c", "--sk-meter": "linear-gradient(90deg,#8f7dff,#6d5dfc)",
         "--sk-player": "#e0e5ec", "--sk-player-border": "0", "--sk-player-shadow": "0 -6px 16px #c2c8d0",
         "--sk-np": "#3d4a5c", "--sk-np-big": "#3d4a5c", "--sk-big": "#6d5dfc", "--sk-big-fg": "#fff",
     }), r"""
§ input,§ select,§ textarea,§ .bar,§ table{box-shadow:inset 4px 4px 8px #b8bec7,inset -4px -4px 8px #ffffff}
§ button:active,§ .btn:active,§ .seg button.on{box-shadow:inset 4px 4px 8px #5a4bd8,inset -4px -4px 8px #8070ff}
§ button:hover,§ .btn:hover{filter:none;color:#4b3bdc}
§ .tile,§ .search-card{box-shadow:6px 6px 12px #b8bec7,-6px -6px 12px #ffffff;border:0}
""",
     {"light": True, "radius": 1.4, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#e0e5ec", "nav": "#e6eaf0", "card": "#e8ecf2", "card2": "#d6dce5", "stroke": "#c8d0db",
                 "text": "#3d4a5c", "dim": "#7b8798", "accent": "#6d5dfc", "accentDark": "#d9d4ff", "onAccent": "#ffffff",
                 "bgGradient": ["#e9edf3", "#e0e5ec", "#d7dde6"]}},
     "#6d5dfc")

# ======================================================================== Необрутализм
skin("neobrutal", "Необрутализм", "Дерзкий плоский дизайн: толстые чёрные рамки, жёсткие тени, кричащие цвета, жирный шрифт",
     _light(**{
         "--bg": "#fff4d6", "--card": "#ffffff", "--card2": "#fff4d6", "--line": "#000000", "--line2": "#000000",
         "--text": "#000000", "--text2": "#111111", "--muted": "#3a3a3a", "--acc": "#ff5ca8", "--acc-fg": "#000000",
         "--acc-soft": "rgba(255,92,168,.2)", "--sans": '"Space Grotesk","Archivo Black","Arial Black",Arial,sans-serif',
         "--sk-body": "radial-gradient(#000 1px,transparent 1.5px) 0 0/22px 22px,#fff4d6", "--sk-sel": "#ffde59", "--sk-sel-fg": "#000",
         "--sk-link": "#2f5bff", "--sk-r": "6px", "--sk-r-btn": "8px", "--sk-r-card": "10px", "--sk-r-head": "8px", "--sk-r-img": "8px",
         "--sk-side": "#ffde59", "--sk-side-border": "3px solid #000", "--sk-side-shadow": "none",
         "--sk-head": "#7cf5c8", "--sk-head-fg": "#000", "--sk-head-sub": "#000", "--sk-head-shadow": "4px 4px 0 #000",
         "--sk-title-font": '"Archivo Black","Arial Black",sans-serif', "--sk-navgrp": "#000", "--sk-nav-fg": "#000",
         "--sk-nav-hover": "#fff", "--sk-nav-hover-fg": "#000", "--sk-nav-on": "#ff5ca8", "--sk-nav-on-fg": "#000",
         "--sk-nav-on-shadow": "3px 3px 0 #000,inset 0 0 0 2px #000", "--sk-eyebrow": "#000", "--sk-h1": "#000",
         "--sk-h1-shadow": "3px 3px 0 #ffde59", "--sk-h1-ls": "-.01em", "--sk-card": "#ffffff", "--sk-card-border": "3px solid #000",
         "--sk-card-shadow": "6px 6px 0 #000", "--sk-card2": "#ffffff", "--sk-h2": "#000", "--sk-stat": "#000",
         "--sk-stat-font": "var(--sk-title-font)", "--sk-input": "#ffffff", "--sk-input-fg": "#000", "--sk-input-border": "3px solid #000",
         "--sk-btn": "#2f5bff", "--sk-btn-fg": "#ffffff", "--sk-btn-border": "3px solid #000", "--sk-btn-shadow": "4px 4px 0 #000",
         "--sk-ghost": "#ffffff", "--sk-ghost-fg": "#000", "--sk-ghost-border": "3px solid #000", "--sk-on": "#ffde59", "--sk-on-fg": "#000",
         "--sk-th": "#7cf5c8", "--sk-th-fg": "#000", "--sk-code": "#fff", "--sk-code-fg": "#000", "--sk-meter": "#ff5ca8",
         "--sk-player": "#ffffff", "--sk-player-border": "3px solid #000", "--sk-player-shadow": "none",
         "--sk-np": "#000", "--sk-np-big": "#000", "--sk-big": "#ff5ca8", "--sk-big-fg": "#000",
     }), r"""
§ button,§ .btn{font-weight:800}
§ button:active,§ .btn:active{transform:translate(3px,3px);box-shadow:1px 1px 0 #000;filter:none}
§ button:hover,§ .btn:hover{filter:none;transform:translate(-1px,-1px);box-shadow:5px 5px 0 #000}
§ .stat:nth-child(3n+1){background:#ffde59}§ .stat:nth-child(3n+2){background:#7cf5c8}§ .stat:nth-child(3n){background:#ff9ecf}
§ table td,§ table th{border-bottom:2px solid #000}
""",
     {"light": True, "radius": 0.3, "bevel": True, "lcdTitles": False, "uppercase": True,
      "colors": {"bg": "#fff4d6", "nav": "#ffde59", "card": "#ffffff", "card2": "#7cf5c8", "stroke": "#000000",
                 "text": "#000000", "dim": "#3a3a3a", "accent": "#ff5ca8", "accentDark": "#ffde59", "onAccent": "#000000",
                 "hi": "#000000", "lo": "#000000",
                 "chrome": ["#2f5bff", "#2f5bff"], "onChrome": "#ffffff"}},
     "#ff5ca8")

# ======================================================================== Пиксель-арт + Y2K
skin("y2k", "Пиксель-арт Y2K", "Пиксели и 2000-е: голографический хром, пиксельные рамки и шрифт, звёздочки-блёстки, сиреневый и розовый",
     _light(**{
         "--bg": "#efe3ff", "--card": "#ffffff", "--card2": "#f6efff", "--line": "#7a4fb3", "--line2": "#7a4fb3",
         "--text": "#2b0f4c", "--text2": "#3d1a66", "--muted": "#7a5aa6", "--acc": "#ff3fb4", "--acc-fg": "#ffffff",
         "--acc-soft": "rgba(255,63,180,.15)", "--sans": '"Press Start 2P","VT323","Silkscreen","Courier New",monospace',
         "--mono": '"VT323","Courier New",monospace',
         "--sk-body": "linear-gradient(rgba(122,79,179,.08) 1px,transparent 1px) 0 0/8px 8px,linear-gradient(90deg,rgba(122,79,179,.08) 1px,transparent 1px) 0 0/8px 8px,linear-gradient(135deg,#ffd6f6,#d9d2ff 45%,#c2fff4)",
         "--sk-sel": "#ff3fb4", "--sk-sel-fg": "#fff", "--sk-link": "#6a2bd9",
         "--sk-r": "0", "--sk-r-btn": "0", "--sk-r-card": "0", "--sk-r-head": "0", "--sk-r-img": "0", "--sk-r-round": "0",
         "--sk-side": "linear-gradient(#e9d9ff,#d9f6ff)", "--sk-side-border": "4px solid #2b0f4c", "--sk-side-shadow": "none",
         "--sk-head": "linear-gradient(90deg,#ff9ee5,#c3a6ff,#8ff0ff,#ffe38f,#ff9ee5)", "--sk-head-fg": "#2b0f4c", "--sk-head-sub": "#6a2bd9",
         "--sk-head-shadow": "0 0 0 3px #2b0f4c", "--sk-title-font": "var(--sans)", "--sk-navgrp": "#7a4fb3",
         "--sk-nav-fg": "#2b0f4c", "--sk-nav-hover": "#ffffff", "--sk-nav-hover-fg": "#ff3fb4", "--sk-nav-on": "#ff3fb4",
         "--sk-nav-on-fg": "#fff", "--sk-nav-on-shadow": "0 0 0 3px #2b0f4c", "--sk-eyebrow": "#7a4fb3", "--sk-h1": "#ff3fb4",
         "--sk-h1-shadow": "3px 3px 0 #2b0f4c,6px 6px 0 #8ff0ff", "--sk-h1-ls": "0",
         "--sk-card": "#ffffff", "--sk-card-border": "0",
         "--sk-card-shadow": "0 -4px 0 #2b0f4c,0 4px 0 #2b0f4c,-4px 0 0 #2b0f4c,4px 0 0 #2b0f4c,8px 8px 0 #c3a6ff",
         "--sk-card2": "#f6efff", "--sk-h2": "#6a2bd9", "--sk-stat": "#ff3fb4", "--sk-stat-font": "var(--sans)",
         "--sk-input": "#ffffff", "--sk-input-fg": "#2b0f4c", "--sk-input-border": "3px solid #2b0f4c",
         "--sk-btn": "linear-gradient(#ffffff,#e3d6ff 40%,#b9a0ff 60%,#e7deff)", "--sk-btn-fg": "#2b0f4c", "--sk-btn-border": "3px solid #2b0f4c",
         "--sk-btn-shadow": "4px 4px 0 #ff9ee5", "--sk-ghost": "#ffffff", "--sk-ghost-fg": "#2b0f4c", "--sk-ghost-border": "3px solid #2b0f4c",
         "--sk-on": "#ff3fb4", "--sk-on-fg": "#fff", "--sk-th": "#e9d9ff", "--sk-th-fg": "#2b0f4c", "--sk-code": "#2b0f4c",
         "--sk-code-fg": "#8ff0ff", "--sk-meter": "repeating-linear-gradient(90deg,#ff3fb4 0 8px,#8ff0ff 8px 16px)",
         "--sk-player": "linear-gradient(90deg,#ffd6f6,#d9d2ff,#c2fff4)", "--sk-player-border": "4px solid #2b0f4c",
         "--sk-player-shadow": "none", "--sk-np": "#2b0f4c", "--sk-np-font": "var(--sans)", "--sk-np-big": "#ff3fb4",
         "--sk-big": "#ff3fb4", "--sk-big-fg": "#fff",
     }), r"""
§ body{font-size:12px;image-rendering:pixelated}
§ .pagehead h1{font-size:28px;line-height:1.5}
§ .pagehead h1::before{content:"✦ ";color:#8ff0ff}§ .pagehead h1::after{content:" ✧";color:#ffe38f}
§ img{image-rendering:pixelated}
§ .card h2::before{content:"★ ";color:#ff3fb4}
""",
     {"light": True, "radius": 0, "bevel": True, "lcdTitles": True, "glow": False, "uppercase": True,
      "fonts": {"sans": "monospace", "mono": "monospace"},
      "colors": {"bg": "#efe3ff", "nav": "#e9d9ff", "card": "#ffffff", "card2": "#f6efff", "stroke": "#2b0f4c",
                 "text": "#2b0f4c", "dim": "#7a5aa6", "accent": "#ff3fb4", "accentDark": "#ffd6f6", "onAccent": "#ffffff",
                 "lcd": "#ff3fb4", "lcdDim": "#6a2bd9", "lcdBg": "#fff6fd", "hi": "#ffffff", "lo": "#2b0f4c",
                 "chrome": ["#ffffff", "#e3d6ff", "#b9a0ff", "#e7deff"], "onChrome": "#2b0f4c",
                 "groove": ["#ff9ee5", "#8ff0ff"], "bgGradient": ["#ffd6f6", "#d9d2ff", "#c2fff4"]}},
     "#ff3fb4")

# ======================================================================== Космос
_stars = ",".join(f"radial-gradient(1.{(i*7)%9}px 1.{(i*3)%9}px at {(i*37)%100}% {(i*53)%100}%,#fff,transparent)" for i in range(1, 40))
skin("space", "Космос", "Глубокий космос: мерцающие звёзды, звездопад и пролетающие кометы, туманности, холодный голубой и фиолетовый свет",
     _dark(**{
         "--bg": "#05061a", "--card": "rgba(14,18,48,.78)", "--card2": "rgba(8,10,30,.85)", "--line": "#262b5c", "--line2": "#3c4590",
         "--text": "#e8ecff", "--text2": "#cdd4ff", "--muted": "#8f98c8", "--acc": "#7c8cff", "--acc-fg": "#05061a",
         "--acc-soft": "rgba(124,140,255,.15)", "--sans": '"Exo 2","Segoe UI",Roboto,Arial,sans-serif',
         "--sk-body": "url(@skin/assets/sky.svg) center/cover no-repeat," + _stars + ",radial-gradient(ellipse at 75% 25%,rgba(150,70,255,.35),transparent 45%),radial-gradient(ellipse at 20% 75%,rgba(0,190,255,.22),transparent 45%),linear-gradient(#0b1030,#05061a 60%,#000)",
         "--sk-sel": "#7c8cff", "--sk-sel-fg": "#05061a", "--sk-link": "#9db4ff",
         "--sk-r": "8px", "--sk-r-btn": "999px", "--sk-r-card": "16px", "--sk-r-head": "12px", "--sk-r-img": "50%",
         "--sk-side": "rgba(5,6,26,.85)", "--sk-side-border": "1px solid #262b5c", "--sk-side-shadow": "none",
         "--sk-head": "linear-gradient(90deg,#3b2a8f,#1e3c8f)", "--sk-head-fg": "#ffffff", "--sk-head-sub": "#9db4ff",
         "--sk-head-shadow": "0 0 18px rgba(124,140,255,.35)", "--sk-navgrp": "#6d76b0", "--sk-nav-fg": "#d6dcff",
         "--sk-nav-hover": "rgba(124,140,255,.12)", "--sk-nav-hover-fg": "#fff", "--sk-nav-on": "linear-gradient(90deg,rgba(124,140,255,.4),rgba(160,80,255,.25))",
         "--sk-nav-on-fg": "#fff", "--sk-nav-on-shadow": "0 0 14px rgba(124,140,255,.35)", "--sk-eyebrow": "#9db4ff",
         "--sk-h1": "#ffffff", "--sk-h1-shadow": "0 0 20px rgba(124,140,255,.7)", "--sk-h1-ls": ".05em",
         "--sk-card": "rgba(14,18,48,.72)", "--sk-card-border": "1px solid rgba(130,150,255,.3)",
         "--sk-card-shadow": "0 0 24px rgba(80,90,220,.2)", "--sk-card2": "rgba(8,10,30,.8)", "--sk-h2": "#b8c6ff",
         "--sk-stat": "#ffffff", "--sk-stat-shadow": "0 0 12px rgba(124,140,255,.8)", "--sk-input": "rgba(5,6,26,.8)",
         "--sk-input-fg": "#e8ecff", "--sk-input-border": "1px solid #3c4590", "--sk-btn": "linear-gradient(90deg,#7c8cff,#a46bff)",
         "--sk-btn-fg": "#fff", "--sk-btn-border": "0", "--sk-btn-shadow": "0 0 14px rgba(124,140,255,.5)",
         "--sk-ghost": "transparent", "--sk-ghost-fg": "#cdd4ff", "--sk-ghost-border": "1px solid #3c4590", "--sk-on": "#7c8cff",
         "--sk-on-fg": "#05061a", "--sk-th": "rgba(124,140,255,.12)", "--sk-th-fg": "#9db4ff", "--sk-code": "rgba(0,0,0,.4)",
         "--sk-code-fg": "#9db4ff", "--sk-meter": "linear-gradient(90deg,#00beff,#7c8cff,#c46bff)",
         "--sk-player": "rgba(5,6,26,.92)", "--sk-player-border": "1px solid #3c4590", "--sk-player-shadow": "0 -4px 24px rgba(124,140,255,.2)",
         "--sk-np": "#e8ecff", "--sk-np-shadow": "0 0 8px rgba(124,140,255,.7)", "--sk-np-big": "#ffffff",
         "--sk-big": "radial-gradient(circle at 35% 30%,#d6dcff,#7c8cff 50%,#3b2a8f)", "--sk-big-fg": "#fff",
     }), r"""
§ .card,§ .side,§ .player,§ #lp-bar{backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px)}
""",
     {"radius": 1.0, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#05061a", "nav": "#0b0f2c", "card": "#cc0e1230", "card2": "#141a44", "stroke": "#3c4590",
                 "text": "#e8ecff", "dim": "#8f98c8", "accent": "#7c8cff", "accentDark": "#262b6c", "onAccent": "#05061a",
                 "bgGradient": ["#1c1250", "#0b1030", "#000000"]}},
     "#7c8cff")

# ======================================================================== Времена года и розовый
SEASONS = [
    ("summer", "Лето", "Лето: солнце, песок и море — тёплые жёлтые и коралловые, бирюзовые акценты", True,
     dict(bg="#fff6dc", card="#ffffff", card2="#fff1c9", line="#f3d79a", text="#3b2a14", muted="#8a6d3b", acc="#ff7a1a",
          acc2="#00b4d8", body="radial-gradient(circle at 88% 8%,#ffe066 0,#ffc93c 60px,rgba(255,201,60,.35) 61px,transparent 130px),linear-gradient(#fff6dc 0,#ffe7b3 60%,#9be7f2 100%)",
          side="linear-gradient(#ffe08a,#ffc46b)", head="linear-gradient(90deg,#ff9a3c,#ff6f61)", headfg="#ffffff",
          font='"Nunito","Trebuchet MS",sans-serif', r=16),
     ["#fff6dc", "#ffe7b3", "#9be7f2"]),
    ("winter", "Зима", "Зима: морозно-голубой и белый, иней, падающий снег на фоне", True,
     dict(bg="#eaf4ff", card="rgba(255,255,255,.88)", card2="#f3f9ff", line="#c7ddf5", text="#1b2b45", muted="#5d7392",
          acc="#2b7de9", acc2="#7fc8ff", body="url(@skin/assets/snow.svg) 0 0/1000px 800px repeat,linear-gradient(#cfe6ff,#eaf4ff 55%,#ffffff)",
          side="linear-gradient(#dcecff,#f4f9ff)", head="linear-gradient(90deg,#5aa9f5,#2b7de9)", headfg="#ffffff",
          font='"Segoe UI",Roboto,Arial,sans-serif', r=14),
     ["#cfe6ff", "#eaf4ff", "#ffffff"]),
    ("autumn", "Осень", "Осень: тёплый вечер, кленовые оранжевый, бордовый и золото на тёмном шоколаде", False,
     dict(bg="#24150d", card="#36211a", card2="#2c1a12", line="#5a3524", text="#f7e6d3", muted="#c9a68a", acc="#e67e22",
          acc2="#c0392b", body="radial-gradient(ellipse at 15% 10%,rgba(230,126,34,.25),transparent 45%),radial-gradient(ellipse at 90% 90%,rgba(192,57,43,.25),transparent 45%),linear-gradient(#3b2214,#24150d)",
          side="linear-gradient(#3b2214,#2a180f)", head="linear-gradient(90deg,#c0392b,#e67e22,#f1c40f)", headfg="#1c0f08",
          font='"Georgia","Times New Roman",serif', r=10),
     ["#4a2a18", "#2e1a10", "#1c0f08"]),
    ("spring", "Весна", "Весна: свежая зелень, цветущая сакура, нежные пастельные тона", True,
     dict(bg="#f3fbef", card="#ffffff", card2="#eef8ea", line="#cfe8c5", text="#24402a", muted="#6a8a6f", acc="#43a047",
          acc2="#ff8fb3", body="radial-gradient(circle at 10% 15%,rgba(255,170,200,.45) 0,transparent 25%),radial-gradient(circle at 85% 80%,rgba(160,220,140,.45) 0,transparent 30%),linear-gradient(#f9fff6,#e8f7e1)",
          side="linear-gradient(#e6f6dc,#fde8ef)", head="linear-gradient(90deg,#7bc96f,#ff9fbf)", headfg="#ffffff",
          font='"Nunito","Segoe UI",sans-serif', r=18),
     ["#fde8ef", "#f3fbef", "#e1f3d8"]),
    ("pink", "Розовый", "Всё в розовом: от нежно-пудрового до яркой фуксии, мягкие скругления", True,
     dict(bg="#ffe8f2", card="#ffffff", card2="#fff0f6", line="#ffc2dc", text="#4a1030", muted="#a05a7f", acc="#e6007e",
          acc2="#ff7ab8", body="linear-gradient(135deg,#ffe0ef,#ffc9e2 50%,#ffd9ec)",
          side="linear-gradient(#ffb3d6,#ff8fc3)", head="linear-gradient(90deg,#ff4fa3,#e6007e)", headfg="#ffffff",
          font='"Quicksand","Nunito","Segoe UI",sans-serif', r=18),
     ["#ffe0ef", "#ffc9e2", "#ffb3d6"]),
]
for sid, nm, ds, light, c, grad in SEASONS:
    base = _light if light else _dark
    r = c["r"]
    v = base(**{
        "--bg": c["bg"], "--card": c["card"], "--card2": c["card2"], "--line": c["line"], "--line2": c["line"],
        "--text": c["text"], "--text2": c["text"], "--muted": c["muted"], "--acc": c["acc"], "--acc-fg": "#ffffff",
        "--acc-soft": c["acc"] + "22", "--sans": c["font"], "--sk-body": c["body"], "--sk-sel": c["acc"], "--sk-sel-fg": "#fff",
        "--sk-link": c["acc"], "--sk-r": f"{r // 2}px", "--sk-r-btn": "999px", "--sk-r-card": f"{r}px", "--sk-r-head": f"{r - 4}px",
        "--sk-r-img": f"{r - 6}px", "--sk-side": c["side"], "--sk-side-border": "0", "--sk-side-shadow": "none",
        "--sk-head": c["head"], "--sk-head-fg": c["headfg"], "--sk-head-sub": c["headfg"], "--sk-head-shadow": "0 4px 14px rgba(0,0,0,.12)",
        "--sk-title-font": c["font"], "--sk-navgrp": c["muted"], "--sk-nav-fg": c["text"], "--sk-nav-hover": c["acc"] + "1a",
        "--sk-nav-hover-fg": c["acc"], "--sk-nav-on": c["acc"], "--sk-nav-on-fg": "#ffffff", "--sk-nav-on-shadow": "0 4px 12px " + c["acc"] + "55",
        "--sk-eyebrow": c["muted"], "--sk-h1": c["acc"] if light else c["acc"], "--sk-h1-shadow": "none", "--sk-h1-ls": "0",
        "--sk-card": c["card"], "--sk-card-border": "1px solid " + c["line"], "--sk-card-shadow": "0 6px 20px rgba(0,0,0,.08)" if light else "0 8px 22px rgba(0,0,0,.45)",
        "--sk-card2": c["card2"], "--sk-h2": c["text"], "--sk-stat": c["acc"], "--sk-stat-shadow": "none",
        "--sk-input": c["card"] if light else "#1c0f08", "--sk-input-fg": c["text"], "--sk-input-border": "1px solid " + c["line"],
        "--sk-btn": f"linear-gradient(90deg,{c['acc']},{c['acc2']})", "--sk-btn-fg": "#ffffff", "--sk-btn-border": "0",
        "--sk-btn-shadow": "0 4px 12px " + c["acc"] + "44", "--sk-ghost": "transparent", "--sk-ghost-fg": c["text"],
        "--sk-ghost-border": "1px solid " + c["line"], "--sk-on": c["acc"], "--sk-on-fg": "#ffffff", "--sk-th": c["card2"],
        "--sk-th-fg": c["muted"], "--sk-code": c["card2"], "--sk-code-fg": c["text"],
        "--sk-meter": f"linear-gradient(90deg,{c['acc2']},{c['acc']})", "--sk-player": c["card"] if light else "#2c1a12",
        "--sk-player-border": "1px solid " + c["line"], "--sk-player-shadow": "0 -4px 18px rgba(0,0,0,.08)",
        "--sk-np": c["text"], "--sk-np-shadow": "none", "--sk-np-big": c["text"], "--sk-big": f"linear-gradient(135deg,{c['acc2']},{c['acc']})",
        "--sk-big-fg": "#ffffff",
    })
    card_m = c["card"] if c["card"].startswith("#") else "#ffffff"
    mob = {"light": light, "radius": round(r / 14, 2), "bevel": False, "lcdTitles": False,
           "colors": {"bg": c["bg"], "nav": card_m, "card": card_m, "card2": c["card2"], "stroke": c["line"],
                      "text": c["text"], "dim": c["muted"], "accent": c["acc"],
                      "accentDark": ("#3d2215" if not light else c["card2"]), "onAccent": "#ffffff", "bgGradient": grad}}
    extra = ""
    if sid == "autumn":
        extra = '§ .pagehead h1::before{content:"🍁 "}\n§ .pagehead h1{font-style:italic}\n'
    if sid == "spring":
        extra = '§ .pagehead h1::before{content:"🌸 "}\n'
    if sid == "summer":
        extra = '§ .pagehead h1::before{content:"☀ "}\n'
    if sid == "winter":
        extra = '§ .pagehead h1::before{content:"❄ "}\n§ .card,§ .side,§ .player,§ #lp-bar{backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px)}\n'
    if sid == "pink":
        extra = '§ .pagehead h1::after{content:" ♡"}\n'
    skin(sid, nm, ds, v, extra, mob, c["acc"])
ASSETS["winter"] = {"assets/snow.svg": gen_assets.snow()}



# ------------------------------------------------------------------------ серия GTA (в порядке выхода игр)
_OUTLINE = "-2px -2px 0 #000,2px -2px 0 #000,-2px 2px 0 #000,2px 2px 0 #000,0 4px 0 #000"


def _gta(sid, name, desc, d, extra, mob, preview, light=False):
    base = _light if light else _dark
    r = d.get("r", 4)
    v = base(**{
        "--bg": d["bg"], "--card": d["card"], "--card2": d["card2"], "--line": d["line"], "--line2": d["line"],
        "--text": d["text"], "--text2": d["text"], "--muted": d["muted"], "--acc": d["acc"], "--acc-fg": d.get("accfg", "#000"),
        "--acc-soft": d["acc"] + "26", "--sans": d.get("font", '"Arial Narrow","Helvetica Neue",Arial,sans-serif'),
        "--sk-body": d["body"], "--sk-sel": d["acc"], "--sk-sel-fg": d.get("accfg", "#000"), "--sk-link": d.get("link", d["acc"]),
        "--sk-r": f"{r}px", "--sk-r-btn": f"{d.get('rb', r)}px", "--sk-r-card": f"{d.get('rc', r)}px", "--sk-r-head": f"{r}px",
        "--sk-r-img": f"{r}px", "--sk-r-round": "50%",
        "--sk-side": d["side"], "--sk-side-border": d.get("sideb", "0"), "--sk-side-shadow": "none",
        "--sk-head": d["head"], "--sk-head-fg": d["headfg"], "--sk-head-sub": d.get("headsub", d["headfg"]),
        "--sk-head-shadow": "0 2px 0 rgba(0,0,0,.4)", "--sk-title-font": d.get("title", '"Impact","Arial Black",sans-serif'),
        "--sk-navgrp": d["muted"], "--sk-nav-fg": d["text"], "--sk-nav-hover": d["acc"] + "1f", "--sk-nav-hover-fg": d["acc"],
        "--sk-nav-on": d.get("navon", d["acc"]), "--sk-nav-on-fg": d.get("navonfg", d.get("accfg", "#000")), "--sk-nav-on-shadow": "none",
        "--sk-eyebrow": d.get("eyebrow", d["muted"]), "--sk-h1": d["h1"], "--sk-h1-shadow": d.get("h1s", _OUTLINE), "--sk-h1-ls": ".02em",
        "--sk-card": d["card"], "--sk-card-border": d.get("cardb", "1px solid " + d["line"]),
        "--sk-card-shadow": d.get("cards", "0 8px 22px rgba(0,0,0,.45)"), "--sk-card2": d["card2"], "--sk-h2": d.get("h2", d["acc"]),
        "--sk-stat": d.get("stat", d["acc"]), "--sk-stat-font": d.get("title", '"Impact","Arial Black",sans-serif'),
        "--sk-stat-shadow": d.get("stats", "2px 2px 0 #000"), "--sk-input": d.get("input", "#0a0a0a"), "--sk-input-fg": d["text"],
        "--sk-input-border": "1px solid " + d["line"], "--sk-btn": d["btn"], "--sk-btn-fg": d.get("btnfg", "#000"),
        "--sk-btn-border": d.get("btnb", "0"), "--sk-btn-shadow": d.get("btns", "0 3px 0 rgba(0,0,0,.5)"), "--sk-btn-ts": "none",
        "--sk-ghost": "transparent", "--sk-ghost-fg": d["text"], "--sk-ghost-border": "1px solid " + d["line"],
        "--sk-on": d["acc"], "--sk-on-fg": d.get("accfg", "#000"), "--sk-th": d["card2"], "--sk-th-fg": d["acc"],
        "--sk-code": d.get("input", "#0a0a0a"), "--sk-code-fg": d["acc"], "--sk-meter": d.get("meter", d["acc"]),
        "--sk-player": d.get("player", d["card"]), "--sk-player-border": "2px solid " + d.get("playerb", d["acc"]),
        "--sk-player-shadow": "none", "--sk-np": d.get("np", d["text"]), "--sk-np-font": d.get("title", "var(--sans)"),
        "--sk-np-shadow": d.get("nps", "1px 1px 0 #000"), "--sk-np-big": d["h1"], "--sk-big": d["btn"], "--sk-big-fg": d.get("btnfg", "#000"),
    })
    skin(sid, name, desc, v, extra, mob, preview)


_gta("gta3", "GTA III", "В стиле GTA III (Либерти-Сити, 2001): мрачный бетон и ночь, белые жирные надписи с чёрной обводкой, такси-жёлтый",
     dict(bg="#121212", card="#1c1c1c", card2="#151515", line="#3a3a3a", text="#f2f2f2", muted="#9a9a9a", acc="#f5c518",
          body="repeating-linear-gradient(0deg,rgba(255,255,255,.02) 0 1px,transparent 1px 3px),radial-gradient(ellipse at 50% 0,#2a2a2a,#0a0a0a 70%)",
          side="#0e0e0e", sideb="1px solid #2a2a2a", head="#f5c518", headfg="#000", h1="#ffffff", btn="#f5c518",
          player="#0e0e0e", stat="#ffffff", r=2),
     "§ .card h2,§ .side a.nav,§ .bname{text-transform:uppercase}\n§ .card h2{color:#fff;text-shadow:2px 2px 0 #000}\n",
     {"radius": 0.15, "bevel": False, "lcdTitles": False, "uppercase": True,
      "colors": {"bg": "#121212", "nav": "#0e0e0e", "card": "#1c1c1c", "card2": "#262626", "stroke": "#3a3a3a", "text": "#f2f2f2",
                 "dim": "#9a9a9a", "accent": "#f5c518", "accentDark": "#3a300a", "onAccent": "#000000",
                 "groove": ["#f5c518", "#121212"], "bgGradient": ["#2a2a2a", "#141414", "#0a0a0a"]}}, "#f5c518")

_gta("vicecity", "GTA Vice City", "В стиле Vice City (Майами, 1986): закат над океаном, неоново-розовый и бирюзовый, белый курсив",
     dict(bg="#1b0f3a", card="rgba(30,12,60,.8)", card2="rgba(20,8,44,.85)", line="#ff3ea5", text="#ffffff", muted="#c9b3ff",
          acc="#ff3ea5", accfg="#ffffff", link="#3ff3ff",
          body="radial-gradient(circle at 50% 70%,#ffd36a 0,#ff8a5c 7%,transparent 18%),linear-gradient(#1b0f3a 0,#5a1a8a 35%,#ff3ea5 62%,#ff9a5c 70%,#0a7a9a 71%,#03344a 100%)",
          side="linear-gradient(#1b0f3a,#0d0726)", head="linear-gradient(90deg,#ff3ea5,#3ff3ff)", headfg="#1b0f3a",
          h1="#ffffff", h1s="3px 3px 0 #ff3ea5,6px 6px 0 #3ff3ff", title='"Brush Script MT","Segoe Script","Lucida Handwriting",cursive',
          btn="linear-gradient(90deg,#ff3ea5,#ff7ac6)", btnfg="#ffffff", navon="#3ff3ff", navonfg="#1b0f3a",
          player="linear-gradient(#2a1050,#120830)", stat="#3ff3ff", stats="0 0 10px rgba(63,243,255,.7)", np="#3ff3ff",
          nps="0 0 6px rgba(63,243,255,.8)", meter="linear-gradient(90deg,#3ff3ff,#ff3ea5)", input="#120830", r=6, rc=10, rb=999),
     "§ .pagehead h1{font-style:italic;font-size:42px}\n§ .card,§ .side,§ .player{backdrop-filter:blur(6px)}\n",
     {"radius": 0.7, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#1b0f3a", "nav": "#140a2e", "card": "#2a1050", "card2": "#3a1866", "stroke": "#ff3ea5", "text": "#ffffff",
                 "dim": "#c9b3ff", "accent": "#ff3ea5", "accentDark": "#0a5a6e", "onAccent": "#ffffff",
                 "bgGradient": ["#1b0f3a", "#5a1a8a", "#ff3ea5", "#0a7a9a"]}}, "#ff3ea5")

_gta("sanandreas", "GTA San Andreas", "В стиле San Andreas (Лос-Сантос, 1992): «зелёный район», тёплый закат над пустыней, золото и чёрный",
     dict(bg="#14170f", card="#1e2316", card2="#171b11", line="#3d4a2a", text="#f1ead6", muted="#a6a184", acc="#3fae49",
          accfg="#000", link="#e8b84a",
          body="radial-gradient(ellipse at 50% 110%,rgba(232,140,60,.45),transparent 55%),linear-gradient(#1a1d12,#0e100a)",
          side="#101309", sideb="1px solid #2c3520", head="linear-gradient(90deg,#2e7d32,#3fae49)", headfg="#000",
          h1="#e8b84a", btn="#3fae49", stat="#e8b84a", h2="#3fae49", player="#101309", meter="linear-gradient(90deg,#2e7d32,#e8b84a)", r=3),
     "§ .card h2,§ .bname{text-transform:uppercase}\n§ .pagehead h1{text-transform:uppercase;font-size:40px}\n",
     {"radius": 0.2, "bevel": False, "lcdTitles": False, "uppercase": True,
      "colors": {"bg": "#14170f", "nav": "#101309", "card": "#1e2316", "card2": "#28301d", "stroke": "#3d4a2a", "text": "#f1ead6",
                 "dim": "#a6a184", "accent": "#3fae49", "accentDark": "#1d3a1f", "onAccent": "#000000",
                 "groove": ["#e8b84a", "#14170f"], "bgGradient": ["#2a2414", "#14170f", "#0e100a"]}}, "#3fae49")

_gta("gta4", "GTA IV", "В стиле GTA IV (Либерти-Сити, 2008): серый город, приглушённые холодные тона, зерно плёнки, сдержанная типографика",
     dict(bg="#1a1c1f", card="#24272b", card2="#1e2124", line="#3c4046", text="#e6e6e6", muted="#9aa0a6", acc="#9fb8cc",
          accfg="#0f1418", link="#c7d6e2",
          body="repeating-radial-gradient(circle at 30% 40%,rgba(255,255,255,.015) 0 1px,transparent 1px 3px),linear-gradient(#2a2d31,#141619)",
          side="#16181b", sideb="1px solid #2c2f34", head="#e6e6e6", headfg="#141619", h1="#f0f0f0",
          h1s="0 2px 12px rgba(0,0,0,.6)", title='"Helvetica Neue","Arial Narrow",Arial,sans-serif',
          btn="#e6e6e6", btnfg="#141619", stat="#ffffff", stats="none", h2="#ffffff", player="#16181b", playerb="#3c4046",
          meter="#9fb8cc", nps="none", r=2),
     "§ .pagehead h1{font-weight:300;letter-spacing:.12em;text-transform:uppercase}\n§ img:not(.dev-art){filter:saturate(.6)}\n",
     {"radius": 0.15, "bevel": False, "lcdTitles": False, "uppercase": True,
      "colors": {"bg": "#1a1c1f", "nav": "#16181b", "card": "#24272b", "card2": "#2e3236", "stroke": "#3c4046", "text": "#e6e6e6",
                 "dim": "#9aa0a6", "accent": "#9fb8cc", "accentDark": "#2f3a44", "onAccent": "#0f1418",
                 "bgGradient": ["#2a2d31", "#1a1c1f", "#141619"]}}, "#9fb8cc")

_gta("gta5", "GTA V", "В стиле GTA V (Лос-Сантос, 2013): тёмные полупрозрачные меню поверх солнечного заката, белый текст, синее выделение, зелёные «деньги»",
     dict(bg="#101318", card="rgba(0,0,0,.72)", card2="rgba(0,0,0,.55)", line="rgba(255,255,255,.14)", text="#ffffff",
          muted="#b8bec7", acc="#2d6eb5", accfg="#ffffff", link="#7fb3ea",
          body="radial-gradient(circle at 80% 30%,rgba(255,200,120,.55),transparent 35%),linear-gradient(160deg,#f2a65a 0,#d9644a 35%,#6a3a6e 65%,#1b1e3a 100%)",
          side="rgba(0,0,0,.78)", head="#2d6eb5", headfg="#ffffff", h1="#ffffff", btn="#ffffff", btnfg="#000",
          stat="#72cc72", stats="1px 1px 0 #000", h2="#ffffff", player="rgba(0,0,0,.82)", playerb="#2d6eb5",
          meter="linear-gradient(90deg,#2d6eb5,#72cc72)", navon="#ffffff", navonfg="#000", input="rgba(0,0,0,.6)", r=0),
     "§ .card,§ .side,§ .player,§ #lp-bar{backdrop-filter:blur(8px)}\n§ .card h2{text-transform:uppercase;letter-spacing:.06em}\n§ .pagehead h1{font-size:44px}\n",
     {"radius": 0, "bevel": False, "lcdTitles": False, "uppercase": True,
      "colors": {"bg": "#101318", "nav": "#d9000000", "card": "#b8000000", "card2": "#99141820", "stroke": "#33ffffff", "text": "#ffffff",
                 "dim": "#b8bec7", "accent": "#2d6eb5", "accentDark": "#1f4c7e", "onAccent": "#ffffff",
                 "bgGradient": ["#f2a65a", "#d9644a", "#6a3a6e", "#1b1e3a"]}}, "#2d6eb5")

_gta("gta6", "GTA VI", "В стиле GTA VI (современный Вайс-Сити): сочный закат — розовый, оранжевый и фиолетовый, глянец, современные формы",
     dict(bg="#1a0c2e", card="rgba(26,10,46,.72)", card2="rgba(18,6,34,.8)", line="rgba(255,120,170,.4)", text="#fff4f8",
          muted="#e0b8d6", acc="#ff4f8b", accfg="#ffffff", link="#ffb36b",
          body="radial-gradient(circle at 70% 75%,#ffd27a 0,#ff9a4a 6%,transparent 16%),linear-gradient(170deg,#ff9a4a 0,#ff4f8b 30%,#a23cff 60%,#1a0c2e 100%)",
          side="rgba(20,6,36,.85)", head="linear-gradient(90deg,#ff9a4a,#ff4f8b,#a23cff)", headfg="#ffffff",
          h1="#ffffff", h1s="0 4px 24px rgba(160,40,120,.6)", title='"Montserrat","Segoe UI Black","Arial Black",sans-serif',
          btn="linear-gradient(90deg,#ff9a4a,#ff4f8b)", btnfg="#ffffff", stat="#ffd27a", stats="0 0 12px rgba(255,160,90,.6)",
          h2="#ffb36b", player="rgba(20,6,36,.88)", playerb="#ff4f8b", meter="linear-gradient(90deg,#ff9a4a,#ff4f8b,#a23cff)",
          navon="linear-gradient(90deg,#ff4f8b,#a23cff)", navonfg="#ffffff", input="rgba(10,2,20,.7)", nps="none", r=10, rc=18, rb=999),
     "§ .card,§ .side,§ .player,§ #lp-bar{backdrop-filter:blur(12px) saturate(1.3)}\n§ .pagehead h1{font-size:44px;font-weight:900;text-transform:uppercase}\n",
     {"radius": 1.2, "bevel": False, "lcdTitles": False,
      "colors": {"bg": "#1a0c2e", "nav": "#e6140624", "card": "#b81a0a2e", "card2": "#cc2a1046", "stroke": "#66ff78aa", "text": "#fff4f8",
                 "dim": "#e0b8d6", "accent": "#ff4f8b", "accentDark": "#5a1a6e", "onAccent": "#ffffff",
                 "bgGradient": ["#ff9a4a", "#ff4f8b", "#a23cff", "#1a0c2e"]}}, "#ff4f8b")

# ------------------------------------------------------------------------ порядок в списке: скины одного стиля рядом
ORDER = [
    "default",
    # плееры
    "winamp", "aimp", "jetaudio",
    # операционные системы
    "winxp", "vista", "apple",
    # тренды дизайна
    "glass", "neumorph", "neobrutal", "y2k",
    # неон и ретрофутуризм
    "neon", "synthwave", "cyber", "matrix",
    # кино и мультфильмы
    "bttf", "bikini",
    # серия GTA — по году выхода
    "gta3", "vicecity", "sanandreas", "gta4", "gta5", "gta6",
    # индустрия и музыка
    "rust", "rock",
    # природа и времена года
    "space", "spring", "summer", "autumn", "winter",
    # цвет
    "pink",
]


def order_of(sid):
    return (ORDER.index(sid) + 1) * 10 if sid in ORDER else 9999


def web_css(id_, name, vars_, extra):
    v = ";".join(f"{k}:{val}" for k, val in vars_.items())
    return (f"/* {name}: оформление веб-панели (интерфейс не меняется). Сгенерировано gen_skins.py */\n"
            f':root[data-skin="{id_}"][data-theme]{{{v}}}\n' + BASE + extra)


for id_, name, desc, wv, wx, mob, preview in SKINS:
    d = os.path.join(PKG, "skins", id_)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "skin.css"), "w", encoding="utf-8") as f:
        f.write(web_css(id_, name, wv, wx))
    with open(os.path.join(d, "skin.json"), "w", encoding="utf-8") as f:
        json.dump({"name": name, "description": desc, "order": order_of(id_), "files": ["skin.css"]}, f, ensure_ascii=False, indent=2)
    for rel, content in ASSETS.get(id_, {}).items():
        ap = os.path.join(d, rel)
        os.makedirs(os.path.dirname(ap), exist_ok=True)
        with open(ap, "w", encoding="utf-8") as f:
            f.write(content)
    md = os.path.join(PKG, "mobile_skins", id_)
    os.makedirs(md, exist_ok=True)
    theme = dict(mob)
    cols = dict(theme.pop("colors"))
    theme["colors"] = cols
    with open(os.path.join(md, "skin.json"), "w", encoding="utf-8") as f:
        json.dump({"name": name, "description": desc, "preview": preview, "order": order_of(id_), "theme": theme},
                  f, ensure_ascii=False, indent=2)
    print("ok", id_)


# скины, написанные вручную (default, winamp): только проставить порядок
for sid in ("default", "winamp"):
    for sub in ("skins", "mobile_skins"):
        fp = os.path.join(PKG, sub, sid, "skin.json")
        if os.path.isfile(fp):
            with open(fp, encoding="utf-8") as f:
                j = json.load(f)
            j["order"] = order_of(sid)
            with open(fp, "w", encoding="utf-8") as f:
                json.dump(j, f, ensure_ascii=False, indent=2)
