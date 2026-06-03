#!/usr/bin/env python3
"""
Moonraker Macro Watcher — listens for CLEANUP_GCODE_FILES macro trigger
via Moonraker's websocket and runs the cleanup script.

Run as: python3 macro_watcher.py
Or in background: nohup python3 macro_watcher.py &
"""

import json
import subprocess
import sys
import time
from pathlib import Path

MOONRAKER_WS = "ws://your-printer-ip:7125/websocket"
CLEANUP_SCRIPT = str(Path(__file__).parent / "cleanup.py")
TRIGGER_MACRO = "CLEANUP_GCODE_FILES"


def main():
    # Try to import websocket-client (only external dep)
    try:
        from websocket import create_connection
    except ImportError:
        print("ERROR: websocket-client not installed.", file=sys.stderr)
        print("Install: pip install websocket-client", file=sys.stderr)
        sys.exit(1)

    print(f"🔌 Connecting to {MOONRAKER_WS}...")
    ws = create_connection(MOONRAKER_WS, timeout=30)
    print(f"✅ Connected. Waiting for {TRIGGER_MACRO} macro...")

    # Subscribe to gcode responses (catches RESPOND messages from macros)
    ws.send(json.dumps({
        "jsonrpc": "2.0",
        "method": "printer.gcode.script",
        "params": {"script": "RESPOND PREFIX='' MSG='watcher_online'"},
        "id": 1
    }))
    time.sleep(0.5)

    # Subscribe to the gcode_response subscription to hear RESPOND messages
    ws.send(json.dumps({
        "jsonrpc": "2.0",
        "method": "printer.objects.subscribe",
        "params": {"objects": {"gcode_move": None}},
        "id": 2
    }))

    last_run = 0
    while True:
        try:
            msg = ws.recv()
            data = json.loads(msg)

            # Moonraker sends various message types. Look for our trigger
            # in gcode responses or raw method calls
            msg_str = json.dumps(data)
            if TRIGGER_MACRO in msg_str:
                now = time.time()
                if now - last_run < 10:
                    continue  # Debounce — ignore rapid repeats
                last_run = now

                print(f"\n🎯 Macro triggered! Running cleanup...")
                result = subprocess.run(
                    ["python3", CLEANUP_SCRIPT, "--commit"],
                    capture_output=True, text=True, timeout=300
                )
                print(result.stdout)
                if result.returncode != 0:
                    print(f"⚠️ Cleanup failed:\n{result.stderr}")

                # Send feedback back to Fluidd console
                ws.send(json.dumps({
                    "jsonrpc": "2.0",
                    "method": "printer.gcode.script",
                    "params": {
                        "script": f'RESPOND MSG="Cleanup complete: {len(result.stdout.splitlines())} lines"'
                    },
                    "id": 999
                }))

        except Exception as e:
            print(f"⚠️ Websocket error: {e}. Reconnecting in 5s...")
            time.sleep(5)
            try:
                ws = create_connection(MOONRAKER_WS, timeout=30)
            except:
                pass


if __name__ == "__main__":
    main()
