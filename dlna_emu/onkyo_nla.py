"""Навигация по меню NET ресивера Onkyo/Integra командами «сетевого управления» NLAL / NLAI.

Как это работает (по спецификации ISCP и по тому, как делает ioBroker.onkyo2):

  NLT…   ресивер сам присылает при каждой смене списка: номер слоя (глубина), число пунктов, название.
  NLAL zzzz ll xxxx yyyy   «дай пункты xxxx…xxxx+yyyy текущего слоя ll» → ответ NLAX…<XML со ВСЕМИ названиями>
  NLAI ll xxxx ----        «выбери пункт xxxx слоя ll» (БЕЗ номера запроса zzzz).

В отличие от NLSL/NTCDOWN это не зависит от окна в 10 строк и от того, с какого числа ресивер
считает курсор: пункт выбирается по абсолютному номеру, названия берутся из XML целиком.
Если модель NLA не поддерживает (нет ответа NLAX) — вызывающий код откатывается на NLSL-навигацию.
"""
from __future__ import annotations

import html
import logging
import re
import time
from typing import Callable, Dict, List, Optional, Tuple

log = logging.getLogger("dlna_emu.onkyo")


def _nlai(layer: int, index: int) -> str:
    """NLAI<слой:2><номер:4>---- — БЕЗ номера запроса (он только у NLAL). Так шлёт штатное приложение Onkyo:
    «NLAI020001----» = слой 2, пункт 1 (проверено по перехвату TX-RZ30)."""
    return "NLAI%02X%04X----" % (layer, index)


class NlaUnsupported(Exception):
    """Ресивер не отвечает на NLAL (нет NLAX) — модель/прошивка без сетевого управления списками."""


class NlaError(Exception):
    """Навигация не удалась (пункт не найден, список не открылся и т. п.)."""


_ITEM_RE = re.compile(r"<item\b([^>]*?)/?>", re.I | re.S)
_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')


def parse_nlax(msg: str) -> Optional[dict]:
    """NLAX<zzzz><S|E><u><rr><xml> → {seq, ok, ui, items:[{title,icon,url}], error}."""
    if not msg.startswith("NLAX") or len(msg) < 12:
        return None
    try:
        seq = int(msg[4:8], 16)
    except ValueError:
        seq = -1
    ok = msg[8] != "E"
    xml = msg[12:]
    res = {"seq": seq, "ok": ok, "ui": msg[9], "items": [], "error": ""}
    if not ok:
        m = re.search(r'message\s*=\s*"([^"]*)"', xml)
        c = re.search(r'code\s*=\s*"([^"]*)"', xml)
        res["error"] = html.unescape(((c.group(1) + " ") if c else "") + (m.group(1) if m else xml[:80]))
        return res
    for m in _ITEM_RE.finditer(xml):
        at = {k.lower(): html.unescape(v) for k, v in _ATTR_RE.findall(m.group(1))}
        res["items"].append({"title": at.get("title", ""), "icon": (at.get("iconid") or "").upper(),
                             "url": at.get("url", "")})
    return res


def _nt(s: str) -> str:
    # с включённым транслитом ресивер показывает латиницу — сравниваем обе стороны в транслите
    from .translit import translit as translit_always   # только если транслит включён
    return "".join(ch for ch in translit_always(s or "").casefold() if ch.isalnum())


def pick_item(items: Dict[int, str], want: str, hint: Optional[int]) -> Optional[int]:
    """Номер пункта по названию: точное совпадение → по вхождению; при нескольких — ближайший к hint."""
    w = _nt(want)
    if not w:
        return None

    def closest(cands: List[int]) -> int:
        if hint is None:
            return min(cands)
        return min(cands, key=lambda i: (abs(i - hint), i))

    exact = [i for i, t in items.items() if _nt(t) == w]
    if exact:
        return closest(exact)
    part = [i for i, t in items.items() if len(_nt(t)) >= 3 and (_nt(t) in w or w in _nt(t))]
    if part:
        return closest(part)
    return None


class NlaNavigator:
    """Одна сессия навигации. Все обращения к сокету — через mgr._raw_quiet (с переподключением)."""

    CHUNK = 48           # сколько пунктов просим за один NLAL
    WINDOW = 24          # окно вокруг подсказки (индекса из каталога)

    def __init__(self, mgr, nlt_info: Callable, deadline: float = 90.0):
        self.m = mgr
        self._nlt_info = nlt_info
        self.seq = 0
        self.t_end = time.time() + deadline
        self.answered = False          # хоть раз получили NLAX → NLA поддерживается
        self.nlt_seen: Optional[dict] = None   # последнее NLT из ЛЮБОГО ответа (оно часто приходит прямо на выбор)

    # ---------------------------------------------------------------- низкий уровень
    def step(self, cmd: str, wait: float = 2.5, quiet: float = 0.35, until: Optional[Callable] = None) -> List[str]:
        if time.time() > self.t_end:
            raise NlaError("превышено время навигации")
        chk = getattr(self.m, "_nav_abort_check", None)
        if chk:
            chk()                      # фоновая синхронизация прервана (▶ или другая папка) — бросает исключение
        # until — вернуться сразу, как пришёл нужный ответ (а не ждать «тишины» quiet): так делает и штатное
        # приложение Onkyo — NLAI → NLT нового списка приходит через ~0,1–0,25 с
        rs = self.m._raw_quiet(cmd, wait=wait, quiet=quiet, until=until)
        log.info("eISCP %s -> %s", cmd, [r[:90] for r in rs[:10]])
        n = self._nlt_info(rs)
        if n:
            self.nlt_seen = n
        return rs

    def _next(self) -> int:
        self.seq = (self.seq + 1) & 0xFFFF or 1
        return self.seq

    def list_info(self) -> Optional[dict]:
        """Узнать текущий слой/число пунктов/название, если ресивер молчит (нет свежего NLT)."""
        for q in ("NLTQSTN", "NLSQSTN"):
            nlt = self._nlt_info(self.step(q, wait=1.5, quiet=0.3))
            if nlt:
                return nlt
        return None

    def wait_list(self, pred: Callable[[dict], bool], timeout: float = 15.0) -> Optional[dict]:
        """Ждать NLT, удовлетворяющий pred (ресивер показывает «Connecting…», пока сервер отвечает).
        Сначала смотрим уже полученное (NLT обычно приходит сразу в ответ на выбор пункта)."""
        t0 = time.time()
        nudges = 0
        while True:
            if self.nlt_seen and pred(self.nlt_seen):
                return self.nlt_seen
            el = time.time() - t0
            if el >= timeout:
                return None
            if el > 3.5 * (nudges + 1) and nudges < 3:
                nudges += 1
                self.list_info()          # переспросить: NLT мог потеряться
                continue
            self.step("", wait=0.9, quiet=0.25)

    # ---------------------------------------------------------------- списки
    def fetch(self, layer: int, start: int, count: int) -> List[dict]:
        """NLAL → пункты [start, start+count) слоя layer (получаем столько, сколько отдал ресивер)."""
        last_err = ""
        cnt = max(1, count)
        for attempt in range(3):
            seq = self._next()
            # пока NLA ни разу не ответил — не ждём долго: так быстро понимаем, что модель его не умеет
            rs = self.step("NLAL%04X%02X%04X%04X" % (seq, layer, start, cnt),
                           wait=(3.5 if self.answered else 2.2), quiet=0.3)
            for r in rs:
                p = parse_nlax(r)
                if p is None:
                    continue
                self.answered = True
                if p["ok"]:
                    return p["items"]
                last_err = p["error"]
            if not any(r.startswith("NLAX") for r in rs):
                if not self.answered:
                    if layer < 2:
                        # штатное приложение Onkyo (перехват TX-RZ30) НИКОГДА не шлёт NLAL для слоёв 0–1 (корень NET и
                        # список серверов) — там ресивер молчит. Это не значит, что модель не умеет NLA.
                        raise NlaError(f"NLAL слой {layer}: ресивер не отвечает на слоях 0–1 (так и должно быть)")
                    raise NlaUnsupported("нет ответа NLAX на NLAL")
                time.sleep(0.5)
                continue
            # ошибка от ресивера: часто «слишком много пунктов» → просим меньше
            cnt = max(1, cnt // 2)
        raise NlaError(f"NLAL слой {layer}: {last_err or 'нет ответа'}")

    def titles(self, layer: int, total: int, lo: int, hi: int) -> Dict[int, str]:
        """{номер: название} для диапазона [lo, hi) — с учётом того, что ресивер может вернуть меньше."""
        out: Dict[int, str] = {}
        pos = max(0, lo)
        hi = min(hi, total) if total else hi
        while pos < hi:
            want_n = min(self.CHUNK, hi - pos)
            got = self.fetch(layer, pos, want_n)
            if not got:
                break
            for k, it in enumerate(got):
                out[pos + k] = it["title"]
            pos += len(got)
            if not total and len(got) < want_n:      # длина списка неизвестна: короткий ответ = конец
                break
        return out

    def find(self, layer: int, total: int, title: str, hint: Optional[int], what: str) -> Tuple[int, str]:
        """Номер нужного пункта в списке слоя layer (сначала окно вокруг hint, потом весь список)."""
        known: Dict[int, str] = {}
        if hint is not None and 0 <= hint < max(total, hint + 1):
            lo = max(0, hint - self.WINDOW // 2)
            known.update(self.titles(layer, total, lo, lo + self.WINDOW))
            idx = pick_item(known, title, hint)
            if idx is not None and _nt(known[idx]) == _nt(title):
                return idx, known[idx]
        known.update(self.titles(layer, total, 0, total or 0xFFFF))
        idx = pick_item(known, title, hint)
        if idx is None:
            if hint is not None and hint in known:
                log.warning("%s «%s» не найден по названию — беру номер %s из каталога (%r)",
                            what, title, hint, known[hint])
                return hint, known[hint]
            sample = [known[i] for i in sorted(known)[:12]]
            raise NlaError(f"{what} «{title}» не найден в списке ресивера: {sample}")
        return idx, known[idx]

    def _layer_pred(self, layer: int) -> Callable[[List[str]], bool]:
        def pred(rs: List[str]) -> bool:
            n = self._nlt_info(rs)
            return bool(n and n["layer"] == layer and n["total"] > 0)
        return pred

    def select(self, layer: int, index: int, until_layer: Optional[int] = None) -> None:
        self.nlt_seen = None
        seq = self._next()
        if until_layer is None:
            self.step(_nlai(layer, index), wait=2.0, quiet=0.3)
        else:
            self.step(_nlai(layer, index), wait=6.0, quiet=0.3,
                      until=self._layer_pred(until_layer))

    def enter(self, layer: int, total: int, title: str, hint: Optional[int], what: str) -> dict:
        """Открыть папку и дождаться нового списка (слой+1). → его NLT.

        Быстрый путь (как в штатном приложении Onkyo): номер папки среди соседей известен из нашего же каталога —
        шлём NLAI сразу, без NLAL-перебора, а правильность проверяем по названию в NLT, которое ресивер присылает
        в ответ на выбор. Список читаем (NLAL) только если название не сошлось."""
        if hint is not None and hint >= 0 and (not total or hint < total) and title:
            self.select(layer, hint, until_layer=layer + 1)
            nlt = self.wait_list(lambda n: n["layer"] == layer + 1 and n["total"] > 0, timeout=20.0)
            if not nlt:
                raise NlaError(f"{what} «{title}» не открылся (ресивер остался на слое {layer})")
            got = nlt.get("title") or ""
            if not got or _same(title, got):
                log.info("%s «%s» → пункт %d слоя %d (по номеру из каталога, без перебора)", what, title, hint, layer)
                return nlt
            log.warning("%s: по номеру %d открылась «%s», а нужна «%s» — возвращаюсь и ищу по списку",
                        what, hint, got, title)
            self.nlt_seen = None
            self.step("NTCRETURN", wait=3.0, quiet=0.3, until=self._layer_pred(layer))
            self.wait_list(lambda n: n["layer"] == layer and n["total"] > 0, timeout=6.0)
        idx, real = self.find(layer, total, title, hint, what)
        log.info("%s «%s» → пункт %d («%s») слоя %d", what, title, idx, real, layer)
        self.select(layer, idx, until_layer=layer + 1)
        nlt = self.wait_list(lambda n: n["layer"] == layer + 1 and n["total"] > 0, timeout=20.0)
        if not nlt:
            raise NlaError(f"{what} «{title}» не открылся (ресивер остался на слое {layer})")
        want, got = _nt(real), _nt(nlt.get("title") or "")
        if want and got and want not in got and got not in want and len(want) > 3:
            log.warning("%s: ждали заголовок «%s», ресивер показал «%s»", what, real, nlt.get("title"))
        return nlt


def _same(a: str, b: str) -> bool:
    x, y = _nt(a), _nt(b)
    return bool(x and y and (x == y or (len(x) > 3 and (x in y or y in x))))


def _set_pos(mgr, trail: List[dict], layer_root: Optional[int]) -> None:
    """Запомнить, в какой папке ресивер стоит сейчас (дальше путь строится от этого места, а не от корня)."""
    try:
        mgr._rx_pos = {"ts": time.time(), "host": mgr.active.host if mgr.active else "", "layer_root": layer_root,
                       "base": None, "trail": [{"title": n.get("title"), "index": n.get("index")} for n in trail]}
    except Exception:           # noqa: BLE001
        pass


def _try_resume(nav: "NlaNavigator", mgr, trail: List[dict]) -> Optional[Tuple[int, int, int, int]]:
    """Ресивер уже стоит в какой-то папке нашего сервера? → (слой, пунктов, сколько папок пути уже открыто, слой корня
    сервера). Поднимаемся «Назад» ровно на нужное число уровней; положение сверяем с самим ресивером (NLT)."""
    pos = getattr(mgr, "_rx_pos", None)
    host = mgr.active.host if mgr.active else ""
    if not pos or pos.get("host") != host or time.time() - pos.get("ts", 0) > 900:
        return None
    cur, lroot = pos.get("trail") or [], pos.get("layer_root")
    if lroot is None:
        return None
    nlt = None
    for _ in range(3):
        nlt = nav.list_info()
        if not nlt:
            return None
        if nlt.get("ui") == "2":                       # экран плеера — вернуться к списку папки
            nav.step("NTCRETURN", 1.5, 0.4)
            nlt = None
            continue
        break
    if not nlt:
        return None
    depth = nlt["layer"] - lroot
    if depth < 0 or depth > len(cur):
        return None
    if depth > 0 and not _same(cur[depth - 1].get("title") or "", nlt.get("title") or ""):
        return None                                    # стоим не там, где помним
    k = 0
    while k < min(depth, len(trail)) and _same(cur[k].get("title") or "", trail[k].get("title") or "") \
            and (cur[k].get("index") in (None, trail[k].get("index")) or trail[k].get("index") is None):
        k += 1
    if depth > k:
        for _ in range(depth - k):
            nav.nlt_seen = None
            nav.step("NTCRETURN", 1.5, 0.4)
        nlt = nav.list_info()
        if not nlt or nlt["layer"] != lroot + k:
            return None
        if k > 0 and not _same(cur[k - 1].get("title") or "", nlt.get("title") or ""):
            return None
    if not nlt.get("total"):
        return None
    _set_pos(mgr, cur[:k], lroot)
    log.info("NLA: ресивер уже в «%s» (глубина %d) — общий путь %d из %d папок", nlt.get("title"), depth, k, len(trail))
    return nlt["layer"], nlt["total"], k, lroot


def navigate(mgr, trail: List[dict], track: Optional[dict], server_hint: str, nlt_info: Callable,
             use_resume: bool = True) -> dict:
    """NET → Music Server → сервер → папки trail → трек (track=None — только дойти до папки: «синхронизация»).
    Если ресивер уже стоит в папке этого сервера — идём от неё (N раз «назад», затем вниз), а не с корня.
    Возвращает {"ok": True, "info": [ответы], "resumed": bool} либо бросает NlaUnsupported / NlaError."""
    nav = NlaNavigator(mgr, nlt_info)
    mgr._last_resumed = False
    start = _try_resume(nav, mgr, trail) if use_resume else None
    if start:
        layer, total, k0, layer_root = start
        mgr._last_resumed = True
    else:
        k0 = 0
        mgr._rx_pos = None
        layer, total, layer_root = _from_root(nav, mgr, server_hint, nlt_info)
        _set_pos(mgr, [], layer_root)

    # 3) папки пути (при продолжении от текущего места — только недостающие)
    for i in range(k0, len(trail)):
        node = trail[i]
        nlt = nav.enter(layer, total, node.get("title") or "", node.get("index"), "папка")
        layer, total = nlt["layer"], nlt["total"]
        _set_pos(mgr, trail[:i + 1], layer_root)
    if not track:
        return {"ok": True, "info": [], "item": "", "resumed": bool(start)}

    # 4) трек
    idx, real = None, ""
    thint = track.get("index")
    if thint is not None and thint >= 0 and (not total or thint < total) and track.get("title"):
        one = nav.fetch(layer, thint, 1)          # один пункт вместо перебора окна/всего списка
        if one and _same(track.get("title") or "", one[0]["title"]):
            idx, real = thint, one[0]["title"]
    if idx is None:
        idx, real = nav.find(layer, total, track.get("title") or "", thint, "трек")
    log.info("трек «%s» → пункт %d («%s») слоя %d", track.get("title"), idx, real, layer)
    seq = nav._next()
    info = nav.step(_nlai(layer, idx), wait=2.5, quiet=0.4)
    return {"ok": True, "info": info, "item": real, "resumed": bool(start)}


def _from_root(nav: "NlaNavigator", mgr, server_hint: str, nlt_info: Callable) -> Tuple[int, int, int]:
    """Путь с корня: питание → NET → Music Server → сервер. → (слой, пунктов, слой корня сервера).

    Слои 0–1 (корень NET и список серверов) короткие и приходят строками NLSU в самом ответе ресивера; штатное
    приложение Onkyo на них NLAL не шлёт (ресивер на NLAL там не отвечает), а выбирает NLSL по номеру строки.
    NLA (NLAL/NLAI) работает с содержимого сервера — слой 2 и глубже."""
    from .onkyo import _best_line, _nls_lines

    nav.step("PWR01", 1.5, 0.4)
    c = getattr(mgr, "_client", None)
    inp = ((c.state.input if c else "") or "").upper()
    rs_in = nav.step("SLI27" if inp == "27" else "SLI2B", 2.5)
    rs_top = nav.step("NTCTOP", 1.5, 0.3)
    top = _nls_lines(rs_top) or _nls_lines(rs_in)
    nlt = nlt_info(rs_top) or nlt_info(rs_in)
    for _ in range(6):                       # ресивер глубоко в каком-то списке/плеере — поднимаемся «Назад»
        if top and (_best_line(top, "Music Server") or (nlt and nlt.get("layer") == 0)):
            break
        rs = nav.step("NTCRETURN", 1.5, 0.3)
        top = _nls_lines(rs) or top
        nlt = nlt_info(rs) or nlt
        if not _nls_lines(rs) and not nlt_info(rs):
            break

    # 1) корень NET → Music Server
    nav.nlt_seen = None
    hit = _best_line(top, "Music Server") if top else None
    rs = nav.step(f"NLSL{hit[0]}", 3.0, 0.4, until=nav._layer_pred(1)) if hit else \
        nav.step("NSV000", 3.0, 0.4, until=nav._layer_pred(1))
    lines = _nls_lines(rs)
    nlt = nav.wait_list(lambda n: n["layer"] == 1 and n["total"] > 0, timeout=15.0)
    if not nlt:
        raise NlaError("Music Server не открылся")
    lines = lines or _nls_lines(nav.step("", 0.6, 0.2))

    # 2) сам сервер (DLNA-emu)
    hit = (_best_line(lines, server_hint) or _best_line(lines, "DLNA")) if lines else None
    if hit is None:
        if lines and nlt["total"] <= len(lines):
            hit = lines[0]
        else:
            raise NlaError(f"сервер «{server_hint}» не найден в Music Server: {[l[1] for l in lines][:10]}")
    log.info("сервер «%s» → строка %s", hit[1], hit[0])
    nav.nlt_seen = None
    nav.step(f"NLSL{hit[0]}", 3.0, 0.4,
             until=lambda rs: bool((n := nlt_info(rs)) and n["layer"] >= 2 and n["total"] > 0))
    nlt = nav.wait_list(lambda n: n["layer"] >= 2 and n["total"] > 0, timeout=25.0)
    if not nlt:
        raise NlaError("сервер не открылся (DLNA-emu не ответил ресиверу?)")
    return nlt["layer"], nlt["total"], nlt["layer"]
