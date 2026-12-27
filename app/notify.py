from datetime import datetime
import html
import queue as std_queue
import threading
import time
from typing import Dict, List, Optional, Tuple

import requests

from app.config import USER_AGENT, VERSION, namemc_link, parse_bool_flag
from app.risk import assess_name_risk


def build_hit_discord_payload(name: str, show_risk: bool = False) -> Dict:
    url = namemc_link(name)
    color = 0x00E5FF
    fields = [
        {"name": "Nickname", "value": f"`{name}`", "inline": True},
        {"name": "Length", "value": str(len(name)), "inline": True},
    ]
    if show_risk:
        risk = assess_name_risk(name)
        if risk.level == "HIGH RISK":
            color = 0xE74C3C
        elif risk.level == "CAUTION":
            color = 0xF5A623
        fields.append({"name": "MS Ban Risk", "value": f"{risk.level} ({risk.reason})", "inline": True})
    fields.append({"name": "NameMC", "value": f"[Open profile on NameMC]({url})", "inline": False})
    return {
        "embeds": [
            {
                "title": f"🟢 CANDIDATE FOUND: {name}",
                "url": url,
                "description": "Not found on active Mojang profile (404) — check status on NameMC.",
                "color": color,
                "fields": fields,
                "footer": {"text": f"KYLO v{VERSION} • Minecraft Name Sweeper"},
            }
        ]
    }


def build_hit_telegram_payload(chat_id: str, name: str, show_risk: bool = False) -> Dict:
    url = namemc_link(name)
    safe_name = html.escape(name)
    extra = ""
    if show_risk:
        risk = assess_name_risk(name)
        risk_icon = "🟢" if risk.level == "SAFE" else ("🟡" if risk.level == "CAUTION" else "🔴")
        extra = f"MS Risk: {risk_icon} <b>{risk.level}</b> ({html.escape(risk.reason)})\n"
    text = (
        f"🟢 <b>CANDIDATE (404)</b>\n"
        f"Name: <code>{safe_name}</code> ({len(name)} chars)\n"
        f"{extra}"
        f"Check status on NameMC:\n"
        f"🔗 <a href=\"{url}\">{url}</a>"
    )
    return {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
        "reply_markup": {
            "inline_keyboard": [
                [{"text": f"🔍 NameMC: {name}", "url": url}]
            ]
        },
    }


def build_drop_discord_payload(name: str, drop_at: float, stage: str) -> Dict:
    url = namemc_link(name)
    dt_str = datetime.fromtimestamp(drop_at).strftime("%d.%m.%Y %H:%M:%S")
    if stage == "now":
        title = f"⚡ DROPPING NOW: {name}"
        desc = "Drop timer reached 0 — claim now!"
        color = 0x00E676
    else:
        title = f"⏱ DROPPING SOON (≤5m): {name}"
        desc = "Get ready to snipe — less than 5 minutes remaining."
        color = 0xF5A623
    return {
        "embeds": [
            {
                "title": title,
                "url": url,
                "description": desc,
                "color": color,
                "fields": [
                    {"name": "Nickname", "value": f"`{name}`", "inline": True},
                    {"name": "Drop Time", "value": dt_str, "inline": True},
                    {"name": "NameMC", "value": f"[Open on NameMC]({url})", "inline": False},
                ],
                "footer": {"text": f"KYLO v{VERSION} • Drop Timer Alert"},
            }
        ]
    }


def build_drop_telegram_payload(chat_id: str, name: str, drop_at: float, stage: str) -> Dict:
    url = namemc_link(name)
    safe_name = html.escape(name)
    dt_str = datetime.fromtimestamp(drop_at).strftime("%d.%m.%Y %H:%M:%S")
    if stage == "now":
        header = "⚡ <b>DROPPING NOW!</b>"
        hint = "Timer reached zero — try claiming the username now!"
    else:
        header = "⏰ <b>DROPPING SOON (≤5 min)</b>"
        hint = "Get ready — about 5 minutes left until drop."
    text = (
        f"{header}\n"
        f"Name: <code>{safe_name}</code>\n"
        f"Drop time: <code>{dt_str}</code>\n"
        f"{hint}\n\n"
        f"🔗 <a href=\"{url}\">{url}</a>"
    )
    return {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
        "reply_markup": {
            "inline_keyboard": [
                [{"text": f"🔍 NameMC: {name}", "url": url}]
            ]
        },
    }


class AsyncNotifier:
    def __init__(self, cfg: Dict[str, str]):
        self.discord_url = cfg.get("discord", "").strip()
        self.tg_token = cfg.get("tg_token", "").strip()
        self.tg_chat = cfg.get("tg_chat", "").strip()
        self.notify_drops = parse_bool_flag(cfg.get("notify_drops"), True)
        self.skip_high_risk = parse_bool_flag(cfg.get("skip_high_risk"), False)
        self.show_risk = parse_bool_flag(cfg.get("show_risk"), False)

        self.has_discord = bool(self.discord_url)
        self.has_telegram = bool(self.tg_token and self.tg_chat)
        self.enabled = self.has_discord or self.has_telegram

        self._queue: std_queue.Queue = std_queue.Queue()
        self._lock = threading.Lock()
        self.sent_count = 0
        self._thread: Optional[threading.Thread] = None
        if self.enabled:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def channels_label(self) -> str:
        ch = []
        if self.has_discord:
            ch.append("Discord")
        if self.has_telegram:
            ch.append("Telegram")
        return " + ".join(ch) if ch else "off"

    def send_hit(self, name: str) -> None:
        if not self.enabled:
            return
        if self.skip_high_risk and assess_name_risk(name).level == "HIGH RISK":
            return
        self._queue.put(("hit", name, 0.0, ""))

    def send_drop_alert(self, name: str, drop_at: float, stage: str) -> None:
        if not self.enabled or not self.notify_drops:
            return
        self._queue.put(("drop", name, drop_at, stage))

    def _post_payloads(
        self,
        session: requests.Session,
        discord_payload: Dict,
        tg_payload: Dict,
    ) -> Tuple[bool, List[str]]:
        delivered = False
        logs: List[str] = []

        if self.has_discord:
            try:
                r = session.post(self.discord_url, json=discord_payload, timeout=10)
                if r.status_code == 429:
                    retry_after = 2.0
                    try:
                        retry_after = float(r.json().get("retry_after", 2.0))
                    except Exception:
                        pass
                    time.sleep(min(retry_after, 10.0))
                    r = session.post(self.discord_url, json=discord_payload, timeout=10)
                if r.ok:
                    delivered = True
                    logs.append(f"Discord: OK (HTTP {r.status_code})")
                else:
                    logs.append(f"Discord: FAIL (HTTP {r.status_code}: {r.text[:120]})")
            except requests.RequestException as e:
                logs.append(f"Discord: ERROR ({e})")

        if self.has_telegram:
            try:
                r = session.post(
                    f"https://api.telegram.org/bot{self.tg_token}/sendMessage",
                    json=tg_payload,
                    timeout=10,
                )
                if r.ok:
                    delivered = True
                    logs.append("Telegram: OK (HTTP 200)")
                else:
                    logs.append(f"Telegram: FAIL (HTTP {r.status_code}: {r.text[:120]})")
            except requests.RequestException as e:
                logs.append(f"Telegram: ERROR ({e})")

        return delivered, logs

    def send_test(self) -> List[str]:
        if not self.enabled:
            return ["No channels configured in notify.conf (set Discord webhook or Telegram bot)."]
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        _, logs = self._post_payloads(
            session,
            build_hit_discord_payload("kylo", show_risk=self.show_risk),
            build_hit_telegram_payload(self.tg_chat, "kylo", show_risk=self.show_risk),
        )
        return logs

    def _run(self) -> None:
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                return
            kind, name, drop_at, stage = item
            if kind == "drop":
                dp = build_drop_discord_payload(name, drop_at, stage)
                tp = build_drop_telegram_payload(self.tg_chat, name, drop_at, stage)
            else:
                dp = build_hit_discord_payload(name, show_risk=self.show_risk)
                tp = build_hit_telegram_payload(self.tg_chat, name, show_risk=self.show_risk)
            delivered, _ = self._post_payloads(session, dp, tp)
            if delivered:
                with self._lock:
                    self.sent_count += 1
            self._queue.task_done()

    def close(self, timeout: float = 5.0) -> None:
        if not self.enabled or self._thread is None:
            return
        self._queue.put(None)
        self._thread.join(timeout=timeout)
