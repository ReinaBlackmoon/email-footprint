from __future__ import annotations

import imaplib
import socket
import time
from pathlib import Path

from email_footprint.analyze import analyze
from email_footprint.fetchparse import parse_fetch, unread_value
from email_footprint.mailboxes import Mailbox, choose_mailboxes, parse_list_response, quote_mailbox
from email_footprint.store import Store

HEADER_FIELDS = (
    "FROM TO CC SUBJECT DATE LIST-UNSUBSCRIBE LIST-ID REPLY-TO "
    "DELIVERED-TO X-ORIGINAL-TO MESSAGE-ID"
)
ROLE_NAMES = {"all": "All Mail", "junk": "Spam", "trash": "Trash"}


class GmailClient:
    def __init__(self, address: str, app_password: str) -> None:
        self.address = address
        self.password = app_password.replace(" ", "")
        self.imap: imaplib.IMAP4_SSL | None = None
        self.selected: str | None = None

    def connect(self) -> None:
        self.close()
        imaplib._MAXLINE = 10_000_000
        imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=300)
        typ, data = imap.login(self.address, self.password)
        if typ != "OK":
            raise imaplib.IMAP4.error(str(data))
        self.imap = imap
        self.selected = None

    def close(self) -> None:
        imap = self.imap
        self.imap = None
        self.selected = None
        if imap is not None:
            try:
                imap.shutdown()
            except Exception:
                pass

    def list_mailboxes(self) -> list[Mailbox]:
        if self.imap is None:
            raise ConnectionError("Not connected")
        typ, data = self.imap.list()
        if typ != "OK":
            raise imaplib.IMAP4.error(str(data))
        return choose_mailboxes(parse_list_response(list(data or [])))

    def select(self, mailbox: Mailbox) -> None:
        if self.imap is None:
            raise ConnectionError("Not connected")
        typ, data = self.imap.select(quote_mailbox(mailbox.name), readonly=True)
        if typ != "OK":
            raise imaplib.IMAP4.error(f"Could not open {mailbox.label}: {data}")
        self.selected = mailbox.name

    def ensure(self, mailbox: Mailbox) -> None:
        if self.imap is None:
            self.connect()
        if self.selected != mailbox.name:
            self.select(mailbox)

    def search_uids(self) -> list[int]:
        if self.imap is None:
            raise ConnectionError("Not connected")
        typ, data = self.imap.uid("SEARCH", "ALL")
        if typ != "OK" or not data or not data[0]:
            return []
        raw = data[0]
        if isinstance(raw, bytes):
            return [int(part) for part in raw.split()]
        return []


def _chunks(items: list[int], size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def format_eta(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _fetch(imap: imaplib.IMAP4_SSL, uids: list[int], body_bytes: int, with_body: bool) -> dict[int, dict]:
    uid_set = ",".join(str(uid) for uid in uids)
    header = f"BODY.PEEK[HEADER.FIELDS ({HEADER_FIELDS})]"
    if with_body:
        query = f"(UID FLAGS {header} BODY.PEEK[TEXT]<0.{int(body_bytes)}>)"
    else:
        query = f"(UID FLAGS {header})"
    typ, data = imap.uid("FETCH", uid_set, query)
    if typ != "OK":
        raise imaplib.IMAP4.error(f"FETCH failed: {typ}")
    return parse_fetch(list(data or []))


def _error_item(uid: int, reason: str) -> dict:
    return {
        "uid": uid,
        "error": reason,
        "header": b"",
        "body": b"",
        "flags": "",
        "saw_flags": False,
    }


def read_uids(client: GmailClient, mailbox: Mailbox, uids: list[int], body_bytes: int) -> dict[int, dict]:
    def split(group: list[int]) -> dict[int, dict]:
        try:
            client.ensure(mailbox)
            assert client.imap is not None
            found = _fetch(client.imap, group, body_bytes, True)
            if found or len(group) == 1:
                return found
            raise imaplib.IMAP4.abort("empty fetch")
        except (imaplib.IMAP4.abort, imaplib.IMAP4.error, OSError, TimeoutError, socket.timeout):
            try:
                time.sleep(2)
                client.connect()
            except Exception as exc:
                raise ConnectionError(
                    "Lost the connection to Gmail. Run py scan.py again to continue from the saved point."
                ) from exc
            if len(group) == 1:
                try:
                    client.ensure(mailbox)
                    assert client.imap is not None
                    found = _fetch(client.imap, group, body_bytes, False)
                    if found:
                        return found
                except Exception as exc:
                    return {group[0]: _error_item(group[0], type(exc).__name__)}
                return {group[0]: _error_item(group[0], "empty")}
            middle = max(1, len(group) // 2)
            merged = split(group[:middle])
            merged.update(split(group[middle:]))
            return merged

    return split(list(uids))


def message_to_row(mailbox: Mailbox, uid: int, item: dict | None, user: str) -> dict:
    blank = {
        "mailbox": mailbox.name,
        "mailbox_role": mailbox.role,
        "uid": uid,
        "message_id": "",
        "ts": None,
        "unread": -1,
        "direction": "",
        "subject": "",
        "from_addr": "",
        "from_name": "",
        "party_key": "",
        "brand": "",
        "domain": "",
        "email": "",
        "categories": "",
        "confidence": "none",
        "has_unsub": 0,
        "skipped": "unreadable",
        "aliases": [],
    }
    if not item or (item.get("error") and not item.get("header")):
        return blank
    try:
        analyzed = analyze(item.get("header") or b"", item.get("body") or b"", user)
    except Exception:
        return blank
    return {
        "mailbox": mailbox.name,
        "mailbox_role": mailbox.role,
        "uid": uid,
        "message_id": analyzed.message_id,
        "ts": analyzed.ts,
        "unread": unread_value(item),
        "direction": analyzed.direction,
        "subject": analyzed.subject,
        "from_addr": analyzed.from_addr,
        "from_name": analyzed.from_name,
        "party_key": analyzed.party_key,
        "brand": analyzed.brand,
        "domain": analyzed.domain,
        "email": analyzed.email,
        "categories": analyzed.categories,
        "confidence": analyzed.confidence,
        "has_unsub": analyzed.has_unsub,
        "skipped": analyzed.skipped,
        "aliases": analyzed.aliases,
    }


def open_mailboxes(client: GmailClient) -> list[tuple[Mailbox, list[int]]]:
    chosen = client.list_mailboxes()
    if not any(mailbox.role == "all" for mailbox in chosen):
        raise RuntimeError(
            "Could not find Gmail's All Mail folder. Turn on IMAP in Gmail settings and run this again."
        )
    opened: list[tuple[Mailbox, list[int]]] = []
    for mailbox in chosen:
        try:
            client.ensure(mailbox)
            opened.append((mailbox, client.search_uids()))
        except Exception as exc:
            if mailbox.role == "all":
                raise
            print(f"Skipping {ROLE_NAMES.get(mailbox.role, mailbox.label)}: {exc}", flush=True)
    return opened


def scan_messages(
    client: GmailClient,
    store: Store,
    user: str,
    *,
    batch_size: int,
    body_bytes: int,
    status_path: Path,
) -> None:
    plans: list[tuple[Mailbox, list[int], list[int]]] = []
    for mailbox, uids in open_mailboxes(client):
        done = store.finished_uids(mailbox.name)
        todo = [uid for uid in uids if uid not in done]
        plans.append((mailbox, uids, todo))
        label = ROLE_NAMES.get(mailbox.role, mailbox.label)
        print(f"{label}: {len(uids)} messages, {len(todo)} still to read", flush=True)

    remaining = sum(len(todo) for _mailbox, _uids, todo in plans)
    already = sum(len(uids) - len(todo) for _mailbox, uids, todo in plans)
    if remaining == 0:
        if already == 0:
            print("Those folders have no messages.", flush=True)
        else:
            print("Every message is already read.", flush=True)
        return

    print(
        f"Reading {remaining} messages ({already} already saved). "
        "Unread mail stays unread. Nothing is deleted.",
        flush=True,
    )
    print("Stop with Ctrl+C and run py scan.py again to continue.", flush=True)
    print("The list is written after every message has been read.", flush=True)
    started = time.time()
    finished = 0
    for mailbox, _uids, todo in plans:
        label = ROLE_NAMES.get(mailbox.role, mailbox.label)
        for batch in _chunks(todo, batch_size):
            found = read_uids(client, mailbox, batch, body_bytes)
            rows = [message_to_row(mailbox, uid, found.get(uid), user) for uid in batch]
            store.save_batch(rows)
            finished += len(batch)
            elapsed = max(time.time() - started, 0.1)
            rate = finished / elapsed
            eta = (remaining - finished) / rate if rate else 0
            line = (
                f"{label}: {finished}/{remaining} | {rate:.1f} messages/s | about {format_eta(eta)} left"
            )
            print(line, flush=True)
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(line + "\n", encoding="utf-8")
