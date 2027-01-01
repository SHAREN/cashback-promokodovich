#!/usr/bin/env python3
"""Authenticated manual editor for Cashback Промокодович; loopback only."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path

import planner

from flask import Flask, jsonify, make_response, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "hermes"))
import cashback_promokodovich as catalog  # noqa: E402

AUTH_PATH = Path(catalog.setting(
    "CASHBACK_AUTH_FILE",
    str(catalog.HOME / "cashback-promokodovich" / "web_edit_auth.json"),
))
PORT = int(catalog.setting("CASHBACK_API_PORT", "18817"))
COOKIE = "cashback_edit"
SESSION_AGE = 30 * 86400
ORIGIN = catalog.setting("CASHBACK_ORIGIN", "https://example.invalid")
MAX_BODY = 32 * 1024

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_BODY
_failures: dict[str, list[float]] = {}
_failure_lock = threading.Lock()

# One-time Telegram codes live in memory only; never save the code in SQLite or the repo.
_otp_lock = threading.Lock()
_otp_challenges: dict[str, dict] = {}
_otp_last_request: dict[str, float] = {}
_otp_ip_requests: dict[str, list[float]] = {}
OTP_TTL_SECONDS = 600
OTP_COOLDOWN_SECONDS = 120
OTP_MAX_REQUESTS_PER_HOUR = 4


def otp_digest(person: str, code: str) -> str:
    secret = auth_config()["signing_secret"]
    return hashlib.sha256(f"cashback-otp:{person}:{code}:{secret}".encode()).hexdigest()


def send_otp_telegram(person: str, code: str) -> None:
    """Use the existing Hermes Telegram transport, never the LLM or reminder queue."""
    helper_root = str(catalog.HELPER_ROOT)
    if helper_root not in sys.path:
        sys.path.insert(0, helper_root)
    from people_reminders import resolve_person, send_telegram

    labels = {key: (name, hermes_key) for key, name, hermes_key in catalog.SEED_PROFILES}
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


def create_auth_file(path: Path | None = None) -> dict[str, str]:
    """One-time setup. Never rotate existing credentials implicitly."""
    path = path or AUTH_PATH
    if path.exists():
        print("Auth file already exists; no codes rotated", file=sys.stderr)
        return {}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    codes = {profile: secrets.token_urlsafe(15) for profile, _, _ in catalog.SEED_PROFILES}
    payload = {
        "version": 1,
        "signing_secret": secrets.token_hex(32),
        "profiles": {
            name: {"salt": (salt := secrets.token_hex(16)),
                   "digest": hashlib.sha256((salt + code).encode()).hexdigest()}
            for name, code in codes.items()
        },
    }
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    return codes


def auth_config() -> dict:
    data = json.loads(AUTH_PATH.read_text(encoding="utf-8"))
    if not isinstance(data.get("profiles"), dict) or not data.get("signing_secret"):
        raise RuntimeError("Auth file has invalid schema")
    return data


def serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(auth_config()["signing_secret"], salt="cashback-edit-v1")


def person_from_cookie() -> str | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    try:
        data = serializer().loads(token, max_age=SESSION_AGE)
        person = data.get("person")
        if person in auth_config()["profiles"] and data.get("v") == 1:
            return person
    except (BadSignature, SignatureExpired, ValueError, TypeError):
        pass
    return None


def json_body() -> dict:
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ValueError("Ожидается JSON-объект")
    return value


def valid_month(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"20[2-9][0-9]-(0[1-9]|1[0-2])", value):
        raise ValueError("Месяц должен быть в формате YYYY-MM")
    return value


def limit_string(raw: object, field: str, maxlen: int) -> str:
    value = str(raw if raw is not None else "").strip()
    if len(value) > maxlen:
        raise ValueError(f"Поле «{field}» слишком длинное")
    return value


def normal_entries(items: object) -> list[dict]:
    if not isinstance(items, list) or len(items) > 40:
        raise ValueError("Допустимо до 40 категорий на банк")
    clean = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Некорректная категория")
        category = limit_string(item.get("category"), "Категория", 100)
        cashback = limit_string(item.get("cashback"), "Процент", 24)
        if not category or not cashback:
            raise ValueError("Категория и процент обязательны")
        match = re.fullmatch(r"([0-9]{1,3}(?:[.,][0-9]{1,2})?)\s*%?", cashback)
        if not match or float(match.group(1).replace(",", ".")) > 100:
            raise ValueError(f"Укажите процент от 0 до 100: {category}")
        cashback = f"{match.group(1).replace('.', ',')}%"
        key = catalog.norm(category)
        if key in seen:
            raise ValueError(f"Повторяется категория: {category}")
        seen.add(key)
        clean.append({
            "category": category,
            "cashback": cashback,
            "limit": limit_string(item.get("limit", item.get("limit_text")), "Лимит", 160),
            "conditions": limit_string(item.get("conditions"), "Условия", 250),
            "note": limit_string(item.get("note"), "Примечание", 250),
        })
    return clean


def connect():
    conn = catalog.connect(catalog.DEFAULT_DB)
    conn.execute("PRAGMA busy_timeout=5000")
    planner.ensure_schema(conn)
    return conn


@app.after_request
def response_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.before_request
def guard_requests():
    if request.method not in ("GET", "POST"):
        return jsonify(error="Недопустимый метод"), 405
    if request.method == "POST":
        if request.headers.get("Origin") != ORIGIN:
            return jsonify(error="Запрос отклонён: происхождение не подтверждено"), 403
        if request.headers.get("X-Cashback-Editor") != "1":
            return jsonify(error="Запрос отклонён"), 403
        if request.mimetype != "application/json":
            return jsonify(error="Требуется application/json"), 415


@app.errorhandler(ValueError)
def invalid(error):
    return jsonify(error=str(error)), 400


@app.errorhandler(413)
def too_large(error):
    return jsonify(error="Слишком большой запрос"), 413


@app.route("/cashback/api/health", methods=["GET"])
def health():
    return jsonify(ok=True)


@app.route("/cashback/api/month", methods=["GET"])
def month_data():
    period = valid_month(request.args.get("month", ""))
    with closing(connect()) as conn:
        return jsonify(catalog.web_payload(conn, period))


@app.route("/cashback/api/catalog", methods=["GET"])
def bank_catalog():
    with closing(connect()) as conn:
        return jsonify(banks=[{
            "name": b["name"], "slug": b["slug"], "reward_type": b["reward_type"]
        } for b in catalog.list_banks(conn) if b["active"]])


@app.route("/cashback/api/session", methods=["GET"])
def session_state():
    person = person_from_cookie()
    return jsonify(authenticated=bool(person), person=person)


@app.route("/cashback/api/request-code", methods=["POST"])
def request_telegram_code():
    data = json_body()
    person = data.get("person")
    if not isinstance(person, str) or person not in {key for key, _, _ in catalog.SEED_PROFILES}:
        raise ValueError("Выберите профиль")
    client = request.headers.get("X-Real-IP") or request.remote_addr or "unknown"
    now = time.monotonic()
    with _otp_lock:
        recent = [t for t in _otp_ip_requests.get(client, []) if now - t < 3600]
        _otp_ip_requests[client] = recent
        last_sent = _otp_last_request.get(person, 0)
        if now - last_sent < OTP_COOLDOWN_SECONDS or len(recent) >= OTP_MAX_REQUESTS_PER_HOUR:
            return jsonify(error="Код уже запрошен. Повторите попытку позже"), 429
        _otp_last_request[person] = now
        _otp_ip_requests[client].append(now)

    code = f"{secrets.randbelow(100_000_000):08d}"
    digest = otp_digest(person, code)
    try:
        send_otp_telegram(person, code)
    except Exception:
        with _otp_lock:
            if _otp_last_request.get(person) == now:
                _otp_last_request.pop(person, None)
            if now in _otp_ip_requests.get(client, []):
                _otp_ip_requests[client].remove(now)
        app.logger.warning("Hermes Telegram delivery failed for cashback editor profile %s", person)
        return jsonify(error="Не удалось отправить код в Telegram. Повторите позже"), 503

    with _otp_lock:
        _otp_challenges[person] = {"digest": digest, "expires": time.monotonic() + OTP_TTL_SECONDS}
    return jsonify(ok=True, message="Одноразовый код отправлен в личный Telegram выбранного профиля", expires_minutes=10)


@app.route("/cashback/api/login", methods=["POST"])
def login():
    data = json_body()
    person = data.get("person")
    code = data.get("code")
    if not isinstance(person, str) or person not in {key for key, _, _ in catalog.SEED_PROFILES}:
        raise ValueError("Выберите пользователя")
    if not isinstance(code, str) or len(code) > 128:
        raise ValueError("Неверный код")
    client = request.headers.get("X-Real-IP") or request.remote_addr or "unknown"
    rate_key = f"{client}:{person}"
    now = time.monotonic()
    with _failure_lock:
        attempts = [t for t in _failures.get(rate_key, []) if now - t < 900]
        _failures[rate_key] = attempts
        if len(attempts) >= 5:
            return jsonify(error="Слишком много попыток. Повторите через 15 минут"), 429
    profile_auth = auth_config()["profiles"][person]
    actual = hashlib.sha256((profile_auth["salt"] + code).encode()).hexdigest()
    valid = hmac.compare_digest(actual, profile_auth["digest"])
    if not valid:
        with _otp_lock:
            challenge = _otp_challenges.get(person)
            if challenge and challenge["expires"] > now and hmac.compare_digest(
                challenge["digest"], otp_digest(person, code)
            ):
                valid = True
                _otp_challenges.pop(person, None)  # One-time code is consumed atomically.
            elif challenge and challenge["expires"] <= now:
                _otp_challenges.pop(person, None)
    if not valid:
        with _failure_lock:
            _failures.setdefault(rate_key, []).append(now)
        return jsonify(error="Неверный или просроченный код"), 401
    with _failure_lock:
        _failures.pop(rate_key, None)
    token = serializer().dumps({"person": person, "v": 1})
    response = make_response(jsonify(ok=True, person=person))
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="Strict",
                        path="/cashback/api/", max_age=SESSION_AGE)
    return response


@app.route("/cashback/api/logout", methods=["POST"])
def logout():
    response = make_response(jsonify(ok=True))
    response.delete_cookie(COOKIE, path="/cashback/api/", secure=True, httponly=True,
                           samesite="Strict")
    return response


def require_person():
    person = person_from_cookie()
    if person is None:
        return None, (jsonify(error="Для сохранения войдите с кодом доступа"), 401)
    return person, None


@app.get("/cashback/api/editor-state")
def editor_state():
    person, error = require_person()
    if error:
        return error
    period = valid_month(request.args.get("month", ""))
    with closing(connect()) as conn:
        conn.execute("BEGIN")
        banks = []
        for b in conn.execute("""SELECT b.id,b.slug,b.name,COALESCE(p.reward_type,b.reward_type) AS unit
                FROM profile_banks p JOIN banks b ON b.id=p.bank_id
                WHERE p.person_key=? AND b.active=1""", (person,)):
            entries, complete, revision = planner.canon(conn, (person, b["id"], period))
            banks.append(dict(slug=b["slug"],name=b["name"],reward_type=b["unit"],entries=entries,
                              complete=complete,actual_revision=revision))
        return jsonify(banks=banks)


@app.errorhandler(planner.Conflict)
def changed(error):
    return jsonify(error=str(error)), 409


@app.route("/cashback/api/planner", methods=["GET", "POST"])
def category_planner():
    person, error = require_person()
    if error:
        return error
    data = json_body() if request.method == "POST" else request.args
    if data.get("profile", person) != person:
        return jsonify(error="Профиль входа изменился. Откройте план снова"), 409
    period = data.get("period", "")
    if not isinstance(period, str):
        raise ValueError("Укажите период")
    if "-W" in period:
        catalog.week_bounds(period)
        if not re.fullmatch(r"20[2-9][0-9]-W[0-9]{2}", period):
            raise ValueError("Неделя вне диапазона")
    else:
        valid_month(period)
    with closing(connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE" if request.method == "POST" else "BEGIN")
        banks = [b for b in catalog.profile_banks(conn, person)
                 if "-W" not in period or b["slug"] == "alfa"]
        if request.method == "GET":
            return jsonify(person=person, period=period,
                           banks=[planner.state(conn, catalog, person, b, period) for b in banks])
        bank = next((b for b in banks if b["slug"] == data.get("bank")), None)
        if bank is None:
            return jsonify(error="Банк недоступен для этого профиля и периода"), 403
        result = planner.write(conn, catalog, normal_entries, person, bank, period, data)
        conn.commit()
        if data.get("action") == "confirm":
            try:
                catalog.publish_web(conn)
            except OSError:
                return jsonify(bank=result, warning="Фактический выбор сохранён, но обновить офлайн-копию не удалось")
        return jsonify(bank=result)


@app.route("/cashback/api/save", methods=["POST"])
def save_bank():
    person, error = require_person()
    if error:
        return error
    data = json_body()
    period = valid_month(data.get("month"))
    bank_name = limit_string(data.get("bank_name"), "Банк", 100)
    bank_slug = limit_string(data.get("bank_slug"), "Идентификатор", 100)
    reward_type = data.get("reward_type", "rubles")
    if reward_type not in ("rubles", "points"):
        raise ValueError("Выберите рубли или баллы")
    entries = normal_entries(data.get("entries"))
    if not bank_slug and not bank_name:
        raise ValueError("Укажите банк")
    complete = data.get("complete") is True
    if not entries and complete:
        raise ValueError("Пустой набор нельзя отметить заполненным")
    with closing(connect()) as conn:
        if bank_slug:
            bank = catalog.resolve_bank(conn, bank_slug)
        else:
            # New bank may have the same name as an existing shared catalog entry.
            existing = None
            try:
                existing = catalog.resolve_bank(conn, bank_name)
            except ValueError:
                pass
            bank = existing or catalog.add_bank(conn, bank_name, [], reward_type, person)
        conn.execute("BEGIN IMMEDIATE")
        key = (person, bank["id"], period)
        _, _, revision = planner.canon(conn, key)
        if data.get("actual_revision", "new") != revision:
            raise planner.Conflict("Набор изменился. Откройте редактор заново")
        catalog.ensure_profile_bank(conn, person, bank["id"])
        for entry, raw in zip(entries, data["entries"]):
            if raw.get("reward_type") in ("points", "rubles"):
                entry["reward_type"] = raw["reward_type"]
        conn.execute(
            "UPDATE profile_banks SET reward_type=?,updated_at=? WHERE person_key=? AND bank_id=?",
            (reward_type, catalog.now_iso(), person, bank["id"]),
        )
        conn.execute("DELETE FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?", key)
        for entry in entries:
            planner.put_actual(conn, catalog, key, entry, "manual", "pwa-editor")
        catalog.set_month_complete(conn, *key, complete)
        conn.commit()
        catalog.publish_web(conn)
        return jsonify(ok=True, person=person, bank=bank["name"], month=period,
                       count=len(entries), complete=complete)


@app.route("/cashback/api/remove-bank", methods=["POST"])
def remove_profile_bank():
    """Hide a bank only for the authenticated profile; keep its history."""
    person, error = require_person()
    if error:
        return error
    data = json_body()
    if data.get("confirm") is not True:
        raise ValueError("Требуется подтверждение удаления")
    bank_slug = limit_string(data.get("bank_slug"), "Банк", 100)
    if not bank_slug:
        raise ValueError("Выберите банк")
    with closing(connect()) as conn:
        bank = catalog.resolve_bank(conn, bank_slug)
        member = conn.execute(
            "SELECT active FROM profile_banks WHERE person_key=? AND bank_id=?",
            (person, bank["id"]),
        ).fetchone()
        if not member or not member["active"]:
            return jsonify(error="Банк отсутствует в выбранном профиле"), 404
        conn.execute(
            "UPDATE profile_banks SET active=0,updated_at=? "
            "WHERE person_key=? AND bank_id=?",
            (catalog.now_iso(), person, bank["id"]),
        )
        conn.commit()
        catalog.publish_web(conn)
        return jsonify(ok=True, person=person, bank=bank["name"],
                       hidden=True, history_preserved=True)


@app.route("/cashback/api/copy", methods=["POST"])
def copy_bank():
    person, error = require_person()
    if error:
        return error
    data = json_body()
    source = valid_month(data.get("source_month"))
    target = valid_month(data.get("target_month"))
    if source == target:
        raise ValueError("Выберите другой месяц")
    bank_slug = limit_string(data.get("bank_slug"), "Банк", 100)
    if not bank_slug:
        raise ValueError("Выберите банк")
    with closing(connect()) as conn:
        bank = catalog.resolve_bank(conn, bank_slug)
        member = conn.execute(
            "SELECT 1 FROM profile_banks WHERE person_key=? AND bank_id=? AND active=1",
            (person, bank["id"]),
        ).fetchone()
        if not member:
            return jsonify(error="Банк не относится к вашему профилю"), 403
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            'SELECT category,cashback,limit_text AS "limit",conditions,note,source_ref FROM cashbacks '
            "WHERE person_key=? AND bank_id=? AND period=? ORDER BY id",
            (person, bank["id"], source),
        ).fetchall()
        if not rows:
            raise ValueError("В исходном месяце нет категорий")
        existing = conn.execute(
            "SELECT 1 FROM cashbacks WHERE person_key=? AND bank_id=? AND period=? LIMIT 1",
            (person, bank["id"], target),
        ).fetchone()
        if existing:
            return jsonify(error="В целевом месяце уже есть категории. Откройте банк для редактирования"), 409
        entries = [planner.read_actual(row) for row in rows]
        for entry in entries:
            planner.put_actual(conn, catalog, (person, bank["id"], target), entry, "import", f"copy:{source}")
        catalog.set_month_complete(conn, person, bank["id"], target, False)
        conn.commit()
        catalog.publish_web(conn)
        return jsonify(ok=True, bank=bank["name"], person=person, month=target,
                       count=len(entries), complete=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup-auth", action="store_true")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    if args.setup_auth:
        print(json.dumps(create_auth_file(), ensure_ascii=False))
        return
    if not AUTH_PATH.is_file():
        raise RuntimeError("Editor auth is not set up; run --setup-auth first")
    app.run(host="127.0.0.1", port=args.port, threaded=True, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
