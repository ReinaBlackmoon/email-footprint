from __future__ import annotations

import sqlite3
from pathlib import Path

from email_footprint.models import MessageRow

_INSERT = """
INSERT OR REPLACE INTO messages (
    mailbox, mailbox_role, uid, message_id, ts, unread, direction, subject,
    from_addr, from_name, party_key, brand, domain, email, categories,
    confidence, has_unsub, skipped
) VALUES (
    :mailbox, :mailbox_role, :uid, :message_id, :ts, :unread, :direction, :subject,
    :from_addr, :from_name, :party_key, :brand, :domain, :email, :categories,
    :confidence, :has_unsub, :skipped
)
"""


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self._init()

    def _init(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages (
                mailbox TEXT NOT NULL,
                mailbox_role TEXT NOT NULL,
                uid INTEGER NOT NULL,
                message_id TEXT,
                ts INTEGER,
                unread INTEGER,
                direction TEXT,
                subject TEXT,
                from_addr TEXT,
                from_name TEXT,
                party_key TEXT,
                brand TEXT,
                domain TEXT,
                email TEXT,
                categories TEXT,
                confidence TEXT,
                has_unsub INTEGER,
                skipped TEXT,
                PRIMARY KEY (mailbox, uid)
            );
            CREATE TABLE IF NOT EXISTS addresses (
                address TEXT NOT NULL,
                source TEXT NOT NULL,
                hits INTEGER NOT NULL,
                PRIMARY KEY (address, source)
            );
            """
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])

    def finished_uids(self, mailbox: str) -> set[int]:
        rows = self.conn.execute("SELECT uid FROM messages WHERE mailbox = ?", (mailbox,))
        return {int(row[0]) for row in rows}

    def save_batch(self, rows: list[dict]) -> None:
        with self.conn:
            for row in rows:
                aliases = row.get("aliases") or []
                payload = {key: row.get(key) for key in (
                    "mailbox",
                    "mailbox_role",
                    "uid",
                    "message_id",
                    "ts",
                    "unread",
                    "direction",
                    "subject",
                    "from_addr",
                    "from_name",
                    "party_key",
                    "brand",
                    "domain",
                    "email",
                    "categories",
                    "confidence",
                    "has_unsub",
                    "skipped",
                )}
                self.conn.execute(_INSERT, payload)
                for address, source in aliases:
                    self.conn.execute(
                        """
                        INSERT INTO addresses (address, source, hits) VALUES (?, ?, 1)
                        ON CONFLICT(address, source) DO UPDATE SET hits = hits + 1
                        """,
                        (address, source),
                    )

    def load_messages(self) -> list[MessageRow]:
        rows = self.conn.execute(
            """
            SELECT mailbox, mailbox_role, uid, message_id, ts, unread, direction, subject,
                   from_addr, from_name, party_key, brand, domain, email, categories,
                   confidence, has_unsub, skipped
            FROM messages
            ORDER BY mailbox, uid
            """
        )
        loaded = []
        for row in rows:
            loaded.append(
                MessageRow(
                    mailbox=row["mailbox"],
                    mailbox_role=row["mailbox_role"],
                    uid=int(row["uid"]),
                    message_id=row["message_id"] or "",
                    ts=None if row["ts"] is None else int(row["ts"]),
                    unread=int(row["unread"] if row["unread"] is not None else -1),
                    direction=row["direction"] or "",
                    subject=row["subject"] or "",
                    from_addr=row["from_addr"] or "",
                    from_name=row["from_name"] or "",
                    party_key=row["party_key"] or "",
                    brand=row["brand"] or "",
                    domain=row["domain"] or "",
                    email=row["email"] or "",
                    categories=row["categories"] or "",
                    confidence=row["confidence"] or "none",
                    has_unsub=int(row["has_unsub"] or 0),
                    skipped=row["skipped"] or "",
                )
            )
        return loaded

    def load_addresses(self) -> list[tuple[str, str, int]]:
        rows = self.conn.execute(
            "SELECT address, source, hits FROM addresses ORDER BY hits DESC, address"
        )
        return [(row["address"], row["source"], int(row["hits"])) for row in rows]
