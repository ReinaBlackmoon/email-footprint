from __future__ import annotations

import re
import unicodedata

FREEMAIL = {
    "gmail.com",
    "googlemail.com",
    "hotmail.com",
    "hotmail.gr",
    "outlook.com",
    "outlook.gr",
    "live.com",
    "msn.com",
    "windowslive.com",
    "yahoo.com",
    "yahoo.gr",
    "yahoo.co.uk",
    "ymail.com",
    "icloud.com",
    "me.com",
    "mac.com",
    "proton.me",
    "protonmail.com",
    "pm.me",
    "aol.com",
    "gmx.com",
    "gmx.net",
    "mail.com",
    "zoho.com",
    "yandex.com",
    "yandex.ru",
    "mail.ru",
    "qq.com",
    "163.com",
    "fastmail.com",
    "hey.com",
    "tutanota.com",
    "tuta.com",
    "mailbox.org",
    "posteo.de",
    "inbox.lv",
    "abv.bg",
    "otenet.gr",
    "hol.gr",
    "forthnet.gr",
}

ESP_DOMAINS = {
    "mailchimp.com",
    "list-manage.com",
    "campaign-archive.com",
    "mandrillapp.com",
    "sendgrid.net",
    "sendgrid.com",
    "amazonses.com",
    "sparkpostmail.com",
    "sparkpost.com",
    "mailgun.org",
    "mailgun.com",
    "mailgun.net",
    "constantcontact.com",
    "klaviyo.com",
    "sendinblue.com",
    "brevo.com",
    "createsend.com",
    "cmail.ctsend.com",
    "exacttarget.com",
    "sailthru.com",
    "marketo.com",
    "mktomail.com",
    "eloqua.com",
    "hubspot.com",
    "hubspotemail.net",
    "hs-send.com",
    "mcsv.net",
    "mcdlv.net",
    "rsgsv.net",
    "eu.sparkpost.com",
}

TRACKERS = ESP_DOMAINS | {
    "doubleclick.net",
    "googleadservices.com",
    "googlesyndication.com",
    "google-analytics.com",
    "gstatic.com",
    "googleusercontent.com",
    "gvt1.com",
    "schema.org",
    "w3.org",
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "goo.gl",
    "ow.ly",
    "mailchi.mp",
}

MULTIPART_SUFFIXES = {
    "co.uk",
    "org.uk",
    "ac.uk",
    "gov.uk",
    "com.au",
    "net.au",
    "org.au",
    "co.jp",
    "co.kr",
    "co.nz",
    "co.za",
    "com.br",
    "com.mx",
    "com.tr",
    "com.ar",
    "com.gr",
    "gov.gr",
    "com.cy",
    "com.sg",
    "co.in",
    "com.cn",
    "com.hk",
    "com.tw",
    "co.il",
    "com.ua",
    "com.pl",
}

_ROLE_LOCALS = {
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "notifications",
    "notification",
    "newsletter",
    "news",
    "billing",
    "invoice",
    "invoices",
    "receipts",
    "receipt",
    "support",
    "info",
    "hello",
    "team",
    "account",
    "accounts",
    "security",
    "alerts",
    "alert",
    "updates",
    "update",
    "mail",
    "email",
    "contact",
    "service",
    "services",
    "orders",
    "order",
    "payments",
    "payment",
    "mailer-daemon",
    "postmaster",
}
_ROLE_COMPACT = {item.replace(".", "").replace("_", "").replace("-", "") for item in _ROLE_LOCALS}

_CMAIL = re.compile(r"cmail\d+\.com$")
_VIA = re.compile(r"\s+via\s+.+$", re.IGNORECASE)


def fold(text: str) -> str:
    lowered = (text or "").casefold().replace("ς", "σ")
    decomposed = unicodedata.normalize("NFD", lowered)
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def norm_addr(address: str) -> str:
    return (address or "").strip().lower()


def is_self(address: str, user: str) -> bool:
    address = norm_addr(address)
    user = norm_addr(user)
    if "@" not in address or "@" not in user:
        return False
    if address == user:
        return True
    local, domain = address.split("@", 1)
    user_local, user_domain = user.split("@", 1)
    if domain in {"gmail.com", "googlemail.com"} and user_domain in {"gmail.com", "googlemail.com"}:
        return _gmail_local(local) == _gmail_local(user_local)
    return False


def _gmail_local(local: str) -> str:
    return local.split("+", 1)[0].replace(".", "")


def registrable_domain(host: str) -> str:
    host = (host or "").lower().strip().rstrip(".")
    if host.startswith("www.") and host.count(".") >= 2:
        host = host[4:]
    if ":" in host:
        host = host.split(":", 1)[0]
    parts = [part for part in host.split(".") if part]
    if len(parts) < 2:
        return ".".join(parts)
    last_two = ".".join(parts[-2:])
    if len(parts) >= 3 and last_two in MULTIPART_SUFFIXES:
        return ".".join(parts[-3:])
    return last_two


def is_esp(domain: str) -> bool:
    domain = (domain or "").lower()
    if not domain:
        return False
    if domain in ESP_DOMAINS or _CMAIL.fullmatch(domain):
        return True
    return any(domain.endswith("." + esp) for esp in ESP_DOMAINS)


def usable_org_domain(domain: str) -> bool:
    domain = (domain or "").lower()
    if "." not in domain:
        return False
    if domain in FREEMAIL or domain in TRACKERS or is_esp(domain):
        return False
    return True


def is_role_address(address: str) -> bool:
    local = norm_addr(address).split("@", 1)[0]
    base = local.split("+", 1)[0]
    compact = base.replace(".", "").replace("_", "").replace("-", "")
    if base in _ROLE_LOCALS or compact in _ROLE_COMPACT:
        return True
    return compact.startswith("noreply") or compact.startswith("donotreply")


def clean_display(name: str) -> str:
    cleaned = re.sub(r"\s+", " ", name or "").strip().strip('"').strip("'").strip()
    cleaned = _VIA.sub("", cleaned).strip()
    return cleaned


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")
    return slug[:80]


def classify_alias(address: str, user: str, source: str, hits: int) -> str | None:
    if is_self(address, user):
        if norm_addr(address) != norm_addr(user):
            return "gmail-alias"
        return None
    if source in {"delivered-to", "original-to"} and hits >= 1:
        return "other-mailbox"
    if source == "to" and hits >= 2:
        return "possible-other-email"
    return None
