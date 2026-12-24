"""Проверка токенов площадок: протух / отозван — показываем это везде.

Раньше «вход OK» запоминался один раз при запуске сервера: если токен потом переставал работать, значок
оставался зелёным, а треки просто не играли. Теперь фоновый поток раз в CHECK_EVERY секунд заново проверяет
вход каждой включённой площадки с токеном (Яндекс Музыка, Звук, КИОН — токен; Deezer — ARL).

Для Deezer предупреждение появляется только после двух гостевых ответов подряд у каждого аккаунта.
Сетевые ошибки и неполные ответы не подтверждают отказ во входе.

Где видно
  * главная веб-панели: карточка площадки — «вход не удался» (подсказка — что делать);
  * все страницы веб-панели: красный баннер сверху;
  * приложение: уведомление (SSE-событие «auth» и поле auth в hello / /app/v1/info).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, List

log = logging.getLogger("dlna_emu.auth_watch")

CHECK_EVERY = 30 * 60        # обычная проверка
RETRY_AFTER = 3 * 60         # после неудачи — перепроверка раньше (вторая неудача подряд = сбой)
FIRST_DELAY = 60             # первая проверка после запуска (сеть роутера успевает подняться)

# площадка → (название, что за ключ, где поменять в настройках)
SITES = {
    "deezer": ("Deezer", "ARL", "Настройки → Deezer"),
    "yandex": ("Яндекс Музыка", "токен", "Настройки → Яндекс Музыка"),
    "zvuk": ("Звук", "токен", "Настройки → Звук"),
    "kion": ("КИОН", "токен", "Настройки → КИОН"),
}

_lock = threading.Lock()
_status: Dict[str, dict] = {}       # site → {state: ok|fail|unknown, fails, checked, error}
_thread = None
_wake = threading.Event()           # внеочередная проверка (сменили токен, открыли страницу при сбое)
_version = 0                        # растёт при каждой смене набора сбоев (SSE шлёт событие)


def _W():
    from . import webui
    return webui


def _has_key(site: str, cl) -> bool:
    """Площадка включена и ключ задан (иначе проверять нечего)."""
    if cl is None:
        return False
    key = getattr(cl, "arl", None) if site == "deezer" else getattr(cl, "token", None)
    return bool((key or "").strip()) if isinstance(key, str) else bool(key)


def _probe(site: str, cl) -> bool:
    """True — вход работает. Повторный login() заодно обновляет служебные ключи (license_token Deezer и т.п.)."""
    try:
        ok = bool(cl.login())
    except Exception as e:   # noqa: BLE001
        log.info("проверка входа %s: %s", site, e)
        ok = False
    if site == "deezer":
        ok = ok and bool(getattr(cl, "_api_token", None))
    return ok


def _deezer_clients():
    pool = _W()._STATE.get("deezer")
    return [c for c in getattr(pool, "clients", [pool]) if _has_key("deezer", c)]


def _sync_deezer():
    """Читаем итоги всех путей входа. Отрисовка страницы не обращается к Deezer."""
    global _version
    with _lock:
        reports = [c.login_status for c in _deezer_clients() if hasattr(c, "login_status")]
        prev = _status.get("deezer", {}).get("state")
        state, error, fails = "unknown", "", 0
        if any(outcome == "ok" for outcome, _, _ in reports):
            state = "ok"
        elif reports and all(n >= 2 for _, n, _ in reports):
            state, fails = "fail", 2
            error = "Deezer повторно вернул гостевой профиль. Проверьте ARL в настройках Deezer."
        elif any(n == 1 or outcome == "unverified" for outcome, n, _ in reports):
            fails = 1
        if (prev == "fail") != (state == "fail"):
            _version += 1
        if reports:
            _status["deezer"] = dict(state=state, fails=fails, error=error,
                                     checked=max(t for _, _, t in reports))
        else:
            _status.pop("deezer", None)
        return state


def check_now(sites=None) -> None:
    """Проверить сейчас (все площадки с ключом или только указанные)."""
    global _version
    W = _W()
    changed = False
    for site in (sites or SITES):
        if site == "deezer":
            for client in _deezer_clients():
                _probe(site, client)
            _sync_deezer()
            continue
        cl = W._STATE.get(site)
        if not _has_key(site, cl):
            with _lock:
                if _status.pop(site, None) is not None:
                    changed = True
            continue
        ok = _probe(site, cl)
        inconclusive = site == "zvuk" and not ok and getattr(cl, "_account_ok", None) is None
        with _lock:
            st = _status.setdefault(site, {"state": "unknown", "fails": 0, "checked": 0, "error": ""})
            prev = st["state"]
            st["checked"] = time.time()
            if inconclusive:
                st.update(state="unknown", fails=0, error="")
            elif ok:
                st.update(state="ok", fails=0, error="")
            else:
                st["fails"] += 1
                if st["fails"] >= 2:
                    title, key, where = SITES[site]
                    st.update(state="fail", error=f"{key} не принят — просрочен или отозван. Обновите: {where}.")
            if st["state"] != prev and "fail" in (st["state"], prev):
                changed = True
        if not ok and not inconclusive:
            log.warning("вход %s не удался (подряд: %s)", site, _status[site]["fails"])
    if changed:
        with _lock:
            _version += 1


def _loop() -> None:
    _wake.wait(FIRST_DELAY)
    _wake.clear()
    while True:
        try:
            check_now()
        except Exception:   # noqa: BLE001
            log.exception("auth_watch")
        with _lock:
            pending = any(s["fails"] for s in _status.values())    # пока есть сбой — проверяем часто
        _wake.wait(RETRY_AFTER if pending else CHECK_EVERY)
        _wake.clear()


def ensure_started() -> None:
    global _thread
    with _lock:
        if _thread is not None:
            return
        _thread = threading.Thread(target=_loop, name="auth-watch", daemon=True)
        _thread.start()


def poke(min_age: float = 30.0) -> None:
    """Перепроверить сбойные площадки сейчас (не блокирует; не чаще раза в min_age секунд)."""
    _sync_deezer()
    now = time.time()
    with _lock:
        stale = any(s["fails"] and now - s["checked"] >= min_age for s in _status.values())
    if stale:
        _wake.set()


def state(site: str) -> str:
    """ok | fail | unknown (не проверялась или ключа нет)."""
    ensure_started()
    if site == "deezer":
        return _sync_deezer()
    with _lock:
        return (_status.get(site) or {}).get("state", "unknown")


def problems() -> List[dict]:
    """[{site, title, error}] — площадки, где вход не удался."""
    ensure_started()
    _sync_deezer()
    with _lock:
        return [{"site": s, "title": SITES[s][0], "error": st["error"]}
                for s, st in _status.items() if st.get("state") == "fail"]


def version() -> int:
    _sync_deezer()
    with _lock:
        return _version


# открытая страница сама убирает плашку (или убирает из неё площадку), когда вход снова заработал
_BANNER_JS = """<script>(function(){
var b=document.querySelector('.auth-banner');if(!b)return;
var tm=setInterval(function(){fetch('/api/auth',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
  var p=j.problems||[];
  if(!p.length){b.remove();clearInterval(tm);return;}
  b.textContent='';
  p.forEach(function(x,i){if(i)b.appendChild(document.createElement('br'));
    var s=document.createElement('b');s.textContent=x.title;
    b.appendChild(document.createTextNode('\\u26a0 '));b.appendChild(s);
    b.appendChild(document.createTextNode(': вход не удался — '+x.error));});
}).catch(function(){});},15000);
})();</script>"""


def banner_html(live=True) -> str:
    """Красный баннер для всех страниц веб-панели (пусто, если всё в порядке)."""
    import html
    if live:
        poke()
    ps = problems()
    if not ps:
        return ""
    rows = "<br>".join(f'⚠ <b>{html.escape(p["title"])}</b>: вход не удался — {html.escape(p["error"])}' for p in ps)
    return f'<div class="flash err auth-banner keep-color" role="alert">{rows}</div>' + (_BANNER_JS if live else '')
