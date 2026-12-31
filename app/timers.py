from datetime import datetime
import json
import os
import threading
import time
from typing import Dict, List, Optional, Tuple

from rich import box
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

try:
    from rich.console import Group
except ImportError:
    from rich.container import Group

from app.config import (
    DEFAULT_DROPS,
    DEFAULT_NOTIFY,
    DROP_ALERT_SOON_SEC,
    READY_GREEN_SEC,
    READY_YELLOW_SEC,
    TIMER_MAX_SHOW_SEC,
    TIMER_REFRESH_SEC,
    GoBack,
    clear_screen,
    format_remaining_min,
    load_config,
    namemc_link,
    parse_datetime_input,
    validate_minecraft_name,
)
from app.notify import AsyncNotifier
from app.ui import ask_int_range, console, print_banner


def readiness_dot(remaining_sec: float) -> Tuple[str, str]:
    if remaining_sec < 0:
        return "bright_cyan bold", "missed"
    if remaining_sec <= READY_GREEN_SEC:
        return "bright_green bold", "ready"
    if remaining_sec <= READY_YELLOW_SEC:
        return "bright_yellow bold", "closer"
    return "bright_red bold", "early"


class DropWatchlist:
    def __init__(self, filepath: str = DEFAULT_DROPS):
        self.filepath = filepath
        self._lock = threading.Lock()
        self._items: Dict[str, Dict] = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            try:
                with open(self.filepath, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._items = {k.lower(): v for k, v in data.items() if isinstance(v, dict)}
                else:
                    self._items = {}
            except (FileNotFoundError, json.JSONDecodeError, OSError):
                self._items = {}

    def _save_unlocked(self) -> None:
        tmp = self.filepath + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._items, f, indent=2)
            os.replace(tmp, self.filepath)
        except OSError:
            pass

    def upsert(self, name: str, drop_at: float) -> None:
        low = name.lower()
        with self._lock:
            self._items[low] = {
                "name": name,
                "drop_at": float(drop_at),
                "added_at": time.time(),
                "alert_5m_sent": False,
                "alert_0m_sent": False,
            }
            self._save_unlocked()

    def remove(self, name: str) -> bool:
        low = name.lower()
        with self._lock:
            if low in self._items:
                del self._items[low]
                self._save_unlocked()
                return True
            return False

    def get(self, name: str) -> Optional[Dict]:
        with self._lock:
            item = self._items.get(name.lower())
            return dict(item) if item else None

    def all_sorted(self) -> List[Dict]:
        with self._lock:
            items = [dict(v) for v in self._items.values()]
        items.sort(key=lambda x: float(x.get("drop_at", x.get("window_start", 0))))
        return items

    def visible_and_hidden(self, now_ts: float) -> Tuple[List[Dict], int]:
        items = self.all_sorted()
        visible: List[Dict] = []
        hidden = 0
        for item in items:
            drop_at = float(item.get("drop_at", item.get("window_start", 0)))
            if drop_at - now_ts > TIMER_MAX_SHOW_SEC:
                hidden += 1
            else:
                visible.append(item)
        return visible, hidden

    def check_due_alerts(self, now_ts: float, notifier: AsyncNotifier) -> List[str]:
        if not notifier.enabled or not notifier.notify_drops:
            return []
        events: List[str] = []
        dirty = False
        to_send: List[Tuple[str, float, str]] = []

        with self._lock:
            for entry in self._items.values():
                name = str(entry.get("name", ""))
                drop_at = float(entry.get("drop_at", entry.get("window_start", 0)))
                if not name or drop_at <= 0:
                    continue
                rem = drop_at - now_ts

                if 0 < rem <= DROP_ALERT_SOON_SEC and not entry.get("alert_5m_sent", False):
                    entry["alert_5m_sent"] = True
                    dirty = True
                    to_send.append((name, drop_at, "soon"))
                    events.append(f"{name} (≤5m alert sent)")

                if -300 <= rem <= 0 and not entry.get("alert_0m_sent", False):
                    entry["alert_0m_sent"] = True
                    dirty = True
                    to_send.append((name, drop_at, "now"))
                    events.append(f"{name} (DROP NOW alert sent)")

            if dirty:
                self._save_unlocked()

        for name, drop_at, stage in to_send:
            notifier.send_drop_alert(name, drop_at, stage)

        return events

    def describe_timer(
        self, name: str, now_ts: float, respect_max_window: bool = True
    ) -> Optional[Tuple[str, str, str]]:
        entry = self.get(name)
        if not entry:
            return None
        drop_at = float(entry.get("drop_at", entry.get("window_start", 0)))
        rem = drop_at - now_ts
        if respect_max_window and rem > TIMER_MAX_SHOW_SEC:
            return None

        date_str = datetime.fromtimestamp(drop_at).strftime("%d.%m.%Y %H:%M")
        dot_style, _ = readiness_dot(rem)

        if rem < 0:
            rem_str = f"missed {format_remaining_min(abs(rem))} ago"
            text_style = "bright_cyan"
        elif rem <= READY_GREEN_SEC:
            rem_str = format_remaining_min(rem)
            text_style = "bright_green"
        elif rem <= READY_YELLOW_SEC:
            rem_str = format_remaining_min(rem)
            text_style = "bright_yellow"
        else:
            rem_str = format_remaining_min(rem)
            text_style = "bright_white"

        return f"{date_str} · {rem_str}", text_style, dot_style


def prompt_add_drop_timer(watchlist: DropWatchlist, preset_name: Optional[str] = None) -> None:
    step = 0
    name = preset_name or ""

    console.print(Text("Tip: enter '0' at any step to go back 1 step.", style="grey50"))
    console.print()

    while True:
        try:
            if step == 0:
                if preset_name:
                    name = preset_name
                    step = 1
                    continue
                raw = console.input(
                    "[bright_cyan]➤[/] Nickname to track [grey50](3–16 English chars, 0 = back)[/]: "
                ).strip()
                if raw == "0":
                    return
                ok, err = validate_minecraft_name(raw)
                if not ok:
                    console.print(Text(f"  ✖ {err}", style="yellow"))
                    continue
                name = raw
                step = 1

            elif step == 1:
                raw_dt = console.input(
                    "[bright_cyan]➤[/] Drop date/time OR countdown from NameMC "
                    "[grey50](e.g. 1/14/2027 · 12:18:41 AM, 14.01.2027 00:18, or 23:06:41:22; 0 = back)[/]: "
                ).strip()
                if raw_dt == "0":
                    raise GoBack()
                ts = parse_datetime_input(raw_dt)
                if ts is None:
                    console.print(
                        Text(
                            "  ✖ Could not parse date/countdown. Examples: "
                            "'1/14/2027 · 12:18:41 AM', '14.01.2027 00:18', '2027-01-14 00:18', '23:06:41:22', '23d 6h 41m'.",
                            style="yellow",
                        )
                    )
                    continue
                watchlist.upsert(name, ts)
                now_ts = time.time()
                desc = watchlist.describe_timer(name, now_ts, respect_max_window=False)
                if desc:
                    timer_txt, txt_style, dot_style = desc
                    console.print(
                        Text.assemble(
                            ("  ✔ Saved ", "bright_cyan"),
                            (name, "bright_white bold"),
                            ("  ", ""),
                            (timer_txt, txt_style),
                            ("  ●", dot_style),
                        )
                    )
                    if ts - now_ts > TIMER_MAX_SHOW_SEC:
                        console.print(
                            Text(
                                "  (>2 days left — hidden from live board until ≤2 days remain)",
                                style="grey50",
                            )
                        )
                return

        except GoBack:
            if step == 1 and preset_name:
                return
            if step == 0:
                return
            step -= 1


def render_drop_timers_panel(
    watchlist: DropWatchlist,
    tick_ts: float,
    empty_countdown: Optional[int] = None,
    webhook_label: str = "off",
    last_alert: str = "",
) -> Panel:
    visible, hidden = watchlist.visible_and_hidden(tick_ts)
    updated_at = datetime.fromtimestamp(tick_ts).strftime("%H:%M")

    if not visible:
        if hidden > 0:
            msg = f"No upcoming drops within 2 days ({hidden} tracked timer(s) > 2d are hidden)."
        else:
            msg = "No drop timers yet. Add one from the Drop Timers menu."
        lines = [Text(msg, style="grey50")]
        if empty_countdown is not None:
            lines.append(Text(""))
            lines.append(
                Text(f"Returning to Main Menu in {empty_countdown}s...", style="bright_cyan")
            )
        body = Group(*lines)
    else:
        table = Table(
            box=box.SIMPLE,
            border_style="grey50",
            header_style="grey50",
            padding=(0, 2),
        )
        table.add_column("Name", style="bright_white bold", width=16)
        table.add_column("Drop Date · Time Left", width=36)
        table.add_column("NameMC", style="grey50")
        table.add_column("", width=2, justify="right")

        for item in visible:
            name = item["name"]
            desc = watchlist.describe_timer(name, tick_ts, respect_max_window=True)
            if desc:
                timer_txt, txt_style, dot_style = desc
                table.add_row(
                    name,
                    Text(timer_txt, style=txt_style),
                    namemc_link(name),
                    Text("●", style=dot_style),
                )

        legend = Text.assemble(
            ("  ● ", "bright_red bold"), ("1–2d early   ", "grey50"),
            ("● ", "bright_yellow bold"), ("≤24h closer   ", "grey50"),
            ("● ", "bright_green bold"), ("≤1h ready!   ", "grey50"),
            ("● ", "bright_cyan bold"), ("missed", "grey50"),
        )
        hidden_note = f"  •  {hidden} hidden (>2d)" if hidden > 0 else ""
        wh_note = f"  •  Webhooks: {webhook_label}"
        footer = Text(
            f"  Updated {updated_at}  •  1m refresh{hidden_note}{wh_note}  •  Ctrl+C to return",
            style="grey50",
        )
        group_items = [table, legend, footer]
        if last_alert:
            group_items.append(Text(f"  ⚡ Last webhook: {last_alert}", style="bright_cyan"))
        body = Group(*group_items)

    return Panel(
        body,
        title="[bright_cyan bold]KYLO // DROP TIMERS (≤2d, 1m REFRESH)[/]",
        border_style="grey50",
        padding=(1, 2),
    )


def run_drop_timers_menu(
    watchlist: DropWatchlist, notify_path: str = DEFAULT_NOTIFY
) -> None:
    while True:
        clear_screen()
        print_banner()
        watchlist.reload()
        visible, hidden = watchlist.visible_and_hidden(time.time())
        board_hint = f"{len(visible)} active ≤2d"
        if hidden:
            board_hint += f", {hidden} hidden >2d"

        menu_lines = [
            f"[bright_cyan bold][1][/] [bright_white bold]Live countdown board[/] [grey50]— {board_hint} (1m refresh + 5m/0m webhooks)[/]",
            "[bright_cyan bold][2][/] [bright_white bold]Add / edit timer[/]     [grey50]— paste NameMC drop date or countdown[/]",
            "[bright_cyan bold][3][/] [bright_white bold]Remove timer[/]         [grey50]— delete a nickname from drops.json[/]",
            "[grey50][0][/] [grey50]Back to Main Menu[/]",
        ]
        console.print(
            Panel(
                "\n".join(menu_lines),
                title="[bright_cyan bold]DROP TIMERS[/]",
                border_style="grey50",
                padding=(1, 2),
            )
        )
        console.print()

        choice = ask_int_range("Select option", default=1, low=0, high=3)
        if choice == 0:
            return
        if choice == 1:
            clear_screen()
            print_banner()
            vis_now, _ = watchlist.visible_and_hidden(time.time())
            if not vis_now:
                try:
                    with Live(
                        render_drop_timers_panel(watchlist, time.time(), empty_countdown=7),
                        console=console,
                        refresh_per_second=4,
                        transient=False,
                    ) as live:
                        for rem in range(7, 0, -1):
                            live.update(
                                render_drop_timers_panel(watchlist, time.time(), empty_countdown=rem)
                            )
                            for _ in range(4):
                                time.sleep(0.25)
                except KeyboardInterrupt:
                    pass
                return

            cfg = load_config(notify_path)
            notifier = AsyncNotifier(cfg)
            wh_label = (
                f"{notifier.channels_label()} (5m & 0m)"
                if (notifier.enabled and notifier.notify_drops)
                else "off"
            )
            last_alert = ""
            tick_ts = time.time()
            last_tick_mono = time.monotonic()
            last_alert_check = 0.0

            try:
                with Live(
                    render_drop_timers_panel(
                        watchlist, tick_ts, webhook_label=wh_label, last_alert=last_alert
                    ),
                    console=console,
                    refresh_per_second=2,
                    transient=False,
                ) as live:
                    while True:
                        time.sleep(0.25)
                        now_mono = time.monotonic()
                        need_redraw = False

                        if now_mono - last_alert_check >= 1.0:
                            fired = watchlist.check_due_alerts(time.time(), notifier)
                            last_alert_check = now_mono
                            if fired:
                                last_alert = ", ".join(fired)
                                tick_ts = time.time()
                                need_redraw = True

                        if now_mono - last_tick_mono >= TIMER_REFRESH_SEC:
                            tick_ts = time.time()
                            last_tick_mono = now_mono
                            need_redraw = True

                        if need_redraw:
                            live.update(
                                render_drop_timers_panel(
                                    watchlist,
                                    tick_ts,
                                    webhook_label=wh_label,
                                    last_alert=last_alert,
                                )
                            )
            except KeyboardInterrupt:
                pass
            finally:
                notifier.close(timeout=3.0)
        elif choice == 2:
            console.print()
            prompt_add_drop_timer(watchlist)
            console.input("\n[grey50]Press Enter to continue...[/]")
        elif choice == 3:
            items = watchlist.all_sorted()
            if not items:
                console.print(Text("  Watchlist is empty.", style="grey50"))
                console.input("\n[grey50]Press Enter to continue...[/]")
                continue
            console.print()
            for idx, item in enumerate(items, start=1):
                console.print(Text(f"  [{idx}] {item['name']}", style="bright_white"))
            console.print()
            raw = console.input(
                "[bright_cyan]➤[/] Number, nickname, or 'all' to remove [grey50](0 = back)[/]: "
            ).strip()
            if raw == "0" or not raw:
                continue
            if raw.lower() == "all":
                for item in items:
                    watchlist.remove(item["name"])
                console.print(Text(f"  ✔ Removed all {len(items)} timer(s).", style="bright_cyan"))
            elif raw.isdigit() and 1 <= int(raw) <= len(items):
                target = items[int(raw) - 1]["name"]
                watchlist.remove(target)
                console.print(Text(f"  ✔ Removed '{target}'.", style="bright_cyan"))
            elif watchlist.remove(raw):
                console.print(Text(f"  ✔ Removed '{raw}'.", style="bright_cyan"))
            else:
                console.print(Text(f"  ✖ '{raw}' not found in drops.json.", style="yellow"))
            console.input("\n[grey50]Press Enter to continue...[/]")