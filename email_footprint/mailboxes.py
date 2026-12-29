from __future__ import annotations

import base64
import re
from dataclasses import dataclass

_LIST_LINE = re.compile(br'\(([^)]*)\)\s+"([^"]*)"\s+(.*)$')


@dataclass(frozen=True)
class ListedMailbox:
    flags: tuple[str, ...]
    name: str


@dataclass(frozen=True)
class Mailbox:
    role: str
    name: str
    label: str


def unquote_mailbox(name: str) -> str:
    name = name.strip()
    if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
        name = name[1:-1]
    out: list[str] = []
    index = 0
    while index < len(name):
        if name[index] == "\\" and index + 1 < len(name):
            out.append(name[index + 1])
            index += 2
            continue
        out.append(name[index])
        index += 1
    return "".join(out)


def quote_mailbox(name: str) -> str:
    raw = unquote_mailbox(name)
    escaped = raw.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def decode_mutf7(text: str) -> str:
    """Decode an IMAP modified UTF-7 mailbox name. ASCII names pass through."""
    out: list[str] = []
    index = 0
    while index < len(text):
        if text[index] != "&":
            out.append(text[index])
            index += 1
            continue
        end = text.find("-", index + 1)
        if end < 0:
            out.append(text[index:])
            break
        token = text[index + 1 : end]
        if token == "":
            out.append("&")
        else:
            encoded = token.replace(",", "/")
            padding = "=" * ((4 - len(encoded) % 4) % 4)
            try:
                out.append(base64.b64decode(encoded + padding).decode("utf-16-be"))
            except Exception:
                out.append(text[index : end + 1])
        index = end + 1
    return "".join(out)


def parse_list_line(line: bytes | None) -> ListedMailbox | None:
    if not line:
        return None
    match = _LIST_LINE.match(line.strip())
    if not match:
        return None
    flags = tuple(match.group(1).decode("ascii", "replace").split())
    name = unquote_mailbox(match.group(3).decode("utf-8", "replace"))
    return ListedMailbox(flags, name)


def parse_list_response(lines: list[bytes | None]) -> list[ListedMailbox]:
    parsed = [parse_list_line(line) for line in lines]
    return [item for item in parsed if item is not None]


def choose_mailboxes(listed: list[ListedMailbox]) -> list[Mailbox]:
    """Pick All Mail, Spam, and Trash using IMAP special-use flags, in that order."""
    wanted = (
        (("\\All",), "all"),
        (("\\Junk", "\\Spam"), "junk"),
        (("\\Trash",), "trash"),
    )
    chosen: list[Mailbox] = []
    used: set[str] = set()
    for flag_options, role in wanted:
        options = {flag.lower() for flag in flag_options}
        for item in listed:
            if item.name in used:
                continue
            flags = {flag.lower() for flag in item.flags}
            if "\\noselect" in flags:
                continue
            if flags.intersection(options):
                chosen.append(Mailbox(role=role, name=item.name, label=decode_mutf7(item.name)))
                used.add(item.name)
                break
    return chosen
