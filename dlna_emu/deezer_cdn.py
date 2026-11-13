"""Учёт «здоровья» CDN-хостов Deezer.

Deezer в ответе ``media.deezer.com/v1/get_url`` отдаёт несколько источников
(разные CDN-хосты). Если с хоста поток часто рвётся / подвисает, хост
временно блокируется: следующие треки берутся с другого источника, а
заблокированный хост используется только как последний шанс (если других нет).

Состояние общее для всех аккаунтов Deezer (CDN от аккаунта не зависит),
поэтому это модульный синглтон: ``get_cdn_health()``.
Блокировки переживают перезапуск (JSON-файл рядом с config.yaml).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from typing import Deque, Dict, List, Optional
from urllib.parse import urlparse

log = logging.getLogger("dlna_emu.deezer.cdn")

DEFAULT_BLOCK_DAYS = 3.0
DEFAULT_FAIL_THRESHOLD = 3       # столько обрывов...
DEFAULT_FAIL_WINDOW_MIN = 10     # ...за столько минут = «частые»
DEFAULT_STALL_SEC = 0.5          # пауза в данных от CDN дольше этого = «подвисание» (0 = не следить)


# Вес одного подвисания в «обрывах»: 3 подвисания ≈ 1 обрыв
STALL_WEIGHT = 1.0 / 3.0


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


class CdnHealth:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.block_days: float = DEFAULT_BLOCK_DAYS
        self.fail_threshold: int = DEFAULT_FAIL_THRESHOLD
        self.fail_window_sec: float = DEFAULT_FAIL_WINDOW_MIN * 60.0
        self.stall_sec: float = DEFAULT_STALL_SEC
        self._path: Optional[str] = None
        self._blocked: Dict[str, float] = {}               # host -> blocked_until (unix ts)
        self._fails: Dict[str, Deque[tuple]] = {}          # host -> (время, вес) последних обрывов

    # ------------------------------------------------------------ настройка

    def configure(
        self,
        block_days=None,
        fail_threshold=None,
        fail_window_min=None,
        stall_sec=None,
        path: Optional[str] = None,
    ) -> None:
        """Применить настройки (можно вызывать повторно — «на лету» из вебки)."""
        with self._lock:
            if block_days is not None:
                try:
                    self.block_days = max(0.0, float(block_days))
                except (TypeError, ValueError):
                    pass
            if fail_threshold is not None:
                try:
                    self.fail_threshold = max(1, int(fail_threshold))
                except (TypeError, ValueError):
                    pass
            if fail_window_min is not None:
                try:
                    self.fail_window_sec = max(1.0, float(fail_window_min)) * 60.0
                except (TypeError, ValueError):
                    pass
            if stall_sec is not None:
                try:
                    self.stall_sec = max(0.0, float(stall_sec))
                except (TypeError, ValueError):
                    pass
            load = False
            if path and path != self._path:
                self._path = path
                load = True
        if load:
            self._load()

    # ------------------------------------------------------------- состояние

    def is_blocked(self, host: str) -> bool:
        if not host:
            return False
        with self._lock:
            until = self._blocked.get(host)
            if until is None:
                return False
            if until <= time.time():
                self._blocked.pop(host, None)
                self._save_locked()
                log.info("CDN %s: срок блокировки истёк — снова используем", host)
                return False
            return True

    def order(self, urls: List[str]) -> List[str]:
        """Источники: сначала незаблокированные, заблокированные — в самый конец (запас)."""
        good = [u for u in urls if not self.is_blocked(host_of(u))]
        bad = [u for u in urls if self.is_blocked(host_of(u))]
        if bad and not good:
            log.warning("все CDN-источники трека в блоке (%s) — используем как есть",
                        ", ".join(sorted({host_of(u) for u in bad})))
        return good + bad

    def report_failure(self, host: str, reason: str = "", weight: float = 1.0) -> bool:
        """Записать обрыв (weight=1) или подвисание (weight<1, доля обрыва).

        True — если из-за этого хост только что заблокирован.
        """
        if not host:
            return False
        now = time.time()
        with self._lock:
            dq = self._fails.setdefault(host, deque())
            dq.append((now, weight))
            while dq and now - dq[0][0] > self.fail_window_sec:
                dq.popleft()
            score = sum(w for _, w in dq)
            log.warning("CDN %s: %s (%s) — счёт %.1f/%d за %d мин",
                        host, "обрыв" if weight >= 1 else "подвисание", reason or "?",
                        score, self.fail_threshold, int(self.fail_window_sec // 60))
            if self.block_days <= 0:
                return False
            if score >= self.fail_threshold - 1e-9 and (self._blocked.get(host) or 0) <= now:
                self._blocked[host] = now + self.block_days * 86400.0
                dq.clear()
                self._save_locked()
                log.warning("CDN %s: частые обрывы/подвисания — блокируем на %g дн.", host, self.block_days)
                return True
        return False

    def blocked(self) -> List[dict]:
        """Для вебки: [{host, until}] (только действующие)."""
        now = time.time()
        with self._lock:
            return [
                {"host": h, "until": u}
                for h, u in sorted(self._blocked.items())
                if u > now
            ]

    def unblock(self, host: Optional[str] = None) -> None:
        """Снять блокировку хоста (или всех, если host не задан)."""
        with self._lock:
            if host:
                self._blocked.pop(host, None)
                self._fails.pop(host, None)
            else:
                self._blocked.clear()
                self._fails.clear()
            self._save_locked()

    # ------------------------------------------------------------- диск

    def _load(self) -> None:
        path = self._path
        if not path or not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            with self._lock:
                for h, u in (data or {}).items():
                    try:
                        u = float(u)
                    except (TypeError, ValueError):
                        continue
                    if u > now:
                        self._blocked[str(h)] = u
                n = len(self._blocked)
            if n:
                log.info("Deezer CDN: загружено блокировок: %d (%s)", n, path)
        except Exception as e:
            log.debug("cdn load: %s", e)

    def _save_locked(self) -> None:
        path = self._path
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._blocked, f, indent=1)
            os.replace(tmp, path)
        except Exception as e:
            log.debug("cdn save: %s", e)


_HEALTH = CdnHealth()


def get_cdn_health() -> CdnHealth:
    return _HEALTH
