#!/data/data/com.termux/files/usr/bin/sh
# Termux:Boot runs this after the tablet starts. The loop keeps the page up
# if the sensor process exits.
sleep 15
while true; do
  sh "$HOME/sensor-live/start-sensor.sh" >> "$HOME/boot.log" 2>&1
  sleep 20
done
