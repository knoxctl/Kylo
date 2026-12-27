import importlib.util
import subprocess
import sys

if not getattr(sys, "frozen", False):
    _missing = [p for p in ("requests", "rich") if importlib.util.find_spec(p) is None]
    if _missing:
        print(f"[KYLO] Installing missing packages: {', '.join(_missing)}...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *_missing])
        
import argparse
import sys
import time
from typing import List

from rich import box
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from app.config import (
    DEFAULT_DROPS,
    DEFAULT_NOTIFY,
    DEFAULT_OUTPUT,
    DEFAULT_PROXIES,
    DEFAULT_WORDLIST,
    LOGO_THEMES,
    VERSION,
    bootstrap_workspace,
    clear_screen,
    load_and_validate_wordlist,
    load_config,
    parse_bool_flag,
    parse_shard,
    save_config_values,
)
from app.notify import AsyncNotifier
from app.proxies import load_proxies, run_proxy_checker
from app.sweeper import execute_sweep, run_single_nick_checker
from app.timers import DropWatchlist, run_drop_timers_menu
from app.ui import (
    ask_int_range,
    ask_yn,
    console,
    print_banner,
    print_main_menu,
    render_gradient_bar,
    run_sweep_wizard,
)


def run_theme_picker(notify_path: str) -> None:
    keys = list(LOGO_THEMES.keys())
    while True:
        clear_screen()
        cfg = load_config(notify_path)
        active = cfg.get("theme", "cyber")
        print_banner(active)

        table = Table(
            box=box.SIMPLE,
            border_style="grey50",
            header_style="grey50",
            padding=(0, 2),
        )
        table.add_column("#", style="bright_cyan bold", width=4)
        table.add_column("Theme", style="bright_white", width=18)
        table.add_column("Palette Preview", width=26)
        table.add_column("Status", width=10)

        for idx, key in enumerate(keys, start=1):
            label, stops = LOGO_THEMES[key]
            mark = Text("● active", style="bright_cyan bold") if key == active else Text("", style="grey50")
            table.add_row(f"[{idx}]", label, render_gradient_bar(stops, width=24), mark)

        console.print(
            Panel(
                table,
                title="[bright_cyan bold]LOGO GRADIENT PALETTE[/]",
                border_style="grey50",
                padding=(1, 2),
            )
        )
        console.print(Text("  Enter 1–6 to preview & apply, or 0 to return.", style="grey50"))
        console.print()

        choice = ask_int_range("Select theme", default=0, low=0, high=len(keys))
        if choice == 0:
            return
        selected_key = keys[choice - 1]
        save_config_values(notify_path, {"theme": selected_key})


def run_config_menu(notify_path: str) -> None:
    while True:
        clear_screen()
        print_banner()
        cfg = load_config(notify_path)
        ds_status = "[bright_cyan]set[/]" if cfg.get("discord") else "[grey50]empty[/]"
        tg_status = "[bright_cyan]set[/]" if (cfg.get("tg_token") and cfg.get("tg_chat")) else "[grey50]empty[/]"
        dr_on = parse_bool_flag(cfg.get("notify_drops"), True)
        hr_on = parse_bool_flag(cfg.get("skip_high_risk"), False)
        sr_on = parse_bool_flag(cfg.get("show_risk"), False)
        theme_key = cfg.get("theme", "cyber")
        theme_label = LOGO_THEMES.get(theme_key, ("Cyber Ice", []))[0]

        lines = [
            f"[bright_cyan bold][1][/] [bright_white bold]Discord Webhook[/]    [grey50]({ds_status}[grey50])[/]",
            f"[bright_cyan bold][2][/] [bright_white bold]Telegram Bot[/]       [grey50]({tg_status}[grey50])[/]",
            f"[bright_cyan bold][3][/] [bright_white bold]Drop Timer alerts[/]  [grey50]({'[bright_cyan]ON[/]' if dr_on else '[yellow]OFF[/]'}[grey50]) — webhook at 5m & 0m while waiting[/]",
            f"[bright_cyan bold][4][/] [bright_white bold]Skip HIGH RISK[/]     [grey50]({'[bright_cyan]ON[/]' if hr_on else '[grey50]OFF[/]'}[grey50]) — skip risky names in alerts[/]",
            f"[bright_cyan bold][5][/] [bright_white bold]Show MS Ban Risk[/]   [grey50]({'[bright_cyan]ON[/]' if sr_on else '[grey50]OFF[/]'}[grey50]) — show risk tags in sweep & checker[/]",
            "[bright_cyan bold][6][/] [bright_white bold]Test notifications[/] [grey50]— send test card to Discord / Telegram[/]",
            f"[bright_cyan bold][7][/] [bright_white bold]Logo Gradient[/]      [grey50](active: [bright_cyan]{theme_label}[/][grey50]) — palette preview[/]",
            "[grey50][0][/] [grey50]Back to Main Menu[/]",
            "",
            "[yellow]Note:[/] [grey50]MS Ban Risk runs on local predefined rules/wordlists. It is experimental[/]",
            "[grey50]and does NOT guarantee 100% protection against Microsoft forced renames or bans.[/]",
        ]
        console.print(
            Panel(
                "\n".join(lines),
                title="[bright_cyan bold]CONFIG & THEME[/]",
                border_style="grey50",
                padding=(1, 2),
            )
        )
        console.print()

        choice = ask_int_range("Select option", default=0, low=0, high=7)
        if choice == 0:
            return

        if choice == 1:
            raw = console.input(
                "[bright_cyan]➤[/] Discord Webhook URL [grey50](Enter = clear, 0 = back)[/]: "
            ).strip()
            if raw == "0":
                continue
            save_config_values(notify_path, {"discord": raw})
            console.print(Text("  ✔ Saved Discord webhook.", style="bright_cyan"))
            console.input("\n[grey50]Press Enter to continue...[/]")

        elif choice == 2:
            tok = console.input(
                "[bright_cyan]➤[/] Telegram Bot Token [grey50](Enter = clear, 0 = back)[/]: "
            ).strip()
            if tok == "0":
                continue
            if not tok:
                save_config_values(notify_path, {"tg_token": "", "tg_chat": ""})
                console.print(Text("  ✔ Cleared Telegram settings.", style="bright_cyan"))
            else:
                chat = console.input(
                    "[bright_cyan]➤[/] Telegram Chat ID [grey50](from @userinfobot, 0 = back)[/]: "
                ).strip()
                if chat == "0":
                    continue
                save_config_values(notify_path, {"tg_token": tok, "tg_chat": chat})
                console.print(Text("  ✔ Saved Telegram bot settings.", style="bright_cyan"))
            console.input("\n[grey50]Press Enter to continue...[/]")

        elif choice == 3:
            save_config_values(notify_path, {"notify_drops": "false" if dr_on else "true"})

        elif choice == 4:
            save_config_values(notify_path, {"skip_high_risk": "false" if hr_on else "true"})

        elif choice == 5:
            save_config_values(notify_path, {"show_risk": "false" if sr_on else "true"})

        elif choice == 6:
            notifier = AsyncNotifier(load_config(notify_path))
            console.print(Text("\n  Sending test alert...", style="grey50"))
            for line in notifier.send_test():
                console.print(Text(f"  {line}", style="bright_white"))
            notifier.close(timeout=2.0)
            console.input("\n[grey50]Press Enter to continue...[/]")

        elif choice == 7:
            run_theme_picker(notify_path)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kylo.py",
        description=f"KYLO v{VERSION} — Fast Minecraft Name Sweeper with Bulk API, Pattern Generator & Webhooks.",
    )
    parser.add_argument("--mode", choices=("brute", "pattern", "wordlist"), default=None)
    parser.add_argument("--min", dest="min_len", type=int, default=3, help="Min nickname length (3-16).")
    parser.add_argument("--max", dest="max_len", type=int, default=None, help="Max nickname length (3-16).")
    parser.add_argument("--letters-only", action="store_true")
    parser.add_argument("--pattern", type=str, default=None, help="Pattern preset (cvcv, vcvc, cvcvc) or mask (e.g. knox_??).")
    parser.add_argument("--random", dest="randomize", action="store_true")
    parser.add_argument("--wordlist", type=str, default=None)
    parser.add_argument("--threads", type=int, default=None, help="Worker threads (rec: 1 without proxies; 5-20 with proxies).")
    parser.add_argument("--delay", type=float, default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch", type=int, default=10)
    parser.add_argument("--output", type=str, default=DEFAULT_OUTPUT)
    parser.add_argument("--proxies", type=str, default=DEFAULT_PROXIES)
    parser.add_argument("--notify-config", type=str, default=DEFAULT_NOTIFY)
    parser.add_argument("--drops-file", type=str, default=DEFAULT_DROPS)
    parser.add_argument("--shard", type=str, default="1/1")
    parser.add_argument("--no-resume", action="store_true", help="Ignore checkpoint and start fresh (clears result list).")
    parser.add_argument("--keep-lists", action="store_true", help="Keep existing result list even when starting a fresh run.")
    parser.add_argument("--check-proxies", action="store_true", help="Test all proxies in proxies.txt against Mojang API and exit.")
    parser.add_argument("--test-notify", action="store_true", help="Send a test Discord/Telegram notification and exit.")
    return parser


def main() -> None:
    interactive = len(sys.argv) == 1
    if not interactive and any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_arg_parser().parse_args()
        return

    if interactive:
        created_once = bootstrap_workspace()
        first_show = True
        while True:
            clear_screen()
            print_banner()
            if first_show and created_once:
                console.print(
                    Text(
                        f"Workspace initialized — created {len(created_once)} missing file(s): "
                        + ", ".join(created_once),
                        style="grey50",
                    )
                )
                console.print()
            first_show = False

            proxies_raw = load_proxies(DEFAULT_PROXIES)
            watchlist = DropWatchlist(DEFAULT_DROPS)
            cfg_now = load_config(DEFAULT_NOTIFY)
            ch_list = []
            if cfg_now.get("discord"):
                ch_list.append("DC")
            if cfg_now.get("tg_token") and cfg_now.get("tg_chat"):
                ch_list.append("TG")
            notify_label = "+".join(ch_list) if ch_list else "off"

            vis_drops, _ = watchlist.visible_and_hidden(time.time())
            print_main_menu(len(proxies_raw), len(vis_drops), notify_label)

            choice = ask_int_range("Select option (Enter = 1)", default=1, low=0, high=7)
            if choice == 0:
                console.print(Text("Bye!", style="grey50"))
                return

            if choice == 4:
                show_risk = parse_bool_flag(cfg_now.get("show_risk"), False)
                run_single_nick_checker(watchlist, proxies_raw, show_risk=show_risk)
                continue

            if choice == 5:
                run_drop_timers_menu(watchlist, DEFAULT_NOTIFY)
                continue

            if choice == 6:
                clear_screen()
                print_banner()
                run_proxy_checker(DEFAULT_PROXIES, interactive=True)
                console.input("[grey50]Press Enter to return to Main Menu...[/]")
                continue

            if choice == 7:
                run_config_menu(DEFAULT_NOTIFY)
                continue

            mode = "brute" if choice == 1 else ("pattern" if choice == 2 else "wordlist")
            clear_screen()
            print_banner()
            wiz = run_sweep_wizard(mode, proxies_raw)
            if wiz is None:
                continue

            execute_sweep(
                interactive=True,
                mode=wiz["mode"],
                min_len=wiz["min_len"],
                max_len=wiz["max_len"],
                letters_only=wiz["letters_only"],
                randomize=wiz["randomize"],
                wordlist_path=wiz["wordlist_path"],
                words=wiz["words"],
                invalid_words=wiz["invalid_words"],
                dup_words=wiz["dup_words"],
                proxies_raw=proxies_raw,
                batch_size=wiz["batch_size"],
                threads=wiz["threads"],
                delay=wiz["delay"],
                limit=wiz["limit"],
                shard_id=wiz["shard_id"],
                shard_count=wiz["shard_count"],
                output_file=DEFAULT_OUTPUT,
                notify_path=DEFAULT_NOTIFY,
                drops_file=DEFAULT_DROPS,
                no_resume=False,
                keep_lists=False,
                pattern=wiz["pattern"],
            )
            if not ask_yn("Return to Main Menu?", default=True):
                return
    else:
        clear_screen()
        print_banner()
        args = build_arg_parser().parse_args()
        bootstrap_workspace(
            output_file=args.output,
            proxies_file=args.proxies,
            notify_file=args.notify_config,
            wordlist_file=args.wordlist or DEFAULT_WORDLIST,
            drops_file=args.drops_file,
        )

        if args.check_proxies:
            run_proxy_checker(args.proxies, interactive=False)
            return

        if args.test_notify:
            cfg = load_config(args.notify_config)
            notifier = AsyncNotifier(cfg)
            console.print(Text(f"Testing notifications from {args.notify_config}...", style="bright_cyan"))
            for line in notifier.send_test():
                console.print(Text(f"  {line}", style="bright_white"))
            notifier.close(timeout=2.0)
            return

        if args.mode:
            mode = args.mode
        elif args.pattern:
            mode = "pattern"
        elif args.wordlist:
            mode = "wordlist"
        else:
            mode = "brute"

        min_len = args.min_len
        max_len = args.max_len if args.max_len is not None else min_len
        if mode == "brute" and not (3 <= min_len <= max_len <= 16):
            console.print(Text("Length must be between 3 and 16.", style="grey50"))
            sys.exit(1)

        try:
            shard_id, shard_count = parse_shard(args.shard)
        except ValueError as e:
            console.print(Text(str(e), style="grey50"))
            sys.exit(1)

        wordlist_path = args.wordlist or DEFAULT_WORDLIST
        words: List[str] = []
        invalid_words = 0
        dup_words = 0
        if mode == "wordlist":
            try:
                words, invalid_words, dup_words = load_and_validate_wordlist(wordlist_path)
            except FileNotFoundError:
                console.print(Text(f"{wordlist_path} not found.", style="grey50"))
                sys.exit(1)
            if not words:
                console.print(Text(f"No valid Minecraft names found in {wordlist_path}.", style="grey50"))
                sys.exit(1)

        proxies_raw = load_proxies(args.proxies)
        rec_threads = max(2, min(len(proxies_raw), 20)) if proxies_raw else 1

        execute_sweep(
            interactive=False,
            mode=mode,
            min_len=min_len,
            max_len=max_len,
            letters_only=args.letters_only,
            randomize=args.randomize,
            wordlist_path=wordlist_path,
            words=words,
            invalid_words=invalid_words,
            dup_words=dup_words,
            proxies_raw=proxies_raw,
            batch_size=max(1, min(args.batch, 10)),
            threads=max(1, min(args.threads if args.threads is not None else rec_threads, 100)),
            delay=max(0.0, args.delay if args.delay is not None else (0.1 if proxies_raw else 1.2)),
            limit=max(0, args.limit),
            shard_id=shard_id,
            shard_count=shard_count,
            output_file=args.output,
            notify_path=args.notify_config,
            drops_file=args.drops_file,
            no_resume=args.no_resume,
            keep_lists=args.keep_lists,
            pattern=args.pattern or "cvcv",
        )


if __name__ == "__main__":
    main()