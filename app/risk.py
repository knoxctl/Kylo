from dataclasses import dataclass
import re
from typing import Tuple

LEET_TABLE = str.maketrans({
    "0": "o",
    "1": "i",
    "3": "e",
    "4": "a",
    "5": "s",
    "7": "t",
    "8": "b",
})

EXACT_HIGH_RISK = {
    "die", "kys", "kms", "kill", "dead", "gore", "rape",
    "kkk", "nazi", "isis", "pedo", "meth", "porn", "xxx", "sex",
    "cum", "fck", "fuc", "fvk", "fuk", "fag", "nig", "jap",
    "ass", "tit", "slut", "cunt", "dick", "cock", "piss",
    "shit", "fuck", "bitch", "whore", "pimp", "thot", "milf",
}

SUBSTR_HIGH_RISK = (
    ("violence/self-harm", ("suicid", "killurself", "killyourself", "murder", "terror", "jihad")),
    ("hate/extremism", ("nazi", "hitler", "kkk", "nigg", "faggot", "retard", "chink", "spic")),
    ("explicit/profanity", ("fuck", "shit", "bitch", "cunt", "whore", "slut", "porn", "hentai", "rape", "pedo", "dildo", "penis", "vagina", "cocain", "heroin")),
)

EXACT_CAUTION = {
    "hell", "hate", "hack", "cheat", "scam", "ddos", "dox", "doxx",
    "drug", "weed", "vape", "beer", "gun", "bomb", "war", "blood",
    "death", "satan", "devil", "demon", "wtf", "stfu", "suck",
    "boob", "butt", "poop", "arse", "damn", "crap", "dumb", "idiot",
    "toxic", "gay", "jew", "666", "420", "1488",
}

IMPERSONATION_WORDS = (
    "mojang", "microsoft", "minecraft", "admin", "moderator",
    "staff", "support", "official", "owner", "notch", "dinnerbone",
    "developer", "sysop", "xbox",
)

SUBSTR_CAUTION = (
    ("impersonation", IMPERSONATION_WORDS),
    ("borderline/edgy", ("hack", "cheat", "scam", "phish", "ddos", "weed", "drug", "satan", "devil", "666", "1488", "stfu", "wtf")),
)


@dataclass(frozen=True)
class RiskReport:
    level: str
    verdict: str
    reason: str
    style: str


def _normalize(name: str) -> Tuple[str, str]:
    low = name.lower()
    stripped = re.sub(r"_+", "", low)
    leet = stripped.translate(LEET_TABLE)
    return stripped, leet


def assess_name_risk(name: str, status: str = "") -> RiskReport:
    if status == "BLOCKED":
        return RiskReport(
            level="HIGH RISK",
            verdict="Skip (blocked by Mojang)",
            reason="Mojang safety filter",
            style="bright_red bold",
        )

    stripped, leet = _normalize(name)
    parts = [p for p in name.lower().split("_") if p]
    leet_parts = [p.translate(LEET_TABLE) for p in parts]

    for token in (stripped, leet, *parts, *leet_parts):
        if token in EXACT_HIGH_RISK:
            return RiskReport(
                level="HIGH RISK",
                verdict="Skip — MS ban / forced rename risk",
                reason="prohibited word",
                style="bright_red bold",
            )

    for reason, stems in SUBSTR_HIGH_RISK:
        for stem in stems:
            if stem in stripped or stem in leet:
                return RiskReport(
                    level="HIGH RISK",
                    verdict="Skip — MS ban / forced rename risk",
                    reason=reason,
                    style="bright_red bold",
                )

    for token in (stripped, leet, *parts, *leet_parts):
        if token in EXACT_CAUTION:
            return RiskReport(
                level="CAUTION",
                verdict="Caution — possible reports/rename",
                reason="sensitive/edgy word",
                style="bright_yellow bold",
            )

    for reason, stems in SUBSTR_CAUTION:
        for stem in stems:
            if stem in stripped or stem in leet:
                return RiskReport(
                    level="CAUTION",
                    verdict="Caution — possible reports/rename",
                    reason=reason,
                    style="bright_yellow bold",
                )

    if len(name) == 3:
        note = "clean 3-char"
    elif len(name) == 4 and name.isalpha():
        note = "clean 4-letter"
    else:
        note = "clean name"

    return RiskReport(
        level="SAFE",
        verdict="Worth claiming",
        reason=note,
        style="bright_green bold",
    )