import sys
import time

import usb.core
import usb.util
import usb.backend.libusb1

LIB = "/data/data/com.termux/files/usr/lib/libusb-1.0.so"
backend = usb.backend.libusb1.get_backend(find_library=lambda name: LIB)

LCR = 0x80 | 0x40 | 0x03  # RX, TX, 8 data bits
SCL_DTR = 0x20
SCL_RTS = 0x40


def out(dev, req, val, idx):
    return dev.ctrl_transfer(0x40, req, val & 0xFFFF, idx & 0xFFFF, b"", 2000)


def inp(dev, req, val, n):
    return bytes(dev.ctrl_transfer(0xC0, req, val & 0xFFFF, 0, n, 2000))


def set_baud(dev, baud):
    if baud == 921600:
        divisor, factor = 7, 0xF300
    elif baud == 307200:
        divisor, factor = 7, 0xD900
    else:
        factor = 1532620800 // baud
        divisor = 3
        while factor > 0xFFF0 and divisor > 0:
            factor >>= 3
            divisor -= 1
        factor = 0x10000 - factor
    divisor |= 0x0080
    val1 = (factor & 0xFF00) | divisor
    val2 = factor & 0xFF
    out(dev, 0x9A, 0x1312, val1)
    out(dev, 0x9A, 0x0F2C, val2)


def main():
    dev = usb.core.find(idVendor=0x1A86, idProduct=0x7523, backend=backend)
    if dev is None:
        print("no ch340")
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
    print("ep", hex(ep_in.bEndpointAddress))

    print("ver", inp(dev, 0x5F, 0, 2).hex())
    out(dev, 0xA1, 0, 0)
    set_baud(dev, 9600)
    print("lcr", inp(dev, 0x95, 0x2518, 2).hex())
    out(dev, 0x9A, 0x2518, LCR)
    print("stat", inp(dev, 0x95, 0x0706, 2).hex())
    out(dev, 0xA1, 0x501F, 0xD90A)
    set_baud(dev, 115200)
    out(dev, 0x9A, 0x2518, LCR)
    # DTR and RTS released, so the ESP32 is not held in reset.
    out(dev, 0xA4, (~(0)) & 0xFFFF, 0)
    print("stat2", inp(dev, 0x95, 0x0706, 2).hex())

    end = time.time() + 4
    buf = b""
    while time.time() < end:
        try:
            chunk = bytes(ep_in.read(256, timeout=400))
        except usb.core.USBError:
            continue
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            text = line.decode("ascii", "replace").strip()
            if text:
                print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
