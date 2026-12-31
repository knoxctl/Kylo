# KYLO

Terminal-based Minecraft username checker and sweeper written in Python.

![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![Status](https://img.shields.io/badge/status-beta-yellow)
![License](https://img.shields.io/badge/license-MIT-green)

## Table of Contents

- [Project Status: Beta](#project-status-beta)
- [Why This Project Exists](#why-this-project-exists)
- [Key Features](#key-features)
- [Drop Schedule & Timers](#drop-schedule--timers)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Installation](#installation)
- [Usage](#usage)
- [CLI Arguments](#cli-arguments)
- [Configuration](#configuration)
- [Proxy Checker](#proxy-checker)
- [Risk Filter](#risk-filter)
- [Workspace Files & Security](#workspace-files--security)
- [Known Limitations](#known-limitations)
- [Contributing & Issues](#contributing--issues)
- [Disclaimer](#disclaimer)
- [License](#license)

## Project Status: Beta

KYLO is currently in **beta** (`v0.1-beta`). Core checking, sweeping, pattern generation, proxy validation, notifications, and drop timers are implemented, but the project is still under active development and may contain bugs or edge cases.

Report bugs and suggestions via GitHub Issues:

https://github.com/knoxctl/Kylo/issues

Do not paste raw tokens, webhook URLs, or proxy credentials into issues.

## Why This Project Exists

Checking and sweeping Minecraft usernames manually is slow and unreliable:

1. The public Mojang API has strict rate limits, and naive scripts quickly hit `429`.
2. Checking names one-by-one wastes time; the Bulk API can validate multiple names per request.
3. Useful name patterns (CVCV, custom masks, wordlists) are hard to generate and track by hand.
4. Upcoming username drops require attention at exact times, often across different time zones.
5. Dead proxies silently break checks and can expose the real IP if not tested first.
6. Logs and configs can accidentally leak webhook URLs or proxy credentials.

KYLO was created as a local terminal tool to solve these practical problems without modifying the game client or bypassing authentication. It uses only public Mojang API endpoints:

- Bulk check: `https://api.mojang.com/profiles/minecraft`
- Single check: `https://api.mojang.com/users/profiles/minecraft/{name}`

The project is an API client with a Rich terminal UI, multi-threaded checking, proxy support, and a local drop watchlist.

## Key Features

- **Bulk POST API** — checks up to 10 usernames per request.
- **Pattern generator** — built-in `CVCV`, `VCVC`, `CVCVC` presets and custom masks:
  - `?` — letter
  - `#` — digit
  - `*` — any allowed character
  - `@` — consonant
  - `$` — vowel
  - Example: `knox_??`
- **Brute force and wordlist** — sweeps from 3 to 16 characters or checks names from `words.txt`, with deduplication, checkpoints, and sharding (`1/4`).
- **Terminal UI** — live progress, worker table, CPM/ETA, and selectable logo gradients.
- **Proxy checker** — tests `proxies.txt` directly against the Mojang API, removes dead proxies, and helps protect the real IP.
- **Drop timers** — tracks upcoming drops (up to 2 days ahead) and sends Discord/Telegram alerts at 5 minutes and at the drop moment.
- **In-app config** — webhooks, filters, and themes are managed inside `[7] Config & Theme`.
- **Risk filter** — optional local "MS Ban Risk" rules, disabled by default.

## Drop Schedule & Timers

KYLO includes a local drop watchlist for usernames that are expected to become available.

How it works:

- Drops are stored in `drops.json` in the project workspace.
- Each entry contains:
  - `name` — Minecraft username
  - `drop_at` — Unix timestamp of the expected drop
  - `added_at` — when the entry was added
  - `alert_5m_sent` — whether the 5-minute alert was already sent
  - `alert_0m_sent` — whether the drop-time alert was already sent
- The timer screen only shows drops within the next **2 days** (`TIMER_MAX_SHOW_SEC = 2 * 86400`). Older entries remain in `drops.json` but are hidden from the main view.
- Alert thresholds:
  - **5-minute warning** — `DROP_ALERT_SOON_SEC = 300`
  - **Drop moment** — `0m`
- Readiness indicators based on remaining time:
  - `missed` — drop time has passed
  - `ready` — within 1 hour (`READY_GREEN_SEC = 3600`)
  - `closer` — within 24 hours (`READY_YELLOW_SEC = 86400`)
  - `early` — more than 24 hours left
- If notifications are enabled, alerts are sent through the configured Discord webhook and/or Telegram bot.
- Timer data is saved atomically via a temporary file and `os.replace`, so `drops.json` is not corrupted if the process exits unexpectedly.

Typical workflow:

1. Open the drop timer section in the terminal UI.
2. Add a username and its expected drop time.
3. Keep the tool running (or check back before the drop).
4. Receive alerts at 5 minutes and at the drop time if webhooks/Telegram are configured.
5. Manually verify the name on NameMC before attempting to claim it, because the public API does not distinguish between available names and names on cooldown.

## Architecture

- `kylo.py` — entry point, interactive menu, CLI argument parsing
- `app/api.py` — Bulk and single Mojang API clients, rate-limit handling
- `app/config.py` — paths, defaults, pattern presets, themes, validation helpers
- `app/sweeper.py` — brute-force and wordlist sweep orchestration
- `app/timers.py` — drop watchlist, readiness statuses, alert scheduling
- `app/proxies.py` — proxy loading, validation, cooldown, dead-proxy cleanup
- `app/notify.py` — async Discord/Telegram notifications
- `app/risk.py` — optional local risk rules
- `app/ui.py` — Rich terminal UI, logo, themes, tables

## Requirements

- Python 3.9 or newer
- `requests`
- `rich`

`sniper.py` / `kylo.py` automatically installs `requests` and `rich` on first run if they are missing (when running from source and not frozen).

## Installation

### Pre-built binary (no Python required)

Download `kylo-windows.exe` or `kylo-linux` from the Releases page:

https://github.com/knoxctl/Kylo/releases

Run the binary directly. Workspace files (`notify.conf`, `proxies.txt`, `drops.json`, `words.txt`, `results/`) are created on first launch.

### From source

```bash
git clone https://github.com/knoxctl/Kylo.git
cd Kylo
```

Windows:

```bat
start.bat
```

or:

```bat
python kylo.py
```

Linux / macOS:

```bash
bash start.sh
```

or:

```bash
python3 kylo.py
```

## Usage

The interactive terminal menu provides access to checking, sweeping, proxy testing, drop timers, and configuration. Main areas include:

- Single and bulk username checking
- Pattern-based sweeps
- Brute-force and wordlist sweeps
- Proxy checker
- Drop timer watchlist
- Config & Theme (`[7]`)

## CLI Arguments

```bash
python kylo.py --mode pattern --pattern cvcv --random
python kylo.py --mode brute --min 4 --max 4 --letters-only --threads 10
python kylo.py --mode pattern --pattern "knox_??"
python kylo.py --check-proxies
python kylo.py --test-notify
```

## Configuration

Workspace files are created automatically on first launch:

| File | Purpose |
|---|---|
| `notify.conf` | Discord webhook, Telegram bot token/chat, theme, risk flags |
| `proxies.txt` | Proxy list (`http://host:port` or `http://user:pass@host:port`) |
| `drops.json` | Drop watchlist with timestamps and alert flags |
| `words.txt` | Custom wordlist for wordlist mode |
| `results/` | Generated sweep results |

`notify.conf` and `proxies.txt` are listed in `.gitignore` and stay strictly local.

## Proxy Checker

The proxy checker tests each proxy in `proxies.txt` against the Mojang API. It supports:

- `http://host:port`
- `http://user:pass@host:port`
- `host:port` (auto-prefixed with `http://`)

Dead proxies can be removed from the file. Proxy cooldown and failure counting are handled during sweeps to avoid repeatedly using broken endpoints.

## Risk Filter

KYLO includes an optional local **MS Ban Risk** filter. It is disabled by default (`skip_high_risk=false`, `show_risk=false`).

Important:

- It relies on local rules and heuristics.
- It does not guarantee protection against Microsoft forced renames or bans.
- Use it as an additional signal, not as a guarantee.

## Workspace Files & Security

Ignored via `.gitignore`:

- `notify.conf`
- `proxies.txt`
- `drops.json`
- `words.txt`
- `results/`
- `logs/`
- `__pycache__/`, `*.pyc`, virtual environments, IDE files

Security notes:

- Never commit `notify.conf` or `proxies.txt` if they contain real credentials.
- Do not paste webhook URLs, Telegram tokens, or proxy passwords into issues.
- Without proxies, keep `threads = 1` and a delay around `1.2s` to avoid `429` rate limits.

## Known Limitations

- The public Mojang API returns `404` for available names, 37-day cooldowns, and filter-blocked names alike. Always verify the final status on NameMC.
- Bulk API checks are limited to 10 names per request.
- Drop timers are local; they do not query a live drop feed. You must add expected drop times yourself.
- The MS Ban Risk filter is heuristic and disabled by default.
- Notification delivery depends on Discord/Telegram availability and valid webhook credentials.
- The project is in beta; timing and edge cases may change.

## Contributing & Issues

Issues and pull requests are welcome:

https://github.com/knoxctl/Kylo/issues

When reporting a bug, include:

- OS and Python version
- What mode/command you ran
- Expected vs actual behavior
- Relevant error output without secrets

## Disclaimer

This project is provided for educational and personal use. You are solely responsible for complying with the Mojang/Microsoft Terms of Service and any applicable server or platform rules. The author assumes no liability for account restrictions, bans, data loss, or misuse.

## License

MIT License

Copyright (c) 2026 knoxctl

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.