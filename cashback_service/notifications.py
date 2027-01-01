"""Optional Hermes transport adapter. Never imported by the MCP server."""

from pathlib import Path
import sys
import subprocess
from . import catalog


def send_otp_telegram(person: str, code: str) -> None:
    """Use the existing Hermes Telegram transport, never the LLM or reminder queue."""
    helper_root = str(
        Path(catalog.setting("CASHBACK_HELPER_ROOT", str(catalog.HOME / "helpers")))
    )
    if helper_root not in sys.path:
        sys.path.insert(0, helper_root)
    from people_reminders import resolve_person, send_telegram

    labels = {
        key: (name, hermes_key) for key, name, hermes_key in catalog.SEED_PROFILES
    }
    if person not in labels:
        raise ValueError("Профиль не найден")
    name, expected_hermes_key = labels[person]
    resolved, recipient = resolve_person(name)
    if resolved != expected_hermes_key:
        raise RuntimeError("Telegram-получатель не соответствует профилю")
    target = recipient.get("telegram_target")
    if not target or not str(target).startswith("telegram:"):
        raise RuntimeError("У профиля не настроен Telegram")
    message = (
        "Код входа в «Кэшбэк Промокодович»\n"
        f"{code}\n\n"
        "Одноразовый код для редактирования. Действует 10 минут. "
        "Никому не пересылайте. Если не запрашивали код — проигнорируйте сообщение."
    )
    send_telegram(str(target), message)


def send_missing_reminder(
    helper_root: Path, name: str, message: str, dedupe_key: str
) -> None:
    """Default scheduler delivery adapter; never registers a second queue."""
    proc = subprocess.run(
        [
            "python3",
            str(helper_root / "people_reminders.py"),
            "send",
            name,
            message,
            "--dedupe-key",
            dedupe_key,
            "--sender-label",
            "Cashback Промокодович",
        ],
        text=True,
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        combined = f"{proc.stdout}\n{proc.stderr}"
        # people_reminders reports a dedupe hit as sent=0 with exit 1/2.
        # That still means today's reminder was already delivered earlier.
        if not ('"sent": 0' in combined and '"errors": []' in combined):
            raise RuntimeError(
                f"Не удалось отправить ежедневное напоминание: {proc.stderr.strip() or proc.stdout.strip()}"
            )
