from __future__ import annotations

import getpass
import json
import os
import sys
from pathlib import Path


def secrets_path() -> Path:
    return Path.home() / ".email-footprint" / "secrets.json"


def load_secrets() -> tuple[str, str] | None:
    path = secrets_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(
            f"Could not read {path}. Delete it and run py scan.py again.\n{exc}"
        ) from exc
    email = str(data.get("email") or "").strip()
    password = str(data.get("app_password") or "").replace(" ", "").strip()
    if "@" not in email or not password:
        raise SystemExit(f"The saved login in {path} is incomplete. Delete it and run py scan.py again.")
    return email, password


def save_secrets(email: str, app_password: str) -> None:
    path = secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"email": email.strip(), "app_password": app_password.replace(" ", "").strip()}),
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def delete_secrets() -> bool:
    path = secrets_path()
    if not path.exists():
        return False
    path.unlink()
    return True


def prompt_secrets() -> tuple[str, str]:
    if not sys.stdin.isatty():
        raise SystemExit(
            "No saved Gmail login. Open a terminal in this folder and run: py scan.py\n"
            "Type the app password there when asked. Do not paste it into chat."
        )
    print("Gmail address to read:")
    email = input("> ").strip()
    if "@" not in email:
        raise SystemExit("That does not look like an email address.")
    password = getpass.getpass("App password (hidden, not your normal Gmail password): ")
    password = password.replace(" ", "").strip()
    if not password:
        raise SystemExit("No app password entered.")
    save_secrets(email, password)
    print(f"Saved the app password in {secrets_path()} so a stopped scan can continue.")
    print("Delete that file, or run py scan.py --forget-login, when you are finished.")
    return email, password


def load_or_prompt() -> tuple[str, str]:
    saved = load_secrets()
    if saved is not None:
        print(f"Using the saved login for {saved[0]}.")
        return saved
    return prompt_secrets()
