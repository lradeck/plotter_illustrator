#!/usr/bin/env python3
"""Live-Anzeige fuer den VL53L0X am Tablet und die Shelly AZ Plug.

Bindet nur an 127.0.0.1:8083. Der Prozess braucht Root, weil der CH340
kein /dev/ttyUSB bekommt und nur ueber USB im Userspace gelesen werden kann.
"""

import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import usb.backend.libusb1
import usb.core
import usb.util

HOST = "127.0.0.1"
PORT = 8083
UDP_PORT = 4210
APP_DIR = Path(__file__).resolve().parent
SETTINGS = APP_DIR / "settings.json"
TRACE = APP_DIR / "trace.log"
LIBUSB = "/data/data/com.termux/files/usr/lib/libusb-1.0.so"
PLUG_MODEL = "S3PL-10112EU"
PLUG_SN = "AZW-2447-3AE"
PLUG_MAC = "e4:b3:23:2c:67:d0"
ESP_MAC = "d0:ef:76:ff:ad:58"
CLOSE_MM = 80
LCR = 0x80 | 0x40 | 0x03

backend = usb.backend.libusb1.get_backend(find_library=lambda name: LIBUSB)
lock = threading.Lock()
state = {
    "sensors": [],
    "plug": {
        "sn": PLUG_SN,
        "found": False,
        "on": None,
        "ip": None,
        "power": None,
        "error": "suche im Netz",
    },
    "light": {"on_below_mm": CLOSE_MM, "off_above_mm": CLOSE_MM, "want_on": None, "force": False},
    "sensor": {"on": True},
    "rate_hz": 40,
    "link": "usb",
}
plug_ip = {"ip": None}
wifi_reading = {"mm": None, "ts": 0, "seq": 0, "raw_n": 0, "n": 0, "rate_t": 0, "error": None}
live_mm = {"mm": None, "ts": 0}
usb_seen = {"ts": 0}
plug_kick = threading.Event()
shelly_lock = threading.Lock()
plug_conn = {"c": None, "ip": None}


def ctrl_out(dev, req, val, idx):
    dev.ctrl_transfer(0x40, req, val & 0xFFFF, idx & 0xFFFF, b"", 2000)


def ctrl_in(dev, req, val, n):
    return bytes(dev.ctrl_transfer(0xC0, req, val & 0xFFFF, 0, n, 2000))


def set_baud(dev, baud):
    factor = 1532620800 // baud
    divisor = 3
    while factor > 0xFFF0 and divisor > 0:
        factor >>= 3
        divisor -= 1
    factor = 0x10000 - factor
    divisor |= 0x0080
    ctrl_out(dev, 0x9A, 0x1312, (factor & 0xFF00) | divisor)
    ctrl_out(dev, 0x9A, 0x0F2C, factor & 0xFF)


def open_ch340(dev):
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except (NotImplementedError, usb.core.USBError):
        pass
    dev.set_configuration()
    usb.util.claim_interface(dev, 0)
    cfg = dev.get_active_configuration()
    intf = cfg[(0, 0)]
    ep_in = usb.util.find_descriptor(
        intf,
        custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN
        and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK,
    )
    ctrl_in(dev, 0x5F, 0, 2)
    ctrl_out(dev, 0xA1, 0, 0)
    set_baud(dev, 9600)
    ctrl_in(dev, 0x95, 0x2518, 2)
    ctrl_out(dev, 0x9A, 0x2518, LCR)
    ctrl_in(dev, 0x95, 0x0706, 2)
    ctrl_out(dev, 0xA1, 0x501F, 0xD90A)
    set_baud(dev, 115200)
    ctrl_out(dev, 0x9A, 0x2518, LCR)
    # Pulse EN with GPIO0 released so the sketch runs instead of the bootloader.
    ctrl_out(dev, 0xA4, (~0x40) & 0xFFFF, 0)
    time.sleep(0.08)
    ctrl_out(dev, 0xA4, 0xFFFF, 0)
    time.sleep(0.2)
    return ep_in


def trace(msg):
    line = "%.3f %s\n" % (time.time(), msg)
    try:
        with trace_lock:
            if TRACE.exists() and TRACE.stat().st_size > 2_000_000:
                previous = TRACE.with_name("trace.log.1")
                if previous.exists():
                    previous.unlink()
                TRACE.replace(previous)
            with TRACE.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except OSError:
        pass


trace_lock = threading.Lock()


def take_reading(slot, mm):
    now = time.time()
    via_usb = slot is not wifi_reading
    link = "usb" if via_usb else "wlan"
    prev = slot.get("prev_t")
    if prev and now - prev > 0.15:
        trace("gap %s %.0fms mm %s" % (link, (now - prev) * 1000, mm))
    slot["prev_t"] = now
    if mm >= 8000:
        slot["far_n"] = slot.get("far_n", 0) + 1
        if slot["far_n"] in (1, 10, 50):
            trace("far %s x%d" % (link, slot["far_n"]))
    elif slot.get("far_n", 0):
        trace("near %s after %d far, mm %s" % (link, slot["far_n"], mm))
        slot["far_n"] = 0
    slot["n"] = slot.get("n", 0) + 1
    this = "usb" if via_usb else "wlan"
    with lock:
        if via_usb:
            usb_seen["ts"] = now
        if state.get("link") == this:
            live_mm["mm"] = mm
            live_mm["ts"] = now
            plug_kick.set()
    if now - slot.get("rate_t", 0) >= 1:
        print("rate %d/s" % slot["n"], flush=True)
        slot["n"] = 0
        slot["rate_t"] = now
    with lock:
        hz = state["rate_hz"]
    step = max(1, int(round(40.0 / hz))) if hz else 40
    slot["raw_n"] = slot.get("raw_n", 0) + 1
    if slot["raw_n"] % step:
        return
    slot["mm"] = mm
    slot["error"] = None
    slot["ts"] = now
    slot["seq"] = slot.get("seq", 0) + 1


def reading_card(slot, index, link):
    age = time.time() - slot["ts"] if slot.get("ts") else None
    fresh = slot.get("mm") is not None and age is not None and age < 4
    return {
        "id": index,
        "mm": slot["mm"] if fresh else None,
        "seq": slot.get("seq", 0),
        "link": link,
        "ok": fresh and not slot.get("error"),
        "error": None if fresh else (slot.get("error") or "keine Messung"),
    }


def udp_loop():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", UDP_PORT))
    sock.settimeout(0.5)
    buf = b""
    last_hi = 0
    peer = None
    print("udp %d" % UDP_PORT, flush=True)
    while True:
        try:
            now = time.time()
            if now - last_hi >= 1:
                targets = [("192.168.0.255", UDP_PORT)]
                esp = mac_ip(ESP_MAC)
                if esp:
                    targets.append((esp, UDP_PORT))
                if peer is not None:
                    targets.append(peer)
                for dest in targets:
                    try:
                        sock.sendto(b"hi\n", dest)
                    except OSError:
                        pass
                last_hi = now
            try:
                data, addr = sock.recvfrom(512)
            except socket.timeout:
                continue
            if addr[0] not in ("127.0.0.1", "0.0.0.0"):
                peer = addr
        except Exception as exc:
            print("udp error %s" % exc, flush=True)
            time.sleep(0.2)
            continue
        buf += data
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            text = line.decode("ascii", "replace").strip()
            if text == "mm timeout":
                take_reading(wifi_reading, 8190)
                continue
            if not text.startswith("mm "):
                continue
            try:
                take_reading(wifi_reading, int(text.split()[1]))
            except ValueError:
                continue


def usb_backend():
    return usb.backend.libusb1.get_backend(find_library=lambda name: LIBUSB)


def sensor_loop():
    opened = {}
    last_count = None
    be = backend
    last_rescan = time.time()
    while True:
        find_t = time.time()
        try:
            devices = list(usb.core.find(
                find_all=True, idVendor=0x1A86, idProduct=0x7523, backend=be
            ) or [])
        except Exception as exc:
            devices = []
            trace("usb find err %s" % exc)
        # A libusb context opened before the cable was plugged in stays empty.
        # Build a new one while nothing is open so a later plug-in is seen.
        if not devices and not opened and time.time() - last_rescan > 1:
            be = usb_backend()
            last_rescan = time.time()
            trace("usb rescan")
        find_dt = time.time() - find_t
        if find_dt > 0.05:
            trace("usb find %.0fms devices %d" % (find_dt * 1000, len(devices)))
        if len(devices) != last_count:
            last_count = len(devices)
            print("usb devices %d" % last_count, flush=True)
        seen = set()
        for index, dev in enumerate(devices, start=1):
            key = (dev.bus, dev.address)
            seen.add(key)
            slot = opened.get(key)
            if slot is None:
                slot = {"index": index, "buf": b"", "ep": None, "dev": dev, "mm": None, "error": "verbinde", "ts": 0, "try_t": 0}
                opened[key] = slot
            slot["dev"] = dev
            if slot["ep"] is None and time.time() - slot["try_t"] > 2:
                slot["try_t"] = time.time()
                try:
                    slot["ep"] = open_ch340(dev)
                    slot["error"] = None
                    print("usb open", flush=True)
                except usb.core.USBError as exc:
                    slot["error"] = str(exc)
                    print("usb fail %s" % exc, flush=True)
            if slot["ep"] is None:
                continue
            try:
                _read_usb(slot)
            except Exception as exc:
                slot["error"] = str(exc)
                slot["ep"] = None
                trace("usb read err %s" % exc)
        for key in list(opened):
            if key not in seen:
                opened.pop(key, None)
        _publish_cards(opened)
        if not devices:
            time.sleep(0.3)


def _read_usb(slot):
    read_t = time.time()
    try:
        chunk = bytes(slot["ep"].read(256, timeout=300))
    except usb.core.USBError as exc:
        stalled = time.time() - read_t
        timed_out = getattr(exc, "errno", None) in (None, 110, 10060) or "timed out" in str(exc).lower()
        if timed_out:
            if stalled > 0.2:
                trace("usb read timeout %.0fms" % (stalled * 1000))
            return
        slot["error"] = str(exc)
        slot["ep"] = None
        trace("usb read err %s" % exc)
        return
    read_dt = time.time() - read_t
    if read_dt > 0.2:
        trace("usb read slow %.0fms" % (read_dt * 1000))
    if not slot.get("logged"):
        slot["logged"] = True
        print("usb bytes %r" % chunk[:48], flush=True)
    slot["buf"] += chunk
    while b"\n" in slot["buf"]:
        line, slot["buf"] = slot["buf"].split(b"\n", 1)
        text = line.decode("ascii", "replace").strip()
        if slot.get("lines", 0) < 8:
            slot["lines"] = slot.get("lines", 0) + 1
            print("usb line %s" % text[:80], flush=True)
        if text == "mm timeout":
            take_reading(slot, 8190)
            continue
        if not text.startswith("mm "):
            continue
        try:
            take_reading(slot, int(text.split()[1]))
        except (IndexError, ValueError):
            continue


def _publish_cards(opened):
    with lock:
        mode = state.get("link") or "usb"
    cards = []
    if mode == "wlan":
        card = reading_card(wifi_reading, 1, "wlan")
        if not card["ok"]:
            card["error"] = "kein WLAN"
            card["link"] = "wlan"
        cards.append(card)
    else:
        for key in sorted(opened):
            slot = opened[key]
            if slot.get("ep") is None:
                cards.append({
                    "id": slot["index"],
                    "mm": None,
                    "ok": False,
                    "error": slot.get("error") or "USB nicht verbunden",
                    "link": "usb",
                    "seq": slot.get("seq", 0),
                })
            else:
                card = reading_card(slot, slot["index"], "usb")
                card["link"] = "usb"
                if not card["ok"]:
                    card["error"] = "keine Messung"
                cards.append(card)
        if not cards:
            cards.append({
                "id": 1, "mm": None, "ok": False,
                "error": "USB nicht verbunden", "link": "usb", "seq": 0,
            })
    with lock:
        state["sensors"] = cards


def http_json(url, timeout=4):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def looks_like_plug(info):
    blob = json.dumps(info)
    return info.get("model") == PLUG_MODEL or PLUG_SN in blob or "AZ Plug" in blob


def mac_ip(mac=PLUG_MAC):
    try:
        text = Path("/proc/net/arp").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    want = mac.lower()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[3].lower() == want:
            return parts[0]
    return None


def probe_plug(ip):
    try:
        info = http_json("http://%s/rpc/Shelly.GetDeviceInfo" % ip, timeout=4)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None
    if isinstance(info, dict) and looks_like_plug(info):
        return info
    return None


def subnet_ips():
    return ["192.168.0.%d" % i for i in range(1, 255)]


def refresh_plug():
    ip = plug_ip["ip"] or mac_ip()
    if ip is None:
        found = []

        def check(host):
            sock = socket.socket()
            sock.settimeout(0.8)
            try:
                if sock.connect_ex((host, 80)) != 0:
                    return
            except OSError:
                return
            finally:
                sock.close()
            info = probe_plug(host)
            if info:
                found.append(host)

        hosts = [h for h in subnet_ips() if not h.endswith(".9")]
        with ThreadPoolExecutor(max_workers=32) as pool:
            list(pool.map(check, hosts))
        if not found:
            with lock:
                state["plug"].update({
                    "found": False,
                    "on": None,
                    "ip": None,
                    "power": None,
                    "error": "nicht im Netz",
                })
            return
        ip = found[0]
    plug_ip["ip"] = ip
    try:
        status = plug_request("/rpc/Switch.GetStatus?id=0", block=False)
    except ShellyBusy:
        return
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, http.client.HTTPException):
        plug_ip["ip"] = None
        with lock:
            state["plug"].update({
                "found": False,
                "on": None,
                "ip": None,
                "power": None,
                "error": "nicht im Netz",
            })
        return
    with lock:
        state["plug"].update({
            "found": True,
            "on": bool(status.get("output")),
            "ip": ip,
            "power": status.get("apower"),
            "error": None,
        })


def plug_loop():
    while True:
        try:
            refresh_plug()
        except Exception as exc:
            with lock:
                state["plug"]["error"] = str(exc)
        time.sleep(4 if plug_ip["ip"] else 15)


class ShellyBusy(Exception):
    pass


def plug_request(path, block=True):
    """Switch commands go first. A status poll skips itself if a switch is in progress."""
    ip = plug_ip["ip"]
    if not ip:
        raise OSError("no plug")
    last_err = None
    for _attempt in (1, 2):
        acquired = shelly_lock.acquire(blocking=block)
        if not acquired:
            raise ShellyBusy()
        try:
            conn = plug_conn["c"]
            if conn is None or plug_conn["ip"] != ip:
                conn = http.client.HTTPConnection(ip, 80, timeout=0.4)
                plug_conn["c"] = conn
                plug_conn["ip"] = ip
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                raw = resp.read()
                if resp.status != 200:
                    raise OSError("http %s" % resp.status)
                return json.loads(raw.decode("utf-8", "replace"))
            except Exception as exc:
                last_err = exc
                plug_conn["c"] = None
                try:
                    conn.close()
                except Exception:
                    pass
        finally:
            shelly_lock.release()
    raise last_err


def apply_plug(on, why="logic"):
    ip = plug_ip["ip"]
    if not ip:
        trace("plug %s %s FAIL no-ip" % ("on" if on else "off", why))
        return False
    path = "/rpc/Switch.Set?id=0&on=%s" % ("true" if on else "false")
    started = time.time()
    try:
        plug_request(path)
        ok = True
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, http.client.HTTPException):
        ok = False
    took = time.time() - started
    with lock:
        mm = live_mm["mm"]
        age = time.time() - live_mm["ts"] if live_mm["ts"] else None
        if ok:
            state["plug"]["on"] = bool(on)
            state["plug"]["found"] = True
            state["plug"]["error"] = None
            state["light"]["want_on"] = bool(on)
    trace(
        "plug %s %s mm %s age %s http %.0fms%s"
        % (
            "on" if on else "off",
            why,
            mm,
            ("%.0fms" % (age * 1000)) if age is not None else "none",
            took * 1000,
            "" if ok else " FAIL",
        )
    )
    return ok


def set_plug(on):
    if not plug_ip["ip"]:
        refresh_plug()
    if not plug_ip["ip"]:
        return {"ok": False, "error": "Steckdose nicht im Netz"}
    if not apply_plug(on, "button"):
        return {"ok": False, "error": "Schalten fehlgeschlagen"}
    with lock:
        body = dict(state["plug"])
    body["ok"] = True
    return body


def set_sensor(on):
    with lock:
        state["sensor"]["on"] = bool(on)
        body = dict(state["sensor"])
    body["ok"] = True
    return body


def light_loop():
    """Turn the socket on below the chosen distance and off above it."""
    held = None
    was_force = False
    while True:
        plug_kick.wait(0.01)
        plug_kick.clear()
        with lock:
            enabled = state["sensor"]["on"]
            force = bool(state["light"].get("force"))
            limit = state["light"]["on_below_mm"]
            mm_now = live_mm["mm"]
            fresh = time.time() - live_mm["ts"] < 0.7
        if force:
            was_force = True
            desired = True
            mm = None
            why = "force"
        else:
            if was_force:
                held = None
                was_force = False
            if not enabled:
                held = None
                time.sleep(0.05)
                continue
            mm = mm_now if fresh else None
            if mm is None:
                desired = False
                why = "stale"
            elif mm >= 8000 or mm > limit:
                desired = False
                why = "above"
            elif mm < limit:
                desired = True
                why = "below"
            else:
                desired = held
                why = "hold"
        if desired is not None and desired != held and plug_ip["ip"]:
            ok = apply_plug(desired, why)
            if ok:
                held = desired
                print("light %s at %s mm" % ("on" if desired else "off", mm), flush=True)
        if not plug_kick.is_set():
            time.sleep(0.005)


def mark_event(kind):
    if kind not in ("cover", "uncover"):
        return {"ok": False, "error": "ungueltig"}
    now = time.time()
    with lock:
        mm = live_mm["mm"]
        age = now - live_mm["ts"] if live_mm["ts"] else None
        sensors = list(state["sensors"])
        plug_on = state["plug"]["on"]
        limit = state["light"]["on_below_mm"]
    link = sensors[0].get("link") if sensors else None
    trace(
        "mark %s mm %s age %s link %s plug %s limit %s"
        % (kind, mm, ("%.0fms" % (age * 1000)) if age is not None else "none", link, plug_on, limit)
    )
    return {"ok": True, "event": kind, "mm": mm}


def set_force(on):
    on = bool(on)
    with lock:
        state["light"]["force"] = on
    return {"ok": True, "force": on}


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    mm = data.get("on_below_mm")
    if isinstance(mm, bool) or not isinstance(mm, int):
        return
    if mm < 20 or mm > 400:
        return
    with lock:
        state["light"]["on_below_mm"] = mm
        state["light"]["off_above_mm"] = mm


def save_settings():
    with lock:
        mm = state["light"]["on_below_mm"]
    SETTINGS.write_text(json.dumps({"on_below_mm": mm}) + "\n", encoding="utf-8")


def set_threshold(mm):
    try:
        mm = int(mm)
    except (TypeError, ValueError):
        mm = CLOSE_MM
    if mm < 20:
        mm = 20
    if mm > 400:
        mm = 400
    with lock:
        state["light"]["on_below_mm"] = mm
        state["light"]["off_above_mm"] = mm
    try:
        save_settings()
    except OSError:
        pass
    return {"ok": True, "mm": mm}


def set_link(link):
    link = "wlan" if link == "wlan" else "usb"
    with lock:
        state["link"] = link
        live_mm["mm"] = None
        live_mm["ts"] = 0
    return {"ok": True, "link": link}


def set_rate(hz):
    try:
        hz = int(hz)
    except (TypeError, ValueError):
        hz = 40
    if hz < 1:
        hz = 1
    if hz > 40:
        hz = 40
    with lock:
        state["rate_hz"] = hz
    return {"ok": True, "hz": hz}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _json(self, payload, code=200):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/status":
            with lock:
                payload = json.loads(json.dumps(state))
            self._json(payload)
            return
        if path == "/":
            path = "/index.html"
        file = (APP_DIR / path.lstrip("/")).resolve()
        if not str(file).startswith(str(APP_DIR)) or not file.is_file():
            self.send_error(404)
            return
        kind = "text/html; charset=utf-8"
        if file.suffix == ".json":
            kind = "application/json"
        elif file.suffix == ".svg":
            kind = "image/svg+xml"
        raw = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/api/plug", "/api/sensor", "/api/rate", "/api/threshold", "/api/force", "/api/mark", "/api/link"):
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json({"ok": False, "error": "ungueltig"}, 400)
            return
        if path == "/api/sensor":
            self._json(set_sensor(bool(body.get("on"))))
            return
        if path == "/api/rate":
            self._json(set_rate(body.get("hz")))
            return
        if path == "/api/threshold":
            self._json(set_threshold(body.get("mm")))
            return
        if path == "/api/force":
            self._json(set_force(body.get("on")))
            return
        if path == "/api/mark":
            self._json(mark_event(body.get("event")))
            return
        if path == "/api/link":
            self._json(set_link(body.get("link")))
            return
        self._json(set_plug(bool(body.get("on"))))


def main():
    trace("start")
    load_settings()
    threading.Thread(target=udp_loop, daemon=True).start()
    threading.Thread(target=sensor_loop, daemon=True).start()
    threading.Thread(target=plug_loop, daemon=True).start()
    threading.Thread(target=light_loop, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print("http://%s:%d" % (HOST, PORT), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
