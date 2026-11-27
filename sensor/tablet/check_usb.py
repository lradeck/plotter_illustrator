import usb.backend.libusb1
import usb.core

LIBUSB = "/data/data/com.termux/files/usr/lib/libusb-1.0.so"
backend = usb.backend.libusb1.get_backend(find_library=lambda name: LIBUSB)
found = list(usb.core.find(find_all=True, idVendor=0x1A86, idProduct=0x7523, backend=backend) or [])
print("ch340 %d" % len(found))
