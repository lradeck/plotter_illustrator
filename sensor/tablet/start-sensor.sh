#!/data/data/com.termux/files/usr/bin/sh
# Sensorseite: http://127.0.0.1:8083  Sitzung "sensor-live"
termux-wake-lock 2>/dev/null
HOME_DIR=/data/data/com.termux/files/home
SRV="$HOME_DIR/sensor-live/server.py"
LOG="$HOME_DIR/sensor-live/server.log"
PY=/data/data/com.termux/files/usr/bin/python
PORT_OK=1
python -c "import socket; s=socket.socket(); s.settimeout(0.4); r=s.connect_ex(('127.0.0.1',8083)); s.close(); raise SystemExit(0 if r==0 else 1)" 2>/dev/null || PORT_OK=0
if [ "$PORT_OK" = "1" ]; then
  echo "Sensoren laeuft bereits: http://127.0.0.1:8083"
  exit 0
fi
if tmux has-session -t sensor-live 2>/dev/null; then
  tmux kill-session -t sensor-live 2>/dev/null || true
fi
tmux new-session -d -s sensor-live "su -c 'export LD_LIBRARY_PATH=/data/data/com.termux/files/usr/lib; export PYTHONPATH=/data/data/com.termux/files/usr/lib/python3.14/site-packages; $PY -u $SRV' >> $LOG 2>&1"
echo "Sensoren laeuft: http://127.0.0.1:8083"
