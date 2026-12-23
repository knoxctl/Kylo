# KYLO

Terminal-based Minecraft username checker and sweeper written in Python (v0.1-beta).

## Features

- Bulk POST API — checks up to 10 usernames per request.
- Pattern generator — built-in CVCV, VCVC, CVCVC presets and custom masks (`?` letter, `#` digit, `*` any, `@` consonant, `$` vowel, e.g. `knox_??`).
- Brute force and wordlist — 3 to 16 character sweeps or `words.txt` checks with deduplication, checkpoints, and sharding (`1/4`).
- Terminal UI — live progress, worker table, CPM/ETA, and selectable logo gradients.
- Proxy checker — tests `proxies.txt` directly against the Mojang API with dead-proxy cleanup and real-IP protection.
- Drop timers — tracks upcoming drops (up to 2 days) with Discord/Telegram alerts at 5m and 0m.
- In-app config — webhooks, filters, and themes are managed inside `[7] Config & Theme`.

## Usage

### Pre-built binary (no Python required)

Download `kylo-windows.exe` or `kylo-linux` from [Releases](https://github.com/knoxctl/Kylo/releases) and run it. Workspace files (`notify.conf`, `proxies.txt`, `drops.json`, `words.txt`, `results/`) are created on first launch.

### From source (Python 3.9+)

```bash
git clone [https://github.com/knoxctl/Kylo.git](https://github.com/knoxctl/Kylo.git)
cd Kylo
```

- Windows: run `start.bat` or `python kylo.py` (`requests` and `rich` install automatically).
- Linux / macOS: run `bash start.sh` or `python3 kylo.py`.

## CLI Arguments

```bash
python kylo.py --mode pattern --pattern cvcv --random
python kylo.py --mode brute --min 4 --max 4 --letters-only --threads 10
python kylo.py --mode pattern --pattern "knox_??"
python kylo.py --check-proxies
python kylo.py --test-notify
```

## Notes

- The public Mojang API returns `404` for available names, 37-day cooldowns, and filter-blocked names alike — verify status on NameMC.
- Without proxies, keep `threads = 1` and a delay around `1.2s` to avoid `429` rate limits.
- The MS Ban Risk filter is disabled by default. It relies on local rules and does not guarantee protection against Microsoft forced renames or bans.
- `notify.conf` and `proxies.txt` are listed in `.gitignore` and stay strictly local.
- Report bugs in the repository Issues.

## License

MIT