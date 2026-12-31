import itertools
import math
import os
import random
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Deque, Dict, Iterator, List, Optional, Set, Tuple

import requests
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

from app.api import check_batch, check_single, get_session
from app.config import (
    FULL_CHARS,
    LETTERS_ONLY,
    MAX_RETRIES,
    MAX_SHUFFLE_SIZE,
    SINGLE_API_URL,
    TIMER_REFRESH_SEC,
    USER_AGENT,
    AllProxiesDeadError,
    BadRequestError,
    RateLimitError,
    WorkerState,
    append_line_locked,
    checkpoint_filename,
    clear_screen,
    inspect_checkpoint,
    load_config,
    load_existing_names,
    namemc_link,
    parse_bool_flag,
    parse_pattern_pools,
    prepare_result_files,
    save_checkpoint,
    validate_minecraft_name,
)
from app.crashlog import log_crash
from app.notify import AsyncNotifier
from app.proxies import ProxyPool
from app.risk import assess_name_risk
from app.timers import DropWatchlist, prompt_add_drop_timer
from app.ui import (
    ask_yn,
    console,
    print_banner,
    print_settings_panel,
    print_summary,
    render_dashboard,
)

# noinspection SpellCheckingInspection
try:
    import termios
except ImportError:
    termios = None


@contextmanager
def _no_tty_echo():
    old = None
    fd = None
    if termios and sys.stdin.isatty():
        try:
            fd = sys.stdin.fileno()
            old = termios.tcgetattr(fd)
            new = termios.tcgetattr(fd)
            new[3] &= ~(termios.ECHO | termios.ICANON)
            termios.tcsetattr(fd, termios.TCSANOW, new)
        except Exception:
            old = None
    try:
        yield
    finally:
        if termios and old is not None and fd is not None:
            try:
                termios.tcflush(fd, termios.TCIFLUSH)
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
            except Exception:
                pass


def _clear_all() -> None:
    clear_screen()
    try:
        sys.stdout.write("\033[3J")
        sys.stdout.flush()
    except Exception:
        pass


def shard_size(global_total: int, shard_id: int, shard_count: int) -> int:
    if global_total < shard_id:
        return 0
    return (global_total - (shard_id - 1) + shard_count - 1) // shard_count


def build_brute_stream(
    min_len: int,
    max_len: int,
    chars: str,
    randomize: bool,
    seed: int,
    shard_id: int,
    shard_count: int,
    start_index: int,
) -> Tuple[Iterator[str], int, int, str]:
    base = len(chars)
    counts = [base ** n for n in range(min_len, max_len + 1)]
    global_total = sum(counts)
    total_for_shard = shard_size(global_total, shard_id, shard_count)

    def index_to_name(k: int) -> str:
        for n, cnt in zip(range(min_len, max_len + 1), counts):
            if k < cnt:
                out = []
                for _ in range(n):
                    k, rem = divmod(k, base)
                    out.append(chars[rem])
                return "".join(reversed(out))
            k -= cnt
        raise IndexError("Brute index out of range")

    if not randomize:
        def sequential_gen():
            for s_idx in range(start_index, total_for_shard):
                g_pos = (shard_id - 1) + s_idx * shard_count
                yield index_to_name(g_pos)

        return sequential_gen(), total_for_shard, global_total, "sequential"

    if global_total <= MAX_SHUFFLE_SIZE:
        rng = random.Random(seed)
        indices = list(range(global_total))
        rng.shuffle(indices)
        sharded = indices[shard_id - 1 :: shard_count][start_index:]

        def shuffled_gen():
            for idx in sharded:
                yield index_to_name(idx)

        return shuffled_gen(), total_for_shard, global_total, "shuffled"

    rng = random.Random(seed)
    offset = rng.randrange(global_total)
    if global_total > 1:
        step = rng.randrange(1, global_total)
        while math.gcd(step, global_total) != 1:
            step = (step + 1) % global_total or 1
    else:
        step = 1

    def stream_shuffled_gen():
        for s_idx in range(start_index, total_for_shard):
            g_pos = (shard_id - 1) + s_idx * shard_count
            perm_idx = (offset + g_pos * step) % global_total
            yield index_to_name(perm_idx)

    return stream_shuffled_gen(), total_for_shard, global_total, "stream-shuffled (O(1) RAM)"


def build_pattern_stream(
    pools: List[str],
    randomize: bool,
    seed: int,
    shard_id: int,
    shard_count: int,
    start_index: int,
) -> Tuple[Iterator[str], int, int, str]:
    global_total = math.prod(len(p) for p in pools)
    total_for_shard = shard_size(global_total, shard_id, shard_count)

    def index_to_name(k: int) -> str:
        out = []
        for p in reversed(pools):
            k, rem = divmod(k, len(p))
            out.append(p[rem])
        return "".join(reversed(out))

    if not randomize:
        def sequential_gen():
            for s_idx in range(start_index, total_for_shard):
                g_pos = (shard_id - 1) + s_idx * shard_count
                yield index_to_name(g_pos)

        return sequential_gen(), total_for_shard, global_total, "sequential"

    if global_total <= MAX_SHUFFLE_SIZE:
        rng = random.Random(seed)
        indices = list(range(global_total))
        rng.shuffle(indices)
        sharded = indices[shard_id - 1 :: shard_count][start_index:]

        def shuffled_gen():
            for idx in sharded:
                yield index_to_name(idx)

        return shuffled_gen(), total_for_shard, global_total, "shuffled"

    rng = random.Random(seed)
    offset = rng.randrange(global_total)
    if global_total > 1:
        step = rng.randrange(1, global_total)
        while math.gcd(step, global_total) != 1:
            step = (step + 1) % global_total or 1
    else:
        step = 1

    def stream_shuffled_gen():
        for s_idx in range(start_index, total_for_shard):
            g_pos = (shard_id - 1) + s_idx * shard_count
            perm_idx = (offset + g_pos * step) % global_total
            yield index_to_name(perm_idx)

    return stream_shuffled_gen(), total_for_shard, global_total, "stream-shuffled (O(1) RAM)"


def build_wordlist_stream(
    words: List[str],
    randomize: bool,
    seed: int,
    shard_id: int,
    shard_count: int,
    start_index: int,
) -> Tuple[Iterator[str], int, int]:
    items = list(words)
    if randomize:
        random.Random(seed).shuffle(items)
    sharded = items[shard_id - 1 :: shard_count]
    return iter(sharded[start_index:]), len(sharded), len(items)


class NameQueue:
    def __init__(
        self, source: Iterator[str], start_index: int, shard_total: int, limit: int
    ):
        self._it = iter(source)
        self._lock = threading.Lock()
        self._dispatched = start_index
        self.total = shard_total if not limit else min(start_index + limit, shard_total)

    def next_batch(self, batch_size: int) -> List[str]:
        with self._lock:
            remaining = self.total - self._dispatched
            if remaining <= 0:
                return []
            take = min(batch_size, remaining)
            batch = list(itertools.islice(self._it, take))
            self._dispatched += len(batch)
            return batch


class Stats:
    def __init__(
        self,
        start_index: int,
        num_workers: int,
        output_file: str,
        existing_free: Set[str],
        notifier: AsyncNotifier,
        show_risk: bool = False,
        initial_recent: Optional[list] = None,
        initial_counts: Optional[dict] = None,
    ):
        self.lock = threading.Lock()
        c = initial_counts or {}
        self.checked = start_index
        self.taken = int(c.get("taken", 0))
        self.hits = int(c.get("hits", c.get("unverified", 0)))
        self.skipped = int(c.get("skipped", 0))
        self.rate_limits = 0
        self.errors = 0
        self.found_hits: List[str] = []
        self.show_risk = show_risk

        self.recent: Deque[Dict[str, Any]] = deque(maxlen=6)
        if initial_recent:
            for item in reversed(initial_recent[:6]):
                if isinstance(item, dict) and "name" in item:
                    self.recent.appendleft(
                        {
                            "name": str(item["name"]),
                            "found_at": float(item.get("found_at", time.time())),
                        }
                    )

        self.last_name = self.recent[0]["name"] if self.recent else "-"
        self.last_status: Optional[str] = "HIT" if self.recent else None
        self.timestamps: Deque[float] = deque()

        self.output_file = output_file
        self.existing_free = existing_free
        self.notifier = notifier
        self.workers: Dict[int, WorkerState] = {
            i: WorkerState(worker_id=i) for i in range(1, num_workers + 1)
        }

    def snapshot_for_checkpoint(self) -> Tuple[int, List[Dict[str, Any]], Dict[str, int]]:
        with self.lock:
            return (
                self.checked,
                [dict(x) for x in self.recent],
                {
                    "taken": self.taken,
                    "hits": self.hits,
                    "skipped": self.skipped,
                },
            )

    def set_worker(
        self,
        worker_id: int,
        target: Optional[str] = None,
        status: Optional[str] = None,
        proxy_label: Optional[str] = None,
    ) -> None:
        with self.lock:
            w = self.workers[worker_id]
            if target is not None:
                w.target = target
            if status is not None:
                w.status = status
            if proxy_label is not None:
                w.proxy_label = proxy_label

    def record_results(self, raw_results: List[Tuple[str, bool]]) -> None:
        now_mono = time.monotonic()
        now_wall = time.time()
        to_write: List[str] = []
        highlight: Optional[str] = None

        with self.lock:
            for name, is_taken in raw_results:
                self.checked += 1
                self.timestamps.append(now_mono)
                if is_taken:
                    self.taken += 1
                else:
                    self.hits += 1
                    highlight = name
                    low = name.lower()
                    if low not in self.existing_free:
                        self.existing_free.add(low)
                        self.found_hits.append(name)
                        self.recent.appendleft({"name": name, "found_at": now_wall})
                        to_write.append(name)

            if highlight is not None:
                self.last_name = highlight
                self.last_status = "HIT"
            elif raw_results:
                self.last_name = raw_results[-1][0]
                self.last_status = "TAKEN"

        for name in to_write:
            if self.show_risk:
                risk = assess_name_risk(name)
                line = f"{name} | {namemc_link(name)} | {risk.level} ({risk.reason})"
            else:
                line = f"{name} | {namemc_link(name)}"
            append_line_locked(self.output_file, line)
            self.notifier.send_hit(name)

    def record_skipped(self, count: int = 1) -> None:
        with self.lock:
            self.checked += count
            self.skipped += count

    def record_rate_limit(self) -> None:
        with self.lock:
            self.rate_limits += 1

    def record_error(self) -> None:
        with self.lock:
            self.errors += 1

    def cpm(self) -> int:
        now = time.monotonic()
        with self.lock:
            while self.timestamps and now - self.timestamps[0] > 60:
                self.timestamps.popleft()
            return len(self.timestamps)


def format_batch_label(batch: List[str]) -> str:
    if len(batch) == 1:
        return batch[0]
    return f"{batch[0]}..{batch[-1]} ({len(batch)})"


def check_single_with_retries(
    worker_id: int,
    name: str,
    session: requests.Session,
    pool: ProxyPool,
    stats: Stats,
    stop_event: threading.Event,
) -> None:
    for attempt in range(1, MAX_RETRIES + 1):
        if stop_event.is_set():
            return
        try:
            entry = pool.acquire(
                stop_event,
                on_wait=lambda s: stats.set_worker(
                    worker_id, target=name, status=f"proxy wait {int(s)}s"
                ),
            )
        except AllProxiesDeadError:
            stats.set_worker(worker_id, status="all proxies dead", proxy_label="-")
            stop_event.set()
            return

        if stop_event.is_set():
            return

        proxy_dict = entry.proxies if entry else None
        proxy_label = f"#{entry.idx}" if entry else "direct"
        stats.set_worker(
            worker_id,
            target=name,
            status="checking" if attempt == 1 else f"retry {attempt}/{MAX_RETRIES}",
            proxy_label=proxy_label,
        )

        try:
            res = check_single(session, name, proxy_dict)
            pool.report_success(entry)
            if res is None:
                stats.record_skipped(1)
            else:
                stats.record_results([(name, res)])
            return
        except RateLimitError as e:
            stats.record_rate_limit()
            if pool.enabled:
                pool.report_rate_limit(entry, e.retry_after)
                wait_s = min(1.0 + attempt, 5.0)
            else:
                wait_s = e.retry_after if e.retry_after else min(10.0 * attempt, 60.0)
            stats.set_worker(worker_id, status=f"429 wait {int(wait_s)}s")
            stop_event.wait(wait_s)
        except requests.RequestException:
            stats.record_error()
            pool.report_error(entry)
            wait_s = min(1.5 * attempt, 8.0)
            stats.set_worker(worker_id, status=f"net err {attempt}/{MAX_RETRIES}")
            stop_event.wait(wait_s)

    stats.record_skipped(1)


def worker_loop(
    worker_id: int,
    name_queue: NameQueue,
    pool: ProxyPool,
    stats: Stats,
    stop_event: threading.Event,
    batch_size: int,
    delay: float,
) -> None:
    try:
        session = get_session()

        while not stop_event.is_set():
            batch = name_queue.next_batch(batch_size)
            if not batch:
                stats.set_worker(worker_id, target="-", status="done")
                return

            if len(batch) == 1:
                check_single_with_retries(
                    worker_id, batch[0], session, pool, stats, stop_event
                )
            else:
                label = format_batch_label(batch)
                fallback_needed = False
                succeeded = False

                for attempt in range(1, MAX_RETRIES + 1):
                    if stop_event.is_set():
                        return
                    try:
                        entry = pool.acquire(
                            stop_event,
                            on_wait=lambda s: stats.set_worker(
                                worker_id, target=label, status=f"proxy wait {int(s)}s"
                            ),
                        )
                    except AllProxiesDeadError:
                        stats.set_worker(worker_id, status="all proxies dead", proxy_label="-")
                        stop_event.set()
                        return

                    if stop_event.is_set():
                        return

                    proxy_dict = entry.proxies if entry else None
                    proxy_label = f"#{entry.idx}" if entry else "direct"
                    stats.set_worker(
                        worker_id,
                        target=label,
                        status="checking" if attempt == 1 else f"retry {attempt}/{MAX_RETRIES}",
                        proxy_label=proxy_label,
                    )

                    try:
                        result_map = check_batch(session, batch, proxy_dict)
                        pool.report_success(entry)
                        stats.record_results([(n, result_map[n]) for n in batch])
                        succeeded = True
                        break
                    except BadRequestError:
                        pool.report_success(entry)
                        fallback_needed = True
                        break
                    except RateLimitError as e:
                        stats.record_rate_limit()
                        if pool.enabled:
                            pool.report_rate_limit(entry, e.retry_after)
                            wait_s = min(1.0 + attempt, 5.0)
                        else:
                            wait_s = e.retry_after if e.retry_after else min(10.0 * attempt, 60.0)
                        stats.set_worker(worker_id, status=f"429 wait {int(wait_s)}s")
                        stop_event.wait(wait_s)
                    except requests.RequestException:
                        stats.record_error()
                        pool.report_error(entry)
                        wait_s = min(1.5 * attempt, 8.0)
                        stats.set_worker(worker_id, status=f"net err {attempt}/{MAX_RETRIES}")
                        stop_event.wait(wait_s)

                if fallback_needed:
                    stats.set_worker(worker_id, status="400 fallback")
                    for single_name in batch:
                        if stop_event.is_set():
                            return
                        check_single_with_retries(
                            worker_id, single_name, session, pool, stats, stop_event
                        )
                        if delay:
                            stop_event.wait(delay)
                elif not succeeded and not stop_event.is_set():
                    stats.record_skipped(len(batch))

            if delay and not stop_event.is_set():
                stop_event.wait(delay)

        stats.set_worker(worker_id, status="stopped")
    except BaseException as exc:
        log_crash(f"worker_loop[{worker_id}]", exc)
        stats.set_worker(worker_id, status=f"crash: {type(exc).__name__}")
        raise


def run_single_nick_checker(
    watchlist: DropWatchlist,
    proxies_raw: List[Dict[str, str]],
    show_risk: bool = False,
) -> None:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    proxy = proxies_raw[0] if proxies_raw else None

    while True:
        clear_screen()
        print_banner()
        rules_text = (
            "[bright_white]Minecraft username rules:[/]\n"
            "  • Length: [bright_cyan]3–16 characters[/]\n"
            "  • Allowed: [bright_cyan]English letters (a-z, A-Z), digits (0-9), underscore (_)[/]\n"
            "  • Forbidden: [grey50]spaces, Cyrillic/non-English letters, special symbols[/]\n"
            "  • Enter [bright_cyan]0[/] to return to Main Menu."
        )
        console.print(
            Panel(
                rules_text,
                title="[bright_cyan bold]CHECK SINGLE NICKNAME[/]",
                border_style="grey50",
                padding=(1, 2),
            )
        )
        console.print()

        while True:
            raw = console.input("[bright_cyan]➤[/] Enter nickname [grey50](0 = back)[/]: ").strip()
            if raw == "0":
                return
            ok, err = validate_minecraft_name(raw)
            if not ok:
                console.print(Text(f"  ✖ {err}", style="yellow"))
                continue
            break

        # noinspection SpellCheckingInspection
        console.print(Text(f"\nChecking '{raw}' via Mojang API...", style="grey50"))
        try:
            r = session.get(SINGLE_API_URL.format(raw), timeout=10, proxies=proxy)
            if r.status_code == 200:
                data = r.json()
                exact_name = data.get("name", raw)
                uuid_val = data.get("id", "-")
                status_line = "[grey50]× TAKEN (active account)[/]"
                is_hit = False
            elif r.status_code in (404, 204):
                exact_name = raw
                uuid_val = "-"
                status_line = "[bright_cyan bold]● CANDIDATE (404 — check NameMC for Available / Locked / Blocked)[/]"
                is_hit = True
            elif r.status_code == 429:
                console.print(Text("  ✖ Rate limited (HTTP 429). Wait a few seconds and try again.", style="yellow"))
                console.input("\n[grey50]Press Enter to continue...[/]")
                continue
            else:
                console.print(Text(f"  ✖ Unexpected HTTP {r.status_code}.", style="yellow"))
                console.input("\n[grey50]Press Enter to continue...[/]")
                continue
        except requests.RequestException as e:
            console.print(Text(f"  ✖ Network error: {e}", style="yellow"))
            console.input("\n[grey50]Press Enter to continue...[/]")
            continue

        rows = [
            f"[grey50]{'Nickname':<14}[/][bright_white bold]{exact_name}[/] [grey50]({len(exact_name)} chars)[/]",
            f"[grey50]{'Status':<14}[/]{status_line}",
        ]
        if show_risk:
            risk = assess_name_risk(exact_name)
            rows.append(f"[grey50]{'MS Ban Risk':<14}[/][{risk.style}]{risk.level}[/] [grey50]({risk.reason})[/]")
            rows.append(f"[grey50]{'Verdict':<14}[/][{risk.style}]{risk.verdict}[/]")
        if uuid_val != "-":
            rows.append(f"[grey50]{'UUID':<14}[/][bright_white]{uuid_val}[/]")
        rows.append(f"[grey50]{'NameMC':<14}[/][bright_cyan]{namemc_link(exact_name)}[/]")

        timer_desc = watchlist.describe_timer(exact_name, time.time(), respect_max_window=False)
        if timer_desc:
            t_txt, t_style, dot_style = timer_desc
            rows.append(f"[grey50]{'Drop Timer':<14}[/][{t_style}]{t_txt}[/]  [{dot_style}]●[/]")

        console.print()
        console.print(
            Panel(
                "\n".join(rows),
                title="[bright_cyan bold]RESULT[/]",
                border_style="grey50",
                padding=(1, 2),
            )
        )
        console.print()

        if is_hit:
            if ask_yn("Add / update Drop Timer for this nickname?", default=False):
                console.print()
                prompt_add_drop_timer(watchlist, preset_name=exact_name)

        console.print()
        if not ask_yn("Check another nickname?", default=True):
            return


def execute_sweep(
    interactive: bool,
    mode: str,
    min_len: int,
    max_len: int,
    letters_only: bool,
    randomize: bool,
    wordlist_path: str,
    words: List[str],
    invalid_words: int,
    dup_words: int,
    proxies_raw: List[Dict[str, str]],
    batch_size: int,
    threads: int,
    delay: float,
    limit: int,
    shard_id: int,
    shard_count: int,
    output_file: str,
    notify_path: str,
    drops_file: str,
    no_resume: bool,
    keep_lists: bool,
    pattern: str = "",
) -> None:
    shard_label = f"{shard_id}/{shard_count}" if shard_count > 1 else ""
    ckpt_file = checkpoint_filename(shard_id, shard_count)

    chars = LETTERS_ONLY if letters_only else FULL_CHARS
    pattern_pools: Optional[list] = None
    resolved_pattern = ""

    if mode == "brute":
        base = len(chars)
        global_total_est = sum(base ** n for n in range(min_len, max_len + 1))
    elif mode == "pattern":
        pattern_pools, resolved_pattern = parse_pattern_pools(pattern)
        if pattern_pools is None:
            console.print(Text(f"Invalid pattern: {resolved_pattern}", style="yellow"))
            return
        global_total_est = math.prod(len(p) for p in pattern_pools)
    else:
        global_total_est = len(words)

    shard_total_est = shard_size(global_total_est, shard_id, shard_count)

    signature = {
        "mode": mode,
        "min_len": min_len if mode == "brute" else None,
        "max_len": max_len if mode == "brute" else None,
        "chars": chars if mode == "brute" else None,
        "pattern": resolved_pattern if mode == "pattern" else None,
        "wordlist": os.path.basename(wordlist_path) if mode == "wordlist" else None,
        "randomize": randomize,
        "shard": f"{shard_id}/{shard_count}",
    }

    ckpt = inspect_checkpoint(ckpt_file, signature)
    start_index = 0
    seed = random.SystemRandom().randrange(1, 2**31)
    restored_recent: List[Dict[str, Any]] = []
    restored_counts: Dict[str, int] = {}

    unfinished_same = (
        ckpt.exists
        and ckpt.matched
        and ckpt.status in ("running", "paused")
        and 0 < ckpt.index < shard_total_est
    )
    unfinished_other = (
        ckpt.exists
        and not ckpt.matched
        and ckpt.status in ("running", "paused")
        and ckpt.index > 0
    )

    if unfinished_same and not no_resume:
        if interactive:
            reason = (
                "terminated unexpectedly (crash/closed)"
                if ckpt.status == "running"
                else "was paused"
            )
            console.print()
            console.print(
                Text(
                    f"Previous session {reason} at #{ckpt.index:,} / {shard_total_est:,}.",
                    style="bright_cyan",
                )
            )
            if ask_yn(
                "Resume from checkpoint and keep existing list? (n = wipe list & start fresh)",
                default=True,
            ):
                start_index = ckpt.index
                if ckpt.seed is not None:
                    seed = ckpt.seed
                should_clear_lists = False
                restored_recent = ckpt.recent or []
                restored_counts = ckpt.counts or {}
                list_action_note = f"resumed #{start_index:,} (kept)"
            else:
                should_clear_lists = True
                list_action_note = "restarted fresh (cleared)"
        else:
            start_index = ckpt.index
            if ckpt.seed is not None:
                seed = ckpt.seed
            should_clear_lists = False
            restored_recent = ckpt.recent or []
            restored_counts = ckpt.counts or {}
            list_action_note = f"resumed #{start_index:,} (kept)"
    elif unfinished_other and interactive and not keep_lists:
        console.print()
        console.print(
            Text(
                f"Previous unfinished session had different settings (stopped at #{ckpt.index:,}).",
                style="yellow",
            )
        )
        should_clear_lists = ask_yn(
            "Clear previous result list before starting new sweep?",
            default=True,
        )
        list_action_note = "fresh (cleared)" if should_clear_lists else "new run (kept old list)"
    else:
        should_clear_lists = True
        list_action_note = "fresh (cleared)"

    if keep_lists and should_clear_lists:
        should_clear_lists = False
        list_action_note = "fresh (kept via --keep-lists)"

    if shard_count > 1 and should_clear_lists:
        should_clear_lists = False
        list_action_note = "multi-shard (appending safely)"

    prepare_result_files([output_file], clear=should_clear_lists)

    order_note = "randomized" if randomize else "sequential"
    if mode == "brute":
        stream, shard_total, global_total, order_note = build_brute_stream(
            min_len, max_len, chars, randomize, seed, shard_id, shard_count, start_index
        )
        target_label = f"{min_len}–{max_len} chars ({'letters' if letters_only else 'full'})"
    elif mode == "pattern":
        stream, shard_total, global_total, order_note = build_pattern_stream(
            pattern_pools or [], randomize, seed, shard_id, shard_count, start_index
        )
        target_label = f"pattern '{pattern}' ({global_total:,} names)"
    else:
        stream, shard_total, global_total = build_wordlist_stream(
            words, randomize, seed, shard_id, shard_count, start_index
        )
        target_label = f"{wordlist_path} ({global_total:,} valid)"

    cfg = load_config(notify_path)
    show_risk = parse_bool_flag(cfg.get("show_risk"), False)

    pool = ProxyPool(proxies_raw)
    notifier = AsyncNotifier(cfg)
    watchlist = DropWatchlist(drops_file)
    existing_free = load_existing_names(output_file)

    settings_rows: List[Tuple[str, str]] = [
        ("Mode", mode),
        ("Target", target_label),
        ("Order", order_note),
        ("API Mode", f"Bulk POST (batch {batch_size})" if batch_size > 1 else "Single GET"),
        ("Threads / Delay", f"{threads} / {delay}s"),
        ("Limit", f"{limit:,}" if limit else "unlimited"),
        ("Proxies", f"{pool.total} loaded" if pool.enabled else "none (direct IP)"),
        ("Notifications", notifier.channels_label()),
        ("MS Ban Risk UI", "ON" if show_risk else "OFF"),
        ("Result List", list_action_note),
    ]
    if mode == "wordlist" and (invalid_words or dup_words):
        settings_rows.append(
            ("Filtered out", f"{invalid_words:,} invalid, {dup_words:,} duplicates")
        )
    if shard_count > 1:
        settings_rows.append(("Shard", f"{shard_id}/{shard_count} ({shard_total:,} names)"))

    if interactive:
        _clear_all()
        print_banner()

    print_settings_panel(settings_rows)

    name_queue = NameQueue(stream, start_index, shard_total, limit)
    stats = Stats(
        start_index,
        threads,
        output_file,
        existing_free,
        notifier,
        show_risk=show_risk,
        initial_recent=restored_recent,
        initial_counts=restored_counts,
    )
    stop_event = threading.Event()

    init_idx, init_recent, init_counts = stats.snapshot_for_checkpoint()
    save_checkpoint(ckpt_file, signature, init_idx, seed, status="running", recent=init_recent, counts=init_counts)

    started = time.monotonic()
    last_save = started
    last_timer_tick_mono = started
    last_alert_check = started
    timer_tick_ts = time.time()
    interrupted = False

    with ThreadPoolExecutor(max_workers=threads) as executor:
        futures = [
            executor.submit(
                worker_loop,
                wid,
                name_queue,
                pool,
                stats,
                stop_event,
                batch_size,
                delay,
            )
            for wid in range(1, threads + 1)
        ]

        try:
            with _no_tty_echo(), Live(
                render_dashboard(
                    stats,
                    name_queue.total,
                    pool,
                    watchlist,
                    timer_tick_ts,
                    batch_size,
                    shard_label,
                    show_risk=show_risk,
                ),
                console=console,
                refresh_per_second=10,
                transient=True,
                auto_refresh=False,
                vertical_overflow="crop",
            ) as live:
                live.refresh()
                while True:
                    time.sleep(0.1)
                    now_mono = time.monotonic()
                    if now_mono - last_alert_check >= 1.0:
                        watchlist.check_due_alerts(time.time(), notifier)
                        last_alert_check = now_mono
                    if now_mono - last_timer_tick_mono >= TIMER_REFRESH_SEC:
                        timer_tick_ts = time.time()
                        last_timer_tick_mono = now_mono
                    live.update(
                        render_dashboard(
                            stats,
                            name_queue.total,
                            pool,
                            watchlist,
                            timer_tick_ts,
                            batch_size,
                            shard_label,
                            show_risk=show_risk,
                        ),
                        refresh=True,
                    )
                    if now_mono - last_save >= 2.0:
                        c_idx, c_recent, c_counts = stats.snapshot_for_checkpoint()
                        save_checkpoint(
                            ckpt_file, signature, c_idx, seed, status="running", recent=c_recent, counts=c_counts
                        )
                        last_save = now_mono
                    if all(f.done() for f in futures) or stop_event.is_set():
                        break
        except KeyboardInterrupt:
            interrupted = True
            stop_event.set()

        for f in futures:
            try:
                f.result(timeout=2.0)
            except BaseException as exc:
                log_crash("execute_sweep.worker_future", exc)
                console.print(Text(f"Worker crashed: {type(exc).__name__}: {exc}", style="red"))

    proxies_exhausted = pool.enabled and pool.alive_count() == 0
    if interrupted:
        console.print(Text("Stopped by user.", style="grey50"))
    elif proxies_exhausted:
        console.print(
            Text(
                "Stopped: all proxies failed (real IP was NOT used).",
                style="bright_cyan",
            )
        )

    final_idx, final_recent, final_counts = stats.snapshot_for_checkpoint()
    if interrupted or proxies_exhausted or final_idx < name_queue.total:
        final_status = "paused"
    else:
        final_status = "completed"

    save_checkpoint(
        ckpt_file,
        signature,
        final_idx,
        seed,
        status=final_status,
        recent=final_recent,
        counts=final_counts,
    )
    notifier.close(timeout=5.0)

    print_summary(
        stats,
        name_queue.total,
        started,
        start_index,
        threads,
        batch_size,
        pool,
        notifier,
        output_file,
        ckpt_file,
        show_risk=show_risk,
    )