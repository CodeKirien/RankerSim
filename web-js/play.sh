#!/bin/sh
# Plays the browser version of RankerSim on this computer (Mac or Linux).
cd "$(dirname "$0")"
echo "RankerSim is running at http://127.0.0.1:8765/  (Ctrl+C to stop)"
( sleep 1; (xdg-open http://127.0.0.1:8765/ || open http://127.0.0.1:8765/) >/dev/null 2>&1 ) &
exec python3 -m http.server 8765 --bind 127.0.0.1
