#!/usr/bin/env python3
"""Stop the sensor server. Matches the python process, not this script."""

import os
import signal
import time

me = os.getpid()
for name in os.listdir("/proc"):
    if not name.isdigit():
        continue
    pid = int(name)
    if pid == me:
        continue
    try:
        cmd = open("/proc/%d/cmdline" % pid, "rb").read()
    except OSError:
        continue
    if b"sensor-live/server.py" in cmd and b"python" in cmd:
        os.kill(pid, signal.SIGTERM)
        print("killed", pid)
time.sleep(0.4)
