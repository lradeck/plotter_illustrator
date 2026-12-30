#!/usr/bin/env python3
"""Live-Anzeige fuer den VL53L0X am Tablet und die Shelly AZ Plug.

Bindet nur an 127.0.0.1:8083. Der Prozess braucht Root, weil der CH340
kein /dev/ttyUSB bekommt und nur ueber USB im Userspace gelesen werden kann.
"""

import bisect
import http.client
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    import usb.backend.libusb1
    import usb.core
    import usb.util
    _HAS_USB = True
except ImportError:
    usb = None
    _HAS_USB = False

HOST = "127.0.0.1"
PORT = 8083
UDP_PORT = 4210
APP_DIR = Path(__file__).resolve().parent
SETTINGS = APP_DIR / "settings.json"
FLAGS = APP_DIR / "flags.json"
TRACE = APP_DIR / "trace.log"
SENSOR_LOG = APP_DIR / "sensor.log"
LIBUSB = "/data/data/com.termux/files/usr/lib/libusb-1.0.so"
PLUG_MODEL = "S3PL-10112EU"
PLUG_SN = "AZW-2447-3AE"
PLUG_MAC = "e4:b3:23:2c:67:d0"
ESP_MAC = "d0:ef:76:ff:ad:58"
CLOSE_MM = 80
LCR = 0x80 | 0x40 | 0x03

backend = usb.backend.libusb1.get_backend(find_library=lambda name: LIBUSB) if _HAS_USB else None
httpd = {"server": None}
restart = {"flag": False}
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
    "light": {
        "on_min_mm": 5,
        "on_below_mm": CLOSE_MM,
        "off_above_mm": CLOSE_MM,
        "want_on": None,
        "force": False,
        "special": False,
        "cover_delay_ms": 0,
        "uncover_delay_ms": 0,
        "hold_ms": 200,
        "stable_mm": 20,
    },
    "sensor": {"on": True},
    "rate_hz": 40,
    "link": "usb",
}
plug_ip = {"ip": None}
wifi_reading = {"mm": None, "ts": 0, "seq": 0, "raw_n": 0, "n": 0, "rate_t": 0, "error": None}
live_mm = {"mm": None, "ts": 0}
history = []
detect_samples = []
DETECT_S = 1.2
plug_events = []
switch_limits = {}
activation_flags = {}
reinit_at = {"ts": 0}
usb_seen = {"ts": 0}
plug_kick = threading.Event()
scan_kick = threading.Event()
esp_nudge = threading.Event()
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
    return ep_in


def pulse_en(dev):
    """Reset the ESP32 with GPIO0 released so the sketch runs, not the bootloader."""
    ctrl_out(dev, 0xA4, (~0x40) & 0xFFFF, 0)
    time.sleep(0.08)
    ctrl_out(dev, 0xA4, 0xFFFF, 0)
    time.sleep(0.25)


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
sensor_log_lock = threading.Lock()


def sensor_log(msg):
    now = time.time()
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    line = "%s.%03d %s\n" % (stamp, int((now % 1) * 1000), msg)
    try:
        with sensor_log_lock:
            if SENSOR_LOG.exists() and SENSOR_LOG.stat().st_size > 4_000_000:
                previous = SENSOR_LOG.with_name("sensor.log.1")
                if previous.exists():
                    previous.unlink()
                SENSOR_LOG.replace(previous)
            with SENSOR_LOG.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except OSError:
        pass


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
        mode = state.get("link") or "usb"
        usb_fresh = now - usb_seen["ts"] < 1.0
        if via_usb:
            usb_seen["ts"] = now
            usb_fresh = True
        # USB stays preferred while the cable is sending. With no cable,
        # a sensor that is only on Wi-Fi is used without restarting the app.
        use = this == mode or (mode == "usb" and this == "wlan" and not usb_fresh)
        if use:
            live_mm["mm"] = mm
            live_mm["ts"] = now
            history.append((now, mm))
            # Keep every reading for detection. The control loop can miss a
            # short spike when several USB lines arrive before it runs.
            noisy = (now - reinit_at["ts"]) < 0.1 and 0 < mm < 8000
            if not noisy:
                detect_samples.append((now, mm))
                cutoff = now - 2.0
                while detect_samples and detect_samples[0][0] < cutoff:
                    detect_samples.pop(0)
            plug_kick.set()
            plug_on = state["plug"].get("on")
            hold_ms = state["light"].get("hold_ms")
            limit = state["light"].get("on_below_mm")
            floor = state["light"].get("on_min_mm", 5)
            stable_mm = state["light"].get("stable_mm", 20)
        else:
            plug_on = None
            hold_ms = None
            limit = None
            stable_mm = None
    if use:
        sensor_log(
            "mm %s link %s plug %s hold %s min %s limit %s stable %s"
            % (mm, link, plug_on, hold_ms, floor, limit, stable_mm)
        )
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
            if esp_nudge.is_set() or now - last_hi >= 1:
                esp_nudge.clear()
                targets = [(host, UDP_PORT) for host in lan_broadcasts()]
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


def ch340_nodes():
    """Device numbers from sysfs. libusb keeps the list from process start."""
    root = Path("/sys/bus/usb/devices")
    found = []
    if not root.is_dir():
        return found
    for dev in root.iterdir():
        vendor = dev / "idVendor"
        product = dev / "idProduct"
        try:
            if not vendor.is_file():
                continue
            if vendor.read_text().strip().lower() != "1a86":
                continue
            if product.read_text().strip().lower() != "7523":
                continue
            devnum = (dev / "devnum").read_text().strip() if (dev / "devnum").is_file() else ""
            found.append(devnum)
        except OSError:
            continue
    return found


def close_backend(be):
    lib = getattr(be, "lib", None)
    ctx = getattr(be, "ctx", None)
    if lib is None or ctx is None:
        return
    try:
        lib.libusb_exit(ctx)
    except Exception:
        pass


def release_dev(dev):
    try:
        usb.util.dispose_resources(dev)
    except Exception:
        pass


def request_restart(reason):
    if restart["flag"]:
        return
    try:
        tries = int(os.environ.get("SENSOR_USB_RESTARTS", "0") or "0")
    except ValueError:
        tries = 0
    if tries >= 2:
        trace("usb replug still invisible")
        return
    os.environ["SENSOR_USB_RESTARTS"] = str(tries + 1)
    os.environ["PYTHONUNBUFFERED"] = "1"
    restart["flag"] = True
    trace(reason)
    srv = httpd.get("server")
    if srv is not None:
        srv.shutdown()


def ch340_port():
    """Windows gives the CH340 a COM port. libusb cannot take it from that driver."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return None
    for port in list_ports.comports():
        if port.vid == 0x1A86 and port.pid == 0x7523:
            return port.device
    return None


def _read_serial(slot):
    port = slot["ep"]
    waiting = port.in_waiting or 0
    chunk = port.read(waiting or 1)
    if not chunk:
        return
    slot["heard_t"] = time.time()
    slot["buf"] += chunk
    while b"\n" in slot["buf"]:
        line, slot["buf"] = slot["buf"].split(b"\n", 1)
        text = line.decode("ascii", "replace").strip()
        if text == "mm timeout":
            slot["mm_t"] = time.time()
            slot["error"] = None
            take_reading(slot, 8190)
            continue
        if not text.startswith("mm "):
            continue
        try:
            slot["mm_t"] = time.time()
            slot["error"] = None
            take_reading(slot, int(text.split()[1]))
        except (IndexError, ValueError):
            continue


def serial_loop():
    import serial

    opened = {}
    while True:
        name = ch340_port()
        if not name:
            for slot in opened.values():
                port = slot.get("ep")
                if port is not None:
                    try:
                        port.close()
                    except Exception:
                        pass
            opened = {}
            _publish_cards(opened)
            time.sleep(0.4)
            continue
        key = ("com", name)
        if key not in opened:
            for slot in opened.values():
                port = slot.get("ep")
                if port is not None:
                    try:
                        port.close()
                    except Exception:
                        pass
            opened = {key: {
                "index": 1, "buf": b"", "ep": None, "mm": None,
                "error": "verbinde", "ts": 0, "try_t": 0,
            }}
        slot = opened[key]
        if slot["ep"] is None and time.time() - slot["try_t"] > 1:
            slot["try_t"] = time.time()
            try:
                port = serial.Serial()
                port.port = name
                port.baudrate = 115200
                port.timeout = 0.3
                port.dtr = False
                port.rts = False
                port.open()
                port.dtr = False
                port.rts = False
                slot["ep"] = port
                slot["buf"] = b""
                slot["error"] = None
                slot["mm_t"] = time.time()
                slot["heard_t"] = time.time()
                print("serial open %s" % name, flush=True)
            except Exception as exc:
                slot["error"] = str(exc)
                slot["ep"] = None
                print("serial fail %s" % exc, flush=True)
        if slot["ep"] is not None:
            try:
                _read_serial(slot)
            except Exception as exc:
                slot["error"] = str(exc)
                try:
                    slot["ep"].close()
                except Exception:
                    pass
                slot["ep"] = None
                trace("serial read err %s" % exc)
        _publish_cards(opened)
        if slot.get("ep") is None:
            time.sleep(0.3)


def sensor_loop():
    opened = {}
    last_count = None
    be = backend
    miss_since = 0
    while True:
        find_t = time.time()
        try:
            devices = list(usb.core.find(
                find_all=True, idVendor=0x1A86, idProduct=0x7523, backend=be
            ) or [])
        except Exception as exc:
            devices = []
            trace("usb find err %s" % exc)
        # libusb does not notice a cable that was unplugged and plugged back in.
        # sysfs does. If libusb stays blind, restart the process. Do not
        # libusb_exit in this process: that aborts the web server.
        nodes = ch340_nodes()
        if nodes and not devices and not opened:
            if miss_since == 0:
                miss_since = time.time()
            elif time.time() - miss_since > 1.2:
                # Do not call libusb_exit here. On this tablet that destroys a
                # mutex still in use and aborts the whole process, which takes
                # the web page down with it. A fresh process scans USB again.
                trace("usb rescan dev %s" % ",".join(nodes))
                try:
                    devices = list(usb.core.find(
                        find_all=True, idVendor=0x1A86, idProduct=0x7523, backend=be
                    ) or [])
                except Exception as exc:
                    devices = []
                    trace("usb find err %s" % exc)
                if not devices:
                    request_restart("usb replug restart dev %s" % ",".join(nodes))
                    time.sleep(0.5)
        else:
            miss_since = 0
            if devices:
                os.environ["SENSOR_USB_RESTARTS"] = "0"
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
                    slot["mm_t"] = time.time()
                    slot["heard_t"] = time.time()
                    slot["reset_t"] = 0
                    print("usb open", flush=True)
                except Exception as exc:
                    slot["error"] = str(exc)
                    release_dev(dev)
                    print("usb fail %s" % exc, flush=True)
            if slot["ep"] is None:
                continue
            try:
                _read_usb(slot)
            except Exception as exc:
                slot["error"] = str(exc)
                slot["ep"] = None
                trace("usb read err %s" % exc)
                continue
            # No bytes at all means the ESP32 itself is stuck. A board that is
            # still printing is left running: resetting it does not power-cycle
            # the distance chip and only interrupts the retry.
            silent = time.time() - slot.get("heard_t", time.time())
            if silent > 3 and time.time() - slot.get("reset_t", 0) > 8:
                slot["reset_t"] = time.time()
                slot["mm_t"] = time.time()
                slot["heard_t"] = time.time()
                slot["error"] = "Sensor startet"
                slot["buf"] = b""
                trace("usb silent %.0fms reset" % (silent * 1000))
                try:
                    pulse_en(slot["dev"])
                except Exception as exc:
                    slot["error"] = str(exc)
                    slot["ep"] = None
                    trace("usb reset err %s" % exc)
        for key in list(opened):
            if key not in seen:
                release_dev(opened[key].get("dev"))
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
            if stalled > 0.2 and time.time() - slot.get("timeout_t", 0) > 2:
                slot["timeout_t"] = time.time()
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
    slot["heard_t"] = time.time()
    slot["buf"] += chunk
    while b"\n" in slot["buf"]:
        line, slot["buf"] = slot["buf"].split(b"\n", 1)
        text = line.decode("ascii", "replace").strip()
        if slot.get("lines", 0) < 8:
            slot["lines"] = slot.get("lines", 0) + 1
            print("usb line %s" % text[:80], flush=True)
        if "vl53" in text or text.startswith("rst"):
            trace("usb boot %s" % text[:60])
        if "vl53 ok" in text or "vl53 start" in text:
            with lock:
                reinit_at["ts"] = time.time()
        if "vl53 fail" in text and slot.get("mm") is None:
            slot["error"] = "Abstandssensor antwortet nicht"
        if text == "mm timeout":
            slot["mm_t"] = time.time()
            slot["error"] = None
            take_reading(slot, 8190)
            continue
        if not text.startswith("mm "):
            continue
        try:
            slot["mm_t"] = time.time()
            slot["error"] = None
            take_reading(slot, int(text.split()[1]))
        except (IndexError, ValueError):
            continue


def wifi_card():
    card = reading_card(wifi_reading, 1, "wlan")
    if not card["ok"]:
        card["error"] = "kein WLAN"
        card["link"] = "wlan"
    return card


def _publish_cards(opened):
    with lock:
        mode = state.get("link") or "usb"
    cards = []
    now = time.time()
    usb_live = any(
        slot.get("ep") is not None and slot.get("mm") is not None and now - (slot.get("ts") or 0) < 4
        for slot in opened.values()
    )
    # USB is preferred only while it is actually delivering readings.
    # A cable that is open but silent must not hide a sensor that is on Wi-Fi.
    if mode == "wlan" or (mode == "usb" and not usb_live and wifi_card()["ok"]):
        cards.append(wifi_card())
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
                    card["error"] = slot.get("error") or "keine Messung"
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


def lan_broadcasts():
    found = []
    try:
        lines = Path("/proc/net/route").read_text(encoding="utf-8", errors="replace").splitlines()[1:]
    except OSError:
        return ["192.168.0.255"]
    for line in lines:
        parts = line.split()
        if len(parts) < 8 or parts[0] == "lo":
            continue
        try:
            dest = int(parts[1], 16)
            mask = int(parts[7], 16)
        except ValueError:
            continue
        if dest == 0 or mask == 0 or mask == 0xFFFFFFFF:
            continue
        bcast = dest | (~mask & 0xFFFFFFFF)
        ip = socket.inet_ntoa(bcast.to_bytes(4, "little"))
        if not ip.startswith("127.") and ip not in found:
            found.append(ip)
    return found or ["192.168.0.255"]


def subnet_find():
    found = []

    def check(host):
        sock = socket.socket()
        sock.settimeout(1.5)
        try:
            if sock.connect_ex((host, 80)) != 0:
                return
        except OSError:
            return
        finally:
            sock.close()
        if probe_plug(host):
            found.append(host)

    hosts = [h for h in subnet_ips() if not h.endswith(".9")]
    with ThreadPoolExecutor(max_workers=32) as pool:
        list(pool.map(check, hosts))
    return found[0] if found else None


def mark_plug_missing():
    plug_ip["ip"] = None
    with lock:
        state["plug"].update({
            "found": False,
            "on": None,
            "ip": None,
            "power": None,
            "error": "nicht im Netz",
        })


def accept_plug(ip):
    plug_ip["ip"] = ip
    try:
        status = plug_request("/rpc/Switch.GetStatus?id=0", block=False, timeout=2)
    except ShellyBusy:
        return
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, http.client.HTTPException):
        plug_fail["n"] += 1
        if plug_fail["n"] < 3:
            return
        mark_plug_missing()
        return
    plug_fail["n"] = 0
    with lock:
        state["plug"].update({
            "found": True,
            "on": bool(status.get("output")),
            "ip": ip,
            "power": status.get("apower"),
            "error": None,
        })


def refresh_plug(force=False):
    if force:
        with lock:
            state["plug"]["error"] = "suche im Netz"
    candidates = []
    for ip in (None if force else plug_ip["ip"], mac_ip(), "192.168.0.64"):
        if ip and ip not in candidates:
            candidates.append(ip)
    for ip in candidates:
        if probe_plug(ip):
            accept_plug(ip)
            return
    now = time.time()
    if force or now - last_plug_scan["t"] >= 20:
        last_plug_scan["t"] = now
        ip = subnet_find()
        if ip:
            accept_plug(ip)
            return
    if plug_fail["n"] >= 3 or not plug_ip["ip"]:
        mark_plug_missing()


def plug_loop():
    first = True
    while True:
        forced = True if first else scan_kick.wait(5)
        first = False
        scan_kick.clear()
        if forced:
            esp_nudge.set()
        try:
            refresh_plug(force=bool(forced))
        except Exception as exc:
            with lock:
                state["plug"]["error"] = str(exc)


class ShellyBusy(Exception):
    pass


plug_fail = {"n": 0}
last_plug_scan = {"t": 0}


def plug_request(path, block=True, timeout=0.4):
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
            if conn is None or plug_conn["ip"] != ip or plug_conn.get("timeout") != timeout:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                conn = http.client.HTTPConnection(ip, 80, timeout=timeout)
                plug_conn["c"] = conn
                plug_conn["ip"] = ip
                plug_conn["timeout"] = timeout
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
            now = time.time()
            plug_events.append((now, bool(on)))
            switch_limits[round(now, 3)] = {
                "hold_ms": state["light"].get("hold_ms", 150),
                "floor": state["light"].get("on_min_mm", 5),
                "limit": state["light"].get("on_below_mm", 45),
                "stable_mm": state["light"].get("stable_mm", 20),
            }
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
    """Turn the socket on below the chosen distance and off above it.

    Cover and uncover each wait for their own delay. If the distance
    changes back before that delay ends, the plug is left as it is.
    """
    held = None
    was_force = False
    pending = None
    pending_at = 0
    last_ts = 0
    ready = False
    was_special = False
    in_cover = False
    cover_i = 0
    uncover_i = 0
    while True:
        plug_kick.wait(0.01)
        plug_kick.clear()
        with lock:
            enabled = state["sensor"]["on"]
            force = bool(state["light"].get("force"))
            special = bool(state["light"].get("special"))
            limit = state["light"]["on_below_mm"]
            floor = state["light"].get("on_min_mm", 5)
            cover_ms = state["light"]["cover_delay_ms"]
            uncover_ms = state["light"]["uncover_delay_ms"]
            hold_ms = state["light"].get("hold_ms", 200)
            stable_mm = state["light"].get("stable_mm", 20)
            mm_now = live_mm["mm"]
            mm_ts = live_mm["ts"]
            fresh = time.time() - mm_ts < 0.7
        if force:
            was_force = True
            desired = True
            mm = None
            why = "force"
            delay_ms = 0
        else:
            if was_force:
                held = None
                was_force = False
                last_ts = 0
                with lock:
                    detect_samples[:] = []
                ready = False
                in_cover = False
                cover_i = 0
                uncover_i = 0
            if not enabled:
                held = None
                pending = None
                last_ts = 0
                with lock:
                    detect_samples[:] = []
                ready = False
                in_cover = False
                cover_i = 0
                uncover_i = 0
                time.sleep(0.05)
                continue
            mm = mm_now if fresh else None
            if mm is None:
                last_ts = 0
                with lock:
                    detect_samples[:] = []
                ready = False
                desired = False
                why = "stale"
                delay_ms = uncover_ms
            else:
                # The distance chip restarts itself when nothing is in range and
                # the next sample is often a false 0 mm. Ignore close readings
                # for a tenth of a second after that restart. A real cover does
                # not restart the chip, so it still switches on the next samples.
                noisy = (time.time() - reinit_at["ts"]) < 0.1 and 0 < mm < 8000
                with lock:
                    recent_samples = [
                        (ts, val) for ts, val in detect_samples if ts >= mm_ts - DETECT_S
                    ]
                # Turn on after a distance drop into the limits, or after a
                # sustained close stretch. The hold itself is hold_ms and must
                # stay inside the limits, with no dropout.
                need_ms = hold_ms
                ready = cover_ready(recent_samples, need_ms, floor, limit, stable_mm)
                held_ready = hold_ready(recent_samples, need_ms, floor, limit, stable_mm)
                if noisy:
                    desired = held
                    why = "hold"
                    delay_ms = 0
                elif mm < floor or mm > limit or mm >= 8000:
                    desired = False
                    why = "above"
                    delay_ms = uncover_ms
                elif ready or (held and held_ready):
                    # Turn on only when the hold window is complete, in range,
                    # and within the spread. The same spread keeps it on.
                    desired = True
                    why = "below"
                    delay_ms = 0
                elif held:
                    # A short in-range spike is not a new cover. Keep the
                    # uncover countdown running so the plug still turns off
                    # after the set delay.
                    desired = False
                    why = "above"
                    delay_ms = uncover_ms
                else:
                    desired = held
                    why = "hold"
                    delay_ms = 0
            if special and not was_special:
                in_cover = False
                cover_i = 0
                uncover_i = 0
                pending = None
            was_special = special
            if special:
                # Count each real cover and uncover. Skip one, then react once,
                # then skip one again. Cover and uncover are counted apart.
                if mm is None or mm < floor or mm > limit or mm >= 8000:
                    covered = False
                    opened = True
                elif (
                    not ready
                    or (time.time() - reinit_at["ts"]) < 0.1
                ):
                    covered = False
                    opened = False
                else:
                    covered = True
                    opened = False
                if covered and not in_cover:
                    in_cover = True
                    cover_i += 1
                    if cover_i % 2 == 0:
                        desired = True
                        why = "below"
                        delay_ms = cover_ms
                        trace("special cover %d on" % cover_i)
                    else:
                        desired = held
                        why = "hold"
                        delay_ms = 0
                        trace("special cover %d skip" % cover_i)
                elif opened and in_cover:
                    in_cover = False
                    uncover_i += 1
                    if uncover_i % 2 == 0:
                        desired = False
                        why = "stale" if mm is None else "above"
                        delay_ms = uncover_ms
                        trace("special uncover %d off" % uncover_i)
                    else:
                        desired = held
                        why = "hold"
                        delay_ms = 0
                        trace("special uncover %d skip" % uncover_i)
                elif in_cover and cover_i % 2 == 0:
                    desired = True
                    why = "below"
                    delay_ms = cover_ms
                elif not in_cover and uncover_i and uncover_i % 2 == 0:
                    desired = False
                    why = "stale" if mm is None else "above"
                    delay_ms = uncover_ms
                else:
                    desired = held
                    why = "hold"
                    delay_ms = 0
        if desired is not None and desired != held and plug_ip["ip"]:
            now = time.time()
            if pending != desired:
                pending = desired
                pending_at = now
            if (now - pending_at) * 1000 + 1 >= delay_ms:
                ok = apply_plug(desired, "%s %dms" % (why, delay_ms))
                if ok:
                    held = desired
                    pending = None
                    print("light %s at %s mm" % ("on" if desired else "off", mm), flush=True)
                    sensor_log(
                        "switch %s mm %s why %s hold %s min %s limit %s stable %s"
                        % (
                            "on" if desired else "off",
                            mm,
                            why,
                            state["light"].get("hold_ms"),
                            state["light"].get("on_min_mm", 5),
                            state["light"].get("on_below_mm"),
                            state["light"].get("stable_mm", 20),
                        )
                    )
        else:
            pending = None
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


def set_special(on):
    on = bool(on)
    with lock:
        state["light"]["special"] = on
    return {"ok": True, "special": on}


def hold_window(samples, hold_ms):
    """Readings that cover the latest hold interval, including dropouts."""
    if len(samples) < 2:
        return None
    if hold_ms <= 0:
        return samples[-2:]
    last = samples[-1][0]
    start = None
    for i in range(len(samples) - 1, -1, -1):
        if (last - samples[i][0]) * 1000 >= hold_ms:
            start = i
            break
    if start is None:
        return None
    return samples[start:]


def hold_ready(samples, hold_ms, floor, limit, stable_mm):
    """True when every reading in the hold interval is in range.

    A 0 mm dropout, a gap longer than the hold interval, a value outside
    the limits, or a spread above stable_mm fails the interval.
    stable_mm None skips the spread check.
    """
    window = hold_window(samples, hold_ms)
    if not window:
        return False
    if hold_ms > 0:
        for i in range(1, len(window)):
            if (window[i][0] - window[i - 1][0]) * 1000 > hold_ms:
                return False
    vals = [mm for _ts, mm in window]
    if any(mm < floor or mm > limit for mm in vals):
        return False
    if stable_mm is not None and max(vals) - min(vals) > stable_mm:
        return False
    return True


FAR_MM = 100


def drop_ready(samples, hold_ms, floor, limit, stable_mm):
    """True after the distance falls from far into the band and then holds.

    The drop is the fall from a reading at or above FAR_MM into the limits.
    A single undershoot below the floor may happen before the band is entered.
    After that entry every reading must stay inside the limits for hold_ms,
    with no gap and with spread at most stable_mm. The far readings themselves
    are not part of that hold window.
    """
    if len(samples) < 2:
        return False
    last_far = None
    for i, (_ts, mm) in enumerate(samples):
        if mm >= FAR_MM:
            last_far = i
    if last_far is None:
        return False
    entry = None
    for i in range(last_far + 1, len(samples)):
        mm = samples[i][1]
        if mm < floor:
            if entry is None:
                continue
            return False
        if floor <= mm <= limit:
            if entry is None:
                entry = i
            continue
        if entry is None:
            continue
        return False
    if entry is None:
        return False
    if samples[last_far][1] - samples[entry][1] <= 0:
        return False
    return hold_ready(samples[entry:], hold_ms, floor, limit, stable_mm)


def low_ready(samples, hold_ms, floor, limit, stable_mm):
    """True when the hold is ready after a sustained stretch below the floor."""
    if not hold_ready(samples, hold_ms, floor, limit, stable_mm):
        return False
    window = hold_window(samples, hold_ms)
    if not window:
        return False
    start = window[0][0]
    before = [(ts, mm) for ts, mm in samples if ts < start]
    if not before:
        return False
    low_ms = max(hold_ms * 2, 300)
    run_start = None
    best = 0
    for ts, mm in before:
        if mm < floor:
            if run_start is None:
                run_start = ts
            best = max(best, (ts - run_start) * 1000)
        else:
            run_start = None
    return best >= low_ms


def cover_ready(samples, hold_ms, floor, limit, stable_mm):
    """True when a cover arrived by a distance drop or from a close stretch.

    Hovering already inside the band does not turn the plug on.
    """
    return drop_ready(samples, hold_ms, floor, limit, stable_mm) or low_ready(
        samples, hold_ms, floor, limit, stable_mm
    )


def clamp_hold(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 200
    value = int(value)
    if value < 0:
        value = 0
    if value > 1000:
        value = 1000
    return value


def clamp_stable(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 20
    value = int(value)
    if value < 0:
        value = 0
    if value > 40:
        value = 40
    return value


def clamp_delay(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    value = int(value)
    if value < 0:
        value = 0
    if value > 5000:
        value = 5000
    return int(round(value / 100.0)) * 100


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    mm = data.get("on_below_mm")
    with lock:
        if not isinstance(mm, bool) and isinstance(mm, int) and 2 <= mm <= 400:
            state["light"]["on_below_mm"] = mm
            state["light"]["off_above_mm"] = mm
        floor = data.get("on_min_mm", 5)
        if not isinstance(floor, bool) and isinstance(floor, int) and 1 <= floor <= 399:
            state["light"]["on_min_mm"] = floor
        if state["light"]["on_min_mm"] >= state["light"]["on_below_mm"]:
            state["light"]["on_min_mm"] = max(1, state["light"]["on_below_mm"] - 1)
        state["light"]["cover_delay_ms"] = clamp_delay(data.get("cover_delay_ms", 0))
        state["light"]["uncover_delay_ms"] = clamp_delay(data.get("uncover_delay_ms", 0))
        if "hold_ms" in data:
            state["light"]["hold_ms"] = clamp_hold(data.get("hold_ms"))
        if "stable_mm" in data:
            state["light"]["stable_mm"] = clamp_stable(data.get("stable_mm"))


def save_settings():
    with lock:
        payload = {
            "on_min_mm": state["light"]["on_min_mm"],
            "on_below_mm": state["light"]["on_below_mm"],
            "cover_delay_ms": state["light"]["cover_delay_ms"],
            "uncover_delay_ms": state["light"]["uncover_delay_ms"],
            "hold_ms": state["light"]["hold_ms"],
            "stable_mm": state["light"].get("stable_mm", 20),
        }
    SETTINGS.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def clamp_mm(value, fallback, low, high):
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = fallback
    if value < low:
        value = low
    if value > high:
        value = high
    return value


def set_threshold(mm=None, minimum=None):
    with lock:
        floor = state["light"].get("on_min_mm", 5)
        top = state["light"]["on_below_mm"]
        if minimum is not None:
            floor = clamp_mm(minimum, floor, 1, 399)
        if mm is not None:
            top = clamp_mm(mm, top, 2, 400)
        if floor >= top:
            if minimum is not None and mm is None:
                floor = top - 1
            else:
                top = floor + 1
        state["light"]["on_min_mm"] = floor
        state["light"]["on_below_mm"] = top
        state["light"]["off_above_mm"] = top
        body = {"ok": True, "min": floor, "mm": top}
    try:
        save_settings()
    except OSError:
        pass
    return body


def set_delays(cover, uncover, hold=None, stable=None):
    with lock:
        if cover is not None:
            state["light"]["cover_delay_ms"] = clamp_delay(cover)
        if uncover is not None:
            state["light"]["uncover_delay_ms"] = clamp_delay(uncover)
        if hold is not None:
            state["light"]["hold_ms"] = clamp_hold(hold)
        if stable is not None:
            state["light"]["stable_mm"] = clamp_stable(stable)
        body = {
            "ok": True,
            "cover_delay_ms": state["light"]["cover_delay_ms"],
            "uncover_delay_ms": state["light"]["uncover_delay_ms"],
            "hold_ms": state["light"]["hold_ms"],
            "stable_mm": state["light"].get("stable_mm", 20),
        }
    try:
        save_settings()
    except OSError:
        pass
    return body


def request_scan():
    esp_nudge.set()
    scan_kick.set()
    with lock:
        if not state["plug"]["found"]:
            state["plug"]["error"] = "suche im Netz"
    return {"ok": True}


def set_link(link):
    link = "wlan" if link == "wlan" else "usb"
    with lock:
        state["link"] = link
        live_mm["mm"] = None
        live_mm["ts"] = 0
        history[:] = []
        detect_samples[:] = []
        plug_events[:] = []
        switch_limits.clear()
    return {"ok": True, "link": link}


def flag_key(ts):
    return "%.3f" % ts


def load_flags():
    if not FLAGS.exists():
        return
    try:
        raw = json.loads(FLAGS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    loaded = {}
    if isinstance(raw, dict):
        for key, mark in raw.items():
            if mark in ("ok", "bad"):
                loaded[str(key)] = mark
    with lock:
        activation_flags.clear()
        activation_flags.update(loaded)


def save_flags():
    with lock:
        payload = dict(activation_flags)
    FLAGS.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def limits_at(on_ts, fallback):
    key = round(on_ts, 3)
    if key in switch_limits:
        return switch_limits[key]
    best = None
    best_dist = 0.05
    for ts, item in switch_limits.items():
        dist = abs(ts - on_ts)
        if dist < best_dist:
            best_dist = dist
            best = item
    return best or fallback


def detection_start(samples, on_ts, hold_ms, floor, limit, stable_mm):
    """Start of the hold calculation that led to this plug-on."""
    buf = []
    ready_start = None
    for ts, mm in samples:
        if ts > on_ts:
            break
        if ts < on_ts - 2.0:
            continue
        buf.append((ts, mm))
        while buf and buf[0][0] < ts - DETECT_S:
            buf.pop(0)
        if cover_ready(buf, hold_ms, floor, limit, stable_mm) or hold_ready(
            buf, hold_ms, floor, limit, stable_mm
        ):
            window = hold_window(buf, hold_ms)
            if window:
                ready_start = window[0][0]
    if ready_start is not None:
        return ready_start
    return on_ts - (hold_ms / 1000.0)


def interval_mark(flags, start, on_ts):
    direct = flags.get(flag_key(start)) or flags.get(flag_key(on_ts))
    if direct:
        return direct
    for key, mark in flags.items():
        try:
            ts = float(key)
        except ValueError:
            continue
        if abs(ts - on_ts) <= 0.15 or abs(ts - start) <= 0.15:
            return mark
    return None


def lead_samples(samples, times, on_ts):
    if not samples:
        return []
    left = bisect.bisect_left(times, on_ts - 2.0)
    right = bisect.bisect_right(times, on_ts)
    return samples[left:right]


def detection_intervals(samples, events, flags, fallback):
    intervals = []
    times = [ts for ts, _mm in samples]
    open_on = None
    for ts, on in events:
        if on:
            open_on = ts
            continue
        if open_on is None:
            continue
        limits = limits_at(open_on, fallback)
        start = detection_start(
            lead_samples(samples, times, open_on),
            open_on,
            limits["hold_ms"],
            limits["floor"],
            limits["limit"],
            limits["stable_mm"],
        )
        intervals.append({
            "start": round(start, 3),
            "end": round(open_on, 3),
            "on": round(open_on, 3),
            "off": round(ts, 3),
            "mark": interval_mark(flags, start, open_on),
        })
        open_on = None
    if open_on is not None:
        limits = limits_at(open_on, fallback)
        start = detection_start(
            lead_samples(samples, times, open_on),
            open_on,
            limits["hold_ms"],
            limits["floor"],
            limits["limit"],
            limits["stable_mm"],
        )
        intervals.append({
            "start": round(start, 3),
            "end": round(open_on, 3),
            "on": round(open_on, 3),
            "off": None,
            "mark": interval_mark(flags, start, open_on),
        })
    return intervals


def current_limits():
    return {
        "hold_ms": state["light"].get("hold_ms", 150),
        "floor": state["light"].get("on_min_mm", 5),
        "limit": state["light"].get("on_below_mm", 45),
        "stable_mm": state["light"].get("stable_mm", 20),
    }


def nearest_detection(ts, intervals):
    inside = None
    best = None
    best_dist = 1.0
    for item in intervals:
        if item["start"] - 0.05 <= ts <= item["end"] + 0.05:
            inside = item
        for key in (item["start"], item["end"], item["on"]):
            dist = abs(key - ts)
            if dist < best_dist:
                best_dist = dist
                best = item
    return inside or best


def set_flag(ts, mark):
    try:
        ts = float(ts)
    except (TypeError, ValueError):
        return {"ok": False, "error": "ungueltig"}
    if mark not in ("ok", "bad", "", None):
        return {"ok": False, "error": "ungueltig"}
    with lock:
        samples = list(history)
        events = list(plug_events)
        flags = dict(activation_flags)
        fallback = current_limits()
    intervals = detection_intervals(samples, events, flags, fallback)
    item = nearest_detection(ts, intervals)
    if item is None:
        return {"ok": False, "error": "kein Intervall"}
    key = flag_key(item["start"])
    old_key = flag_key(item["on"])
    with lock:
        if mark in ("ok", "bad"):
            activation_flags[key] = mark
        else:
            activation_flags.pop(key, None)
        if old_key != key:
            activation_flags.pop(old_key, None)
        flags = dict(activation_flags)
        events = list(plug_events)
        samples = list(history)
        fallback = current_limits()
    try:
        save_flags()
    except OSError:
        return {"ok": False, "error": "speichern fehlgeschlagen"}
    return {
        "ok": True,
        "on": round(item["start"], 3),
        "mark": mark or None,
        "intervals": detection_intervals(samples, events, flags, fallback),
    }


def history_payload(after=None):
    with lock:
        if after is None:
            points = [{"t": round(ts, 3), "mm": mm} for ts, mm in history]
            events = [{"t": round(ts, 3), "on": on} for ts, on in plug_events]
        else:
            points = [{"t": round(ts, 3), "mm": mm} for ts, mm in history if ts > after]
            events = [{"t": round(ts, 3), "on": on} for ts, on in plug_events if ts > after]
        flags = dict(activation_flags)
        all_events = list(plug_events)
        samples = list(history)
        fallback = current_limits()
        start = history[0][0] if history else None
        end = history[-1][0] if history else None
    span = round(end - start, 3) if start is not None and end is not None else 0
    return {
        "ok": True,
        "complete": True,
        "seconds": span,
        "points": points,
        "events": events,
        "intervals": detection_intervals(samples, all_events, flags, fallback),
    }


def parse_log_ts(date, clock):
    if "." in clock:
        base, frac = clock.split(".", 1)
        ts = time.mktime(time.strptime(date + " " + base, "%Y-%m-%d %H:%M:%S"))
        ts += int((frac + "000")[:3]) / 1000.0
        return ts
    return time.mktime(time.strptime(date + " " + clock, "%Y-%m-%d %H:%M:%S"))


def parse_switch_limits(parts):
    values = {}
    for i, part in enumerate(parts):
        if part in ("hold", "min", "limit", "stable") and i + 1 < len(parts):
            try:
                values[part] = int(parts[i + 1])
            except ValueError:
                return None
    if not all(key in values for key in ("hold", "min", "limit", "stable")):
        return None
    return {
        "hold_ms": values["hold"],
        "floor": values["min"],
        "limit": values["limit"],
        "stable_mm": values["stable"],
    }


def read_log_history(path, loaded, switches):
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            ts = parse_log_ts(parts[0], parts[1])
        except (ValueError, OverflowError):
            continue
        if parts[2] == "mm" and len(parts) >= 4:
            try:
                loaded.append((ts, int(parts[3])))
            except ValueError:
                continue
        elif parts[2] == "switch" and parts[3] in ("on", "off"):
            switches.append((ts, parts[3] == "on"))
            if parts[3] == "on":
                parsed = parse_switch_limits(parts)
                if parsed:
                    switch_limits[round(ts, 3)] = parsed


def load_history():
    loaded = []
    switches = []
    switch_limits.clear()
    read_log_history(SENSOR_LOG.with_name("sensor.log.1"), loaded, switches)
    read_log_history(SENSOR_LOG, loaded, switches)
    with lock:
        history[:] = loaded
        plug_events[:] = switches
        detect_samples[:] = []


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
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/status":
            with lock:
                payload = json.loads(json.dumps(state))
            self._json(payload)
            return
        if path == "/api/history":
            after = None
            raw_after = parse_qs(parsed.query).get("after", [None])[0]
            if raw_after not in (None, ""):
                try:
                    after = float(raw_after)
                except ValueError:
                    after = None
            self._json(history_payload(after))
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
        elif file.suffix == ".js":
            kind = "text/javascript; charset=utf-8"
        elif file.suffix == ".png":
            kind = "image/png"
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
        if path not in ("/api/plug", "/api/sensor", "/api/rate", "/api/threshold", "/api/force", "/api/special", "/api/mark", "/api/flag", "/api/link", "/api/delay", "/api/scan"):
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
            self._json(set_threshold(body.get("mm"), body.get("min")))
            return
        if path == "/api/force":
            self._json(set_force(body.get("on")))
            return
        if path == "/api/special":
            self._json(set_special(body.get("on")))
            return
        if path == "/api/mark":
            self._json(mark_event(body.get("event")))
            return
        if path == "/api/flag":
            self._json(set_flag(body.get("t"), body.get("mark")))
            return
        if path == "/api/link":
            self._json(set_link(body.get("link")))
            return
        if path == "/api/delay":
            self._json(
                set_delays(
                    body.get("cover"),
                    body.get("uncover"),
                    body.get("hold"),
                    body.get("stable"),
                )
            )
            return
        if path == "/api/scan":
            self._json(request_scan())
            return
        self._json(set_plug(bool(body.get("on"))))


def main():
    trace("start")
    sensor_log("start")
    load_settings()
    load_flags()
    load_history()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd["server"] = server
    threading.Thread(target=udp_loop, daemon=True).start()
    if sys.platform == "win32":
        threading.Thread(target=serial_loop, daemon=True).start()
    else:
        threading.Thread(target=sensor_loop, daemon=True).start()
    threading.Thread(target=plug_loop, daemon=True).start()
    threading.Thread(target=light_loop, daemon=True).start()
    print("http://%s:%d" % (HOST, PORT), flush=True)
    server.serve_forever()
    server.server_close()
    if restart["flag"]:
        os.execv(sys.executable, [sys.executable] + sys.argv)


if __name__ == "__main__":
    main()
