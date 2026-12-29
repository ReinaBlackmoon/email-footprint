from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime, parseaddr
from datetime import timezone

from email_footprint.classify import classify_text
from email_footprint.identity import (
    FREEMAIL,
    clean_display,
    is_esp,
    is_self,
    norm_addr,
    registrable_domain,
    slugify,
    usable_org_domain,
)
from email_footprint.textutil import clean_subject, visible_text

_URL_HOST = re.compile(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,})", re.IGNORECASE)
_LIST_ID = re.compile(r"<([^>]+)>")


@dataclass
class Analyzed:
    skipped: str = ""
    message_id: str = ""
    ts: int | None = None
    subject: str = ""
    from_addr: str = ""
    from_name: str = ""
    direction: str = ""
    party_key: str = ""
    brand: str = ""
    domain: str = ""
    email: str = ""
    categories: str = ""
    confidence: str = "none"
    has_unsub: int = 0
    aliases: list[tuple[str, str]] = field(default_factory=list)

    @staticmethod
    def empty(skipped: str, **kwargs) -> "Analyzed":
        return Analyzed(skipped=skipped, **kwargs)


def parse_date(value: str) -> int | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def list_id_domain(value: str) -> str:
    if not value:
        return ""
    match = _LIST_ID.search(value)
    token = match.group(1) if match else value
    token = token.strip().lower()
    if "@" in token:
        token = token.rsplit("@", 1)[-1]
    if "." not in token:
        return ""
    return registrable_domain(token)


def link_domain(text: str) -> str:
    counts: Counter[str] = Counter()
    for host in _URL_HOST.findall(text or ""):
        domain = registrable_domain(host.strip(").,>\"']"))
        if usable_org_domain(domain):
            counts[domain] += 1
    if not counts:
        return ""
    return counts.most_common(1)[0][0]


def _domain_of(address: str) -> str:
    if "@" not in address:
        return ""
    return registrable_domain(address.rsplit("@", 1)[-1])


def _first_usable(*domains: str) -> str:
    for domain in domains:
        if usable_org_domain(domain):
            return domain
    return ""


def resolve_party(display_name: str, address: str, list_id: str, reply_to: str, body: str) -> tuple[str, str, str, str]:
    address = norm_addr(address)
    local_domain = _domain_of(address)
    brand = clean_display(display_name) or local_domain or address
    if is_esp(local_domain):
        resolved = _first_usable(list_id_domain(list_id), _domain_of(reply_to), link_domain(body))
        if resolved:
            return f"dom:{resolved}", brand, resolved, address
        slug = slugify(brand) or address
        return f"esp:{slug}", brand, local_domain, address
    if not local_domain or local_domain in FREEMAIL:
        return f"addr:{address}", brand or address, local_domain, address
    return f"dom:{local_domain}", brand or local_domain, local_domain, address


def _address_pairs(message, header: str) -> list[tuple[str, str]]:
    values = message.get_all(header, [])
    pairs = []
    for name, address in getaddresses(values):
        address = norm_addr(address)
        if address:
            pairs.append((clean_display(name), address))
    return pairs


def collect_aliases(message, user_email: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(address: str, source: str) -> None:
        address = norm_addr(address)
        if "@" not in address:
            return
        key = (address, source)
        if key in seen:
            return
        seen.add(key)
        found.append(key)

    for header, source in (("Delivered-To", "delivered-to"), ("X-Original-To", "original-to")):
        for _name, address in _address_pairs(message, header):
            add(address, source)
    recipients = _address_pairs(message, "To")
    if len(recipients) == 1:
        add(recipients[0][1], "to")
    return found


def analyze(header: bytes, body: bytes, user_email: str) -> Analyzed:
    if not header.endswith(b"\n"):
        header = header + b"\r\n"
    try:
        message = BytesParser(policy=policy.default).parsebytes(header)
    except Exception:
        return Analyzed.empty("unreadable")

    subject_raw = str(message.get("Subject") or "")
    subject = clean_subject(subject_raw)
    from_name, from_addr = parseaddr(str(message.get("From") or ""))
    from_addr = norm_addr(from_addr)
    from_name = clean_display(from_name)
    message_id = str(message.get("Message-ID") or message.get("Message-Id") or "")
    message_id = message_id.strip().strip("<>").lower()[:300]
    timestamp = parse_date(str(message.get("Date") or ""))
    has_unsub = bool(message.get("List-Unsubscribe") or message.get("List-Unsubscribe-Post"))
    list_id = str(message.get("List-ID") or message.get("List-Id") or "")
    _reply_name, reply_addr = parseaddr(str(message.get("Reply-To") or ""))
    reply_addr = norm_addr(reply_addr)
    aliases = collect_aliases(message, user_email)
    text = visible_text(body)

    recipients = _address_pairs(message, "To") + _address_pairs(message, "Cc")
    base = {
        "message_id": message_id,
        "ts": timestamp,
        "subject": subject,
        "from_addr": from_addr,
        "from_name": from_name,
        "aliases": aliases,
        "has_unsub": int(has_unsub),
    }

    if is_self(from_addr, user_email):
        other = next(((name, addr) for name, addr in recipients if not is_self(addr, user_email)), None)
        if other is None:
            return Analyzed.empty("self", direction="sent", **base)
        direction = "sent"
        party_name, party_addr = other
    elif not from_addr:
        return Analyzed.empty("unreadable", **base)
    else:
        direction = "received"
        party_name, party_addr = from_name, from_addr

    classification = classify_text(
        subject_raw,
        text,
        has_unsub=has_unsub,
        has_list_id=bool(list_id),
        direction=direction,
    )
    local = party_addr.split("@", 1)[0]
    if local in {"mailer-daemon", "postmaster"} and not classification.categories:
        return Analyzed.empty("bounce", direction=direction, **base)

    party_key, brand, domain, email = resolve_party(party_name, party_addr, list_id, reply_addr, text)
    return Analyzed(
        skipped="",
        direction=direction,
        party_key=party_key,
        brand=brand,
        domain=domain,
        email=email,
        categories=classification.label,
        confidence=classification.confidence,
        **base,
    )
