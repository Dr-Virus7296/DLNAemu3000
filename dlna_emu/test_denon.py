"""Тесты поддержки Denon: разбор протокола, клиент + менеджер на симуляторе ресивера, DLNA-запуск (UPnP AVTransport)
и веб-панель (/denon, /api/denon/live, /denon/cmd, настройки).

Запуск:  python -m pytest dlna_emu/test_denon.py -q        (или просто  python dlna_emu/test_denon.py)

Симулятор — ``FakeDenon``: TCP-сервер с текстовым протоколом Denon (CR) и ТОЛЬКО командами из проектов-референсов
(PW / ZM / MV / MU / SI / MS / Z2 / Z3 / NSFRN). На реальном ресивере код не проверялся (см. denon.py).
"""

import json
import os
import socketserver
import sys
import threading
import time
import types
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

_here = os.path.dirname(os.path.abspath(__file__))
for _d in (_here, os.path.dirname(_here)):
    if os.path.isdir(os.path.join(_d, "dlna_emu")):
        sys.path.insert(0, _d)
        break


class _Finder:           # в песочнице может не быть сторонних пакетов проекта — подставляем заглушки ТОЛЬКО для них
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top in ("Crypto", "requests", "yaml", "mutagen", "aiohttp", "bs4", "lxml", "PIL",
                   "cryptography", "urllib3", "certifi", "yandex_music", "pydantic"):
            import importlib.machinery as m
            if m.PathFinder.find_spec(top) is not None:          # пакет установлен — используем настоящий
                return None
            return m.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        return mock.MagicMock(__path__=[], __name__=spec.name)

    def exec_module(self, module):
        pass


try:
    import Crypto  # noqa: F401
except ImportError:
    sys.meta_path.insert(0, _Finder())

import pytest  # noqa: E402

from dlna_emu import denon as D  # noqa: E402
from dlna_emu import denon_codes as DC  # noqa: E402


# ---------------------------------------------------------------------------
# Симулятор ресивера (только команды из проектов-референсов: PW / ZM / MV / MU / SI / MS / Z2 / Z3 / NSFRN)
# ---------------------------------------------------------------------------

class FakeDenon:
    """Один ресивер. Все принятые команды пишутся в ``log``. Неизвестная команда — молчание, как у настоящего."""

    def __init__(self):
        self.power, self.main = True, True
        self.vol, self.mute, self.input, self.surround = 100, False, "DVD", "STEREO"
        self.z2 = {"power": True, "vol": 80, "input": "CD", "mute": False}
        self.log = []
        self.lock = threading.Lock()

    def handle(self, cmd: str) -> bytes:
        with self.lock:
            self.log.append(cmd)
            r = []
            vol = lambda v: f"{v // 2:02d}" + ("5" if v % 2 else "")           # noqa: E731
            if cmd == "PW?":
                r.append("PWON" if self.power else "PWSTANDBY")
            elif cmd in ("PWON", "PWSTANDBY"):
                self.power = cmd == "PWON"
                r.append(cmd)
                if self.power:
                    r.append("ZMON" if self.main else "ZMOFF")
            elif cmd == "ZM?":
                r.append("ZMON" if self.main else "ZMOFF")
            elif cmd in ("ZMON", "ZMOFF"):
                self.main = cmd == "ZMON"
                r.append(cmd)
            elif cmd == "MV?":
                r += ["MV" + vol(self.vol), "MVMAX 98"]
            elif cmd == "MVUP":
                self.vol = min(196, self.vol + 1)
                r.append("MV" + vol(self.vol))
            elif cmd == "MVDOWN":
                self.vol = max(0, self.vol - 1)
                r.append("MV" + vol(self.vol))
            elif cmd.startswith("MV") and cmd[2:].isdigit():
                d = cmd[2:]
                self.vol = int(d[:2]) * 2 + (1 if len(d) == 3 and d[2] == "5" else 0)
                r.append("MV" + vol(self.vol))
            elif cmd == "MU?":
                r.append("MUON" if self.mute else "MUOFF")
            elif cmd in ("MUON", "MUOFF"):
                self.mute = cmd == "MUON"
                r.append(cmd)
            elif cmd == "SI?":
                r.append("SI" + self.input)
            elif cmd.startswith("SI"):
                self.input = cmd[2:]
                r.append("SI" + self.input)
            elif cmd == "MS?":
                r.append("MS" + self.surround)
            elif cmd.startswith("MSQUICK"):
                r.append(cmd)
            elif cmd.startswith("MS"):
                self.surround = cmd[2:]
                r.append(cmd)
            elif cmd == "NSFRN ?":
                r.append("NSFRN Living Room")
            elif cmd == "Z2?":
                r += ["Z2ON" if self.z2["power"] else "Z2OFF", "Z2" + vol(self.z2["vol"]), "Z2" + self.z2["input"]]
            elif cmd == "Z2MU?":
                r.append("Z2MUON" if self.z2["mute"] else "Z2MUOFF")
            elif cmd in ("Z2ON", "Z2OFF"):
                self.z2["power"] = cmd == "Z2ON"
                r.append(cmd)
            elif cmd in ("Z2MUON", "Z2MUOFF"):
                self.z2["mute"] = cmd == "Z2MUON"
                r.append(cmd)
            elif cmd == "Z2UP":
                self.z2["vol"] += 1
                r.append("Z2" + vol(self.z2["vol"]))
            return b"".join(x.encode() + b"\r" for x in r)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        fake: FakeDenon = self.server.fake
        buf = b""
        self.request.settimeout(0.5)
        while not self.server.stop:
            try:
                d = self.request.recv(1024)
            except TimeoutError:
                continue
            except OSError:
                return
            if not d:
                return
            buf += d
            while b"\r" in buf:
                line, buf = buf.split(b"\r", 1)
                out = fake.handle(line.decode(errors="replace").strip())
                if out:
                    try:
                        self.request.sendall(out)
                    except OSError:
                        return


class _Srv(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


@pytest.fixture
def fake(monkeypatch):
    for k, v in dict(CMD_GAP=0.01, IDLE_PROBE=3600.0, ZM_DELAY=0.05, BOOT_WAIT=0.05).items():   # ускоряем паузы
        monkeypatch.setattr(D, k, v)
    f = FakeDenon()
    srv = _Srv(("127.0.0.1", 0), _Handler)
    srv.fake, srv.stop = f, False
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    f.port = srv.server_address[1]
    yield f
    srv.stop = True
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def mgr(fake):
    m = D.DenonManager()
    assert m.select("127.0.0.1", fake.port)
    c = m.client()
    t0 = time.time()
    while not c.connected and time.time() - t0 < 3:
        time.sleep(0.05)
    c.refresh()                                                        # дождаться начального опроса
    yield m
    m.stop_auto()
    if m._client:
        m._client.close()


# ---------------------------------------------------------------------------
# Разбор протокола
# ---------------------------------------------------------------------------

def test_volume_codec():
    assert D.parse_volume("50") == 100 and D.parse_volume("505") == 101 and D.parse_volume("005") == 1
    assert D.parse_volume("MAX") is None and D.parse_volume("") is None
    for raw in (0, 1, 99, 100, 101, 160, 195, 196):
        assert D.parse_volume(D.format_volume(raw)) == raw
    assert D.vol_db(160) == 0.0 and D.vol_db(100) == -30.0 and D.db_to_raw(-30) == 100 and D.db_to_raw(18) == 196
    assert D.db_to_raw(99) == 196 and D.db_to_raw(-999) == 0           # границы


def test_split_frames():
    buf = bytearray(b"PWON\rZMON\r\nMV505\rMVMAX 98\rMUOFF")
    assert D.split_frames(buf) == [b"PWON", b"ZMON", b"MV505", b"MVMAX 98"]
    assert bytes(buf) == b"MUOFF"                                      # неполный хвост остаётся


def test_parse_lines():
    c = D.DenonClient("x")
    for ln in ("PWON", "ZMOFF", "MV505", "MVMAX 98", "MUON", "SISAT/CBL", "MSDOLBY DIGITAL", "MSQUICK2",
               "NSFRN Living", "Z2ON", "Z245", "Z2MUON", "Z2CD", "Z2QUICK1", "Z2PSBAS 50", "Z3OFF", "Z3SOURCE"):
        c._apply(c.state, ln)
    st = c.state
    assert st.pw is True and st.main is False and st.power is False          # ZMOFF → главная зона выключена
    assert st.volume == 101 and st.vol_max == 196 and st.mute is True and st.input == "SAT/CBL"
    assert st.surround == "DOLBY DIGITAL" and st.friendly == "Living"        # MSQUICK2 режим не сбивает
    assert c.state.zones["2"] == {"power": True, "volume": 90, "mute": True, "input": "CD"}
    assert c.state.zones["3"]["power"] is False and c.state.zones["3"]["input"] == "SOURCE"
    c._apply(st, "PWSTANDBY")
    assert st.power is False


def test_codes_only_from_references():
    ids = [k for k, _ in DC.INPUTS]
    assert len(ids) == len(set(ids)) and {"SERVER", "SAT/CBL", "NET", "MPLAY", "BT"} <= set(ids)
    modes = [k for k, _ in DC.SURROUND]
    assert len(modes) == len(set(modes))
    assert {"STEREO", "DIRECT", "PURE DIRECT", "MCH STEREO", "DOLBY ATMOS", "DTS:X", "NEURAL:X"} <= set(modes)
    for invented in ("NET/USB", "DVR", "VCR", "DAB", "8K", "NEURAL", "DOLBY PL2", "DTS NEO:6", "MXPORT"):
        assert invented not in ids and invented not in modes, invented
    assert not hasattr(DC, "NET_INPUTS") and not hasattr(DC, "HOME_STRINGS")


def test_no_menu_navigation_in_module():
    """В протоколе нет NSE / NS9x (меню NET ресивера): их нет ни в одном референсе."""
    src = open(D.__file__, encoding="utf-8").read()
    for bad in ('"NSE"', "NS90", "NS94", "NS9A", "SISERVER\")"):
        assert bad not in src, bad


def test_detect_and_hint(fake):
    info = D.detect("127.0.0.1", fake.port)
    assert info and info.port == fake.port and info.proto == "denon"
    assert D.detect("127.0.0.1", 1, timeout=0.5) is None and "Network Standby" in D.LAST_DETECT_HINT


# ---------------------------------------------------------------------------
# Менеджер: AVR-функции
# ---------------------------------------------------------------------------

def test_status_and_state(mgr, fake):
    st = mgr.cmd("status")
    assert st["ok"] and st["state"]["power"] is True and st["state"]["volume"] == 100 and st["state"]["input"] == "DVD"
    live = mgr.live_state()
    assert live["ok"] and live["online"] and live["vol_db"] == -30.0 and live["mute"] is False
    assert live["input_name"] == "DVD" and live["listening"] == "STEREO" and live["proto"] == "denon"
    assert live["model"] == "manual" or live["model"]                       # имя берётся из выбора / NSFRN
    assert "zone2" in live["zones"] and live["zones"]["zone2"]["input"] == "CD" and "zone3" not in live["zones"]
    assert live["zones"]["zone2"]["mute"] is False                           # Z2MU? опрошен
    assert any(i["id"] == "SERVER" for i in live["inputs"]) and any(p["id"] == "STEREO" for p in live["programs"])
    assert "net" not in live
    assert mgr.client().state.friendly == "Living Room"                      # NSFRN ? опрошен


def test_only_reference_commands_sent(mgr, fake):
    mgr.cmd("status")
    mgr.cmd("power_on")
    mgr.cmd("vol_set_db", "-30")
    mgr.cmd("input", "BD")
    mgr.cmd("listening", "DIRECT")
    allowed = ("PW", "ZM", "MV", "MU", "SI", "MS", "Z2", "Z3", "NSFRN")
    assert all(c.startswith(allowed) for c in fake.log), fake.log
    assert not any(c.startswith("NS") and not c.startswith("NSFRN") for c in fake.log)


def test_power_volume_mute_input(mgr, fake):
    assert mgr.cmd("power_off")["ok"] and fake.power is False and "PWSTANDBY" in fake.log
    assert mgr.cmd("power_on")["ok"] and fake.power is True
    assert mgr.cmd("vol_set_db", "-35.5")["ok"] and fake.vol == 89           # (-35.5*2)+160
    assert "MV445" in fake.log                                                # 44,5 → 89 полушагов
    assert mgr.cmd("vol_up", "2")["ok"] and fake.vol == 91
    assert mgr.cmd("vol_down", "1")["ok"] and fake.vol == 90
    assert mgr.cmd("mute")["ok"] and fake.mute is True and mgr.cmd("unmute")["ok"] and fake.mute is False
    assert mgr.cmd("mute_toggle")["ok"] and fake.mute is True
    assert mgr.cmd("input", "BD")["ok"] and fake.input == "BD"
    assert mgr.cmd("input", "next")["ok"] and fake.input != "BD"            # следующий по списку
    assert mgr.cmd("listening", "DIRECT")["ok"] and fake.surround == "DIRECT"
    assert mgr.cmd("listening", "DTS:X")["ok"] and fake.surround == "DTS:X"
    assert not mgr.cmd("input", "DVD; rm -rf")["ok"]                          # недопустимое имя входа
    assert not mgr.cmd("nosuchcmd")["ok"]
    assert not mgr.cmd("net_refresh")["ok"] and not mgr.cmd("repeat")["ok"]


def test_main_zone_zm(mgr, fake):
    """PW и ZM — разные вещи: при PWON, но ZMOFF, главная зона выключена, и включает её ZMON."""
    fake.main = False
    mgr.cmd("status")
    assert mgr.live_state()["power"] is False
    fake.log.clear()
    assert mgr.cmd("power_on")["ok"] and fake.main is True and "ZMON" in fake.log and "PWON" not in fake.log
    assert mgr.live_state()["power"] is True
    # из STANDBY: PWON, затем ZMON
    fake.power, fake.main = False, False
    mgr.cmd("status")
    fake.log.clear()
    assert mgr.cmd("power_on")["ok"] and fake.power is True and fake.main is True
    assert fake.log.index("PWON") < fake.log.index("ZMON")
    assert mgr.cmd("power_toggle")["ok"] and fake.power is False


def test_volume_limit(mgr, fake):
    mgr.max_db = -20.0                                                        # потолок −20 дБ = MV60
    r = mgr.cmd("vol_set_db", "-5")
    assert r["ok"] and fake.vol == 120
    fake.vol = 120
    mgr.cmd("status")
    r = mgr.cmd("vol_up", "3")
    assert not r["ok"] and "предел" in r["error"] and fake.vol == 120         # выше предела не поднимаем
    assert mgr.cmd("vol_set", "190")["ok"] and fake.vol == 120                # и прямой установкой тоже


def test_zone2(mgr, fake):
    assert mgr.cmd("z2_power_off")["ok"] and fake.z2["power"] is False
    assert mgr.cmd("z2_power_on")["ok"] and fake.z2["power"] is True
    assert mgr.cmd("z2_mute")["ok"] and fake.z2["mute"] is True and "Z2MUON" in fake.log
    assert mgr.cmd("z2_vol_up")["ok"] and "Z2UP" in fake.log
    assert "Z2OFF" in fake.log and "Z2ON" in fake.log


def test_quick_and_raw(mgr, fake):
    assert mgr.cmd("quick", "2")["ok"] and "MSQUICK2" in fake.log and not mgr.cmd("quick", "9")["ok"]
    r = mgr.cmd("raw", "pw?")
    assert r["ok"] and "PWON" in r["response"]
    assert not mgr.cmd("raw", "PWON; DROP")["ok"]


# ---------------------------------------------------------------------------
# DLNA: запуск трека и транспорт — UPnP AVTransport
# ---------------------------------------------------------------------------

def test_play_url_uses_shared_upnp(mgr, fake):
    """DLNA push: UPnP-код общий с Onkyo; менеджер зовёт его и перед этим включает ресивер (PWON, ZMON)."""
    fake.power, fake.main = False, False
    mgr.cmd("status")
    fake.log.clear()
    with mock.patch("dlna_emu.onkyo.play_url_on_renderer", return_value={"ok": True, "control": "http://x/ctl"}) as p:
        r = mgr.play_url("http://192.168.1.2:8200/a.flac", title="A")
    assert r["ok"] and p.called and p.call_args.kwargs.get("prefer_host") == "127.0.0.1"
    assert fake.power is True and fake.main is True and fake.log.index("PWON") < fake.log.index("ZMON")
    assert mgr._renderer_control == "http://x/ctl"
    fake.log.clear()
    with mock.patch("dlna_emu.onkyo._soap_play", return_value={"ok": True}) as s:
        r = mgr.play_url("http://192.168.1.2:8200/b.flac", title="B")           # второй раз — по кэшу control
    assert r["ok"] and s.call_args.args[0] == "http://x/ctl"
    assert "PWON" not in fake.log and "ZMON" not in fake.log                  # уже включён — не дёргаем


def test_play_url_failure_is_reported_and_not_blocked(mgr, fake):
    with mock.patch("dlna_emu.onkyo.play_url_on_renderer", return_value={"ok": False, "error": "нет рендерера"}):
        assert not mgr.play_url("http://h/a.flac")["ok"]
    mgr._upnp_skip_until = time.time() + 600                                 # веб-слой пытается «отключить» UPnP
    assert mgr._upnp_skip_until == 0.0                                       # — для Denon это единственный путь
    assert mgr.play_server_path([], {"title": "x"})["ok"] is False
    assert mgr.sync_browse([], "DLNA") is False and mgr.sync_browse_wait([], "DLNA") is False


def test_transport_upnp(mgr, fake):
    calls = []
    with mock.patch("dlna_emu.renderer_control.control", side_effect=lambda h, a: (calls.append((h, a)), (True, "OK"))[1]), \
         mock.patch("dlna_emu.renderer_control.position_info", return_value={"state": "PLAYING", "pos": 12, "dur": 240}):
        for name in ("stop", "next", "prev", "play"):
            assert mgr.cmd(name)["ok"]
        assert mgr.cmd("pause")["ok"]                                          # играет → пауза
    assert [a for _, a in calls] == ["stop", "next", "previous", "play", "pause"]
    assert all(h == "127.0.0.1" for h, _ in calls)
    with mock.patch("dlna_emu.renderer_control.control", return_value=(False, "нет рендерера")):
        r = mgr.cmd("next")
    assert not r["ok"] and "рендерера" in r["error"]
    with mock.patch("dlna_emu.renderer_control.seek", return_value=(True, "OK")) as sk:
        assert mgr.cmd("seek", "75")["ok"] and sk.call_args.args == ("127.0.0.1", 75)
    fake.power = False
    mgr.cmd("status")
    assert not mgr.cmd("next")["ok"]                                          # ресивер выключен


def test_now_playing(mgr, fake):
    with mock.patch("dlna_emu.renderer_control.position_info", return_value={"state": "PLAYING", "pos": 12, "dur": 240}):
        np = mgr.now_playing()
    assert np["ok"] and np["control_only"] and np["playing"] is True
    assert np["pos"] == 12 and np["dur"] == 240 and np["source"] == "DVD"


# ---------------------------------------------------------------------------
# Веб-панель
# ---------------------------------------------------------------------------

@pytest.fixture
def web(fake, monkeypatch, tmp_path):
    from dlna_emu import webui as W
    old = dict(W._STATE)
    rc = {"denon": True, "denon_max_db": -20}
    W._STATE.update({"cfg": {"remote_control": rc, "server": {"name": "DLNA-emu"}, "web": {"port": 0}},
                     "announce_ip": "127.0.0.1", "config_path": str(tmp_path / "config.yaml")})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), W.WebUIHandler)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield types.SimpleNamespace(W=W, base=base, rc=rc, fake=fake)
    srv.shutdown()
    srv.server_close()
    D.manager.stop_auto()
    if D.manager._client:
        D.manager._client.close()
    D.manager.active, D.manager._client, D.manager.receivers = None, None, []
    W._STATE.clear()
    W._STATE.update(old)


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read().decode("utf-8", "replace")


def _post(url, **form):
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status, r.read().decode("utf-8", "replace")


def test_web_brand_helpers(web):
    W = web.W
    assert W._brand_on("denon") and not W._brand_on("onkyo") and W._eiscp_enabled()
    assert W._rx_brand() == "denon" and W._rx_module("denon") is D
    assert W._sync_flag("sync", "denon") is True                                # по умолчанию включено
    web.rc["denon_sync"] = False
    assert W._sync_flag("sync", "denon") is False and W._sync_flag("sync", "onkyo") is True
    mgr = types.SimpleNamespace()
    W._denon_apply_cfg(mgr)
    assert mgr.max_db == -20.0
    web.rc["denon_max_db"] = 99
    W._denon_apply_cfg(mgr)
    assert mgr.max_db == 18.0                                                    # не выше +18 дБ
    web.rc["denon_max_db"] = "мусор"
    W._denon_apply_cfg(mgr)
    assert mgr.max_db == 0.0


def test_web_disabled(web):
    web.rc["denon"] = False
    st, body = _get(web.base + "/denon")
    assert st == 200 and "выключено" in body
    st, body = _get(web.base + "/api/denon/live")
    assert json.loads(body).get("disabled") is True
    st, body = _post(web.base + "/denon/cmd", cmd="status")
    assert json.loads(body)["ok"] is False


def test_web_denon_flow(web):
    fake = web.fake
    # страница без выбранного ресивера
    st, body = _get(web.base + "/denon")
    assert st == 200 and "Denon / Marantz" in body and "/denon/discover" in body and 'value="23"' in body
    assert 'href="/denon"' in body                                               # пункт меню виден, когда марка включена
    # выбор ресивера вручную
    st, body = _post(web.base + "/denon/select", host="127.0.0.1", port=str(fake.port))
    assert st == 200
    assert D.manager.active and D.manager.active.port == fake.port
    t0 = time.time()
    while time.time() - t0 < 5 and not (D.manager.client() and D.manager.client().state.last_update):
        time.sleep(0.05)
    # команды
    st, body = _post(web.base + "/denon/cmd", cmd="status")
    j = json.loads(body)
    assert j["ok"] and j["state"]["power"] is True
    st, body = _post(web.base + "/denon/cmd", cmd="vol_set_db", arg="-45")
    assert json.loads(body)["ok"] and fake.vol == 70
    st, body = _post(web.base + "/denon/cmd", cmd="input", arg="SERVER")
    assert json.loads(body)["ok"] and fake.input == "SERVER"
    st, body = _post(web.base + "/denon/cmd", cmd="net_refresh")
    assert json.loads(body)["ok"] is False                                      # меню ресивера не поддерживается
    # живое состояние
    st, body = _get(web.base + "/api/denon/live")
    j = json.loads(body)
    assert j["ok"] and j["online"] and j["input"] == "SERVER" and j["proto"] == "denon"
    # страница с выбранным ресивером: есть шапка, каталог и тот же endpoint
    st, body = _get(web.base + "/denon")
    assert "pc-power" in body and "/denon/cmd" in body and "pnet-list" not in body and "IRADIO" in body
    assert "NSE" not in body and "NS9" not in body
    assert f"127.0.0.1:{fake.port}" in body
    # «Что играет» для плеера (/api/nowplaying) идёт через тот же менеджер
    st, body = _get(web.base + "/api/nowplaying")
    assert json.loads(body)["ok"] is True


def test_web_browse_play_dlna(web):
    """«▶ Играть на ресивере» из каталога эмулятора: UPnP-push; отказ рендерера — понятная ошибка, а не меню."""
    fake = web.fake
    _post(web.base + "/denon/select", host="127.0.0.1", port=str(fake.port))
    t0 = time.time()
    while time.time() - t0 < 5 and not (D.manager.client() and D.manager.client().state.last_update):
        time.sleep(0.05)
    W = web.W
    trail = json.dumps([{"title": "Музыка", "index": 0}, {"title": "Rock", "index": 0}])
    fake.power, fake.main = False, False
    D.manager.cmd("status")
    with mock.patch("dlna_emu.onkyo.play_url_on_renderer", return_value={"ok": True, "control": "http://x/ctl"}) as p:
        with mock.patch.object(W, "_pause_current", lambda m: None):
            res = W._play_on_receiver(D.manager, "files:/Rock", "03 Track C.flac", "http://127.0.0.1:1/a.flac", 2,
                                      trail)
    assert res["ok"], res
    assert p.call_args.args[0] == "http://127.0.0.1:1/a.flac" and fake.power is True and fake.main is True
    # отказ рендерера → ошибка; следующая попытка снова идёт по UPnP (веб-слой не «отключает» его на 10 минут)
    with mock.patch("dlna_emu.onkyo.play_url_on_renderer", return_value={"ok": False, "error": "нет рендерера"}):
        with mock.patch.object(W, "_pause_current", lambda m: None):
            res = W._play_on_receiver(D.manager, "files:/Rock", "03 Track C.flac", "http://127.0.0.1:1/a.flac", 2,
                                      trail)
    assert not res["ok"]
    with mock.patch("dlna_emu.onkyo.play_url_on_renderer", return_value={"ok": True, "control": "http://x/ctl"}) as p2:
        with mock.patch.object(W, "_pause_current", lambda m: None):
            res = W._play_on_receiver(D.manager, "files:/Rock", "04 Track D.flac", "http://127.0.0.1:1/b.flac", 3,
                                      trail)
    assert res["ok"] and p2.called


def test_web_settings_page(web):
    st, body = _get(web.base + "/settings")
    assert st == 200
    for needle in ('name="rc_denon"', 'name="rc_denon_max_db"', "Denon / Marantz — AVR control protocol",
                   "HEOS-API не"):
        assert needle in body, needle
    assert 'name="rc_denon_sync"' not in body and "NET → Media Server" not in body


def test_web_settings_save(web, tmp_path):
    """POST /settings: флаги и предел громкости Denon попадают в конфиг (в файл и в живой cfg) и применяются."""
    import yaml
    with mock.patch.object(D.DenonManager, "start_auto") as started:
        st, body = _post(web.base + "/settings", rc_denon="1", rc_denon_max_db="7,5",
                         name="DLNA-emu", dlna_port="8200", web_port="8080")
    assert st == 200 and "Сохранено в" in body and "Ошибка записи" not in body
    rc = web.W._cfg()["remote_control"]
    assert rc["denon"] is True
    assert rc["denon_max_db"] == 7.5 and D.manager.max_db == 7.5 and started.called
    saved = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert saved["remote_control"]["denon"] is True and saved["remote_control"]["denon_max_db"] == 7.5
    # предел зажимается в допустимый диапазон, мусор → 0, выключение гасит менеджер
    with mock.patch.object(D.DenonManager, "start_auto"), mock.patch.object(D.DenonManager, "stop_auto") as stopped:
        _post(web.base + "/settings", rc_denon="1", rc_denon_max_db="99", name="DLNA-emu", dlna_port="8200")
        assert web.W._cfg()["remote_control"]["denon_max_db"] == 18.0
        _post(web.base + "/settings", rc_denon="1", rc_denon_max_db="abc", name="DLNA-emu", dlna_port="8200")
        assert web.W._cfg()["remote_control"]["denon_max_db"] == 0.0
        _post(web.base + "/settings", name="DLNA-emu", dlna_port="8200")           # галка «Включить» снята
        assert web.W._cfg()["remote_control"]["denon"] is False and stopped.called


def test_web_all_pages_render_for_each_brand(web):
    """Страницы остальных марок и обзор не сломались от добавления Denon."""
    for brand in ("onkyo", "yamaha", "pioneer"):
        web.rc.clear()
        web.rc[{"onkyo": "eiscp"}.get(brand, brand)] = True
        st, body = _get(web.base + f"/{brand}")
        assert st == 200
        st, body = _get(web.base + "/")
        assert st == 200 and (f'href="/{brand}"' in body)
        assert 'href="/denon"' not in body                                       # Denon выключен — пункта меню нет


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-x"]))
