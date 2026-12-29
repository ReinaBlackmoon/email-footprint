from __future__ import annotations

import re

_UID = re.compile(br"\bUID (\d+)")
_FLAGS = re.compile(br"FLAGS \(([^)]*)\)")


def parse_fetch(data: list) -> dict[int, dict]:
    """Turn an imaplib FETCH response into uid -> header/body/flags.

    imaplib yields ``(meta, literal)`` tuples, then leftover bytes such as ``)``.
    A later body part often omits the UID, so it stays attached to the current message.
    """
    records: dict[int, dict] = {}
    current: dict | None = None

    def ensure(uid: int) -> dict:
        record = records.get(uid)
        if record is None:
            record = {
                "uid": uid,
                "flags": "",
                "saw_flags": False,
                "header": b"",
                "body": b"",
                "error": "",
            }
            records[uid] = record
        return record

    def note_meta(meta: bytes) -> str | None:
        nonlocal current
        uid_match = _UID.search(meta)
        if uid_match:
            current = ensure(int(uid_match.group(1)))
        if current is not None and b"FLAGS" in meta:
            flags_match = _FLAGS.search(meta)
            if flags_match:
                current["flags"] = flags_match.group(1).decode("ascii", "replace")
                current["saw_flags"] = True
        header_at = meta.upper().rfind(b"BODY[HEADER")
        text_at = meta.upper().rfind(b"BODY[TEXT")
        if header_at < 0 and text_at < 0:
            return None
        if text_at > header_at:
            return "body"
        return "header"

    for item in data:
        if item is None:
            continue
        if isinstance(item, tuple):
            meta, literal = item[0], item[1]
            if not isinstance(meta, (bytes, bytearray)):
                meta = str(meta).encode("utf-8", "replace")
            if not isinstance(literal, (bytes, bytearray)):
                literal = str(literal).encode("utf-8", "replace")
            kind = note_meta(bytes(meta))
            if kind and current is not None:
                current[kind] += bytes(literal)
            continue
        if isinstance(item, (bytes, bytearray)):
            note_meta(bytes(item))
    return records


def unread_value(item: dict) -> int:
    """1 unread, 0 read, -1 if the server did not send flags."""
    if not item.get("saw_flags"):
        return -1
    return 0 if "\\Seen" in (item.get("flags") or "") else 1
