from datetime import datetime
from pathlib import Path

src = Path(r"c:\Users\Leon\Downloads\doublecut\sensor\tablet\excerpt-205510.txt")
rows = []
switch = None
for ln in src.read_text(encoding="utf-8-sig").splitlines():
    ln = ln.strip()
    if not ln:
        continue
    parts = ln.split()
    stamp = parts[0] + " " + parts[1]
    t = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S.%f")
    if "switch" in ln:
        switch = (t, ln)
        continue
    mm = int(parts[3])
    plug = parts[7]
    rows.append((t, mm, plug, ln))

start = datetime.strptime("2026-12-29 20:55:05.770", "%Y-%m-%d %H:%M:%S.%f")
end = datetime.strptime("2026-12-29 20:55:15.770", "%Y-%m-%d %H:%M:%S.%f")
win = [r for r in rows if start <= r[0] <= end]
print("window", len(win))
print("first", win[0][3])
print("last", win[-1][3])
print("switch", switch[1])
print("in_5_45", sum(1 for r in win if 5 <= r[1] <= 45))
print("oor", sum(1 for r in win if r[1] >= 8000))
print("under5", sum(1 for r in win if r[1] < 5))
finite = [r[1] for r in win if r[1] < 8000]
print("min", min(r[1] for r in win), "maxfinite", max(finite))

runs = []
cur = []
for r in win:
    if r[0] > switch[0]:
        break
    if 5 <= r[1] <= 45:
        cur.append(r)
    else:
        if cur:
            runs.append(cur)
            cur = []
if cur:
    runs.append(cur)
print("runs_before_switch", len(runs))
for run in runs:
    dur = (run[-1][0] - run[0][0]).total_seconds() * 1000
    print(
        "run",
        len(run),
        "samples",
        round(dur),
        "ms",
        run[0][0].strftime("%H:%M:%S.%f")[:-3],
        [x[1] for x in run],
    )

s0 = datetime.strptime("2026-12-29 20:55:10.000", "%Y-%m-%d %H:%M:%S.%f")
s1 = datetime.strptime("2026-12-29 20:55:11.200", "%Y-%m-%d %H:%M:%S.%f")
print("---AROUND---")
for r in win:
    if s0 <= r[0] <= s1:
        print(r[0].strftime("%H:%M:%S.%f")[:-3], r[1], r[2])

out = Path(r"c:\Users\Leon\Downloads\doublecut\sensor\tablet\excerpt-window.json")
payload = []
for t, mm, plug, ln in win:
    payload.append(
        {
            "t": t.strftime("%H:%M:%S.%f")[:-3],
            "ms": int((t - start).total_seconds() * 1000),
            "mm": mm,
            "plug": plug,
        }
    )
import json

out.write_text(json.dumps(payload), encoding="utf-8")
print("wrote", out, "n", len(payload))
