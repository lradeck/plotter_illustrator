"""Serve the latest VL53L0X reading from the ESP32 on COM4."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import serial

PORT_NAME = "COM4"
BAUD = 115200
HTTP_PORT = 8765

latest = {"mm": None, "error": "Warte auf Sensor"}
lock = threading.Lock()


def read_serial():
    global latest
    try:
        port = serial.Serial()
        port.port = PORT_NAME
        port.baudrate = BAUD
        port.timeout = 1
        port.dtr = False
        port.rts = False
        port.open()
    except serial.SerialException as exc:
        with lock:
            latest = {"mm": None, "error": str(exc)}
        return
    with lock:
        latest = {"mm": None, "error": "Warte auf erste Messung"}
    while True:
        line = port.readline().decode("ascii", "replace").strip()
        if not line.startswith("mm "):
            continue
        try:
            mm = int(line.split()[1])
        except (IndexError, ValueError):
            continue
        with lock:
            latest = {"mm": mm}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path.startswith("/reading"):
            with lock:
                body = json.dumps(latest).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        path = __file__.replace("server.py", "index.html")
        with open(path, "rb") as handle:
            body = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    thread = threading.Thread(target=read_serial, daemon=True)
    thread.start()
    server = ThreadingHTTPServer(("127.0.0.1", HTTP_PORT), Handler)
    print("http://127.0.0.1:%d" % HTTP_PORT, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
