import threading
from typing import Dict, List, Optional

import requests

from app.config import (
    BULK_API_URL,
    SINGLE_API_URL,
    USER_AGENT,
    BadRequestError,
    RateLimitError,
    parse_retry_after,
)

_thread_local = threading.local()


def get_session() -> requests.Session:
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        _thread_local.session = session
    return session


def check_single(
    session: requests.Session, nickname: str, proxies: Optional[Dict[str, str]]
) -> Optional[bool]:
    r = session.get(SINGLE_API_URL.format(nickname), timeout=10, proxies=proxies)
    if r.status_code == 200:
        return True
    if r.status_code in (404, 204):
        return False
    if r.status_code == 400:
        return None
    if r.status_code == 429:
        raise RateLimitError(parse_retry_after(r.headers.get("Retry-After")))
    r.raise_for_status()
    return None


def check_batch(
    session: requests.Session, names: List[str], proxies: Optional[Dict[str, str]]
) -> Dict[str, bool]:
    r = session.post(BULK_API_URL, json=names, timeout=10, proxies=proxies)
    if r.status_code == 200:
        data = r.json()
        taken_lower = {
            item["name"].lower()
            for item in data
            if isinstance(item, dict) and "name" in item
        }
        return {name: (name.lower() in taken_lower) for name in names}
    if r.status_code == 400:
        raise BadRequestError("Bulk API rejected batch with 400")
    if r.status_code == 429:
        raise RateLimitError(parse_retry_after(r.headers.get("Retry-After")))
    r.raise_for_status()
    return {}