from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from email_footprint.identity import classify_alias, is_role_address
from email_footprint.models import MessageRow

SECTION_ORDER = ("accounts", "billing", "applications", "subscriptions", "other", "personal")

SECTION_TITLES = {
    "accounts": "Accounts and logins",
    "billing": "Purchases, receipts, and billing",
    "applications": "Applications",
    "subscriptions": "Subscriptions and mailing lists",
    "other": "Other organizations",
    "personal": "Personal contacts",
}

SECTION_ACTIONS = {
    "accounts": "Close this account",
    "billing": "Check for an account or saved payment details",
    "applications": "Ask them to delete the application record",
    "subscriptions": "Unsubscribe",
    "other": "Review this. Delete the account if you recognize one",
}

EVIDENCE_LABELS = {
    "account": "signup or welcome",
    "login": "password or sign-in",
    "billing": "order or receipt",
    "application": "application",
    "subscription": "mailing list",
}

ROLE_NAMES = {"all": "All Mail", "junk": "Spam", "trash": "Trash"}
_ROLE_RANK = {"all": 0, "junk": 1, "trash": 2}
_CONF_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}
_SAMPLE_PRIORITY = {"account": 0, "login": 1, "application": 2, "billing": 3, "subscription": 4}
_ALIAS_RANK = {"other-mailbox": 3, "gmail-alias": 2, "possible-other-email": 1}
_ALIAS_LABELS = {
    "gmail-alias": "Variant of this Gmail address",
    "other-mailbox": "Other address that received this mail",
    "possible-other-email": "Possible other email (the message was addressed there more than once)",
}


@dataclass
class Service:
    key: str
    brand: str
    domain: str
    email: str
    section: str
    categories: dict[str, int]
    confidence: str
    messages: int
    unread: int
    sent: int
    received: int
    first_ts: int | None
    last_ts: int | None
    has_unsub: bool
    samples: list[tuple[int | None, str]] = field(default_factory=list)


@dataclass
class Catalog:
    sections: dict[str, list[Service]]
    stats: dict


def ymd(timestamp: int | None) -> str:
    if not timestamp:
        return ""
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d")


def section_for(categories: set[str], key: str, email: str) -> str:
    if categories.intersection({"account", "login"}):
        return "accounts"
    if "application" in categories:
        return "applications"
    if "billing" in categories:
        return "billing"
    if "subscription" in categories:
        return "subscriptions"
    if key.startswith("addr:") and not is_role_address(email):
        return "personal"
    return "other"


def _prefer(candidate: MessageRow, current: MessageRow) -> bool:
    candidate_rank = _ROLE_RANK.get(candidate.mailbox_role, 9)
    current_rank = _ROLE_RANK.get(current.mailbox_role, 9)
    if candidate_rank != current_rank:
        return candidate_rank < current_rank
    return len(candidate.categories.split()) > len(current.categories.split())


def _samples(group: list[MessageRow], limit: int) -> list[tuple[int | None, str]]:
    def rank(row: MessageRow) -> tuple:
        cats = [cat for cat in row.categories.split() if cat]
        best = min((_SAMPLE_PRIORITY.get(cat, 9) for cat in cats), default=9)
        return (best, -(row.ts or 0), row.subject.casefold())

    chosen: list[tuple[int | None, str]] = []
    seen: set[str] = set()
    for row in sorted(group, key=rank):
        subject = row.subject or "(no subject)"
        marker = subject.casefold()
        if marker in seen:
            continue
        seen.add(marker)
        chosen.append((row.ts, subject))
        if len(chosen) >= limit:
            break
    return chosen


def _service_from(key: str, group: list[MessageRow]) -> Service:
    categories: Counter[str] = Counter()
    brands: Counter[str] = Counter()
    domains: Counter[str] = Counter()
    emails: Counter[str] = Counter()
    confidences: list[str] = []
    first_ts = None
    last_ts = None
    unread = sent = received = 0
    has_unsub = False
    for row in group:
        for category in row.categories.split():
            if category:
                categories[category] += 1
        if row.brand and "@" not in row.brand:
            brands[row.brand] += 1
        if row.domain:
            domains[row.domain] += 1
        if row.email:
            emails[row.email] += 1
        confidences.append(row.confidence or "none")
        if row.ts is not None:
            first_ts = row.ts if first_ts is None else min(first_ts, row.ts)
            last_ts = row.ts if last_ts is None else max(last_ts, row.ts)
        if row.unread == 1:
            unread += 1
        if row.direction == "sent":
            sent += 1
        else:
            received += 1
        has_unsub = has_unsub or bool(row.has_unsub)
    email = emails.most_common(1)[0][0] if emails else ""
    domain = domains.most_common(1)[0][0] if domains else ""
    brand = brands.most_common(1)[0][0] if brands else (domain or email or "Unknown")
    section = section_for(set(categories), key, email)
    confidence = max(confidences, key=lambda name: _CONF_RANK.get(name, 0))
    return Service(
        key=key,
        brand=brand,
        domain=domain,
        email=email,
        section=section,
        categories=dict(categories),
        confidence=confidence,
        messages=len(group),
        unread=unread,
        sent=sent,
        received=received,
        first_ts=first_ts,
        last_ts=last_ts,
        has_unsub=has_unsub,
        samples=_samples(group, 8 if section == "accounts" else 5),
    )


def build_catalog(rows: list[MessageRow]) -> Catalog:
    stats = {
        "fetched": len(rows),
        "self": sum(1 for row in rows if row.skipped == "self"),
        "bounce": sum(1 for row in rows if row.skipped == "bounce"),
        "unreadable": sum(1 for row in rows if row.skipped == "unreadable"),
        "folders": dict(Counter(row.mailbox_role for row in rows)),
    }
    usable: list[MessageRow] = []
    best: dict[str, MessageRow] = {}
    for row in rows:
        if row.skipped or not row.party_key:
            continue
        if not row.message_id:
            usable.append(row)
            continue
        current = best.get(row.message_id)
        if current is None or _prefer(row, current):
            best[row.message_id] = row
    usable.extend(best.values())
    timestamps = [row.ts for row in usable if row.ts]
    stats["listed"] = len(usable)
    stats["first"] = min(timestamps) if timestamps else None
    stats["last"] = max(timestamps) if timestamps else None
    stats["unread"] = sum(1 for row in usable if row.unread == 1)

    grouped: dict[str, list[MessageRow]] = {}
    for row in usable:
        grouped.setdefault(row.party_key, []).append(row)
    sections = {name: [] for name in SECTION_ORDER}
    for key, group in grouped.items():
        service = _service_from(key, group)
        sections.setdefault(service.section, []).append(service)
    for name, services in sections.items():
        if name in {"accounts", "billing", "applications"}:
            services.sort(key=lambda item: (-(item.last_ts or 0), -item.messages, item.brand.casefold()))
        else:
            services.sort(key=lambda item: (-item.messages, -(item.last_ts or 0), item.brand.casefold()))
    return Catalog(sections=sections, stats=stats)


def describe_aliases(rows: list[tuple[str, str, int]], user: str) -> list[tuple[str, str, str, int]]:
    """Return address, kind, source, hits. The strongest source wins for each address."""
    chosen: dict[str, tuple[str, str, int]] = {}
    for address, source, hits in rows:
        kind = classify_alias(address, user, source, hits)
        if not kind:
            continue
        current = chosen.get(address)
        if current is None or _ALIAS_RANK[kind] > _ALIAS_RANK[current[0]] or (
            kind == current[0] and hits > current[2]
        ):
            chosen[address] = (kind, source, hits)
    listed = [(address, kind, source, hits) for address, (kind, source, hits) in chosen.items()]
    listed.sort(key=lambda item: (-_ALIAS_RANK[item[1]], -item[3], item[0]))
    return listed


def _heading(service: Service, seen: set[str]) -> str:
    brand = " ".join((service.brand or "Unknown").replace("#", "").split())[:120]
    key = brand.casefold()
    if key in seen:
        extra = service.domain or service.email
        if extra:
            brand = f"{brand} ({extra})"
    seen.add(brand.casefold())
    return brand


def _evidence(service: Service) -> str:
    parts = []
    for category in ("account", "login", "application", "billing", "subscription"):
        count = service.categories.get(category, 0)
        if count:
            parts.append(f"{count} {EVIDENCE_LABELS[category]}")
    return ", ".join(parts) if parts else "correspondence only"


def _one_line(text: str) -> str:
    return " ".join(text.replace("|", "/").split())


def render_markdown(
    catalog: Catalog,
    aliases: list[tuple[str, str, str, int]],
    user: str,
    *,
    generated_at: str,
    template_path: Path,
) -> str:
    stats = catalog.stats
    lines: list[str] = [
        f"# Email footprint for {user}",
        "",
        f"Generated {generated_at}.",
        "",
        f"Read {stats['fetched']} messages"
        + (f" from {ymd(stats['first'])} to {ymd(stats['last'])}." if stats.get("first") else "."),
        f"Used {stats['listed']} of them after skipping notes-to-self, bounces, and duplicates.",
        f"Unread among those: {stats['unread']}.",
    ]
    folder_bits = []
    for role, count in sorted(stats["folders"].items(), key=lambda item: _ROLE_RANK.get(item[0], 9)):
        folder_bits.append(f"{ROLE_NAMES.get(role, role)} {count}")
    if folder_bits:
        lines.append("Folder counts (before duplicate removal): " + ", ".join(folder_bits) + ".")
    if stats["unreadable"]:
        lines.append(f"Could not read {stats['unreadable']} messages.")
    lines.extend(
        [
            "",
            "Nothing in the mailbox was deleted, and unread mail was left unread.",
            "Subjects below have links and one-time codes removed.",
            "Close the accounts first, then the billing records, then unsubscribe.",
            "Do that while you still have this inbox, because those sites will email a confirmation here.",
            f"A short deletion request you can send is in `{template_path}`.",
            "",
            "## Counts",
            "",
        ]
    )
    for name in SECTION_ORDER:
        lines.append(f"- {SECTION_TITLES[name]}: {len(catalog.sections.get(name, []))}")
    lines.append("")

    seen_headings: set[str] = set()
    for name in ("accounts", "billing", "applications", "subscriptions", "other"):
        services = catalog.sections.get(name, [])
        lines.append(f"## {SECTION_TITLES[name]}")
        lines.append("")
        if not services:
            lines.append("None found.")
            lines.append("")
            continue
        action = SECTION_ACTIONS[name]
        for service in services:
            lines.append(f"### {_heading(service, seen_headings)}")
            lines.append("")
            lines.append(f"- [ ] {action}")
            if service.domain:
                lines.append(f"- Domain: {service.domain}")
            if service.email:
                lines.append(f"- Mail from: {service.email}")
            span = f"{ymd(service.first_ts) or '?'} → {ymd(service.last_ts) or '?'}"
            lines.append(
                f"- Messages: {service.messages} ({service.unread} unread, {service.sent} sent, {service.received} received)"
            )
            lines.append(f"- Dates: {span}")
            lines.append(f"- Evidence: {_evidence(service)}")
            if service.has_unsub:
                lines.append("- An unsubscribe header was present.")
            if service.samples:
                lines.append("- Sample subjects:")
                for timestamp, subject in service.samples:
                    when = ymd(timestamp) or "undated"
                    lines.append(f"  - {when} — {_one_line(subject)}")
            lines.append("")

    lines.append("## Addresses")
    lines.append("")
    lines.append(f"Mailbox that was read: {user}")
    lines.append("")
    if aliases:
        for address, kind, _source, hits in aliases:
            lines.append(f"- {address} — {_ALIAS_LABELS[kind]} — {hits} messages")
    else:
        lines.append("No extra addresses were found.")
    lines.append("")

    people = catalog.sections.get("personal", [])
    lines.append("## Personal contacts")
    lines.append("")
    lines.append(f"{len(people)} people, listed in `personal-contacts.csv`. These are not websites.")
    lines.append("")
    for person in people[:20]:
        lines.append(
            f"- {_one_line(person.brand)} — {person.email} — {person.messages} messages — last {ymd(person.last_ts) or '?'}"
        )
    if len(people) > 20:
        lines.append(f"- … and {len(people) - 20} more in the CSV file.")
    lines.append("")
    lines.append("## What this inbox cannot show")
    lines.append("")
    lines.append("- Accounts that never sent mail, or that used a different email address.")
    lines.append("- Copies kept by the company, a data broker, or someone else's inbox.")
    lines.append("- Attachments. Those were not opened.")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _write_services_csv(path: Path, catalog: Catalog) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "section",
                "brand",
                "domain",
                "email",
                "confidence",
                "messages",
                "unread",
                "sent",
                "received",
                "first_date",
                "last_date",
                "has_unsubscribe",
                "evidence",
                "sample_subjects",
            ]
        )
        for name in ("accounts", "billing", "applications", "subscriptions", "other"):
            for service in catalog.sections.get(name, []):
                samples = " | ".join(
                    f"{ymd(timestamp) or 'undated'}: {_one_line(subject)}" for timestamp, subject in service.samples
                )
                writer.writerow(
                    [
                        name,
                        service.brand,
                        service.domain,
                        service.email,
                        service.confidence,
                        service.messages,
                        service.unread,
                        service.sent,
                        service.received,
                        ymd(service.first_ts),
                        ymd(service.last_ts),
                        "yes" if service.has_unsub else "no",
                        _evidence(service),
                        samples,
                    ]
                )


def _write_people_csv(path: Path, people: list[Service]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["name", "email", "messages", "unread", "first_date", "last_date", "sample_subjects"])
        for person in people:
            samples = " | ".join(_one_line(subject) for _ts, subject in person.samples)
            writer.writerow(
                [
                    person.brand,
                    person.email,
                    person.messages,
                    person.unread,
                    ymd(person.first_ts),
                    ymd(person.last_ts),
                    samples,
                ]
            )


def _write_address_csv(path: Path, aliases: list[tuple[str, str, str, int]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["address", "kind", "source", "messages"])
        for address, kind, source, hits in aliases:
            writer.writerow([address, kind, source, hits])


def write_report(
    catalog: Catalog,
    alias_rows: list[tuple[str, str, int]],
    user: str,
    report_dir: Path,
    template_path: Path,
) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    aliases = describe_aliases(alias_rows, user)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        catalog,
        aliases,
        user,
        generated_at=generated_at,
        template_path=template_path,
    )
    destination = report_dir / "footprint.md"
    destination.write_text(markdown, encoding="utf-8")
    _write_services_csv(report_dir / "services.csv", catalog)
    _write_people_csv(report_dir / "personal-contacts.csv", catalog.sections.get("personal", []))
    _write_address_csv(report_dir / "addresses.csv", aliases)
    return destination
