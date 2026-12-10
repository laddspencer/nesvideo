#!/bin/bash
# Play a video on the NES Video Player, from the handheld itself.
# Usage: play.sh VIDEO [--loop] [--dither ordered|fs|none] [--fps N]
#        play.sh --demo
# Launches "NES Video Player.nes" through EmulationStation if RetroArch is
# not already running, waits for it to answer, then streams the frames.
DIR="$(cd "$(dirname "$0")" && pwd)"
ROM="/userdata/roms/nes/NES Video Player.nes"
SEND="$DIR/nes_video_send.py"

if [ $# -eq 0 ]; then
    sed -n '2,6p' "$0"
    exit 1
fi

if ! python3 "$SEND" --selftest >/dev/null 2>&1; then
    if pgrep -x retroarch >/dev/null; then
        echo "Another game is running in RetroArch; quit it first." >&2
        exit 1
    fi
    curl -s -m 10 -d "$ROM" http://127.0.0.1:1234/launch >/dev/null
    for _ in $(seq 30); do
        sleep 1
        python3 "$SEND" --selftest >/dev/null 2>&1 && break
    done
fi
exec python3 "$SEND" "$@"
