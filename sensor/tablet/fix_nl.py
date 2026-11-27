from pathlib import Path
for name in ("start-bridge.sh", "ch340_rfc2217.py"):
    path = Path("sensor-live") / name
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
print("ok")
