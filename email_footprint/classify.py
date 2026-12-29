from __future__ import annotations

import re
from dataclasses import dataclass

from email_footprint.identity import fold

_ACCOUNT_ANY = (
    r"verify your e-?mail",
    r"confirm your e-?mail",
    r"confirm your account",
    r"activate your (?:account|e-?mail)",
    r"verify your account",
    r"thanks for signing up",
    r"thank you for signing up",
    r"thanks for registering",
    r"thank you for registering",
    r"thanks for joining",
    r"thank you for joining",
    r"thanks for creating",
    r"your account has been created",
    r"account (?:has been )?created",
    r"registration (?:is )?complete",
    r"complete your registration",
    r"registration confirmation",
    r"account confirmation",
    r"e-?mail (?:address )?verification",
    r"ευχαριστουμε για την εγγραφη",
    r"επιβεβαιωστε",
    r"επιβεβαιωση (?:email|e-mail|λογαριασμου)",
    r"ο λογαριασμος σας δημιουργηθηκε",
)
_ACCOUNT_SUBJECT = (
    r"\bwelcome to\b",
    r"\bwelcome aboard\b",
    r"\bκαλως ηρθατε\b",
    r"\bκαλως ηρθες\b",
)
_LOGIN_ANY = (
    r"reset your password",
    r"\bpassword reset\b",
    r"forgot your password",
    r"password (?:was |has been )?changed",
    r"new sign-?in",
    r"new login",
    r"signed in from",
    r"new device sign",
    r"security alert",
    r"suspicious login",
    r"unusual login",
    r"unusual sign-?in",
    r"verification code",
    r"security code",
    r"authentication code",
    r"one[- ]time password",
    r"one[- ]time passcode",
    r"two[- ]factor",
    r"\b2fa\b",
    r"επαναφορα κωδικου",
    r"κωδικος επαληθευσης",
    r"νεα συνδεση",
    r"ειδοποιηση ασφαλειας",
)
_LOGIN_SUBJECT = (
    r"\byour password\b",
    r"\bnew device\b",
)
_BILLING_ANY = (
    r"order confirmation",
    r"payment received",
    r"payment confirmation",
    r"your receipt",
    r"tax invoice",
    r"subscription renewed",
    r"επιβεβαιωση παραγγελιας",
)
_BILLING_SUBJECT = (
    r"\binvoice\b",
    r"\breceipt\b",
    r"\byour order\b",
    r"\border number\b",
    r"\byour statement\b",
    r"αποδειξη",
    r"τιμολογιο",
    r"παραγγελια",
)
_APPLICATION_ANY = (
    r"thank you for applying",
    r"thanks for applying",
    r"thanks for your application",
    r"thank you for your application",
    r"we received your application",
    r"application received",
    r"your application to",
    r"your job application",
    r"application has been submitted",
    r"η αιτηση σας",
    r"ευχαριστουμε για την αιτηση",
)
_APPLICATION_SENT = (
    r"\bapplication\b",
    r"curriculum vitae",
    r"\bmy cv\b",
    r"\bαιτηση\b",
)
_SUBSCRIPTION_ANY = (
    r"\bunsubscribe\b",
    r"e-?mail preferences",
    r"manage your preferences",
    r"manage preferences",
    r"you are subscribed",
    r"you(?:'| a)?re subscribed",
    r"you have been subscribed",
    r"subscription confirmed",
    r"\bnewsletter\b",
    r"απεγγραφη",
)


def _compile(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    # Fold Greek accents and final sigma so patterns match the folded message text.
    return tuple(re.compile(fold(pattern), re.IGNORECASE) for pattern in patterns)


ACCOUNT_ANY = _compile(_ACCOUNT_ANY)
ACCOUNT_SUBJECT = _compile(_ACCOUNT_SUBJECT)
LOGIN_ANY = _compile(_LOGIN_ANY)
LOGIN_SUBJECT = _compile(_LOGIN_SUBJECT)
BILLING_ANY = _compile(_BILLING_ANY)
BILLING_SUBJECT = _compile(_BILLING_SUBJECT)
APPLICATION_ANY = _compile(_APPLICATION_ANY)
APPLICATION_SENT = _compile(_APPLICATION_SENT)
SUBSCRIPTION_ANY = _compile(_SUBSCRIPTION_ANY)

_CONFIDENCE = (
    ("high", ("account", "login")),
    ("medium", ("billing", "application")),
    ("low", ("subscription",)),
)


@dataclass(frozen=True)
class Classification:
    categories: frozenset[str]
    confidence: str

    @property
    def label(self) -> str:
        return " ".join(sorted(self.categories))


def _hits(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def classify_text(
    subject: str,
    body: str,
    *,
    has_unsub: bool,
    has_list_id: bool,
    direction: str,
) -> Classification:
    subject_folded = fold(subject or "")
    body_folded = fold(body or "")
    blob = subject_folded + "\n" + body_folded
    categories: set[str] = set()
    if _hits(ACCOUNT_ANY, blob) or _hits(ACCOUNT_SUBJECT, subject_folded):
        categories.add("account")
    if _hits(LOGIN_ANY, blob) or _hits(LOGIN_SUBJECT, subject_folded):
        categories.add("login")
    if _hits(BILLING_ANY, blob) or _hits(BILLING_SUBJECT, subject_folded):
        categories.add("billing")
    if _hits(APPLICATION_ANY, blob) or (direction == "sent" and _hits(APPLICATION_SENT, subject_folded)):
        categories.add("application")
    if has_unsub or has_list_id or _hits(SUBSCRIPTION_ANY, blob):
        categories.add("subscription")
    confidence = "none"
    for name, members in _CONFIDENCE:
        if categories.intersection(members):
            confidence = name
            break
    return Classification(frozenset(categories), confidence)
