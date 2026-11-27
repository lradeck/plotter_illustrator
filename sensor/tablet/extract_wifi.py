#!/usr/bin/env python3
"""Write wifi_secret.h for the ESP32. Prints only a status word."""

import re
from pathlib import Path

paths = (
    Path("/data/misc/wifi/WifiConfigStore.xml"),
    Path("/data/misc/apexdata/com.android.wifi/WifiConfigStore.xml"),
)
text = ""
for path in paths:
    if path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        break
if not text:
    print("missing-file")
    raise SystemExit(1)

ssid = "Vodafone-41A6"
idx = text.find("&quot;" + ssid + "&quot;")
if idx < 0:
    idx = text.find(ssid)
if idx < 0:
    print("missing-ssid")
    raise SystemExit(1)
chunk = text[idx:idx + 4000]
match = re.search(r'name="PreSharedKey">&quot;(.*?)&quot;<', chunk)
if not match:
    match = re.search(r'name="PreSharedKey">"(.*?)"<', chunk)
if not match:
    print("missing-key")
    raise SystemExit(1)
password = (
    match.group(1)
    .replace("&quot;", '"')
    .replace("&amp;", "&")
    .replace("&lt;", "<")
    .replace("&gt;", ">")
)
escaped = password.replace("\\", "\\\\").replace('"', '\\"')
out = Path("/data/data/com.termux/files/home/sensor-live/wifi_secret.h")
out.write_text(
    '#pragma once\n#define WIFI_SSID "Vodafone-41A6"\n#define WIFI_PASS "%s"\n' % escaped,
    encoding="utf-8",
)
out.chmod(0o600)
print("wrote")
