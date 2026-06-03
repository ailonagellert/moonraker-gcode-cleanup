# Moonraker G-code Cleanup 🧹

**Auto-archive stale duplicate gcode files from your 3D printer.**

If you slice and re-slice models (we all do), your printer's file list fills up with
`Model_PLA_25m44s.gcode`, `Model_PLA_25m17s.gcode`, `Model_PLA_27m36s.gcode`...
This tool finds the duplicates, keeps the newest, and archives the rest.

Works with **any Moonraker/Klipper printer**: SnapMaker U1, Voron, Ender 3, Prusa, etc.

## How it works

```
  Printer (Moonraker API)
       │
       ├─ List gcode files ──┐
       ├─ Print history ─────┤
       │                      ▼
       │              Group by base name
       │              (strip PL_25m44s suffixes)
       │                      │
       │              Find oldest in each group
       │              not printed in 7+ days
       │                      │
       ▼                      ▼
  Download ──→ Verify ──→ Archive ──→ Delete from printer
```

## Quick start

```bash
# Clone
git clone https://github.com/ailonagellert/moonraker-gcode-cleanup.git
cd moonraker-gcode-cleanup

# Configure (edit your printer's IP)
cp .env.example .env
# Edit .env → set MOONRAKER_URL=http://your-printer-ip

# Dry run — see what would be archived
python3 cleanup.py

# Commit — actually archive and clean
python3 cleanup.py --commit
```

## Docker

```bash
# Dry run
docker compose run --rm cleanup

# Commit
docker compose run --rm cleanup --commit
```

Archived files land in `./archive/` (mounted as a volume).

## Scheduled cleanup (cron)

```bash
# Run every Sunday at 3am
0 3 * * 0 cd /path/to/moonraker-gcode-cleanup && python3 cleanup.py --commit
```

Or use the included `docker-compose.yml` with [Ofelia](https://github.com/mcuadros/ofelia) for
Docker-native scheduling.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `MOONRAKER_URL` | `http://your-printer-ip:7125` | Your printer's Moonraker URL |
| `ARCHIVE_DIR` | `./archive` | Where to save archived gcode files |
| `STALE_DAYS` | `7` | Days since last print before archive |
| `HISTORY_LIMIT` | `200` | Max history jobs to fetch |

Set via `.env` file or environment variables.

## What gets archived?

A file is a candidate for archival when:
1. There are **2+ files with the same base name** (after stripping slicer suffixes)
2. It's the **oldest** in its group
3. It hasn't been printed in **7+ days** (configurable)

The script **never** deletes the only copy of a file — it only cleans up duplicates.

## Example

**Before** (printer has 409 gcode files, many duplicates):
```
Magnificent Habbi-Turing_PLA_25m44s.gcode
Magnificent Habbi-Turing_PLA_25m17s.gcode
Magnificent Habbi-Turing_PLA_27m36s.gcode
Pulley_Easyprint_PLA_18m33s.gcode
Pulley_Easyprint_PLA_1h14m.gcode
Pulley_Easyprint_PLA_3h1m.gcode
```

**After** (oldest unprinted duplicates archived):
```
Magnificent Habbi-Turing_PLA_25m44s.gcode  ← archived (oldest, not printed)
Magnificent Habbi-Turing_PLA_25m17s.gcode   ← kept
Magnificent Habbi-Turing_PLA_27m36s.gcode   ← kept (printed recently)
Pulley_Easyprint_PLA_18m33s.gcode           ← archived
Pulley_Easyprint_PLA_1h14m.gcode            ← kept
Pulley_Easyprint_PLA_3h1m.gcode             ← kept
```

## Compatibility

| Printer | Moonraker | Status |
|---------|-----------|--------|
| SnapMaker U1 (extended firmware) | ✅ | Tested daily |
| Voron 2.4 | ✅ | Compatible |
| Ender 3 w/ Klipper | ✅ | Compatible |
| Prusa MK4 w/ Klipper | ✅ | Compatible |
| Any Klipper/Moonraker printer | ✅ | Compatible |

## Safety

- **Dry-run by default** — run without `--commit` to preview
- **Verify before delete** — downloads and checks file size before removing from printer
- **Duplicates only** — never touches files that are the only copy
- **Stdlib only** — zero dependencies, runs on any Python 3.9+

## License

MIT — do whatever you want. PRs welcome!
