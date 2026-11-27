#!/usr/bin/env python3
"""Expose the CH340 on the tablet as a PTY so esptool can flash the ESP32."""

import array
import fcntl
import os
import pty
import sys
import termios
import threading
import time
import tty

import usb.backend.libusb1
import usb.core
import usb.util

LIB = "/data/data/com.termux/files/usr/lib/libusb-1.0.so"
backend = usb.backend.libusb1.get_backend(find_library=lambda name: LIB)
LCR = 0x80 | 0x40 | 0x03
TIOCMGET = 0x5415
TIOCM_DTR = 0x002
TIOCM_RTS = 0x004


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


def set_lines(dev, dtr, rts):
    bits = (0x20 if dtr else 0) | (0x40 if rts else 0)
    ctrl_out(dev, 0xA4, (~bits) & 0xFFFF, 0)


def main():
    dev = usb.core.find(idVendor=0x1A86, idProduct=0x7523, backend=backend)
    if dev is None:
        print("no ch340", flush=True)
        return 1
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
    ep_out = usb.util.find_descriptor(
        intf,
        custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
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
    set_lines(dev, False, False)

    master, slave = pty.openpty()
    tty.setraw(master)
    name = os.ttyname(slave)
    os.chmod(name, 0o666)
    print("PTY %s" % name, flush=True)

    def usb_to_pty():
        while True:
            try:
                chunk = bytes(ep_in.read(256, timeout=50))
            except usb.core.USBError:
                continue
            if chunk:
                os.write(master, chunk)

    def pty_to_usb():
        while True:
            try:
                chunk = os.read(master, 256)
            except OSError:
                time.sleep(0.01)
                continue
            offset = 0
            while offset < len(chunk):
                piece = chunk[offset:offset + 32]
                ep_out.write(piece, timeout=1000)
                offset += 32

    def lines():
        last = None
        while True:
            buf = array.array("i", [0])
            try:
                fcntl.ioctl(slave, TIOCMGET, buf)
            except OSError:
                time.sleep(0.02)
                continue
            dtr = bool(buf[0] & TIOCM_DTR)
            rts = bool(buf[0] & TIOCM_RTS)
            if (dtr, rts) != last:
                try:
                    set_lines(dev, dtr, rts)
                    last = (dtr, rts)
                except usb.core.USBError:
                    pass
            time.sleep(0.005)

    threading.Thread(target=usb_to_pty, daemon=True).start()
    threading.Thread(target=pty_to_usb, daemon=True).start()
    threading.Thread(target=lines, daemon=True).start()
    while True:
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
