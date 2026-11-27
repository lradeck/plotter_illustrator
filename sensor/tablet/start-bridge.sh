#!/data/data/com.termux/files/usr/bin/sh
tmux kill-session -t sensor-live 2>/dev/null || true
tmux kill-session -t ch340 2>/dev/null || true
sleep 1
tmux new-session -d -s ch340 "su -c 'export LD_LIBRARY_PATH=/data/data/com.termux/files/usr/lib; /data/data/com.termux/files/usr/bin/python -u /data/data/com.termux/files/home/sensor-live/ch340_rfc2217.py' >> /data/data/com.termux/files/home/sensor-live/rfc2217.log 2>&1"
sleep 2
echo ---LOG---
cat /data/data/com.termux/files/home/sensor-live/rfc2217.log
