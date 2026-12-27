from datetime import datetime
import json
import os
import re
import string
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import quote

VERSION = "0.1"
BULK_API_URL = "https://api.mojang.com/profiles/minecraft"
SINGLE_API_URL = "https://api.mojang.com/users/profiles/minecraft/{}"
NAMEMC_URL = "https://namemc.com/search?q={}"
USER_AGENT = f"KYLO-Sweeper/{VERSION}"

RESULTS_DIR = "results"
DEFAULT_OUTPUT = os.path.join(RESULTS_DIR, "available", "available.txt")
DEFAULT_PROXIES = "proxies.txt"
DEFAULT_NOTIFY = "notify.conf"
DEFAULT_WORDLIST = "words.txt"
DEFAULT_DROPS = "drops.json"

FULL_CHARS = string.ascii_lowercase + string.digits + "_"
LETTERS_ONLY = string.ascii_lowercase
VOWELS = "aeiou"
CONSONANTS = "bcdfghjklmnpqrstvwxyz"
VALID_NAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,16}$")
ALLOWED_CHAR_SET = set(string.ascii_letters + string.digits + "_")

PATTERN_PRESETS = {
    "cvcv": "@$@$",
    "vcvc": "$@$@",
    "cvcvc": "@$@$@",
}

MAX_SHUFFLE_SIZE = 2_000_000
MAX_RETRIES = 5
MAX_PROXY_FAILS = 5
DEFAULT_PROXY_COOLDOWN = 45.0
MAX_VISIBLE_WORKERS = 8
TIMER_REFRESH_SEC = 60

TIMER_MAX_SHOW_SEC = 2 * 86400
READY_GREEN_SEC = 3600
READY_YELLOW_SEC = 86400
DROP_ALERT_SOON_SEC = 300

PROXIES_TEMPLATE = ""
NOTIFY_TEMPLATE = (
    "discord=\n"
    "tg_token=\n"
    "tg_chat=\n"
    "notify_drops=true\n"
    "skip_high_risk=false\n"
    "show_risk=false\n"
    "theme=cyber\n"
)
WORDS_TEMPLATE = ""

LOGO = [
    "██╗  ██╗██╗   ██╗██╗      ██████╗ ",
    "██║ ██╔╝╚██╗ ██╔╝██║     ██╔═══██╗",
    "█████╔╝  ╚████╔╝ ██║     ██║   ██║",
    "██╔═██╗   ╚██╔╝  ██║     ██║   ██║",
    "██║  ██╗   ██║   ███████╗╚██████╔╝",
    "╚═╝  ╚═╝   ╚═╝   ╚══════╝ ╚═════╝ ",
]

LOGO_THEMES: Dict[str, Tuple[str, List[Tuple[int, int, int]]]] = {
    "cyber": ("Cyber Ice", [(255, 255, 255), (0, 229, 255), (120, 128, 138)]),
    "neon": ("Neon Synth", [(255, 0, 200), (140, 82, 255), (0, 229, 255)]),
    "sunset": ("Sunset Fire", [(255, 230, 80), (255, 110, 40), (220, 20, 90)]),
    "matrix": ("Emerald Matrix", [(200, 255, 210), (0, 230, 118), (0, 120, 80)]),
    "crimson": ("Crimson Blood", [(255, 255, 255), (255, 65, 85), (120, 15, 35)]),
    "gold": ("Royal Gold", [(255, 250, 210), (255, 195, 40), (180, 110, 20)]),
}
DEFAULT_THEME = "cyber"
LOGO_GRADIENT_STOPS = LOGO_THEMES[DEFAULT_THEME][1]


def get_theme_stops(theme_name: str) -> List[Tuple[int, int, int]]:
    key = (theme_name or DEFAULT_THEME).strip().lower()
    if key in LOGO_THEMES:
        return LOGO_THEMES[key][1]
    return LOGO_THEMES[DEFAULT_THEME][1]


def parse_bool_flag(raw: Optional[str], default: bool = False) -> bool:
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "y", "on")


class RateLimitError(Exception):
    def __init__(self, retry_after: Optional[float] = None):
        super().__init__("Rate limited (429)")
        self.retry_after = retry_after


class BadRequestError(Exception):
    pass


class AllProxiesDeadError(Exception):
    pass


class GoBack(Exception):
    pass


@dataclass
class WorkerState:
    worker_id: int
    target: str = "-"
    status: str = "idle"
    proxy_label: str = "direct"


@dataclass
class CheckpointInfo:
    exists: bool = False
    matched: bool = False
    index: int = 0
    seed: Optional[int] = None
    status: str = ""
    recent: Optional[List[Dict]] = None
    counts: Optional[Dict[str, int]] = None


def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def lerp_rgb(t: float, stops: List[Tuple[int, int, int]]) -> str:
    t = max(0.0, min(1.0, t))
    scaled = t * (len(stops) - 1)
    idx = min(int(scaled), len(stops) - 2)
    frac = scaled - idx
    c1, c2 = stops[idx], stops[idx + 1]
    r = int(c1[0] + (c2[0] - c1[0]) * frac)
    g = int(c1[1] + (c2[1] - c1[1]) * frac)
    b = int(c1[2] + (c2[2] - c1[2]) * frac)
    return f"rgb({r},{g},{b})"


def namemc_link(name: str) -> str:
    return NAMEMC_URL.format(quote(name))


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours:02d}h {minutes:02d}m"


def format_remaining_min(seconds: float) -> str:
    sec = max(0, int(seconds))
    if sec < 60:
        return "<1m"
    total_min = sec // 60
    days, rem_min = divmod(total_min, 1440)
    hours, minutes = divmod(rem_min, 60)
    if days > 0:
        return f"{days}d {hours:02d}h {minutes:02d}m"
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def validate_minecraft_name(raw: str) -> Tuple[bool, str]:
    if not raw:
        return False, "Nickname cannot be empty."
    if any(ch.isspace() for ch in raw):
        return False, "Spaces are not allowed in Minecraft usernames."

    non_ascii = [ch for ch in raw if ord(ch) > 127]
    if non_ascii:
        sample = "".join(dict.fromkeys(non_ascii))[:6]
        return (
            False,
            f"Only English letters (a-z, A-Z), digits (0-9) and '_' are allowed (found: '{sample}').",
        )

    bad_chars = [ch for ch in raw if ch not in ALLOWED_CHAR_SET]
    if bad_chars:
        sample = "".join(dict.fromkeys(bad_chars))[:6]
        return (
            False,
            f"Invalid characters: '{sample}'. Allowed: English letters, digits, underscore (_).",
        )

    if len(raw) < 3:
        return False, f"Too short ({len(raw)} chars). Minimum length is 3 characters."
    if len(raw) > 16:
        return False, f"Too long ({len(raw)} chars). Maximum length is 16 characters."

    return True, "OK"


def parse_pattern_pools(pattern: str) -> Tuple[Optional[List[str]], str]:
    raw = pattern.strip()
    if raw.lower() in PATTERN_PRESETS:
        raw = PATTERN_PRESETS[raw.lower()]
    if not (3 <= len(raw) <= 16):
        return None, "Pattern length must be between 3 and 16 characters."

    pools: List[str] = []
    for ch in raw:
        if ch == "?":
            pools.append(LETTERS_ONLY)
        elif ch == "#":
            pools.append(string.digits)
        elif ch == "*":
            pools.append(FULL_CHARS)
        elif ch == "@":
            pools.append(CONSONANTS)
        elif ch == "$":
            pools.append(VOWELS)
        elif ch in ALLOWED_CHAR_SET:
            pools.append(ch.lower())
        else:
            return (
                None,
                f"Invalid symbol '{ch}'. Use ? (letter), # (digit), * (any), @ (consonant), $ (vowel), or a-z/0-9/_.",
            )
    return pools, raw


def parse_retry_after(header_value: Optional[str]) -> Optional[float]:
    if not header_value:
        return None
    try:
        val = float(header_value)
        return max(5.0, min(val, 120.0))
    except ValueError:
        return None


def parse_shard(raw: str) -> Tuple[int, int]:
    parts = raw.strip().split("/")
    if len(parts) != 2:
        raise ValueError("Shard must be in X/Y format (e.g. 1/4).")
    shard_id, shard_count = int(parts[0]), int(parts[1])
    if shard_count < 1 or not (1 <= shard_id <= shard_count):
        raise ValueError("Shard X/Y requires 1 <= X <= Y.")
    return shard_id, shard_count


def parse_duration_seconds(raw: str) -> Optional[float]:
    s = raw.strip().lower()
    if not s:
        return None

    if re.fullmatch(r"\d+:\d{1,2}:\d{1,2}(:\d{1,2})?", s):
        nums = [int(x) for x in s.split(":")]
        if len(nums) == 4:
            return float(nums[0] * 86400 + nums[1] * 3600 + nums[2] * 60 + nums[3])
        if len(nums) == 3:
            return float(nums[0] * 3600 + nums[1] * 60 + nums[2])

    tokens = re.findall(r"(\d+(?:[.,]\d+)?)\s*([dhms])", s)
    if tokens:
        mult = {"d": 86400.0, "h": 3600.0, "m": 60.0, "s": 1.0}
        total = 0.0
        for num_s, unit in tokens:
            total += float(num_s.replace(",", ".")) * mult[unit]
        return total

    return None


def parse_datetime_input(raw: str) -> Optional[float]:
    cleaned = raw.strip()
    if not cleaned:
        return None

    cleaned = re.split(r"\s*(?:±|\+-)\s*", cleaned, maxsplit=1)[0].strip()

    rel = parse_duration_seconds(cleaned)
    if rel is not None and rel > 0:
        return time.time() + rel

    norm = re.sub(r"\s*[·•|]\s*", " ", cleaned)
    norm = re.sub(r"\s+", " ", norm)

    formats = [
        "%m/%d/%Y %I:%M:%S %p",
        "%m/%d/%Y %I:%M %p",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(norm, fmt)
            return dt.timestamp()
        except ValueError:
            continue

    return None


def ensure_parent_dir(filepath: str) -> None:
    parent = os.path.dirname(filepath)
    if parent:
        os.makedirs(parent, exist_ok=True)


def bootstrap_workspace(
    output_file: str = DEFAULT_OUTPUT,
    proxies_file: str = DEFAULT_PROXIES,
    notify_file: str = DEFAULT_NOTIFY,
    wordlist_file: str = DEFAULT_WORDLIST,
    drops_file: str = DEFAULT_DROPS,
) -> List[str]:
    created: List[str] = []

    ensure_parent_dir(output_file)
    if not os.path.exists(output_file):
        with open(output_file, "w", encoding="utf-8"):
            pass
        created.append(output_file)

    templates = [
        (proxies_file, PROXIES_TEMPLATE),
        (notify_file, NOTIFY_TEMPLATE),
        (wordlist_file, WORDS_TEMPLATE),
        (drops_file, "{}\n"),
    ]
    for path, content in templates:
        ensure_parent_dir(path)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            created.append(path)

    return created


def prepare_result_files(paths: List[str], clear: bool) -> None:
    for path in paths:
        ensure_parent_dir(path)
        if clear:
            with open(path, "w", encoding="utf-8"):
                pass
        elif not os.path.exists(path):
            with open(path, "w", encoding="utf-8"):
                pass


def append_line_locked(filepath: str, line: str) -> None:
    ensure_parent_dir(filepath)
    with open(filepath, "a+", encoding="utf-8") as f:
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    f.seek(0, os.SEEK_END)
                    f.write(line + "\n")
                    f.flush()
                finally:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                try:
                    f.seek(0, os.SEEK_END)
                    f.write(line + "\n")
                    f.flush()
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UNLCK)
        except OSError:
            f.seek(0, os.SEEK_END)
            f.write(line + "\n")
            f.flush()


def load_existing_names(filepath: str) -> Set[str]:
    existing: Set[str] = set()
    try:
        with open(filepath, encoding="utf-8") as f:
            for line in f:
                raw = line.split("|", 1)[0].strip().lower()
                if raw:
                    existing.add(raw)
    except FileNotFoundError:
        pass
    return existing


def load_config(filepath: str) -> Dict[str, str]:
    cfg = {
        "tg_token": "",
        "tg_chat": "",
        "discord": "",
        "notify_drops": "true",
        "skip_high_risk": "false",
        "show_risk": "false",
        "theme": DEFAULT_THEME,
    }
    try:
        with open(filepath, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    k = k.strip().lower()
                    v = v.strip().strip('"').strip("'")
                    if k in cfg:
                        cfg[k] = v
    except FileNotFoundError:
        pass

    if cfg["theme"].lower() not in LOGO_THEMES:
        cfg["theme"] = DEFAULT_THEME

    return cfg


def save_config_values(filepath: str, updates: Dict[str, str]) -> None:
    current = load_config(filepath)
    for k, v in updates.items():
        current[k.lower()] = v
    order = [
        "discord",
        "tg_token",
        "tg_chat",
        "notify_drops",
        "skip_high_risk",
        "show_risk",
        "theme",
    ]
    ensure_parent_dir(filepath)
    with open(filepath, "w", encoding="utf-8") as f:
        for k in order:
            f.write(f"{k}={current.get(k, '')}\n")


def load_and_validate_wordlist(filepath: str) -> Tuple[List[str], int, int]:
    with open(filepath, encoding="utf-8", errors="ignore") as f:
        raw_lines = [
            line.split("|", 1)[0].strip()
            for line in f
            if line.strip() and not line.lstrip().startswith("#")
        ]

    valid: List[str] = []
    seen: Set[str] = set()
    invalid_count = 0
    duplicate_count = 0

    for word in raw_lines:
        if not VALID_NAME_RE.match(word):
            invalid_count += 1
            continue
        low = word.lower()
        if low in seen:
            duplicate_count += 1
            continue
        seen.add(low)
        valid.append(word)

    return valid, invalid_count, duplicate_count


def checkpoint_filename(shard_id: int, shard_count: int) -> str:
    if shard_count > 1:
        return f"checkpoint_s{shard_id}of{shard_count}.json"
    return "checkpoint.json"


def inspect_checkpoint(filepath: str, signature: Dict) -> CheckpointInfo:
    try:
        with open(filepath, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return CheckpointInfo()

    if not isinstance(data, dict):
        return CheckpointInfo()

    idx = max(0, int(data.get("index", 0)))
    seed = data.get("seed")
    status = str(data.get("status", "paused" if idx > 0 else "completed"))
    matched = data.get("signature") == signature
    recent = data.get("recent") if isinstance(data.get("recent"), list) else []
    counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
    return CheckpointInfo(
        exists=True,
        matched=matched,
        index=idx,
        seed=seed,
        status=status,
        recent=recent,
        counts=counts,
    )


def save_checkpoint(
    filepath: str,
    signature: Dict,
    index: int,
    seed: Optional[int],
    status: str,
    recent: Optional[List[Dict]] = None,
    counts: Optional[Dict[str, int]] = None,
) -> None:
    payload = {
        "version": VERSION,
        "status": status,
        "signature": signature,
        "index": index,
        "seed": seed,
        "recent": recent if recent is not None else [],
        "counts": counts if counts is not None else {},
        "updated_at": int(time.time()),
    }
    tmp = filepath + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, filepath)
    except OSError:
        pass