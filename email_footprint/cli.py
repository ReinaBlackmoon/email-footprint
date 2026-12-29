from __future__ import annotations

import argparse
import imaplib
import re
import sys
from pathlib import Path

from email_footprint.engine import GmailClient, scan_messages
from email_footprint.report import build_catalog, write_report
from email_footprint.secrets import delete_secrets, load_or_prompt, load_secrets
from email_footprint.store import Store

ROOT = Path(__file__).resolve().parents[1]
LOGIN_HELP = """
Gmail rejected the login. The normal Gmail password will not work.

1. Turn on IMAP
   https://mail.google.com/mail/u/0/#settings/fwdandpop
   Forwarding and POP/IMAP → Enable IMAP → Save Changes

2. Turn on 2-Step Verification if it is off
   https://myaccount.google.com/signinoptions/two-step-verification

3. Create an app password named email-footprint
   https://myaccount.google.com/apppasswords
   Copy the 16-character password.

4. Run py scan.py again and type that app password when asked.
   Do not paste the app password into chat.

If the app-password page is missing, turn on 2-Step Verification first.
A work account or Advanced Protection account can block app passwords.
""".strip()


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def account_slug(email: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", email.lower()).strip("-")
    return slug or "account"


def account_paths(email: str) -> tuple[Path, Path]:
    slug = account_slug(email)
    return ROOT / "data" / slug, ROOT / "report" / slug


def last_account_path() -> Path:
    return ROOT / "data" / "last-account.txt"


def remember_account(email: str) -> None:
    path = last_account_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(email.strip() + "\n", encoding="utf-8")


def remembered_account() -> str:
    path = last_account_path()
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


def reset_progress(data_dir: Path) -> None:
    database = data_dir / "mailbox.sqlite"
    for path in (database, Path(str(database) + "-wal"), Path(str(database) + "-shm"), data_dir / "status.txt"):
        path.unlink(missing_ok=True)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read every message in a Gmail mailbox and list accounts, subscriptions, applications, and logins."
    )
    parser.add_argument("--check", action="store_true", help="Sign in and print how many messages are in each folder")
    parser.add_argument("--reset", action="store_true", help="Delete saved reading progress for this account, then scan")
    parser.add_argument("--forget-login", action="store_true", help="Delete the saved app password and stop")
    parser.add_argument(
        "--partial-report",
        action="store_true",
        help="Write a list from what has been read so far, without reading more mail",
    )
    parser.add_argument("--account", help="Gmail address to report on, when you have scanned more than one")
    parser.add_argument("--batch-size", type=int, default=20, help="Messages to download at a time (default 20)")
    parser.add_argument(
        "--body-bytes",
        type=int,
        default=64000,
        help="How much of each message body to read, in bytes (default 64000)",
    )
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")
    if not 1000 <= args.body_bytes <= 500_000:
        parser.error("--body-bytes must be between 1000 and 500000")
    return args


def publish(email: str, data_dir: Path, report_dir: Path) -> Path:
    database = data_dir / "mailbox.sqlite"
    if not database.exists():
        raise SystemExit("No messages have been read yet. Run py scan.py first.")
    store = Store(database)
    try:
        rows = store.load_messages()
        if not rows:
            raise SystemExit("No messages have been read yet. Run py scan.py first.")
        if all(row.skipped == "unreadable" for row in rows):
            database = store.path
            store.close()
            store = None
            reset_progress(data_dir)
            raise SystemExit(
                "Every message failed to parse, so no list was written and the bad progress was cleared. "
                f"The database was {database}. Run py scan.py again."
            )
        catalog = build_catalog(rows)
        aliases = store.load_addresses()
    finally:
        if store is not None:
            store.close()
    destination = write_report(
        catalog,
        aliases,
        email,
        report_dir,
        ROOT / "templates" / "deletion-request.txt",
    )
    _print_summary(catalog, destination)
    return destination


def _print_summary(catalog, destination: Path) -> None:
    sections = catalog.sections
    print("", flush=True)
    print(f"Accounts and logins: {len(sections.get('accounts', []))}", flush=True)
    print(f"Billing records: {len(sections.get('billing', []))}", flush=True)
    print(f"Applications: {len(sections.get('applications', []))}", flush=True)
    print(f"Subscriptions: {len(sections.get('subscriptions', []))}", flush=True)
    print(f"Other organizations: {len(sections.get('other', []))}", flush=True)
    print(f"Personal contacts: {len(sections.get('personal', []))}", flush=True)
    print("", flush=True)
    for service in sections.get("accounts", []):
        domain = service.domain or service.email
        last = ""
        if service.last_ts:
            from email_footprint.report import ymd

            last = f" — last {ymd(service.last_ts)}"
        print(f"- {service.brand} — {domain} — {service.messages} messages{last}", flush=True)
    print("", flush=True)
    print(f"Full list: {destination}", flush=True)
    print(f"Spreadsheet: {destination.parent / 'services.csv'}", flush=True)


def run_check(client: GmailClient) -> int:
    opened = client.list_mailboxes()
    if not opened:
        print("Signed in, but no All Mail, Spam, or Trash folder was found.")
        return 1
    for mailbox in opened:
        client.ensure(mailbox)
        count = len(client.search_uids())
        from email_footprint.engine import ROLE_NAMES

        print(f"{ROLE_NAMES.get(mailbox.role, mailbox.label)}: {count} messages", flush=True)
    print("Run py scan.py to read them and write the list.", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    args = parse_args(argv)
    if args.forget_login:
        if delete_secrets():
            print("Removed the saved app password.")
        else:
            print("There was no saved app password.")
        return 0

    if args.partial_report:
        email = (args.account or remembered_account() or "").strip()
        if not email:
            saved = load_secrets()
            email = saved[0] if saved else ""
        if not email:
            print("No scan to report. Run py scan.py first.")
            return 1
        data_dir, report_dir = account_paths(email)
        if args.reset:
            reset_progress(data_dir)
        try:
            publish(email, data_dir, report_dir)
        except SystemExit as exc:
            print(exc)
            return 1
        return 0

    email, password = load_or_prompt()
    remember_account(email)
    data_dir, report_dir = account_paths(email)
    if args.reset:
        reset_progress(data_dir)
        print(f"Cleared saved progress for {email}.")

    client = GmailClient(email, password)
    store: Store | None = None
    try:
        try:
            client.connect()
        except imaplib.IMAP4.error as exc:
            print(LOGIN_HELP)
            print(f"Gmail said: {exc}")
            delete_secrets()
            print("Removed the saved app password so the next run can ask again.")
            return 1
        except OSError as exc:
            print(f"Could not reach imap.gmail.com. Check the network and run py scan.py again.\n{exc}")
            return 1

        print(f"Signed in as {email}.", flush=True)
        if args.check:
            return run_check(client)

        store = Store(data_dir / "mailbox.sqlite")
        scan_messages(
            client,
            store,
            email,
            batch_size=args.batch_size,
            body_bytes=args.body_bytes,
            status_path=data_dir / "status.txt",
        )
        store.close()
        store = None
        publish(email, data_dir, report_dir)
        return 0
    except KeyboardInterrupt:
        print("\nStopped. Run py scan.py again to continue. Nothing was deleted.", flush=True)
        return 130
    except ConnectionError as exc:
        print(str(exc), flush=True)
        return 1
    finally:
        if store is not None:
            store.close()
        client.close()
