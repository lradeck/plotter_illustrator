#!/data/data/com.termux/files/usr/bin/sh
/data/data/com.termux/files/usr/bin/python - <<'PY'
import json, time, urllib.request
raw = urllib.request.urlopen("http://127.0.0.1:8083/api/status", timeout=3).read()
data = json.loads(raw.decode("utf-8", "replace"))
light = data.get("light") or {}
print("hold", light.get("hold_ms"), "limit", light.get("on_below_mm"), "cover", light.get("cover_delay_ms"), "uncover", light.get("uncover_delay_ms"), "special", light.get("special"))
end = time.time() + 60
last = None
last_plug = None
events = []
window = 0
samples = 0
while time.time() < end:
    raw = urllib.request.urlopen("http://127.0.0.1:8083/api/status", timeout=2).read()
    data = json.loads(raw.decode("utf-8", "replace"))
    s = (data.get("sensors") or [{}])[0]
    plug = (data.get("plug") or {}).get("on")
    seq = s.get("seq")
    mm = s.get("mm")
    now = time.time()
    if seq != last:
        last = seq
        samples += 1
        if mm is not None and 5 <= mm <= 45:
            window += 1
            print("win", "%.3f" % now, seq, mm, "plug", plug)
        if plug != last_plug:
            print("plug", "%.3f" % now, last_plug, "->", plug, "mm", mm, "seq", seq)
            events.append((now, last_plug, plug, mm))
            last_plug = plug
    time.sleep(0.008)
print("samples", samples, "window_samples", window, "plug_changes", len(events))
PY
echo ---LIGHT---
grep -a "light " /data/data/com.termux/files/home/sensor-live/server.log | tail -n 12
