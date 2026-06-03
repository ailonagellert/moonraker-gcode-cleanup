#!/usr/bin/env python3
"""
Moonraker G-code Cleanup
=========================
Deduplicates gcode files on Klipper/Moonraker printers by archiving old,
unprinted duplicates. Helps keep your printer's file list clean.

Works with any Moonraker-based printer: SnapMaker U1, Voron, Ender 3 w/ Klipper,
Prusa w/ Klipper, etc.

Strategy:
  1. List all .gcode files via Moonraker API
  2. Query print history to find last-print time per file
  3. Group files by "base name" (strips slicer timestamps, version markers)
  4. For groups with 2+ files, archive the oldest if not printed recently
  5. Download → verify → delete from printer

Usage:
  python3 cleanup.py                  # dry-run (report only)
  python3 cleanup.py --commit          # actually archive and delete

Config (env vars or .env file):
  MOONRAKER_URL     - http://your-printer-ip:7125  (default: http://your-printer-ip:7125)
  ARCHIVE_DIR       - where to save archived files (default: ./archive)
  STALE_DAYS        - days since last print to consider stale (default: 7)
  HISTORY_LIMIT     - max history jobs to fetch (default: 200)
"""

import json
import os
import re
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

# ── Configuration (env vars with defaults) ────────────────────

MOONRAKER_URL = os.environ.get("MOONRAKER_URL", "http://your-printer-ip:7125").rstrip("/")
ARCHIVE_DIR = Path(os.environ.get("ARCHIVE_DIR", str(Path(__file__).parent / "archive")))
STALE_DAYS = int(os.environ.get("STALE_DAYS", "7"))
HISTORY_LIMIT = int(os.environ.get("HISTORY_LIMIT", "200"))
GCODES_ROOT = "gcodes"
DRY_RUN = "--commit" not in sys.argv
NOW = time.time()

# Bold/color helpers for terminal output
BOLD = "\033[1m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
RESET = "\033[0m"


# ── API helpers ──────────────────────────────────────────────


def moonraker_get(endpoint: str) -> dict:
    """GET a Moonraker API endpoint, return result dict."""
    url = f"{MOONRAKER_URL}{endpoint}"
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:
            data = json.loads(resp.read())
        return data.get("result", {})
    except Exception as e:
        print(f"{RED}ERROR{RESET}: {endpoint} → {e}", file=sys.stderr)
        return {}


def moonraker_delete(filepath: str) -> bool:
    """Delete a file from Moonraker (permanently)."""
    safe_path = quote(filepath, safe="/")
    url = f"{MOONRAKER_URL}/server/files/{GCODES_ROOT}/{safe_path}"
    try:
        req = urllib.request.Request(url, method="DELETE")
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status == 200
    except Exception as e:
        print(f"{RED}ERROR{RESET} deleting {filepath}: {e}", file=sys.stderr)
        return False


def download_file(remote_path: str, local_path: Path) -> bool:
    """Download a gcode file from Moonraker to local path."""
    safe_path = quote(remote_path, safe="/")
    url = f"{MOONRAKER_URL}/server/files/{GCODES_ROOT}/{safe_path}"
    local_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=120) as resp:
            data = resp.read()
            local_path.write_bytes(data)
        return True
    except Exception as e:
        print(f"{RED}ERROR{RESET} downloading {remote_path}: {e}", file=sys.stderr)
        return False


# ── Base-name extraction ─────────────────────────────────────


def strip_slicer_suffix(filename: str) -> str:
    """
    Strip slicer-generated suffixes to extract the "base" model name.

    Handles patterns from OrcaSlicer, PrusaSlicer, Cura, etc.:
      - Material + estimated time:  _PLA_2h30m, _PETG_45m12s, _ABS_1d3h
      - Version markers:           _v2, _v3, _final, _test, _draft, _old
      - OS dupe markers:           (1), (2), - Copy, - Copy (2)
      - Merged files:              _Merged
      - STL reference IDs:         -tNAe, -cnlW, -Jrlv (@Print3DWorld shortcodes)

    Returns the cleaned base name. Falls back to original filename if stripping
    would produce an empty string.
    """
    name = filename
    # Remove file extension
    if name.lower().endswith(".gcode"):
        name = name[:-6]

    # Strip material + time suffix (most common OrcaSlicer pattern)
    # Matches: _PLA_25m44s, _PETG_1h49m, _ABS_1d12h25m, _PLA+_2h30m
    name = re.sub(
        r"_([A-Za-z0-9+]+)_(\d+d)?(\d+h)?(\d+m)?(\d+s)?$",
        "",
        name,
    )

    # Strip shortcodes like -tNAe, -cnlW appended by some slicers
    name = re.sub(r"-[a-zA-Z]{3,6}\b", "", name)

    # Strip version/dup markers
    name = re.sub(
        r"[-_ ](v\d+|rev\d+|final|test|draft|old|bak|tmp)\b.*",
        "",
        name,
        flags=re.I,
    )
    name = re.sub(r"\s*\(\d+\)\s*$", "", name)  # " (1)", " (2)"
    name = re.sub(r"\s*-\s*Copy(\s+\d+)?\s*$", "", name, flags=re.I)
    name = re.sub(r"_Merged", "", name)

    # Clean up: collapse whitespace, remove trailing separators
    name = re.sub(r"\s+", " ", name).strip()
    name = name.strip("_- ")

    return name if name else filename


# ── Core logic ───────────────────────────────────────────────


def get_last_print_times(history: List[dict]) -> Dict[str, float]:
    """
    From completed print history, map FILENAME → most recent end_time.
    A file printed multiple times gets its latest completion time.
    """
    last_prints: Dict[str, float] = {}
    for job in history:
        if job.get("status") != "completed":
            continue
        fname = job.get("filename", "")
        end_time = job.get("end_time")
        if fname and end_time:
            if fname not in last_prints or end_time > last_prints[fname]:
                last_prints[fname] = end_time
    return last_prints


def find_stale_duplicates(
    files: List[dict],
    last_prints: Dict[str, float],
) -> List[Tuple[str, str, float, int]]:
    """
    Returns list of (filename, base_name, modified_time, size) for files
    that should be archived.

    A file is a candidate when:
      - It has at least one sibling with the same base name
      - It's the oldest file in its group (by modification time)
      - It hasn't been printed in >= STALE_DAYS
    """
    # Group by base name
    groups: Dict[str, List[dict]] = defaultdict(list)
    for f in files:
        base = strip_slicer_suffix(f["path"])
        groups[base].append(f)

    candidates = []
    for base, group in groups.items():
        if len(group) < 2:
            continue  # No duplicates — nothing to clean

        # Sort by modification time, oldest first
        group.sort(key=lambda f: f["modified"])
        oldest = group[0]
        fname = oldest["path"]
        mtime = oldest["modified"]
        size = oldest.get("size", 0)
        last_print = last_prints.get(fname, 0)
        age_days = (NOW - max(mtime, last_print)) / 86400

        if age_days >= STALE_DAYS:
            candidates.append((fname, base, mtime, size))

    # Sort by modification time (oldest first)
    candidates.sort(key=lambda x: x[2])
    return candidates


def readable_size(size_bytes: int) -> str:
    """Format bytes as human-readable string."""
    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.0f}{unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f}TB"


def readable_time(timestamp: Optional[float]) -> str:
    """Format Unix timestamp as human-readable date."""
    if not timestamp:
        return "never"
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")


# ── Main ─────────────────────────────────────────────────────


def main() -> None:
    print(f"{BOLD}Moonraker G-code Cleanup{RESET}")
    print(f"  Mode:      {YELLOW + 'DRY RUN' if DRY_RUN else GREEN + 'LIVE'}{RESET}")
    print(f"  Printer:   {MOONRAKER_URL}")
    print(f"  Archive:   {ARCHIVE_DIR}")
    print(f"  Threshold: {STALE_DAYS} days\n")

    # 1. Get file list
    print("Fetching file list...", end=" ", flush=True)
    files = moonraker_get(f"/server/files/list?root={GCODES_ROOT}")
    if not files:
        print(f"{RED}failed{RESET}")
        sys.exit(1)
    gcode_files = [f for f in files if f["path"].lower().endswith(".gcode")]
    print(f"{GREEN}{len(gcode_files)} .gcode files{RESET}")

    # 2. Get print history
    print("Fetching print history...", end=" ", flush=True)
    history_data = moonraker_get(f"/server/history/list?limit={HISTORY_LIMIT}")
    if isinstance(history_data, dict):
        history = history_data.get("jobs", [])
    else:
        history = []
    completed = [j for j in history if j.get("status") == "completed"]
    print(f"{GREEN}{len(completed)} completed jobs{RESET}")

    # 3. Map filenames → most recent print time
    last_prints = get_last_print_times(history)

    # 4. Find candidates
    print("Analyzing duplicates...", end=" ", flush=True)
    candidates = find_stale_duplicates(gcode_files, last_prints)
    print(f"{GREEN}{len(candidates)} stale duplicates found{RESET}")

    if not candidates:
        print("\n✨ No stale duplicates. All clean!")
        return

    # 5. Report
    print(f"\n{BOLD}{'WOULD archive' if DRY_RUN else 'ARCHIVING'} {len(candidates)} files:{RESET}")
    total_size = 0
    for fname, base, mtime, size in candidates:
        total_size += size
        last_p = last_prints.get(fname)
        print(f"  {fname}")
        print(f"    base: {base}  |  modified: {readable_time(mtime)}  |  "
              f"printed: {readable_time(last_p)}  |  size: {readable_size(size)}")

    print(f"\n{BOLD}Total: {readable_size(total_size)}{RESET}")

    if DRY_RUN:
        print(f"\n{YELLOW}DRY RUN — no files moved.{RESET}")
        print(f"Run with {BOLD}--commit{RESET} to archive these files.")
        return

    # 6. Archive and delete
    print(f"\n{GREEN}Committing...{RESET}")
    archived = 0
    failed = 0
    for fname, base, mtime, size in candidates:
        safe_name = fname.replace("/", "_").replace(" ", "_")
        local_path = ARCHIVE_DIR / safe_name
        print(f"  {fname} → {local_path} ...", end=" ", flush=True)

        if download_file(fname, local_path):
            actual = local_path.stat().st_size
            if actual == size:
                print(f"{GREEN}downloaded{RESET}", end=" ")
                if moonraker_delete(fname):
                    print(f"{GREEN}deleted{RESET}")
                    archived += 1
                else:
                    print(f"{YELLOW}delete failed (file archived){RESET}")
                    archived += 1
            else:
                print(f"{RED}size mismatch (got {actual}, expected {size}){RESET}")
                failed += 1
        else:
            print(f"{RED}download failed{RESET}")
            failed += 1

    print(f"\n{BOLD}Done: {GREEN}{archived} archived{RESET}, {RED}{failed} failed{RESET}")


if __name__ == "__main__":
    main()
