#!/usr/bin/env python3
"""CH340 on the tablet as an RFC2217 serial port for esptool on the PC."""

import socket
import sys
import threading
import time

usb_lock = threading.Lock()

import usb.backend.libusb1
import usb.core
import usb.util

LIB = "/data/data/com.termux/files/usr/lib/libusb-1.0.so"
backend = usb.backend.libusb1.get_backend(find_library=lambda name: LIB)
LCR = 0x80 | 0x40 | 0x03
IAC = 255
SB = 250
SE = 240
WILL = 251
DO = 253
COM = 44
SET_BAUD = 1
SET_DATASIZE = 2
SET_PARITY = 3
SET_STOPSIZE = 4
SET_CONTROL = 5
PURGE = 12
DTR_ON = 8
DTR_OFF = 9
RTS_ON = 11
RTS_OFF = 12


def ctrl_out(dev, req, val, idx):
    with usb_lock:
        dev.ctrl_transfer(0x40, req, val & 0xFFFF, idx & 0xFFFF, b"", 2000)


def ctrl_in(dev, req, val, n):
    with usb_lock:
        return bytes(dev.ctrl_transfer(0xC0, req, val & 0xFFFF, 0, n, 2000))


def set_baud(dev, baud):
    if baud < 300:
        baud = 115200
    factor = 1532620800 // baud
    divisor = 3
    while factor > 0xFFF0 and divisor > 0:
        factor >>= 3
        divisor -= 1
    factor = 0x10000 - factor
    divisor |= 0x0080
    ctrl_out(dev, 0x9A, 0x1312, (factor & 0xFF00) | divisor)
    ctrl_out(dev, 0x9A, 0x0F2C, factor & 0xFF)


def set_lines(dev, dtr, rts):
    bits = (0x20 if dtr else 0) | (0x40 if rts else 0)
    ctrl_out(dev, 0xA4, (~bits) & 0xFFFF, 0)
    print("lines dtr=%s rts=%s" % (dtr, rts), flush=True)


def enter_bootloader(dev):
    set_lines(dev, False, True)
    time.sleep(0.12)
    set_lines(dev, True, False)
    time.sleep(0.08)
    set_lines(dev, False, False)


def open_chip():
    devs = list(usb.core.find(
        find_all=True, idVendor=0x1A86, idProduct=0x7523, backend=backend
    ) or [])
    print("found %d" % len(devs), flush=True)
    dev = devs[0] if devs else None
    if dev is None:
        raise SystemExit("no ch340")
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except (NotImplementedError, usb.core.USBError):
        pass
    dev.set_configuration()
    usb.util.claim_interface(dev, 0)
    cfg = dev.get_active_configuration()
    intf = cfg[(0, 0)]

    def bulk(direction):
        return usb.util.find_descriptor(
            intf,
            custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == direction
            and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK,
        )

    ep_in = bulk(usb.util.ENDPOINT_IN)
    ep_out = bulk(usb.util.ENDPOINT_OUT)
    ctrl_in(dev, 0x5F, 0, 2)
    ctrl_out(dev, 0xA1, 0, 0)
    set_baud(dev, 9600)
    ctrl_in(dev, 0x95, 0x2518, 2)
    ctrl_out(dev, 0x9A, 0x2518, LCR)
    ctrl_in(dev, 0x95, 0x0706, 2)
    ctrl_out(dev, 0xA1, 0x501F, 0xD90A)
    set_baud(dev, 115200)
    ctrl_out(dev, 0x9A, 0x2518, LCR)
    set_lines(dev, False, False)
    return dev, ep_in, ep_out


def sub(cmd, payload=b""):
    return bytes([IAC, SB, COM, cmd]) + payload + bytes([IAC, SE])


def main():
    dev, ep_in, ep_out = open_chip()
    lines = {"dtr": False, "rts": False}
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", 2217))
    server.listen(1)
    print("rfc2217 2217", flush=True)
    conn, addr = server.accept()
    conn.settimeout(0.05)
    print("client %s" % (addr,), flush=True)
    enter_bootloader(dev)

    def usb_to_net():
        while True:
            try:
                with usb_lock:
                    chunk = bytes(ep_in.read(256, timeout=30))
            except usb.core.USBError:
                continue
            if not chunk:
                continue
            out = bytearray()
            for byte in chunk:
                out.append(byte)
                if byte == IAC:
                    out.append(IAC)
            try:
                conn.sendall(out)
            except OSError:
                return

    buf = bytearray()
    while True:
        try:
            chunk = bytes(ep_in.read(256, timeout=20))
        except usb.core.USBError:
            chunk = b""
        if chunk:
            out = bytearray()
            for byte in chunk:
                out.append(byte)
                if byte == IAC:
                    out.append(IAC)
            try:
                conn.sendall(out)
            except OSError:
                break
        try:
            data = conn.recv(1024)
        except socket.timeout:
            continue
        except OSError:
            break
        if not data:
            break
        buf.extend(data)
        plain = bytearray()
        i = 0
        while i < len(buf):
            if buf[i] != IAC:
                plain.append(buf[i])
                i += 1
                continue
            if i + 1 >= len(buf):
                break
            cmd = buf[i + 1]
            if cmd == IAC:
                plain.append(IAC)
                i += 2
                continue
            if cmd in (WILL, DO, 252, 254) and i + 2 < len(buf):
                if cmd in (WILL, DO) and buf[i + 2] == COM:
                    which = DO if cmd == WILL else WILL
                    try:
                        conn.sendall(bytes([IAC, which, COM]))
                    except OSError:
                        return
                i += 3
                continue
            if cmd == SB:
                end = buf.find(bytes([IAC, SE]), i + 2)
                if end < 0:
                    break
                body = bytes(buf[i + 2:end])
                i = end + 2
                if len(body) >= 2 and body[0] == COM:
                    opt = body[1]
                    payload = body[2:]
                    if opt == SET_BAUD and len(payload) == 4:
                        baud = int.from_bytes(payload, "big")
                        try:
                            set_baud(dev, baud)
                        except usb.core.USBError:
                            pass
                    elif opt == SET_CONTROL and payload:
                        value = payload[0]
                        if value == DTR_ON:
                            lines["dtr"] = True
                        elif value == DTR_OFF:
                            lines["dtr"] = False
                        elif value == RTS_ON:
                            lines["rts"] = True
                        elif value == RTS_OFF:
                            lines["rts"] = False
                        try:
                            set_lines(dev, lines["dtr"], lines["rts"])
                        except usb.core.USBError:
                            pass
                    if opt < 100:
                        try:
                            conn.sendall(sub(opt + 100, payload))
                        except OSError:
                            return
                continue
            i += 2
        del buf[:i]
        if plain:
            raw = bytes(plain)
            offset = 0
            while offset < len(raw):
                piece = raw[offset:offset + 32]
                try:
                    with usb_lock:
                        ep_out.write(piece, timeout=1000)
                except usb.core.USBError:
                    break
                offset += 32
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
