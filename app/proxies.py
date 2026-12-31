import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import requests
from rich import box
from rich.table import Table
from rich.text import Text

from app.config import (
    BULK_API_URL,
    DEFAULT_PROXY_COOLDOWN,
    MAX_PROXY_FAILS,
    USER_AGENT,
    AllProxiesDeadError,
)
from app.ui import ask_yn, console


@dataclass
class ProxyEntry:
    idx: int
    proxies: Dict[str, str]
    cooldown_until: float = 0.0
    consecutive_fails: int = 0
    dead: bool = False


def format_proxy(line: str) -> Optional[Dict[str, str]]:
    if "://" in line:
        return {"http": line, "https": line}
    if "@" in line:
        creds, host = line.rsplit("@", 1)
        if ":" not in creds or ":" not in host:
            return None
        user, pw = creds.split(":", 1)
        url = f"http://{user}:{pw}@{host}"
        return {"http": url, "https": url}
    parts = line.split(":")
    if len(parts) == 2:
        url = f"http://{parts[0]}:{parts[1]}"
    elif len(parts) == 4:
        url = f"http://{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
    else:
        return None
    return {"http": url, "https": url}


def proxy_has_auth(proxy_dict: Dict[str, str]) -> bool:
    return "@" in proxy_dict.get("http", "")


def mask_proxy_url(proxy_dict: Dict[str, str]) -> str:
    url = proxy_dict.get("http", "")
    scheme = ""
    rest = url
    if "://" in url:
        scheme, rest = url.split("://", 1)
        scheme += "://"
    if "@" in rest:
        creds, host = rest.rsplit("@", 1)
        user = creds.split(":", 1)[0]
        return f"{scheme}{user}:***@{host}"
    return f"{scheme}{rest}"


def load_proxies_with_raw(filepath: str) -> List[Tuple[str, Dict[str, str]]]:
    try:
        with open(filepath, encoding="utf-8") as f:
            lines = [
                line.strip()
                for line in f
                if line.strip() and not line.lstrip().startswith("#")
            ]
    except FileNotFoundError:
        return []
    result: List[Tuple[str, Dict[str, str]]] = []
    for line in lines:
        parsed = format_proxy(line)
        if parsed:
            result.append((line, parsed))
    return result


def load_proxies(filepath: str) -> List[Dict[str, str]]:
    return [parsed for _, parsed in load_proxies_with_raw(filepath)]


def run_proxy_checker(filepath: str, interactive: bool) -> None:
    items = load_proxies_with_raw(filepath)
    if not items:
        console.print(
            Text(
                f"No proxies found in {filepath}. Add proxies (ip:port or ip:port:user:pass) and run again.",
                style="bright_cyan",
            )
        )
        return

    console.print(
        Text(
            f"Testing {len(items)} proxies from {filepath} against Mojang Bulk API...",
            style="bright_cyan",
        )
    )
    console.print()

    def test_one(idx: int, raw: str, p_dict: Dict[str, str]):
        started = time.monotonic()
        has_auth = proxy_has_auth(p_dict)
        masked = mask_proxy_url(p_dict)
        try:
            r = requests.post(
                BULK_API_URL,
                json=["Notch"],
                headers={"User-Agent": USER_AGENT},
                proxies=p_dict,
                timeout=8,
            )
            ms = int((time.monotonic() - started) * 1000)
            if r.status_code == 200:
                return (idx, raw, masked, has_auth, "OK", ms, True)
            if r.status_code == 429:
                return (idx, raw, masked, has_auth, "429 Rate Limit", ms, True)
            if r.status_code == 407:
                return (idx, raw, masked, has_auth, "407 Auth Failed", ms, False)
            return (idx, raw, masked, has_auth, f"HTTP {r.status_code}", ms, False)
        except requests.exceptions.ProxyError as e:
            msg = str(e)
            if "407" in msg:
                return (idx, raw, masked, has_auth, "407 Auth Required", 0, False)
            if "SOCKS" in msg.upper() or "Missing dependencies" in msg:
                return (idx, raw, masked, has_auth, "Install requests[socks]", 0, False)
            return (idx, raw, masked, has_auth, "Proxy Error", 0, False)
        except requests.exceptions.Timeout:
            return (idx, raw, masked, has_auth, "Timeout", 0, False)
        except requests.RequestException:
            return (idx, raw, masked, has_auth, "Dead / Error", 0, False)

    results = []
    with ThreadPoolExecutor(max_workers=min(20, len(items))) as pool:
        futs = [
            pool.submit(test_one, i + 1, raw, p_dict)
            for i, (raw, p_dict) in enumerate(items)
        ]
        for fut in as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda x: x[0])

    table = Table(
        box=box.ROUNDED,
        border_style="grey50",
        title="[bright_white bold]PROXY CHECK RESULTS[/]",
        padding=(0, 2),
    )
    table.add_column("#", style="grey50", width=4)
    table.add_column("Proxy", style="bright_white")
    table.add_column("Auth", style="grey50", width=6)
    table.add_column("Status", width=22)
    table.add_column("Ping", style="grey50", width=8)

    alive_raw: List[str] = []
    ok_cnt = 0
    rl_cnt = 0
    dead_cnt = 0

    for idx, raw, masked, has_auth, status, ms, is_usable in results:
        if status == "OK":
            ok_cnt += 1
            st_text = Text("● OK", style="bright_cyan bold")
        elif "429" in status:
            rl_cnt += 1
            st_text = Text("◐ 429 (cooldown)", style="yellow")
        else:
            dead_cnt += 1
            st_text = Text(f"× {status}", style="grey50")

        if is_usable:
            alive_raw.append(raw)

        table.add_row(
            str(idx),
            masked,
            "yes" if has_auth else "no",
            st_text,
            f"{ms}ms" if ms else "-",
        )

    console.print(table)
    console.print()
    console.print(
        Text.assemble(
            ("Summary: ", "grey50"),
            (f"{ok_cnt} OK", "bright_cyan bold"),
            ("  |  ", "grey50"),
            (f"{rl_cnt} Rate-Limited", "yellow"),
            ("  |  ", "grey50"),
            (f"{dead_cnt} Dead", "grey50"),
        )
    )

    if dead_cnt > 0 and interactive:
        console.print()
        if ask_yn(f"Remove {dead_cnt} dead proxies from {filepath}?", default=True):
            with open(filepath, "w", encoding="utf-8") as f:
                for line in alive_raw:
                    f.write(line + "\n")
            console.print(
                Text(
                    f"Saved {len(alive_raw)} working proxies back to {filepath}.",
                    style="bright_cyan",
                )
            )
    console.print()


class ProxyPool:
    def __init__(self, proxies: List[Dict[str, str]]):
        self._entries = [ProxyEntry(idx=i + 1, proxies=p) for i, p in enumerate(proxies)]
        self._cursor = 0
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self._entries)

    @property
    def total(self) -> int:
        return len(self._entries)

    def alive_count(self) -> int:
        with self._lock:
            return sum(1 for e in self._entries if not e.dead)

    def acquire(
        self, stop_event: threading.Event, on_wait=None
    ) -> Optional[ProxyEntry]:
        if not self._entries:
            return None

        while not stop_event.is_set():
            wait_sec = 0.0
            with self._lock:
                alive = [e for e in self._entries if not e.dead]
                if not alive:
                    raise AllProxiesDeadError("All proxies failed and were marked dead.")

                now = time.monotonic()
                n = len(self._entries)
                for _ in range(n):
                    entry = self._entries[self._cursor]
                    self._cursor = (self._cursor + 1) % n
                    if not entry.dead and entry.cooldown_until <= now:
                        return entry

                earliest = min(e.cooldown_until for e in alive)
                wait_sec = max(0.2, earliest - now)

            if on_wait:
                on_wait(wait_sec)
            stop_event.wait(min(wait_sec, 1.0))

        return None

    def report_success(self, entry: Optional[ProxyEntry]) -> None:
        if entry is None:
            return
        with self._lock:
            entry.consecutive_fails = 0

    def report_rate_limit(
        self, entry: Optional[ProxyEntry], retry_after: Optional[float] = None
    ) -> None:
        if entry is None:
            return
        cooldown = retry_after if retry_after is not None else DEFAULT_PROXY_COOLDOWN
        with self._lock:
            entry.cooldown_until = time.monotonic() + cooldown

    def report_error(self, entry: Optional[ProxyEntry]) -> None:
        if entry is None:
            return
        with self._lock:
            entry.consecutive_fails += 1
            if entry.consecutive_fails >= MAX_PROXY_FAILS:
                entry.dead = True
            else:
                entry.cooldown_until = time.monotonic() + min(2.0 * entry.consecutive_fails, 10.0)