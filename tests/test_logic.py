from __future__ import annotations

import base64
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from email_footprint.analyze import analyze
from email_footprint.fetchparse import parse_fetch, unread_value
from email_footprint.identity import fold, is_self, registrable_domain
from email_footprint.mailboxes import choose_mailboxes, decode_mutf7, parse_list_response, quote_mailbox
from email_footprint.models import MessageRow
from email_footprint.redact import redact
from email_footprint.report import build_catalog, write_report
from email_footprint.store import Store


def _encode_mutf7(text: str) -> str:
    out: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if not buf:
            return
        raw = "".join(buf).encode("utf-16-be")
        encoded = base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")
        out.append("&" + encoded + "-")
        buf.clear()

    for char in text:
        if char == "&":
            flush()
            out.append("&-")
        elif 0x20 <= ord(char) <= 0x7E:
            flush()
            out.append(char)
        else:
            buf.append(char)
    flush()
    return "".join(out)


def _header(**fields: str) -> bytes:
    lines = [f"{name}: {value}" for name, value in fields.items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")


def _row(**kwargs) -> MessageRow:
    timestamp = int(datetime(2016, 3, 1, 12, tzinfo=timezone.utc).timestamp())
    base = dict(
        mailbox="[Gmail]/All Mail",
        mailbox_role="all",
        uid=1,
        message_id="m-1",
        ts=timestamp,
        unread=0,
        direction="received",
        subject="Hello",
        from_addr="a@example.com",
        from_name="Example",
        party_key="dom:example.com",
        brand="Example",
        domain="example.com",
        email="a@example.com",
        categories="",
        confidence="none",
        has_unsub=0,
        skipped="",
    )
    base.update(kwargs)
    return MessageRow(**base)


class IdentityTests(unittest.TestCase):
    def test_domains(self):
        self.assertEqual(registrable_domain("mailer.netflix.com"), "netflix.com")
        self.assertEqual(registrable_domain("foo.com.gr"), "foo.com.gr")
        self.assertEqual(registrable_domain("a.b.co.uk"), "b.co.uk")
        self.assertEqual(registrable_domain("www.netflix.com"), "netflix.com")

    def test_gmail_dots_and_plus_are_the_same_account(self):
        self.assertTrue(is_self("anton.385@gmail.com", "anton385@gmail.com"))
        self.assertTrue(is_self("anton385+shop@googlemail.com", "anton385@gmail.com"))
        self.assertFalse(is_self("other@gmail.com", "anton385@gmail.com"))

    def test_greek_fold_drops_accents_and_final_sigma(self):
        self.assertEqual(fold("Καλώς ήρθατε"), fold("καλώς ήρθατε"))
        self.assertNotIn("ς", fold("Καλώς"))
        self.assertIn("ηρθατε", fold("Καλώς ήρθατε"))


class RedactTests(unittest.TestCase):
    def test_codes_and_links_are_removed(self):
        cleaned = redact("Your verification code is 123456 https://example.com/reset?t=abc")
        self.assertNotIn("123456", cleaned)
        self.assertNotIn("http", cleaned)
        self.assertIn("[redacted]", cleaned)
        self.assertIn("[link]", cleaned)

    def test_password_reset_subject_stays_readable(self):
        self.assertEqual(redact("Password reset"), "Password reset")


class MailboxTests(unittest.TestCase):
    def test_special_use_flags_and_quoting(self):
        lines = [
            br'(\HasNoChildren \All) "/" "[Gmail]/All Mail"',
            br'(\HasNoChildren \Junk) "/" "[Gmail]/Spam"',
            br'(\HasNoChildren \Trash) "/" "[Gmail]/Trash"',
            br'(\HasChildren \Noselect) "/" "[Gmail]"',
        ]
        chosen = choose_mailboxes(parse_list_response(lines))
        self.assertEqual([item.role for item in chosen], ["all", "junk", "trash"])
        self.assertEqual(chosen[0].name, "[Gmail]/All Mail")
        self.assertEqual(quote_mailbox(chosen[0].name), '"[Gmail]/All Mail"')

    def test_modified_utf7_roundtrip(self):
        for name in ("Εισερχόμενα", "All Mail", "a&b", "café"):
            self.assertEqual(decode_mutf7(_encode_mutf7(name)), name)


class FetchTests(unittest.TestCase):
    def test_parser_keeps_read_and_unread_flags(self):
        data = [
            (
                b'1 (UID 10 FLAGS (\\Seen) BODY[HEADER.FIELDS (FROM)] {24}',
                b"From: A <a@netflix.com>\r\n\r\n",
            ),
            (b" BODY[TEXT]<0> {5}", b"Hello"),
            b")",
            (
                b"2 (UID 11 FLAGS () BODY[HEADER.FIELDS (FROM)] {16}",
                b"From: b@x.com\r\n\r\n",
            ),
            (b" BODY[TEXT]<0> {2}", b"Yo"),
            b")",
        ]
        parsed = parse_fetch(data)
        self.assertEqual(parsed[10]["body"], b"Hello")
        self.assertEqual(unread_value(parsed[10]), 0)
        self.assertEqual(parsed[11]["header"], b"From: b@x.com\r\n\r\n")
        self.assertEqual(unread_value(parsed[11]), 1)


class AnalyzeTests(unittest.TestCase):
    def test_welcome_mail_is_a_netflix_account(self):
        header = _header(
            **{
                "From": "Netflix <noreply@mailer.netflix.com>",
                "To": "user@gmail.com",
                "Subject": "Welcome to Netflix",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<abc@netflix.com>",
                "List-Unsubscribe": "<mailto:unsub@netflix.com>",
            }
        )
        body = b"<html><body><p>Thanks for signing up. Your account is ready.</p></body></html>"
        result = analyze(header, body, "user@gmail.com")
        self.assertEqual(result.domain, "netflix.com")
        self.assertEqual(result.brand, "Netflix")
        self.assertIn("account", result.categories.split())
        self.assertEqual(result.confidence, "high")
        self.assertEqual(result.skipped, "")
        self.assertEqual(result.direction, "received")

    def test_greek_welcome_and_encoded_subject(self):
        encoded = base64.b64encode("Καλώς ήρθατε".encode()).decode()
        header = _header(
            **{
                "From": "Υπηρεσία <hello@example.gr>",
                "To": "user@gmail.com",
                "Subject": f"=?utf-8?b?{encoded}?=",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<g@example.gr>",
            }
        )
        result = analyze(header, b"", "user@gmail.com")
        self.assertIn("account", result.categories.split())
        self.assertEqual(result.domain, "example.gr")
        self.assertIn("Καλώς", result.subject)

    def test_password_reset_is_login_evidence_without_losing_the_subject(self):
        header = _header(
            **{
                "From": "Steam <support@steampowered.com>",
                "To": "user@gmail.com",
                "Subject": "Your verification code is 123456",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<s@steampowered.com>",
            }
        )
        result = analyze(header, b"password reset", "user@gmail.com")
        self.assertEqual(result.domain, "steampowered.com")
        self.assertIn("login", result.categories.split())
        self.assertNotIn("123456", result.subject)
        self.assertIn("[redacted]", result.subject)

    def test_newsletter_stays_a_subscription(self):
        header = _header(
            **{
                "From": "News <news@lists.example.com>",
                "To": "user@gmail.com",
                "Subject": "Monday brief",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<n@example.com>",
                "List-Unsubscribe": "<mailto:unsub@example.com>",
            }
        )
        result = analyze(header, "Unsubscribe any time".encode(), "user@gmail.com")
        self.assertEqual(result.categories.split(), ["subscription"])
        self.assertEqual(result.confidence, "low")
        self.assertEqual(result.domain, "example.com")

    def test_mailchimp_order_uses_the_real_shop_domain(self):
        header = _header(
            **{
                "From": '"Cool Shop via Mailchimp" <bounce@mail.mailchimp.com>',
                "Reply-To": "Cool Shop <hello@coolshop.com>",
                "To": "user@gmail.com",
                "Subject": "Your order",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<o@mailchimp.com>",
                "List-ID": "Cool Shop <shop.coolshop.com>",
            }
        )
        result = analyze(header, b"Thanks for your order", "user@gmail.com")
        self.assertEqual(result.domain, "coolshop.com")
        self.assertEqual(result.party_key, "dom:coolshop.com")
        self.assertEqual(result.brand, "Cool Shop")
        self.assertIn("billing", result.categories.split())

    def test_sent_application_is_tracked_from_the_recipient(self):
        header = _header(
            **{
                "From": "User <anton.385@gmail.com>",
                "To": "Jobs <jobs@example.com>",
                "Subject": "Application for the analyst role",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<me@gmail.com>",
            }
        )
        result = analyze(header, b"Please consider my application.", "anton385@gmail.com")
        self.assertEqual(result.direction, "sent")
        self.assertEqual(result.domain, "example.com")
        self.assertIn("application", result.categories.split())

    def test_a_person_is_not_an_organization(self):
        header = _header(
            **{
                "From": "Maria <maria@gmail.com>",
                "To": "user@gmail.com",
                "Subject": "Lunch tomorrow",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<lunch@gmail.com>",
            }
        )
        result = analyze(header, b"Are you free?", "user@gmail.com")
        self.assertEqual(result.party_key, "addr:maria@gmail.com")
        self.assertEqual(result.categories, "")
        self.assertEqual(result.confidence, "none")

    def test_note_to_self_is_skipped(self):
        header = _header(
            **{
                "From": "User <user@gmail.com>",
                "To": "user+notes@gmail.com",
                "Subject": "Remember this",
                "Date": "Tue, 01 Mar 2016 12:00:00 +0000",
                "Message-ID": "<self@gmail.com>",
            }
        )
        result = analyze(header, b"note", "user@gmail.com")
        self.assertEqual(result.skipped, "self")


class ReportTests(unittest.TestCase):
    def test_catalog_groups_evidence_and_drops_duplicate_messages(self):
        welcome = _row(
            uid=1,
            message_id="same",
            party_key="dom:netflix.com",
            brand="Netflix",
            domain="netflix.com",
            email="noreply@netflix.com",
            categories="account subscription",
            confidence="high",
            subject="Welcome to Netflix",
            has_unsub=1,
        )
        duplicate = _row(
            uid=9,
            mailbox_role="junk",
            message_id="same",
            party_key="dom:netflix.com",
            brand="Netflix",
            domain="netflix.com",
            email="noreply@netflix.com",
            categories="subscription",
            confidence="low",
            subject="A copy in spam",
        )
        friend = _row(
            uid=2,
            message_id="friend",
            party_key="addr:maria@gmail.com",
            brand="Maria",
            domain="gmail.com",
            email="maria@gmail.com",
            subject="Lunch",
        )
        catalog = build_catalog([duplicate, welcome, friend])
        accounts = catalog.sections["accounts"]
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].brand, "Netflix")
        self.assertEqual(accounts[0].messages, 1)
        self.assertEqual(accounts[0].samples[0][1], "Welcome to Netflix")
        self.assertEqual(len(catalog.sections["personal"]), 1)
        self.assertEqual(catalog.stats["listed"], 2)

    def test_report_file_lists_the_account(self):
        catalog = build_catalog(
            [
                _row(
                    party_key="dom:netflix.com",
                    brand="Netflix",
                    domain="netflix.com",
                    email="noreply@netflix.com",
                    categories="account",
                    confidence="high",
                    subject="Welcome to Netflix",
                )
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = write_report(catalog, [], "user@gmail.com", Path(tmp), Path("templates/deletion-request.txt"))
            text = path.read_text(encoding="utf-8")
        self.assertIn("Netflix", text)
        self.assertIn("Close this account", text)
        self.assertIn("Welcome to Netflix", text)
        self.assertIn("2016-03-01", text)


class StoreTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "mailbox.sqlite")
            store.save_batch(
                [
                    {
                        "mailbox": "[Gmail]/All Mail",
                        "mailbox_role": "all",
                        "uid": 4,
                        "message_id": "abc",
                        "ts": 1456833600,
                        "unread": 1,
                        "direction": "received",
                        "subject": "Welcome",
                        "from_addr": "noreply@netflix.com",
                        "from_name": "Netflix",
                        "party_key": "dom:netflix.com",
                        "brand": "Netflix",
                        "domain": "netflix.com",
                        "email": "noreply@netflix.com",
                        "categories": "account",
                        "confidence": "high",
                        "has_unsub": 1,
                        "skipped": "",
                        "aliases": [("user+shop@gmail.com", "delivered-to")],
                    }
                ]
            )
            self.assertEqual(store.finished_uids("[Gmail]/All Mail"), {4})
            loaded = store.load_messages()
            addresses = store.load_addresses()
            store.close()
        self.assertEqual(loaded[0].brand, "Netflix")
        self.assertEqual(loaded[0].unread, 1)
        self.assertEqual(addresses, [("user+shop@gmail.com", "delivered-to", 1)])


if __name__ == "__main__":
    unittest.main()
