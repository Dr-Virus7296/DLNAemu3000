"""Перекодирование треков «на лету» через ffmpeg — для ресиверов, которые не понимают часть форматов.

Две независимые опции (Настройки → Сервер):

  * «Кодировать в FLAC» — lossless-форматы, отличные от FLAC (ALAC в m4a/mp4, APE, WavPack, WAV, AIFF, DSD,
    TTA, TAK, WMA Lossless, FLAC внутри ogg/m4a/mp4 …) отдаются ресиверу как FLAC;
  * «Кодировать в MP3» — lossy-форматы, отличные от MP3 (OGG Vorbis, Opus, WMA, AAC и AAC в m4a/mp4, Musepack …)
    отдаются как MP3 320 kbps.

Контейнер m4a / mp4 / ogg / wma может нести любой кодек, поэтому по расширению там решать нельзя:
кодек определяется самим ffmpeg (результат кэшируется). Так MP3 внутри m4a считается обычным lossy-треком
(в MP3 он просто переупаковывается без перекодирования), а не «lossless», и наоборот.

К каждой опции можно привязать IP устройств: пусто — для всех ресиверов, иначе только для перечисленных.
Настройки: cfg["server"]["transcode"] = {flac, flac_devices, mp3, mp3_devices, mp3_kbps}, путь к ffmpeg —
cfg["server"]["ffmpeg"] (старый cfg["akniga"]["ffmpeg"] читается как запасной).
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from collections import OrderedDict
from typing import Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("dlna_emu.transcode")

# --- расширения ---------------------------------------------------------------------------------------------
# Формат однозначно lossless / lossy (кодек можно не проверять)
EXT_LOSSLESS = {".ape", ".wv", ".wav", ".aif", ".aiff", ".dsf", ".dff", ".tta", ".tak", ".alac"}
EXT_LOSSY = {".opus", ".mpc", ".aac", ".mp2", ".ac3"}
# Контейнер с любым кодеком — смотрим, что внутри
EXT_PROBE = {".m4a", ".m4b", ".mp4", ".ogg", ".oga", ".wma", ".mka"}
# Если кодек проверить нельзя: в ogg / wma почти всегда lossy; m4a / mp4 без проверки не трогаем
EXT_GUESS = {".ogg": "lossy", ".oga": "lossy", ".wma": "lossy"}
# Уже то, что нужно
EXT_FLAC = {".flac"}
EXT_MP3 = {".mp3"}

# --- кодеки (названия как в ffmpeg) ----------------------------------------------------------------------------
LOSSLESS_CODECS = {
    "flac", "alac", "ape", "wavpack", "tta", "tak", "wmalossless", "shorten", "mlp", "truehd",
    "atrac3al", "als", "mp4als", "dst",
}
LOSSLESS_PREFIXES = ("pcm_", "dsd_")
LOSSY_CODECS = {
    "mp3", "mp2", "aac", "aac_latm", "vorbis", "opus", "wmav1", "wmav2", "wmapro", "wmavoice", "musepack7",
    "musepack8", "ac3", "eac3", "dts", "atrac1", "atrac3", "atrac3p", "amr_nb", "amr_wb", "speex", "cook",
    "ra_144", "ra_288",
}

KIND_FLAC = "flac"
KIND_MP3 = "mp3"

MIME = {KIND_FLAC: "audio/flac", KIND_MP3: "audio/mpeg"}
EXT = {KIND_FLAC: ".flac", KIND_MP3: ".mp3"}

# Суффикс в конце URL: /stream/file/<путь>/tc.flac — ресиверы, выбирающие декодер по расширению ссылки,
# видят «.flac» / «.mp3», а не «.m4a»
URL_SUFFIX_RE = re.compile(r"^(?P<base>.+)/tc\.(?P<kind>flac|mp3)$")

_STREAM_RE = re.compile(r"Stream #\d+:\d+[^\n]*?: Audio: ([A-Za-z0-9_]+)([^\n]*)")
_RATE_RE = re.compile(r"(\d+) Hz")


def parse_devices(value) -> List[str]:
    """«192.168.1.10, 192.168.1.11» (через запятую / пробел / перенос строки) → список IP."""
    if isinstance(value, (list, tuple)):
        value = " ".join(str(v) for v in value)
    out: List[str] = []
    for tok in re.split(r"[\s,;]+", str(value or "")):
        tok = tok.strip()
        if tok and tok not in out:
            out.append(tok)
    return out


def _as_bool(v, default: bool = False) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    if v is None:
        return default
    return bool(v)


def resolve_ffmpeg(path: str = "") -> str:
    """Путь к рабочему ffmpeg: заданный явно (файл или имя команды) либо из $PATH. Пусто — не найден."""
    path = (path or "").strip()
    if path:
        if os.path.isfile(path):
            return path
        found = shutil.which(path)
        return found or ""
    return shutil.which("ffmpeg") or ""


def configured_ffmpeg(cfg: dict) -> str:
    """Путь из конфига: server.ffmpeg, а если его нет — прежний akniga.ffmpeg."""
    srv = (cfg or {}).get("server") or {}
    ak = (cfg or {}).get("akniga") or {}
    return str(srv.get("ffmpeg") or ak.get("ffmpeg") or "").strip()


def classify_codec(codec: str) -> Optional[str]:
    """'lossless' | 'lossy' | None (кодек неизвестен)."""
    c = (codec or "").lower()
    if c in LOSSLESS_CODECS or c.startswith(LOSSLESS_PREFIXES):
        return "lossless"
    if c in LOSSY_CODECS:
        return "lossy"
    return None


class Transcoder:
    """Настройки + решение «перекодировать ли этот файл для этого ресивера» + запуск ffmpeg."""

    PROBE_CACHE_MAX = 4000

    def __init__(self) -> None:
        self.ffmpeg_cfg = ""          # как задано в настройках
        self.flac = False
        self.mp3 = False
        self.flac_devices: List[str] = []
        self.mp3_devices: List[str] = []
        self.mp3_kbps = 320
        self._probe_cache: "OrderedDict[tuple, Tuple[str, int]]" = OrderedDict()
        self._net_codec: "OrderedDict[str, Tuple[str, int]]" = OrderedDict()   # «хранилище/путь» → (кодек, частота)
        self._net_files: "OrderedDict[str, Tuple[str, float]]" = OrderedDict()  # «хранилище/путь» → (временный файл, время)
        self._lock = threading.Lock()

    # ---------------- настройки ----------------
    def configure(self, cfg: dict) -> None:
        srv = (cfg or {}).get("server") or {}
        tc = srv.get("transcode") if isinstance(srv.get("transcode"), dict) else {}
        self.ffmpeg_cfg = configured_ffmpeg(cfg)
        self.flac = _as_bool(tc.get("flac"))
        self.mp3 = _as_bool(tc.get("mp3"))
        self.flac_devices = parse_devices(tc.get("flac_devices"))
        self.mp3_devices = parse_devices(tc.get("mp3_devices"))
        try:
            self.mp3_kbps = max(96, min(320, int(tc.get("mp3_kbps") or 320)))
        except (TypeError, ValueError):
            self.mp3_kbps = 320

    @property
    def ffmpeg(self) -> str:
        return resolve_ffmpeg(self.ffmpeg_cfg)

    @property
    def active(self) -> bool:
        return bool(self.flac or self.mp3)

    # ---------------- определение формата ----------------
    def probe(self, path: str) -> Tuple[str, int]:
        """(кодек, частота дискретизации) первого аудиопотока. ('', 0) — не удалось определить."""
        ff = self.ffmpeg
        if not ff:
            return "", 0
        try:
            st = os.stat(path)
            key = (path, st.st_mtime_ns, st.st_size)
        except OSError:
            key = (path, 0, 0)
        with self._lock:
            hit = self._probe_cache.get(key)
            if hit is not None:
                self._probe_cache.move_to_end(key)
                return hit
        codec, rate = "", 0
        try:
            r = subprocess.run(
                [ff, "-hide_banner", "-nostdin", "-i", path],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15,
            )
            txt = (r.stderr or b"").decode("utf-8", "replace")
            m = _STREAM_RE.search(txt)
            if m:
                codec = m.group(1).lower()
                rm = _RATE_RE.search(m.group(2))
                rate = int(rm.group(1)) if rm else 0
        except Exception as e:                                      # noqa: BLE001
            log.warning("ffmpeg: не удалось определить кодек %s: %s", os.path.basename(path), e)
            return "", 0
        with self._lock:
            self._probe_cache[key] = (codec, rate)
            while len(self._probe_cache) > self.PROBE_CACHE_MAX:
                self._probe_cache.popitem(last=False)
        return codec, rate

    def source_kind(self, name: str, path: str = "", probe: bool = True) -> Optional[str]:
        """Что за файл: 'lossless' (не FLAC), 'lossy' (не MP3) или None (FLAC / MP3 / неизвестно / не наш).

        name — имя или путь (нужно только расширение). path — реальный файл для проверки кодека
        (m4a / mp4 / ogg / wma …); без него или при probe=False такие контейнеры не определяются.
        """
        ext = os.path.splitext(name or "")[1].lower()
        if ext in EXT_FLAC or ext in EXT_MP3:
            return None
        if ext in EXT_LOSSLESS:
            return "lossless"
        if ext in EXT_LOSSY:
            return "lossy"
        if ext in EXT_PROBE and path and probe:
            codec, _rate = self.probe(path)
            return classify_codec(codec)
        if ext in EXT_PROBE:
            return EXT_GUESS.get(ext)          # кодек не проверяли (сетевое хранилище, не успели) — по умолчанию
        return None

    # ---------------- сетевые хранилища ----------------
    NET_TMP_MAX_BYTES = 300 * 1024 * 1024     # больше не качаем во временный файл
    NET_TMP_KEEP = 3                          # сколько временных файлов держим
    NET_TMP_TTL = 600.0                       # сек

    def net_needs_file(self, name: str) -> bool:
        """Контейнер, кодек в котором виден только в самом файле (m4a / mp4 / ogg / wma …)."""
        return os.path.splitext(name or "")[1].lower() in EXT_PROBE

    def net_file(self, key: str, opener, size: Optional[int] = None) -> str:
        """Скачать файл сетевого хранилища во временный (один раз, кэш на несколько минут) → путь.
        opener() → объект с read()/close(). Пусто — не получилось / слишком большой."""
        import tempfile
        import time as _t
        now = _t.time()
        with self._lock:
            for k in [k for k, (pth, ts) in self._net_files.items() if now - ts > self.NET_TMP_TTL]:
                self._drop_net_file(k)
            hit = self._net_files.get(key)
            if hit and os.path.isfile(hit[0]):
                self._net_files[key] = (hit[0], now)
                self._net_files.move_to_end(key)
                return hit[0]
        if size is not None and size > self.NET_TMP_MAX_BYTES:
            log.warning("перекодирование %s: файл %d МБ больше лимита %d МБ — отдаём как есть",
                        key, size // 1048576, self.NET_TMP_MAX_BYTES // 1048576)
            return ""
        ext = os.path.splitext(key)[1].lower() or ".bin"
        fd, tmp = tempfile.mkstemp(prefix="dlna_emu_tc_", suffix=ext)
        try:
            reader = opener()
            done = 0
            with os.fdopen(fd, "wb") as f:
                while True:
                    chunk = reader.read(256 * 1024)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > self.NET_TMP_MAX_BYTES:
                        raise OSError("файл больше лимита")
                    f.write(chunk)
            try:
                reader.close()
            except Exception:                                       # noqa: BLE001
                pass
        except Exception as e:                                      # noqa: BLE001
            log.warning("перекодирование %s: не удалось скачать во временный файл: %s", key, e)
            try:
                os.remove(tmp)
            except OSError:
                pass
            return ""
        with self._lock:
            self._net_files[key] = (tmp, _t.time())
            while len(self._net_files) > self.NET_TMP_KEEP:
                self._drop_net_file(next(iter(self._net_files)))
        codec, rate = self.probe(tmp)
        if codec:
            with self._lock:
                self._net_codec[key] = (codec, rate)
                while len(self._net_codec) > self.PROBE_CACHE_MAX:
                    self._net_codec.popitem(last=False)
        return tmp

    def _drop_net_file(self, key: str) -> None:
        item = self._net_files.pop(key, None)
        if item:
            try:
                os.remove(item[0])
            except OSError:
                pass

    def net_kind(self, name: str, key: str) -> Optional[str]:
        """'lossless' | 'lossy' | None по расширению или по уже известному кодеку (после первого проигрывания)."""
        ext = os.path.splitext(name or "")[1].lower()
        if ext in EXT_PROBE:
            known = self._net_codec.get(key)
            return classify_codec(known[0]) if known else EXT_GUESS.get(ext)
        return self.source_kind(name, "", False)

    def decide_net(self, client_ip: str, name: str, key: str) -> Optional[str]:
        """Как decide(), но для файла в сетевом хранилище, который не лежит на диске."""
        if not self.active:
            return None
        ext = os.path.splitext(name or "")[1].lower()
        if ext in EXT_FLAC or ext in EXT_MP3:
            return None
        need_flac = self.flac and self._device_ok(self.flac_devices, client_ip)
        need_mp3 = self.mp3 and self._device_ok(self.mp3_devices, client_ip)
        kind = self.net_kind(name, key)
        if kind == "lossless" and need_flac:
            return KIND_FLAC
        if kind == "lossy" and need_mp3:
            return KIND_MP3
        return None

    def net_wanted(self, client_ip: str, name: str) -> bool:
        """Есть ли смысл скачивать файл для проверки: включена хотя бы одна опция для этого устройства."""
        return self.net_needs_file(name) and (
            (self.flac and self._device_ok(self.flac_devices, client_ip))
            or (self.mp3 and self._device_ok(self.mp3_devices, client_ip)))

    # ---------------- решение ----------------
    def _device_ok(self, devices: Iterable[str], client_ip: str) -> bool:
        devices = list(devices)
        return (not devices) or (client_ip in devices)

    def decide(self, client_ip: str, name: str, path: str = "", probe: bool = True) -> Optional[str]:
        """'flac' | 'mp3' | None — во что перекодировать этот файл для этого устройства."""
        if not self.active:
            return None
        ext = os.path.splitext(name or "")[1].lower()
        if ext in EXT_FLAC or ext in EXT_MP3:
            return None
        need_flac = self.flac and self._device_ok(self.flac_devices, client_ip)
        need_mp3 = self.mp3 and self._device_ok(self.mp3_devices, client_ip)
        if not (need_flac or need_mp3):
            return None
        kind = self.source_kind(name, path, probe)
        if kind == "lossless" and need_flac:
            return KIND_FLAC
        if kind == "lossy" and need_mp3:
            return KIND_MP3
        return None

    # ---------------- ffmpeg ----------------
    def command(self, src: str, kind: str, rate: int = 0, codec: str = "", from_stdin: bool = False) -> List[str]:
        ff = self.ffmpeg
        cmd = [ff, "-hide_banner", "-loglevel", "error"]
        if not from_stdin:
            cmd.append("-nostdin")
        cmd += ["-i", "pipe:0" if from_stdin else src, "-vn", "-map", "0:a:0", "-map_metadata", "0"]
        if kind == KIND_FLAC:
            cmd += ["-c:a", "flac", "-compression_level", "3"]
            if rate and rate > 192000:
                cmd += ["-ar", "192000"]
            cmd += ["-f", "flac"]
        else:
            if codec == "mp3":
                cmd += ["-c:a", "copy"]                              # MP3 в m4a / mp4 — просто переупаковать
            else:
                cmd += ["-c:a", "libmp3lame", "-b:a", f"{self.mp3_kbps}k", "-ac", "2"]
                if rate and rate > 48000:
                    cmd += ["-ar", "48000"]
            cmd += ["-id3v2_version", "3", "-write_xing", "0", "-f", "mp3"]
        cmd.append("pipe:1")
        return cmd

    def open(self, src: str, kind: str) -> Optional[subprocess.Popen]:
        """Запустить ffmpeg: файл на диске → поток FLAC / MP3 в stdout."""
        if not self.ffmpeg:
            log.error("перекодирование: ffmpeg не найден (Настройки → Сервер → путь к ffmpeg)")
            return None
        codec, rate = self.probe(src)
        try:
            return subprocess.Popen(
                self.command(src, kind, rate, codec),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        except Exception as e:                                      # noqa: BLE001
            log.warning("перекодирование %s → %s: %s", os.path.basename(src), kind, e)
            return None

    def open_from_reader(self, reader, kind: str, ext_hint: str = "") -> Optional[subprocess.Popen]:
        """То же для файла, которого нет на диске (сетевое хранилище): исходник идёт в stdin ffmpeg.
        Контейнеры, где индекс лежит в конце файла (часть m4a / mp4), через stdin не читаются."""
        if not self.ffmpeg:
            log.error("перекодирование: ffmpeg не найден (Настройки → Сервер → путь к ffmpeg)")
            return None
        try:
            proc = subprocess.Popen(
                self.command("", kind, from_stdin=True),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        except Exception as e:                                      # noqa: BLE001
            log.warning("перекодирование (stdin) → %s: %s", kind, e)
            return None

        def feed() -> None:
            try:
                while True:
                    chunk = reader.read(64 * 1024)
                    if not chunk:
                        break
                    proc.stdin.write(chunk)
            except Exception:                                       # noqa: BLE001
                pass                                                # ffmpeg закрылся / клиент ушёл
            finally:
                try:
                    proc.stdin.close()
                except Exception:                                   # noqa: BLE001
                    pass
                try:
                    reader.close()
                except Exception:                                   # noqa: BLE001
                    pass

        threading.Thread(target=feed, name="tc-feed", daemon=True).start()
        return proc


_TC = Transcoder()


def get() -> Transcoder:
    return _TC


def configure(cfg: dict) -> Transcoder:
    _TC.configure(cfg)
    return _TC


def check_settings(flac: bool, mp3: bool, ffmpeg_path: str) -> str:
    """Проверка формы настроек. Пустая строка — всё в порядке, иначе текст ошибки."""
    if not (flac or mp3):
        return ""
    path = (ffmpeg_path or "").strip()
    if not path:
        if shutil.which("ffmpeg"):
            return ""
        return "Укажите путь до ffmpeg: он нужен для кодирования треков на лету (Настройки → Сервер)."
    if not resolve_ffmpeg(path):
        return f"Укажите путь до ffmpeg: по пути «{path}» файл не найден."
    return ""
