"""Навигация по меню NET ресивера Onkyo/Integra командами «сетевого управления» NLAL / NLAI.

Как это работает (по спецификации ISCP и по тому, как делает ioBroker.onkyo2):

  NLT…   ресивер сам присылает при каждой смене списка: номер слоя (глубина), число пунктов, название.
  NLAL zzzz ll xxxx yyyy   «дай пункты xxxx…xxxx+yyyy текущего слоя ll» → ответ NLAX…<XML со ВСЕМИ названиями>
  NLAI zzzz ll xxxx ----   «выбери пункт xxxx слоя ll».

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
    def step(self, cmd: str, wait: float = 2.5, quiet: float = 0.35) -> List[str]:
        if time.time() > self.t_end:
            raise NlaError("превышено время навигации")
        rs = self.m._raw_quiet(cmd, wait=wait, quiet=quiet)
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
                    # ресивер отвечает на всё остальное, а на NLAL молчит — модель NLA не умеет (TX-RZ30 именно так)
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

    def select(self, layer: int, index: int) -> None:
        self.nlt_seen = None
        seq = self._next()
        self.step("NLAI%04X%02X%04X----" % (seq, layer, index), wait=2.0, quiet=0.3)

    def enter(self, layer: int, total: int, title: str, hint: Optional[int], what: str) -> dict:
        """Найти пункт по названию, выбрать его и дождаться нового списка (слой+1). → его NLT."""
        idx, real = self.find(layer, total, title, hint, what)
        log.info("%s «%s» → пункт %d («%s») слоя %d", what, title, idx, real, layer)
        self.select(layer, idx)
        nlt = self.wait_list(lambda n: n["layer"] == layer + 1 and n["total"] > 0, timeout=20.0)
        if not nlt:
            raise NlaError(f"{what} «{title}» не открылся (ресивер остался на слое {layer})")
        want, got = _nt(real), _nt(nlt.get("title") or "")
        if want and got and want not in got and got not in want and len(want) > 3:
            log.warning("%s: ждали заголовок «%s», ресивер показал «%s»", what, real, nlt.get("title"))
        return nlt


def navigate(mgr, trail: List[dict], track: dict, server_hint: str, nlt_info: Callable) -> dict:
    """NET → Music Server → сервер → папки trail → трек. Возвращает {"ok": True, "info": [ответы]}
    либо бросает NlaUnsupported / NlaError."""
    nav = NlaNavigator(mgr, nlt_info)
    nav.step("PWR01", 1.5, 0.4)
    rs_in = nav.step("SLI2B", 2.5)
    nav.step("NTCTOP", 1.5, 0.3)
    nlt = nlt_info(rs_in)           # без лишнего NLTQSTN: верхний слой NET — всегда 0
    if not nlt or nlt.get("layer") != 0:
        # NTCTOP уже выполнен; верхний слой NET — 0. Если ресивер не подтвердил — всё равно пробуем
        nlt = {"layer": 0, "total": 0, "cursor": 0, "title": "NET"}

    # 1) корень NET → Music Server
    layer, total = 0, nlt.get("total") or 0
    top = nav.titles(0, total, 0, total or 24)
    if not top:
        raise NlaError("верхний список NET пуст")
    idx = pick_item(top, "Music Server", None)
    if idx is None:
        log.info("в корне NET нет «Music Server» (%s) — NSV000", list(top.values())[:12])
        nav.nlt_seen = None
        nav.step("NSV000", 2.5)
        nlt = nav.wait_list(lambda n: n["layer"] >= 1 and n["total"] > 0, timeout=15.0)
        if not nlt:
            raise NlaError("Music Server не открылся")
    else:
        nav.select(0, idx)
        nlt = nav.wait_list(lambda n: n["layer"] == 1 and n["total"] > 0, timeout=15.0)
        if not nlt:
            raise NlaError("Music Server не открылся")
    layer, total = nlt["layer"], nlt["total"]

    # 2) сам сервер (DLNA-emu)
    servers = nav.titles(layer, total, 0, total)
    if not servers:
        raise NlaError("в Music Server нет ни одного сервера")
    sidx = pick_item(servers, server_hint, None)
    if sidx is None:
        sidx = pick_item(servers, "DLNA", None)
    if sidx is None:
        raise NlaError(f"сервер «{server_hint}» не найден в Music Server: {list(servers.values())[:10]}")
    log.info("сервер «%s» → пункт %d", servers[sidx], sidx)
    nav.select(layer, sidx)
    nlt = nav.wait_list(lambda n: n["layer"] == layer + 1 and n["total"] > 0, timeout=25.0)
    if not nlt:
        raise NlaError("сервер не открылся (DLNA-emu не ответил ресиверу?)")
    layer, total = nlt["layer"], nlt["total"]

    # 3) папки пути
    for node in trail:
        nlt = nav.enter(layer, total, node.get("title") or "", node.get("index"), "папка")
        layer, total = nlt["layer"], nlt["total"]

    # 4) трек
    idx, real = nav.find(layer, total, track.get("title") or "", track.get("index"), "трек")
    log.info("трек «%s» → пункт %d («%s») слоя %d", track.get("title"), idx, real, layer)
    seq = nav._next()
    info = nav.step("NLAI%04X%02X%04X----" % (seq, layer, idx), wait=2.5, quiet=0.4)
    return {"ok": True, "info": info, "item": real}
