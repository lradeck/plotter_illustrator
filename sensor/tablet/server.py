#!/usr/bin/env python3
"""Live-Anzeige fuer den VL53L0X am Tablet und die Shelly AZ Plug.

Bindet nur an 127.0.0.1:8083. Der Prozess braucht Root, weil der CH340
kein /dev/ttyUSB bekommt und nur ueber USB im Userspace gelesen werden kann.
"""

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
TRACE = APP_DIR / "trace.log"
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
        "on_below_mm": CLOSE_MM,
        "off_above_mm": CLOSE_MM,
        "want_on": None,
        "force": False,
        "special": False,
        "cover_delay_ms": 0,
        "uncover_delay_ms": 0,
    },
    "sensor": {"on": True},
    "rate_hz": 40,
    "link": "usb",
}
plug_ip = {"ip": None}
wifi_reading = {"mm": None, "ts": 0, "seq": 0, "raw_n": 0, "n": 0, "rate_t": 0, "error": None}
live_mm = {"mm": None, "ts": 0}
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
    close_run = 0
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
            cover_ms = state["light"]["cover_delay_ms"]
            uncover_ms = state["light"]["uncover_delay_ms"]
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
                close_run = 0
                in_cover = False
                cover_i = 0
                uncover_i = 0
            if not enabled:
                held = None
                pending = None
                last_ts = 0
                close_run = 0
                in_cover = False
                cover_i = 0
                uncover_i = 0
                time.sleep(0.05)
                continue
            mm = mm_now if fresh else None
            if mm is None:
                last_ts = 0
                close_run = 0
                desired = False
                why = "stale"
                delay_ms = uncover_ms
            else:
                # The distance chip restarts itself when nothing is in range and
                # the next sample is often a false 0 mm. Ignore close readings
                # for a tenth of a second after that restart. A real cover does
                # not restart the chip, so it still switches on the next samples.
                noisy = (time.time() - reinit_at["ts"]) < 0.1 and 0 < mm < 8000
                if mm_ts != last_ts:
                    last_ts = mm_ts
                    if noisy or mm <= 0:
                        pass
                    elif mm < limit:
                        close_run += 1
                    else:
                        close_run = 0
                if noisy or mm <= 0:
                    desired = held
                    why = "hold"
                    delay_ms = 0
                elif mm >= 8000 or mm > limit:
                    desired = False
                    why = "above"
                    delay_ms = uncover_ms
                elif close_run >= 2:
                    desired = True
                    why = "below"
                    delay_ms = cover_ms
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
                if mm is None or mm >= 8000 or (mm > limit):
                    covered = False
                    opened = True
                elif mm <= 0 or close_run < 2 or (time.time() - reinit_at["ts"]) < 0.1:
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
        if not isinstance(mm, bool) and isinstance(mm, int) and 20 <= mm <= 400:
            state["light"]["on_below_mm"] = mm
            state["light"]["off_above_mm"] = mm
        state["light"]["cover_delay_ms"] = clamp_delay(data.get("cover_delay_ms", 0))
        state["light"]["uncover_delay_ms"] = clamp_delay(data.get("uncover_delay_ms", 0))


def save_settings():
    with lock:
        payload = {
            "on_below_mm": state["light"]["on_below_mm"],
            "cover_delay_ms": state["light"]["cover_delay_ms"],
            "uncover_delay_ms": state["light"]["uncover_delay_ms"],
        }
    SETTINGS.write_text(json.dumps(payload) + "\n", encoding="utf-8")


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


def set_delays(cover, uncover):
    with lock:
        if cover is not None:
            state["light"]["cover_delay_ms"] = clamp_delay(cover)
        if uncover is not None:
            state["light"]["uncover_delay_ms"] = clamp_delay(uncover)
        body = {
            "ok": True,
            "cover_delay_ms": state["light"]["cover_delay_ms"],
            "uncover_delay_ms": state["light"]["uncover_delay_ms"],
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
        if path not in ("/api/plug", "/api/sensor", "/api/rate", "/api/threshold", "/api/force", "/api/special", "/api/mark", "/api/link", "/api/delay", "/api/scan"):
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
        if path == "/api/special":
            self._json(set_special(body.get("on")))
            return
        if path == "/api/mark":
            self._json(mark_event(body.get("event")))
            return
        if path == "/api/link":
            self._json(set_link(body.get("link")))
            return
        if path == "/api/delay":
            self._json(set_delays(body.get("cover"), body.get("uncover")))
            return
        if path == "/api/scan":
            self._json(request_scan())
            return
        self._json(set_plug(bool(body.get("on"))))


def main():
    trace("start")
    load_settings()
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
