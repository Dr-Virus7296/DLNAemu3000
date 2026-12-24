"""Воспроизведение не на ресивере, а на самом устройстве: в браузере (веб-панель) и в телефоне (приложение).
Только стриминги и каталоги (треки площадок, альбомы, исполнители, папки, Flow, локальные файлы);
радио и vTuner на устройствах не играют: их ▶ всегда идёт на ресивер обычным путём (клиенты сюда их не шлют).

Ресивер играет потоки эмулятора /stream/… с DLNA-порта. Те же потоки может играть и браузер, и телефон —
нужно только (1) собрать очередь (альбом / папку / плейлист радио), с которой пользователь нажал ▶, и
(2) отдать поток через порт панели/API (адрес DLNA-порта, который сервер определил сам, с телефона бывает
недоступен — как и с обложками). Ресивер при этом не трогается вообще.

Эндпоинты
  приложение (токен app.token, как весь /app/v1):
    POST /app/v1/local/resolve {kind, …}   — тело как у /app/v1/play (browse | file | search; radio/vtuner — отказ)
    GET  /app/v1/stream?p=/stream/…        — аудиопоток (Range, ICY-метаданные пробрасываются)
  веб-панель:
    POST /api/local/resolve  what=<путь кнопки ▶> + поля её формы  (/search/play, /browse/play,
                             /api/files/play)
    GET  /api/local/stream?p=/stream/…
    GET  /api/local/cover?p=/cover/…

Ответ resolve: {ok, title, index, live, items:[{title, artist, album, cover, stream, duration, live, site, tid}]}
  stream — путь /stream/… (клиент оборачивает его в свой /…/stream?p=), cover — /cover/… или https://….
"""
from __future__ import annotations

import http.client
import os
import logging
import re
from typing import Dict, List, Optional
from urllib.parse import quote, unquote

log = logging.getLogger("dlna_emu.local_play")

MAX_QUEUE = 500
RADIO_ONLY_RX = "радио запускается на ресивере (POST /app/v1/play или кнопка ▶ панели), а не на устройстве"
WAVE_SLOTS = 60
_SITE_RE = re.compile(r"^[a-z_]{2,20}$")
_FLOW_RE = re.compile(r"/stream/deezer_flow/([^/?#]+)/(\d+)")
_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authenticate",
        "proxy-authorization"}


def _W():
    from . import webui
    return webui


def _A():
    from . import appapi
    return appapi


def _dlna_port() -> int:
    try:
        return int(((_W()._cfg().get("server") or {}).get("port")) or 8200)
    except (TypeError, ValueError):
        return 8200


def _stream_path(url: str) -> str:
    """http://ip:8200/stream/deezer/1 → /stream/deezer/1 (с query, если есть)."""
    i = (url or "").find("/stream/")
    return url[i:] if i >= 0 else ""


def _item(title: str, stream: str, artist: str = "", album: str = "", cover: str = "", duration: int = 0,
          live: bool = False, site: str = "", tid: str = "") -> dict:
    return {"title": title or "—", "artist": artist or "", "album": album or "", "cover": cover or "",
            "stream": stream, "duration": int(duration or 0), "live": bool(live), "site": site, "tid": tid}


def _ok(title: str, items: List[dict], index: int = 0) -> dict:
    items = [it for it in items if it.get("stream")][:MAX_QUEUE]
    if not items:
        return {"ok": False, "error": "нечего играть"}
    index = max(0, min(index, len(items) - 1))
    return {"ok": True, "title": title, "index": index, "live": bool(items[index].get("live")), "items": items}


# ------------------------------------------------------------------------------------------- источники

def _folder(oid: str, start: int = 0) -> List[dict]:
    """Треки папки дерева сервера (до MAX_QUEUE), как их видит «Каталоги»: [{id, title, artist, cover, stream}]."""
    W = _W()
    tree = W._STATE.get("tree")
    if tree is None:
        return []
    out: List[dict] = []
    page = 200
    try:
        W._browse_client_scope(tree)
    except Exception:   # noqa: BLE001
        pass
    try:
        while len(out) < MAX_QUEUE:
            xml, count, total = tree.browse(oid, start, page)
            rows = W._parse_didl(xml or "")
            try:
                arts = W._didl_arts(xml or "")
            except Exception:   # noqa: BLE001
                arts = {}
            for kind, cid, _pid, title, res in rows:
                if kind == "container" or not cid or cid.startswith("savecur:"):
                    continue
                path = _stream_path(res) or f"/stream/{cid.replace(':', '/', 1)}"
                art = arts.get(cid, "") or ""
                m = W._STREAM_ID_RE.search(path)
                site, tid = (m.group(1), m.group(2)) if m else ("", "")
                if not art and site in getattr(W, "_COVER_SITES", ()):
                    art = f"/cover/{site}/{tid}"
                ci = art.find("/cover/")
                if ci > 0 and art.startswith("http://"):
                    art = art[ci:]                                  # свои обложки — через прокси
                artist, sep, name = (title or "").partition(" — ")
                if not sep:
                    artist, name = "", title
                out.append({"id": cid, "title": (name or "").strip(), "artist": artist.strip(), "cover": art,
                            "stream": path, "site": site if site in getattr(W, "_COVER_SITES", ()) else "",
                            "tid": tid})
            n = int(count or len(rows) or 0)
            start += n
            if n <= 0 or start >= int(total or 0):
                break
    except Exception as e:   # noqa: BLE001
        log.info("local: папка %s: %s", oid, e)
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")
    return out


def _from_folder(title: str, tracks: List[dict], want_id: str, want_url: str = "") -> dict:
    items, index = [], -1
    for t in tracks:
        if index < 0 and (t["id"] == want_id or unquote(t["id"]) == unquote(want_id or "")):
            index = len(items)
        items.append(_item(t["title"], t["stream"], live=t["stream"].startswith(("/stream/radio/", "/stream/vt/")), artist=t["artist"], cover=t["cover"], site=t["site"], tid=t["tid"]))
    if index < 0:
        sp = _stream_path(want_url)
        if not sp:
            return {"ok": False, "error": "трек не найден"}
        return _ok(title, [_item(title, sp, live=sp.startswith(("/stream/radio/", "/stream/vt/")))])
    return _ok(title, items, index)


def _browse(body: dict) -> dict:
    from .wiim_queue import mark
    return mark(_resolve_folder(body),body.get("parent"),body.get("id"),body.get("url"),body.get("trail"))

def _resolve_folder(body: dict) -> dict:
    W = _W()
    tid = str(body.get("id") or "")
    url = str(body.get("url") or "")
    title = str(body.get("title") or tid)
    parent = str(body.get("parent") or "0")
    if W._ak_invalid_stream(parent, url):
        return {"ok": False, "error": W._AK_UNAVAILABLE}
    m = _FLOW_RE.search(url)
    if m:                                   # волна Deezer Flow: бесконечные слоты, сервер догружает треки сам
        cfg, n = m.group(1), int(m.group(2))
        items = [_item(title, f"/stream/deezer_flow/{cfg}/{n + i}", album="Flow") for i in range(WAVE_SLOTS)]
        return _ok(title, items, 0)
    try:
        parent = W._flow_wave_parent(parent)
    except Exception:   # noqa: BLE001
        pass
    # Page around the chosen row rather than clamping track 501 to track 500.
    try:
        index = int(body.get("idx") or 0)
    except (TypeError, ValueError):
        index = 0
    start = max(0, index - MAX_QUEUE // 2) if index >= MAX_QUEUE - 1 else 0
    return _from_folder(title, _folder(parent, start), tid, url)


def _file(cid: str) -> dict:
    W = _W()
    import os
    lib = W._fe_lib()
    if lib is None:
        return {"ok": False, "error": "локальные файлы не подключены"}
    real = W._fe_resolve(cid or "", W._fe_roots())
    if not real or not os.path.isfile(real):
        return {"ok": False, "error": "файл не найден"}
    raw = W._fe_cid_path(cid)
    pdir = os.path.dirname(raw)
    rr = [r for r in (getattr(lib, "roots", None) or []) if os.path.isdir(str(r))]
    parent = ("files" if len(rr) == 1 and os.path.realpath(str(rr[0])) == os.path.realpath(pdir)
              else "files:" + quote(pdir, safe=""))
    return _from_folder(os.path.basename(raw), _folder(parent), cid, f"/stream/{cid.replace(':', '/', 1)}")


def _open_tracks(site: str, kind: str, ident: str) -> List[dict]:
    """Треки альбома / исполнителя площадки (страницы подряд, до MAX_QUEUE)."""
    out: List[dict] = []
    page = 1
    while len(out) < MAX_QUEUE and page <= 20:
        r = _A()._open(site, kind, ident, "tracks", page, "")
        if not r.get("ok"):
            break
        out.extend(r.get("tracks") or [])
        if page >= int(r.get("pages") or 1):
            break
        page += 1
    return out


def _search(body: dict) -> dict:
    site = str(body.get("site") or "").lower()
    stype = str(body.get("type") or "track")
    ident = str(body.get("id") or "")
    if site == "files":
        rows=body.get("search_tracks")
        if isinstance(rows,str):
            import json
            try:rows=json.loads(rows)
            except (ValueError,RecursionError):rows=None
        if isinstance(rows,list) and rows:
            import os
            w=_W()
            roots=w._fe_roots()
            items=[]
            for row in rows[:MAX_QUEUE]:
                if not isinstance(row,dict):continue
                cid=str(row.get("id") or "")
                if not cid.startswith("file:"):continue
                path=w._fe_resolve(cid,roots)
                if not path or not os.path.isfile(path):continue
                items.append(_item(str(row.get("title") or os.path.basename(path)),
                    "/stream/file/"+quote(w._fe_cid_path(cid),safe=""),artist=str(row.get("artist") or ""),
                    album=str(row.get("album") or ""),site="files",tid=cid))
            if items and items[0]["tid"]==ident:
                return _ok(body.get("query") or "Поиск",items)
        return _file(ident)
    if not _SITE_RE.match(site) or not ident:
        return {"ok": False, "error": "это нельзя воспроизвести"}

    def conv(t: dict) -> dict:
        return _item(t.get("title") or "", f"/stream/{site}/{t.get('id')}", artist=t.get("artist") or "",
                     album=t.get("album") or "", cover=t.get("cover") or f"/cover/{site}/{t.get('id')}",
                     duration=t.get("duration") or 0, site=site, tid=str(t.get("id") or ""))

    title = str(body.get("title") or "")
    if stype in ("album", "artist"):
        tracks = _open_tracks(site, stype, ident)
        return _ok(title, [conv(t) for t in tracks if t.get("id")], 0) if tracks else \
            {"ok": False, "error": "не удалось загрузить треки"}
    if site in ("zvuk","deezer","yandex","kion","drivemusic","zaycev","promodj") and not body.get("list_artist_id"):
        rows=body.get("search_tracks")
        if isinstance(rows,str):
            import json
            try:rows=json.loads(rows)
            except (ValueError,RecursionError):rows=None
        if isinstance(rows,list) and rows:
            tracks=[]
            for row in rows[:MAX_QUEUE]:
                if not isinstance(row,dict):continue
                tid=str(row.get("id") or "")
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",tid):continue
                try:duration=max(0,int(row.get("duration") or 0))
                except (TypeError,ValueError,OverflowError):duration=0
                tracks.append(conv(dict(id=tid,duration=duration,
                    **{k:str(row.get(k) or "") for k in ("title","artist","album")})))
            if tracks and tracks[0]["tid"]==ident:
                return _ok(str(body.get("query") or title),tracks)
    one = conv({"id": ident, "title": title, "artist": body.get("artist") or "", "album": body.get("album") or "",
                "duration": body.get("duration") or 0, "cover": f"/cover/{site}/{ident}"})
    if site == "deezer" and not body.get("list_artist_id"):
        if not body.get("album_id") and ident.isdecimal():
            body = dict(body, album_id=_W()._album_id_of_track(site, ident))
    # трек со страницы исполнителя → дальше его список; иначе — альбом трека; не вышло — один трек
    for kind, src in (("artist", body.get("list_artist_id")), ("album", body.get("album_id"))):
        src = str(src or "")
        if not src:
            continue
        try:
            tracks = [t for t in _open_tracks(site, kind, src) if t.get("id")]
        except Exception as e:   # noqa: BLE001
            log.info("local: %s %s/%s: %s", kind, site, src, e)
            tracks = []
        ids = [str(t["id"]) for t in tracks]
        if ident in ids:
            return _ok(title, [conv(t) for t in tracks], ids.index(ident))
    return _ok(title, [one], 0)


def resolve(body: dict) -> dict:
    """Тело как у /app/v1/play → очередь для воспроизведения на устройстве."""
    kind = str(body.get("kind") or "")
    try:
        if kind == "radio":
            pid = str(body.get("pid") or "")
            idx = int(body.get("idx", -1))
            library = _W()._STATE.get("radio")
            playlist = library.get_playlist(pid) if library else None
            if not playlist or not 0 <= idx < len(playlist.stations):
                return {"ok": False, "error": "станции нет в каталоге"}
            start = max(0, idx - MAX_QUEUE // 2)
            return _ok(playlist.title, [_item(st.name, f"/stream/radio/{quote(pid, safe='')}/{n}",
                        live=True, site="radio", tid=f"{pid}:{n}")
                        for n, st in enumerate(playlist.stations[start:start+MAX_QUEUE], start)], idx-start)
        if kind == "vtuner":
            return {"ok": False, "error": RADIO_ONLY_RX}
        if kind == "browse":
            return _browse(body)
        if kind == "file":
            return _file(str(body.get("id") or body.get("cid") or ""))
        if kind == "search":
            return _search(body)
        if kind == "queue":
            return {"ok": False, "error": "«Далее» — очередь ресивера; на устройстве запустите трек из поиска или каталога"}
    except Exception as e:   # noqa: BLE001
        log.exception("local resolve %s", kind)
        return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "неизвестный вид запуска"}


def resolve_web(what: str, form: Dict[str, str]) -> dict:
    """Кнопка ▶ веб-панели (путь её формы + поля) → очередь."""
    if what == "/search/play":
        st = form.get("type") or "track"
        ident = form.get("track_id") if st == "track" else (form.get("album_id") if st == "album" else form.get("artist_id"))
        return resolve({"kind": "search", "site": form.get("site"), "type": st, "id": ident,
                        "search_tracks":form.get("search_tracks"), "query":form.get("query"),
                        "title": form.get("name") or form.get("title"), "artist": form.get("artist"),
                        "album": form.get("album"), "album_id": form.get("album_id") if st == "track" else "",
                        "list_artist_id": form.get("list_artist_id"), "duration": form.get("duration")})
    if what in ("/api/radio/play", "/api/vtuner/play"):
        return {"ok": False, "error": RADIO_ONLY_RX}
    if what == "/browse/play":
        return resolve({"kind": "browse", "id": form.get("id"), "url": form.get("url"), "title": form.get("title"),
                        "parent": form.get("parent"), "idx": form.get("idx")})
    if what == "/api/files/play":
        if form.get("search_tracks"):
            return _search(dict(site="files",id=form.get("cid"),search_tracks=form["search_tracks"]))
        return resolve({"kind": "file", "id": form.get("cid")})
    return {"ok": False, "error": "эту кнопку нельзя воспроизвести на устройстве"}


# ------------------------------------------------------------------------------------------- поток

_INFO: dict = {}     # путь потока → формат, битрейт, размер, файл на USB (для плеера «Этот браузер»)


def stream_info(p: str) -> dict:
    return dict(_INFO.get(p) or {}, ok=p in _INFO)


def _probe(p: str, r):
    """Что за поток пошёл в браузер: тем же определителем, что и на вкладке ресивера."""
    try:
        from . import stream_rate
        from .server import get_active_clients
        info = _INFO.pop(p, {})
        _INFO[p] = info
        while len(_INFO) > 500:
            _INFO.pop(next(iter(_INFO)), None)
        m = re.match(r"/stream/([a-z_]+)/(?:a\d+/)?([^/?#]+)", p)
        if m:
            for c in get_active_clients():
                if (c.get("ip") == "127.0.0.1" and c.get("service") == m.group(1)
                        and str(c.get("track_id")) == m.group(2)):
                    info["usb"] = (os.path.basename(c.get("usb_path") or "")
                                   if c.get("source") == "usb" else "")

        def publish(codec, rate, avg):
            if codec:
                info["format"] = codec
            if rate:
                info.update(kbps=rate, estimated=avg)

        raw = ("HTTP/1.1 %d OK\r\n" % r.status
               + "".join("%s: %s\r\n" % kv for kv in r.getheaders())).encode("latin1", "replace")
        probe = stream_rate.Probe(raw, None, "127.0.0.1", {}, publish)
        if getattr(probe, "total", 0):
            info["size"] = probe.total
        return probe
    except Exception as e:   # noqa: BLE001
        log.debug("local info %s: %s", p, e)
        return None


def stream_proxy(h, p: str) -> None:
    """Поток /stream/… с DLNA-порта (localhost) → клиенту. Range и ICY пробрасываются, тело — кусками."""
    if not p.startswith("/stream/") or ".." in p or len(p) > 2000 or "\r" in p or "\n" in p:
        h._send_json({"ok": False, "error": "не поток"}, 404)
        return
    path_, _, query_ = p.partition("?")
    target = quote(path_, safe="/%:@") + (("?" + quote(query_, safe="=&%")) if query_ else "")
    head = getattr(h, "command", "GET") == "HEAD"
    hdrs = {"User-Agent": "dlna-emu-local/1", "Accept": "*/*"}
    for k in ("Range", "Icy-MetaData"):
        v = h.headers.get(k)
        if v:
            hdrs[k] = v
    conn = http.client.HTTPConnection("127.0.0.1", _dlna_port(), timeout=60)
    try:
        conn.request("HEAD" if head else "GET", target, headers=hdrs)
        r = conn.getresponse()
    except Exception as e:   # noqa: BLE001
        log.info("local stream %s: %s", p, e)
        try:
            conn.close()
        except Exception:   # noqa: BLE001
            pass
        h._send_json({"ok": False, "error": "поток недоступен"}, 502)
        return
    try:
        h.send_response(r.status)
        for k, v in r.getheaders():
            kl = k.lower()
            if kl in _HOP or kl in ("set-cookie", "server", "date"):
                continue
            h.send_header(k, v)
        h.send_header("Cache-Control", "no-store")
        h.send_header("Connection", "close")
        h.end_headers()
        h.close_connection = True
        if head:
            return
        probe = _probe(p, r)
        while True:
            chunk = r.read1(64 * 1024) if hasattr(r, "read1") else r.read(64 * 1024)
            if not chunk:
                break
            if probe is not None:
                probe.feed(chunk)
            h.wfile.write(chunk)
            h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass                                     # слушатель ушёл / перемотал — нормально
    finally:
        try:
            conn.close()
        except Exception:   # noqa: BLE001
            pass
