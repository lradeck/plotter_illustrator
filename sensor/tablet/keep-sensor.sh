#!/data/data/com.termux/files/usr/bin/sh
# Restarts the sensor page whenever it is not listening.
while true; do
  sh "$HOME/sensor-live/start-sensor.sh" >> "$HOME/sensor-live/keep.log" 2>&1
  sleep 20
done
