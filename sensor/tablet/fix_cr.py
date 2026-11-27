from pathlib import Path
p = Path("sensor-live/server.py")
p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
print(p.read_text().splitlines()[16])
