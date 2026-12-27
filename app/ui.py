import math
import time
from typing import Any, Dict, List, Optional, Tuple

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

try:
    from rich.console import Group
except ImportError:
    from rich.container import Group

from app.config import (
    DEFAULT_NOTIFY,
    DEFAULT_WORDLIST,
    LOGO,
    MAX_VISIBLE_WORKERS,
    VERSION,
    GoBack,
    WorkerState,
    format_duration,
    get_theme_stops,
    lerp_rgb,
    load_and_validate_wordlist,
    load_config,
    namemc_link,
    parse_pattern_pools,
    parse_shard,
)
from app.risk import assess_name_risk

console = Console()


def render_gradient_bar(stops: List[Tuple[int, int, int]], width: int = 24) -> Text:
    bar = Text()
    for x in range(width):
        bar.append("█", style=lerp_rgb(x / max(width - 1, 1), stops))
    return bar


def hit_dot_style(name: str, show_risk: bool = False) -> str:
    if show_risk:
        return assess_name_risk(name).style
    if len(name) == 3:
        return "bright_cyan bold"
    if len(name) == 4 and name.isalpha():
        return "bright_green bold"
    if len(name) == 4:
        return "bright_yellow bold"
    return "bright_white bold"


def print_banner(theme_name: Optional[str] = None) -> None:
    if theme_name is None:
        theme_name = load_config(DEFAULT_NOTIFY).get("theme", "cyber")
    stops = get_theme_stops(theme_name)
    max_w = max(len(line) for line in LOGO)
    col_styles = [
        lerp_rgb(x / max(max_w - 1, 1), stops)
        for x in range(max_w)
    ]
    for line in LOGO:
        row = Text()
        for x, ch in enumerate(line):
            row.append(ch, style=col_styles[x] if ch != " " else "")
        console.print(row)
    console.print(
        Text(f"Minecraft Name Sweeper // v{VERSION}", style="grey50"),
        justify="center",
    )
    console.print()


def print_main_menu(
    proxies_count: int,
    drops_active: int,
    notify_label: str,
) -> None:
    not_tag = f"[bright_cyan]{notify_label}[/]" if notify_label != "off" else "[grey50]OFF[/]"
    lines = [
        "[bright_cyan bold][1][/] [bright_white bold]Brute force[/]       [grey50]— sweep all combinations by length (Enter = default)[/]",
        "[bright_cyan bold][2][/] [bright_white bold]Pattern / CVCV[/]    [grey50]— pronounceable names (kylo, mora) & custom masks[/]",
        "[bright_cyan bold][3][/] [bright_white bold]Wordlist[/]          [grey50]— check usernames from words.txt[/]",
        "[bright_cyan bold][4][/] [bright_white bold]Check nickname[/]    [grey50]— check 1 username (rules, NameMC & optional risk)[/]",
        f"[bright_cyan bold][5][/] [bright_white bold]Drop timers[/]       [grey50]— live 1m countdowns ≤2d + webhooks ({drops_active} active)[/]",
        f"[bright_cyan bold][6][/] [bright_white bold]Check proxies[/]     [grey50]— test proxies.txt against Mojang API ({proxies_count} loaded)[/]",
        f"[bright_cyan bold][7][/] [bright_white bold]Config & Theme[/]    [grey50]— Discord/TG webhooks, MS risk & logo palette ({not_tag}[grey50])[/]",
        "[grey50][0][/] [grey50]Exit[/]              [grey50]— close KYLO[/]",
    ]
    console.print(
        Panel(
            "\n".join(lines),
            title="[bright_cyan bold]MAIN MENU[/]",
            border_style="grey50",
            padding=(1, 2),
        )
    )
    console.print()


def ask(prompt: str, default=None, cast=str, allow_back: bool = False):
    suffix = f" [grey50]\\[{default}][/]: " if default is not None else ": "
    while True:
        raw = console.input(f"[bright_cyan]➤[/] {prompt}{suffix}").strip()
        if allow_back and raw == "0":
            raise GoBack()
        if not raw:
            if default is not None:
                return default
            continue
        try:
            return cast(raw)
        except ValueError:
            console.print(Text("  Invalid input, try again.", style="grey50"))


def ask_int_range(
    prompt: str, default: int, low: int, high: int, allow_back: bool = False
) -> int:
    while True:
        val = ask(prompt, default=default, cast=int, allow_back=allow_back)
        if low <= val <= high:
            return val
        console.print(
            Text(f"  Value must be between {low} and {high}.", style="grey50")
        )


def ask_yn(prompt: str, default: bool = True, allow_back: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        raw = console.input(
            f"[bright_cyan]➤[/] {prompt} [grey50]\\[{hint}][/]: "
        ).strip().lower()
        if allow_back and raw == "0":
            raise GoBack()
        if not raw:
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        console.print(Text("  Invalid input, enter 'y' or 'n' (or '0' to go back).", style="grey50"))


def ask_delay(default: float, allow_back: bool = True) -> float:
    hint = "0.0 = no delay, 0 = back" if allow_back else "0.0 = no delay"
    while True:
        raw = console.input(
            f"[bright_cyan]➤[/] Delay between requests, sec [grey50]({hint}) \\[{default}][/]: "
        ).strip().lower()
        if allow_back and raw == "0":
            raise GoBack()
        if not raw:
            return default
        if raw in ("none", "no"):
            return 0.0
        try:
            val = float(raw.replace(",", "."))
            if val < 0:
                console.print(Text("  Delay must be >= 0.", style="grey50"))
                continue
            return val
        except ValueError:
            console.print(Text("  Invalid number, try again (use 0.0 for zero delay).", style="grey50"))


def ask_limit(default: int = 0, allow_back: bool = True) -> int:
    default_label = "unlimited" if default == 0 else str(default)
    hint = "Enter = unlimited, 0 = back" if allow_back else "Enter = unlimited"
    while True:
        raw = console.input(
            f"[bright_cyan]➤[/] How many to check [grey50]({hint}) \\[{default_label}][/]: "
        ).strip().lower()
        if allow_back and raw == "0":
            raise GoBack()
        if not raw:
            return default
        if raw in ("unlimited", "all", "inf"):
            return 0
        try:
            val = int(raw)
            if val < 1:
                console.print(Text("  Enter a number >= 1, or press Enter for unlimited.", style="grey50"))
                continue
            return val
        except ValueError:
            console.print(Text("  Invalid number, try again.", style="grey50"))


def ask_shard(default: str = "1/1", allow_back: bool = True) -> Tuple[int, int]:
    while True:
        raw = ask(
            "Shard (X/Y, Enter = single run)",
            default=default,
            cast=str,
            allow_back=allow_back,
        )
        try:
            return parse_shard(raw)
        except ValueError as e:
            console.print(Text(f"  {e}", style="grey50"))


def status_badge(status: Optional[str], name: str = "", show_risk: bool = False) -> Text:
    if status is None:
        return Text("…", style="grey50")
    if status == "HIT":
        style = hit_dot_style(name, show_risk=show_risk)
        return Text("● CANDIDATE (404)", style=style)
    return Text("× taken", style="grey50")


def render_dashboard(
    stats: Any,
    total: int,
    pool: Any,
    watchlist: Any,
    timer_tick_ts: float,
    batch_size: int,
    shard_label: str,
    show_risk: bool = False,
) -> Panel:
    cpm = stats.cpm()
    with stats.lock:
        checked = stats.checked
        taken = stats.taken
        hits = stats.hits
        rate_limits = stats.rate_limits
        last_name = stats.last_name
        last_status = stats.last_status
        recent = [dict(x) for x in stats.recent]
        workers_snap = [
            WorkerState(w.worker_id, w.target, w.status, w.proxy_label)
            for w in stats.workers.values()
        ]

    remaining = max(total - checked, 0)
    eta = (remaining / cpm * 60.0) if cpm > 0 else 0.0
    width = 44
    pct = (checked / total) if total else 0.0
    filled = int(width * min(pct, 1.0))

    bar = Text()
    bar.append("━" * filled, style="bright_cyan")
    bar.append("━" * (width - filled), style="grey50")

    line1 = Text.assemble(
        ("Last: ", "grey50"),
        (f"{last_name:<16}", "bright_white bold"),
        ("  ", ""),
        status_badge(last_status, last_name, show_risk=show_risk),
    )
    line2 = Text.assemble(
        bar,
        (f"  {pct * 100:5.1f}%", "bright_white bold"),
        (f"  [{checked:,}/{total:,}]", "grey50"),
        (f"  ETA {format_duration(eta) if cpm else '--'}", "grey50"),
    )

    proxy_str = f"{pool.alive_count()}/{pool.total}" if pool.enabled else "direct"
    line3 = Text.assemble(
        ("CPM ", "grey50"), (f"{cpm:,}", "bright_white bold"),
        ("   Hits(404) ", "grey50"), (f"{hits:,}", "bright_cyan bold"),
        ("   Taken ", "grey50"), (f"{taken:,}", "bright_white"),
        ("   429 ", "grey50"), (f"{rate_limits:,}", "bright_white"),
        ("   Batch ", "grey50"), (str(batch_size), "bright_white"),
        ("   Proxies ", "grey50"), (proxy_str, "bright_cyan" if pool.enabled else "grey50"),
    )

    parts = [line1, Text(""), line2, line3]

    w_table = Table(
        box=None,
        show_header=True,
        header_style="grey50",
        padding=(0, 2, 0, 0),
        expand=False,
    )
    w_table.add_column("Worker", style="bright_cyan", width=6)
    w_table.add_column("Target", style="bright_white", width=22)
    w_table.add_column("Status", width=18)
    w_table.add_column("Proxy", style="grey50", width=8)

    for w in workers_snap[:MAX_VISIBLE_WORKERS]:
        st_style = "grey50"
        if w.status == "checking":
            st_style = "bright_white"
        elif "429" in w.status or "wait" in w.status or "err" in w.status:
            st_style = "bright_cyan"
        w_table.add_row(
            f"W{w.worker_id}",
            w.target[:22],
            Text(w.status, style=st_style),
            w.proxy_label,
        )

    parts.append(Text(""))
    parts.append(w_table)
    if len(workers_snap) > MAX_VISIBLE_WORKERS:
        hidden = len(workers_snap) - MAX_VISIBLE_WORKERS
        parts.append(Text(f"  … and {hidden} more workers", style="grey50"))

    if recent:
        parts.append(Text(""))
        parts.append(Text("Recent hits:", style="grey50"))
        for item in recent:
            n = item["name"]
            dot_style = hit_dot_style(n, show_risk=show_risk)
            risk_part = ("", "")
            if show_risk:
                risk = assess_name_risk(n)
                risk_part = (f"[{risk.level:<9}]  ", risk.style)

            drop_info = watchlist.describe_timer(n, timer_tick_ts, respect_max_window=True)
            if drop_info:
                timer_str, timer_style, end_dot_style = drop_info
                parts.append(
                    Text.assemble(
                        ("  ● ", dot_style),
                        (f"{n:<16}", "bright_white bold"),
                        risk_part,
                        (f"{timer_str:<30}", timer_style),
                        (namemc_link(n), "grey50"),
                        ("  ●", end_dot_style),
                    )
                )
            else:
                parts.append(
                    Text.assemble(
                        ("  ● ", dot_style),
                        (f"{n:<16}", "bright_white bold"),
                        risk_part,
                        (namemc_link(n), "grey50"),
                    )
                )

    title = "[bright_cyan bold]KYLO // LIVE[/]"
    if shard_label:
        title += f" [grey50](shard {shard_label})[/]"

    return Panel(
        Group(*parts),
        title=title,
        border_style="grey50",
        padding=(1, 2),
    )


def print_settings_panel(rows: List[Tuple[str, str]]) -> None:
    body = "\n".join(f"[grey50]{k:<18}[/][bright_white]{v}[/]" for k, v in rows)
    console.print(
        Panel(
            body,
            title="[bright_cyan bold]SWEEP SETTINGS[/]",
            border_style="grey50",
            padding=(1, 2),
        )
    )
    console.print()


def print_summary(
    stats: Any,
    total: int,
    started: float,
    start_index: int,
    threads: int,
    batch_size: int,
    pool: Any,
    notifier: Any,
    output_file: str,
    ckpt_file: str,
    show_risk: bool = False,
) -> None:
    elapsed = time.monotonic() - started
    with stats.lock:
        checked = stats.checked
        taken = stats.taken
        hits = stats.hits
        skipped = stats.skipped
        rate_limits = stats.rate_limits
        errors = stats.errors
        found_hits = list(stats.found_hits)

    session_done = max(checked - start_index, 0)
    avg_cpm = (session_done / elapsed * 60.0) if elapsed > 0 else 0.0

    table = Table(
        box=box.ROUNDED,
        border_style="grey50",
        title="[bright_white bold]SUMMARY[/]",
        title_style="bright_white bold",
        padding=(0, 2),
    )
    table.add_column("Metric", style="grey50")
    table.add_column("Value", style="bright_white")

    proxy_summary = f"{pool.alive_count()}/{pool.total} alive" if pool.enabled else "direct"
    rows = [
        ("Elapsed", format_duration(elapsed)),
        ("Session Checked", f"{session_done:,}"),
        ("Total Progress", f"{checked:,} / {total:,}"),
        ("Candidates (404)", f"{hits:,}"),
        ("Taken", f"{taken:,}"),
        ("Skipped / Failed", f"{skipped:,}"),
        ("Rate Limits (429)", f"{rate_limits:,}"),
        ("Network Errors", f"{errors:,}"),
        ("Avg CPM", f"{avg_cpm:,.1f}"),
        ("Threads / Batch", f"{threads} / {batch_size}"),
        ("MS Ban Risk UI", "ON" if show_risk else "OFF"),
        ("Proxies", proxy_summary),
        ("Notified", f"{notifier.sent_count:,} ({notifier.channels_label()})" if notifier.enabled else "off"),
        ("Results file", output_file),
        ("Checkpoint", ckpt_file),
    ]
    for k, v in rows:
        table.add_row(k, v)

    console.print()
    console.print(table)
    console.print()

    if found_hits:
        console.print(Text("CANDIDATES FOUND (404):", style="bright_cyan bold"))
        for n in found_hits[:25]:
            dot_style = hit_dot_style(n, show_risk=show_risk)
            if show_risk:
                risk = assess_name_risk(n)
                console.print(
                    Text.assemble(
                        ("  ● ", dot_style),
                        (f"{n:<16}", "bright_white bold"),
                        (f"[{risk.level:<9}]  ", risk.style),
                        (namemc_link(n), "grey50"),
                    )
                )
            else:
                console.print(
                    Text.assemble(
                        ("  ● ", dot_style),
                        (f"{n:<16}", "bright_white bold"),
                        ("  ", ""),
                        (namemc_link(n), "grey50"),
                    )
                )
        if len(found_hits) > 25:
            console.print(Text(f"  … and {len(found_hits) - 25} more", style="grey50"))
        console.print()
    else:
        console.print(Text("No new hits found this session.", style="grey50"))
        console.print()


def run_sweep_wizard(mode: str, proxies_raw: List[Dict[str, str]]) -> Optional[Dict]:
    cfg: Dict = {
        "mode": mode,
        "min_len": 3,
        "max_len": 3,
        "letters_only": False,
        "pattern": "@$@$",
        "randomize": mode == "pattern",
        "wordlist_path": DEFAULT_WORDLIST,
        "words": [],
        "invalid_words": 0,
        "dup_words": 0,
        "batch_size": 10,
        "threads": max(2, min(len(proxies_raw), 20)) if proxies_raw else 1,
        "delay": 0.1 if proxies_raw else 1.2,
        "limit": 0,
        "shard_id": 1,
        "shard_count": 1,
    }

    if mode == "brute":
        steps = ["min_len", "max_len", "chars", "randomize", "batch", "threads", "delay", "limit", "shard"]
    elif mode == "pattern":
        steps = ["pattern", "randomize", "batch", "threads", "delay", "limit", "shard"]
    else:
        steps = ["wordlist", "randomize", "batch", "threads", "delay", "limit", "shard"]

    idx = 0
    console.print(Text("Tip: type '0' at any question to go back 1 step.", style="grey50"))
    console.print()

    while 0 <= idx < len(steps):
        st = steps[idx]
        try:
            if st == "min_len":
                cfg["min_len"] = ask_int_range(
                    "Nickname length (from)", default=cfg["min_len"], low=3, high=16, allow_back=True
                )
                if cfg["max_len"] < cfg["min_len"]:
                    cfg["max_len"] = cfg["min_len"]

            elif st == "max_len":
                cfg["max_len"] = ask_int_range(
                    "Nickname length (to)",
                    default=max(cfg["max_len"], cfg["min_len"]),
                    low=cfg["min_len"],
                    high=16,
                    allow_back=True,
                )

            elif st == "chars":
                use_full = ask_yn(
                    "Include digits and underscore",
                    default=not cfg["letters_only"],
                    allow_back=True,
                )
                cfg["letters_only"] = not use_full

            elif st == "pattern":
                console.print(
                    Panel(
                        "[bright_cyan bold][1][/] [bright_white]CVCV[/]   [grey50]— 4-letter pronounceable (kylo, mora, zeto) • 11,025 names[/]\n"
                        "[bright_cyan bold][2][/] [bright_white]VCVC[/]   [grey50]— 4-letter vowel-start (arok, elun, oren) • 11,025 names[/]\n"
                        "[bright_cyan bold][3][/] [bright_white]CVCVC[/]  [grey50]— 5-letter pronounceable (kylon, merek)   • 231,525 names[/]\n"
                        "[bright_cyan bold][4][/] [bright_white]Custom[/] [grey50]— mask: ? letter, # digit, * any, @ cons, $ vowel (e.g. knox_??)[/]",
                        title="[bright_cyan bold]PATTERN PRESETS[/]",
                        border_style="grey50",
                        padding=(0, 2),
                    )
                )
                p_choice = ask_int_range("Select preset", default=1, low=1, high=4, allow_back=True)
                if p_choice == 1:
                    cfg["pattern"] = "cvcv"
                elif p_choice == 2:
                    cfg["pattern"] = "vcvc"
                elif p_choice == 3:
                    cfg["pattern"] = "cvcvc"
                else:
                    while True:
                        raw_p = ask(
                            "Custom mask (e.g. knox_??, ??mc, @$@$)",
                            default=cfg["pattern"],
                            cast=str,
                            allow_back=True,
                        )
                        pools, info = parse_pattern_pools(raw_p)
                        if pools is None:
                            console.print(Text(f"  ✖ {info}", style="yellow"))
                            continue
                        total_c = math.prod(len(p) for p in pools)
                        console.print(Text(f"  Mask '{info}' -> {total_c:,} combinations.", style="bright_cyan"))
                        cfg["pattern"] = info
                        break

            elif st == "wordlist":
                path = ask("Wordlist file", default=cfg["wordlist_path"], cast=str, allow_back=True)
                try:
                    words, inv, dups = load_and_validate_wordlist(path)
                except FileNotFoundError:
                    console.print(Text(f"  ✖ File '{path}' not found.", style="yellow"))
                    continue
                if not words:
                    console.print(
                        Text(f"  ✖ No valid Minecraft usernames (3–16 English chars) in '{path}'.", style="yellow")
                    )
                    continue
                cfg["wordlist_path"] = path
                cfg["words"] = words
                cfg["invalid_words"] = inv
                cfg["dup_words"] = dups

            elif st == "randomize":
                cfg["randomize"] = ask_yn("Randomize order", default=cfg["randomize"], allow_back=True)

            elif st == "batch":
                cfg["batch_size"] = ask_int_range(
                    "Batch size via Bulk API (1-10)", default=cfg["batch_size"], low=1, high=10, allow_back=True
                )

            elif st == "threads":
                if proxies_raw:
                    rec_hi = min(len(proxies_raw), 20)
                    hint = (
                        f"rec: 5–{rec_hi} with {len(proxies_raw)} proxies"
                        if rec_hi >= 5
                        else f"rec: 1–{rec_hi} with {len(proxies_raw)} proxies"
                    )
                else:
                    hint = "rec: 1 without proxies; add proxies.txt for 5–20"
                cfg["threads"] = ask_int_range(
                    f"Threads [grey50]({hint})[/]",
                    default=cfg["threads"],
                    low=1,
                    high=100,
                    allow_back=True,
                )

            elif st == "delay":
                cfg["delay"] = ask_delay(default=cfg["delay"], allow_back=True)

            elif st == "limit":
                cfg["limit"] = ask_limit(default=cfg["limit"], allow_back=True)

            elif st == "shard":
                default_sh = f"{cfg['shard_id']}/{cfg['shard_count']}"
                sid, scnt = ask_shard(default=default_sh, allow_back=True)
                cfg["shard_id"] = sid
                cfg["shard_count"] = scnt

            idx += 1

        except GoBack:
            if idx == 0:
                return None
            idx -= 1
            console.print(Text("  ↩ Back 1 step.", style="grey50"))

    return cfg