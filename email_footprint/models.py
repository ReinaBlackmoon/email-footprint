from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MessageRow:
    mailbox: str
    mailbox_role: str
    uid: int
    message_id: str
    ts: int | None
    unread: int
    direction: str
    subject: str
    from_addr: str
    from_name: str
    party_key: str
    brand: str
    domain: str
    email: str
    categories: str
    confidence: str
    has_unsub: int
    skipped: str
