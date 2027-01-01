#!/usr/bin/env python3
"""Backward-compatible Hermes CLI and the sole scheduled reminder adapter."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

# Permit the documented in-repository legacy invocation as well as an installed package.
if (Path(__file__).resolve().parents[1] / "cashback_service").is_dir():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cashback_service.notifications import send_missing_reminder
# Also re-export the historical Python interface.
from cashback_service.catalog import (  # noqa: E402
    CONFIG_KEYS,
    DEFAULT_DB,
    DEFAULT_PERSON_KEY,
    HOME,
    RUNTIME_CONFIG,
    SEED_BANKS,
    SEED_PROFILES,
    STATE_DIR,
    TZ,
    WEB_DATA_PATH,
    add_bank,
    add_period_arguments,
    add_week_choice,
    connect,
    ensure_profile_bank,
    extract_json_array,
    format_summary,
    init_db,
    list_banks,
    load_runtime_config,
    migrate_person_scope,
    month_is_complete,
    norm,
    now_iso,
    period_label,
    profile_banks,
    publish_web,
    replace_month,
    replace_week,
    require_alfa_week,
    resolve_bank,
    resolve_profile,
    ru_month,
    ru_month_genitive,
    selected_period,
    set_bank_active,
    set_bank_reward_type,
    set_month_complete,
    setting,
    slugify,
    summary_json,
    table_columns,
    upsert_cashback,
    valid_month,
    web_payload,
    week_bounds,
    week_period,
    weekly_entries_for_month,
    weekly_missing,
)

HELPER_ROOT = Path(setting("CASHBACK_HELPER_ROOT", str(HOME / "helpers")))
LIFE_ASSISTANT = HELPER_ROOT / "life_assistant.py"
LIFE_CONTEXT = HELPER_ROOT / "life_context.py"
PEOPLE_REMINDERS = HELPER_ROOT / "people_reminders.py"


def board_has_title(title: str) -> str | None:
    proc = subprocess.run(
        ["hermes", "kanban", "--board", "life", "list", "--json"],
        text=True,
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    start = raw.find("[")
    if start < 0:
        return None
    try:
        cards = json.loads(raw[start:])
    except json.JSONDecodeError:
        return None
    for card in cards:
        if str(card.get("title", "")).strip() == title and card.get("status") != "done":
            return str(card.get("id", ""))
    return None


def board_cards() -> dict[str, dict[str, Any]]:
    proc = subprocess.run(
        ["hermes", "kanban", "--board", "life", "list", "--json"],
        text=True,
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Не удалось прочитать Kanban life: {proc.stderr.strip() or proc.stdout.strip()}")
    raw = proc.stdout.strip()
    start = raw.find("[")
    if start < 0:
        raise RuntimeError("Kanban life вернул неожиданный ответ")
    cards = json.loads(raw[start:])
    return {str(card.get("id")): card for card in cards if card.get("id")}


def create_bank_task(
    conn: sqlite3.Connection,
    profile: sqlite3.Row,
    bank: sqlite3.Row,
    period: str,
    cards: dict[str, dict[str, Any]],
) -> str:
    person_key = profile["person_key"]
    existing = conn.execute(
        "SELECT * FROM bank_month_tasks WHERE person_key=? AND bank_id=? AND period=?",
        (person_key, bank["id"], period),
    ).fetchone()
    if existing and existing["task_ref"]:
        card = cards.get(existing["task_ref"])
        if card and card.get("status") not in {"done", "archived"}:
            return existing["task_ref"]

    owner_prefix = "" if person_key == DEFAULT_PERSON_KEY else f"{profile['name']}: "
    title = f"Заполнить кэшбэки {owner_prefix}{bank['name']} — {ru_month(period)}"
    body = (
        f"Cashback Промокодович: профиль {profile['name']}; для {bank['name']} нужно полностью заполнить "
        f"категории/предложения кэшбэка на {ru_month(period)}. "
        "Можно прислать скриншоты из приложения банка или написать данные текстом. "
        "Задача остаётся активной, пока полный набор за месяц не сохранён в базе; частичные данные задачу не закрывают."
    )
    suffix = ""
    if existing and existing["task_ref"] and cards.get(existing["task_ref"], {}).get("status") in {"done", "archived"}:
        suffix = f":retry:{datetime.now(TZ).strftime('%Y%m%d')}"
    key = f"cashback-promokodovich:{person_key}:{period}:{bank['slug']}{suffix}"
    proc = subprocess.run(
        [
            "hermes", "kanban", "--board", "life", "create", title,
            "--body", body,
            "--priority", "3",
            "--idempotency-key", key,
            "--created-by", "cashback-promokodovich",
            "--json",
        ],
        text=True,
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Не удалось создать задачу {bank['name']}: {proc.stderr.strip() or proc.stdout.strip()}")
    raw = (proc.stdout or "").strip()
    match = re.search(r'"id"\s*:\s*"(t_[0-9a-fA-F]+)"', raw) or re.search(r"t_[0-9a-fA-F]+", raw)
    if not match:
        raise RuntimeError(f"Не удалось определить ID задачи {bank['name']}")
    task_ref = match.group(1) if match.lastindex else match.group(0)

    for cmd in (
        ["python3", str(LIFE_CONTEXT), "location", task_ref, "anywhere"],
        ["python3", str(LIFE_CONTEXT), "lane", task_ref, "today"],
    ):
        helper = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        if helper.returncode != 0:
            raise RuntimeError(f"Задача {task_ref} создана, но не удалось классифицировать её: {helper.stderr.strip() or helper.stdout.strip()}")

    ts = now_iso()
    conn.execute(
        """
        INSERT INTO bank_month_tasks(person_key,bank_id,period,task_ref,task_title,status,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(person_key,bank_id,period) DO UPDATE SET
          task_ref=excluded.task_ref,
          task_title=excluded.task_title,
          status='active',
          updated_at=excluded.updated_at
        """,
        (person_key, bank["id"], period, task_ref, title, "active", ts, ts),
    )
    conn.commit()
    return task_ref


def complete_bank_task(
    conn: sqlite3.Connection,
    profile: sqlite3.Row,
    bank: sqlite3.Row,
    period: str,
    cards: dict[str, dict[str, Any]],
) -> str | None:
    person_key = profile["person_key"]
    row = conn.execute(
        "SELECT * FROM bank_month_tasks WHERE person_key=? AND bank_id=? AND period=?",
        (person_key, bank["id"], period),
    ).fetchone()
    if not row or not row["task_ref"]:
        return None
    task_ref = row["task_ref"]
    card = cards.get(task_ref)
    if card and card.get("status") != "done":
        proc = subprocess.run(
            [
                "hermes", "kanban", "--board", "life", "complete", task_ref,
                "--result", f"Cashback Промокодович: {profile['name']} — {bank['name']} полностью заполнен за {ru_month(period)}.",
            ],
            text=True,
            capture_output=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Не удалось закрыть задачу {task_ref}: {proc.stderr.strip() or proc.stdout.strip()}")
    conn.execute(
        "UPDATE bank_month_tasks SET status='complete',updated_at=? WHERE person_key=? AND bank_id=? AND period=?",
        (now_iso(), person_key, bank["id"], period),
    )
    conn.commit()
    return task_ref


def send_daily_missing(
    conn: sqlite3.Connection,
    profile: sqlite3.Row,
    period: str,
    missing: list[str],
    on_date: date,
) -> bool:
    if not missing:
        return False
    person_key = profile["person_key"]
    day = on_date.isoformat()
    already = conn.execute(
        "SELECT 1 FROM daily_notifications WHERE person_key=? AND period=? AND notification_date=?",
        (person_key, period, day),
    ).fetchone()
    if already:
        return False

    bullets = "\n".join(f"• {name}" for name in missing)
    if "-W" in period:
        message = (f"Ещё не заполнены недельные кэшбэки ({period_label(period)}):\n{bullets}\n"
                   "Пришли одну категорию, которую выбрал в Альфе (не Апельсинка).")
    else:
        message = (
            f"На {ru_month(period)} ещё не заполнены кэшбэки:\n{bullets}\n"
            "Пришли скриншоты или напиши категории. По каждому банку задача останется активной до полного заполнения."
        )
    send_missing_reminder(HELPER_ROOT, profile["name"], message,
                          f"cashback-promokodovich:{person_key}:{period}:{day}")
    conn.execute(
        "INSERT OR IGNORE INTO daily_notifications(person_key,period,notification_date,sent_at) VALUES(?,?,?,?)",
        (person_key, period, day, now_iso()),
    )
    conn.commit()
    return True


def daily_sync(
    conn: sqlite3.Connection,
    on_date: date,
    period: str | None = None,
    *,
    person: str | None = None,
    notify: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    period = valid_month(period or on_date.strftime("%Y-%m"))
    profile = resolve_profile(conn, person)
    person_key = profile["person_key"]
    banks = profile_banks(conn, person_key)
    cards = board_cards() if not dry_run else {}
    missing: list[str] = []
    created: list[str] = []
    completed: list[str] = []

    for bank in banks:
        if month_is_complete(conn, person_key, bank["id"], period):
            if not dry_run:
                ref = complete_bank_task(conn, profile, bank, period, cards)
                if ref:
                    completed.append(ref)
            continue
        missing.append(bank["name"])
        if not dry_run:
            before = conn.execute(
                "SELECT task_ref FROM bank_month_tasks WHERE person_key=? AND bank_id=? AND period=?",
                (person_key, bank["id"], period),
            ).fetchone()
            ref = create_bank_task(conn, profile, bank, period, cards)
            if not before or before["task_ref"] != ref:
                created.append(ref)

    notified = False
    if notify and missing and not dry_run:
        notified = send_daily_missing(conn, profile, period, missing, on_date)
    week = week_period(on_date)
    missing_week = weekly_missing(conn, person_key, week) if on_date.weekday() == 0 else []
    weekly_notified = bool(notify and missing_week and not dry_run
                           and send_daily_missing(conn, profile, week, missing_week, on_date))

    return {
        "person": {"key": person_key, "name": profile["name"]},
        "period": period,
        "missing": missing,
        "complete": not missing,
        "created_tasks": created,
        "completed_tasks": completed,
        "notified": notified,
        "weekly_period": week,
        "weekly_missing": missing_week,
        "weekly_notified": weekly_notified,
    }


def task_check(
    conn: sqlite3.Connection,
    on_date: date,
    *,
    person: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    profile = resolve_profile(conn, person)
    person_key = profile["person_key"]
    target = on_date + timedelta(days=2)
    if target.day != 1:
        return {"action": "none", "person": person_key, "date": on_date.isoformat(), "reason": "not_two_days_before_month"}
    period = target.strftime("%Y-%m")
    existing = conn.execute(
        "SELECT * FROM monthly_tasks WHERE person_key=? AND period=?", (person_key, period)
    ).fetchone()
    if existing:
        return {"action": "exists", "person": person_key, "period": period, "task_ref": existing["task_ref"]}

    owner_suffix = "" if person_key == DEFAULT_PERSON_KEY else f" — {profile['name']}"
    title = f"Заполнить кэшбэки на {ru_month(period)}{owner_suffix}"
    board_ref = board_has_title(title)
    if board_ref:
        conn.execute(
            "INSERT OR REPLACE INTO monthly_tasks(person_key,period,task_title,task_ref,status,created_at) VALUES(?,?,?,?,?,?)",
            (person_key, period, title, board_ref, "found_existing", now_iso()),
        )
        conn.commit()
        return {"action": "exists_on_board", "person": person_key, "period": period, "task_ref": board_ref}

    banks = [r["name"] for r in profile_banks(conn, person_key)]
    if not banks:
        return {
            "action": "none",
            "person": person_key,
            "period": period,
            "reason": "no_profile_banks",
        }
    bank_text = ", ".join(banks)
    body = (
        f"Автоматически создано Cashback Промокодович за 2 дня до начала {ru_month_genitive(period)}. "
        f"Профиль: {profile['name']}. Нужно собрать категории/предложения кэшбэка по банкам: {bank_text}. "
        "Данные можно присылать скриншотами из банковских приложений или обычным текстом; Hermes должен распознать их и сохранить в SQLite-базу Cashback Промокодович. "
        "После заполнения проверить сводный список и явно отметить банки, по которым данных нет."
    )
    if dry_run:
        return {"action": "would_create", "person": person_key, "period": period, "title": title, "body": body}

    proc = subprocess.run(
        ["python3", str(LIFE_ASSISTANT), "task-add", title, "--body", body, "--priority", "3"],
        text=True,
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Не удалось создать life-задачу: {proc.stderr.strip() or proc.stdout.strip()}")
    output = (proc.stdout or "").strip()
    ref_match = re.search(r"t_[0-9a-fA-F]+", output)
    task_ref = ref_match.group(0) if ref_match else ""
    conn.execute(
        "INSERT INTO monthly_tasks(person_key,period,task_title,task_ref,status,created_at) VALUES(?,?,?,?,?,?)",
        (person_key, period, title, task_ref, "created", now_iso()),
    )
    conn.commit()
    return {"action": "created", "person": person_key, "period": period, "task_ref": task_ref, "title": title}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cashback-promokodovich", description="SQLite-каталог кэшбэков Hermes")
    p.add_argument("--db", default=str(DEFAULT_DB), help="Путь к SQLite (для тестов можно указать другой)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")
    sub.add_parser("banks")
    sub.add_parser("profiles")
    sub.add_parser("publish-web")

    badd = sub.add_parser("bank-add")
    badd.add_argument("name")
    badd.add_argument("--alias", action="append", default=[])
    badd.add_argument("--reward-type", choices=["rubles", "points"])
    badd.add_argument("--person", default=DEFAULT_PERSON_KEY)

    btype = sub.add_parser("bank-reward-type")
    btype.add_argument("bank")
    btype.add_argument("reward_type", choices=["rubles", "points"])

    ben = sub.add_parser("bank-enable")
    ben.add_argument("bank")
    bdis = sub.add_parser("bank-disable")
    bdis.add_argument("bank")

    add = sub.add_parser("add")
    add.add_argument("--bank", required=True)
    add_period_arguments(add)
    add.add_argument("--person", default=DEFAULT_PERSON_KEY)
    add.add_argument("--category", required=True)
    add.add_argument("--cashback", default="")
    add.add_argument("--limit", default="")
    add.add_argument("--conditions", default="")
    add.add_argument("--note", default="")
    add.add_argument("--source", choices=["manual", "screenshot", "import"], default="manual")
    add.add_argument("--source-ref", default="")

    rep = sub.add_parser("replace-json")
    rep.add_argument("--bank", required=True)
    add_period_arguments(rep)
    rep.add_argument("--person", default=DEFAULT_PERSON_KEY)
    src = rep.add_mutually_exclusive_group(required=True)
    src.add_argument("--json")
    src.add_argument("--file")
    rep.add_argument("--source", choices=["manual", "screenshot", "import"], default="manual")
    rep.add_argument("--source-ref", default="")

    clear = sub.add_parser("clear-month")
    clear.add_argument("--bank", required=True)
    clear.add_argument("--month")
    clear.add_argument("--person", default=DEFAULT_PERSON_KEY)
    clear_week = sub.add_parser("clear-week")
    clear_week.add_argument("--bank", required=True)
    clear_week.add_argument("--week", required=True)
    clear_week.add_argument("--person", default=DEFAULT_PERSON_KEY)

    weekly = sub.add_parser("bank-weekly")
    weekly.add_argument("bank")
    weekly.add_argument("mode", choices=["on", "off"])
    weekly.add_argument("--person", default=DEFAULT_PERSON_KEY)

    ls = sub.add_parser("list")
    add_period_arguments(ls)
    ls.add_argument("--bank")
    ls.add_argument("--person", default=DEFAULT_PERSON_KEY)
    ls.add_argument("--json", action="store_true")

    miss = sub.add_parser("missing")
    add_period_arguments(miss)
    miss.add_argument("--person", default=DEFAULT_PERSON_KEY)

    mark = sub.add_parser("mark-complete")
    mark.add_argument("--bank", required=True)
    mark.add_argument("--month")
    mark.add_argument("--person", default=DEFAULT_PERSON_KEY)
    unmark = sub.add_parser("mark-incomplete")
    unmark.add_argument("--bank", required=True)
    unmark.add_argument("--month")
    unmark.add_argument("--person", default=DEFAULT_PERSON_KEY)

    ds = sub.add_parser("daily-sync")
    ds.add_argument("--date", help="YYYY-MM-DD; по умолчанию сегодня в настроенном часовом поясе")
    ds.add_argument("--month")
    ds.add_argument("--person", default=DEFAULT_PERSON_KEY)
    ds.add_argument("--notify", action="store_true")
    ds.add_argument("--dry-run", action="store_true")
    ds.add_argument("--json", action="store_true")

    tc = sub.add_parser("task-check")
    tc.add_argument("--date", help="YYYY-MM-DD; по умолчанию сегодня в настроенном часовом поясе")
    tc.add_argument("--person", default=DEFAULT_PERSON_KEY)
    tc.add_argument("--dry-run", action="store_true")
    tc.add_argument("--json", action="store_true")
    return p


def main() -> int:
    args = parser().parse_args()
    db_path = Path(args.db).expanduser()
    try:
        conn = connect(db_path)
        if args.cmd == "init":
            print(f"OK: {db_path}")
        elif args.cmd == "banks":
            print(json.dumps(list_banks(conn), ensure_ascii=False, indent=2))
        elif args.cmd == "profiles":
            profiles = [dict(row) for row in conn.execute("SELECT person_key,name,hermes_key,active FROM profiles ORDER BY person_key")]
            print(json.dumps(profiles, ensure_ascii=False, indent=2))
        elif args.cmd == "publish-web":
            path = publish_web(conn)
            print(json.dumps({"ok": True, "path": str(path)}, ensure_ascii=False))
        elif args.cmd == "bank-add":
            profile = resolve_profile(conn, args.person)
            bank = add_bank(conn, args.name, args.alias, args.reward_type, profile["person_key"])
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": bank["name"], "slug": bank["slug"], "reward_type": bank["reward_type"]}, ensure_ascii=False))
        elif args.cmd == "bank-reward-type":
            set_bank_reward_type(conn, args.bank, args.reward_type)
            print(json.dumps({"ok": True, "bank": args.bank, "reward_type": args.reward_type}, ensure_ascii=False))
        elif args.cmd in {"bank-enable", "bank-disable"}:
            set_bank_active(conn, args.bank, args.cmd == "bank-enable")
            print(json.dumps({"ok": True, "bank": args.bank, "active": args.cmd == "bank-enable"}, ensure_ascii=False))
        elif args.cmd == "bank-weekly":
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            require_alfa_week(bank, week_period(datetime.now(TZ).date()))
            if args.mode == "on":
                if bank["id"] not in {row["id"] for row in profile_banks(conn, profile["person_key"])}:
                    raise ValueError("Банк не активен в этом профиле")
                conn.execute("INSERT OR IGNORE INTO weekly_banks(person_key,bank_id) VALUES(?,?)",
                             (profile["person_key"], bank["id"]))
            else:
                conn.execute("DELETE FROM weekly_banks WHERE person_key=? AND bank_id=?",
                             (profile["person_key"], bank["id"]))
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "weekly": args.mode == "on"}))
        elif args.cmd == "add":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            entry = {
                "category": args.category,
                "cashback": args.cashback,
                "limit": args.limit,
                "conditions": args.conditions,
                "note": args.note,
            }
            if "-W" in period:
                add_week_choice(conn, profile["person_key"], bank, period, entry, args.source, args.source_ref)
            else:
                upsert_cashback(conn, profile["person_key"], bank["id"], period, entry, args.source, args.source_ref)
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": bank["name"], "period": period, "category": args.category}, ensure_ascii=False))
        elif args.cmd == "replace-json":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            text = args.json if args.json is not None else Path(args.file).read_text(encoding="utf-8")
            entries = extract_json_array(text)
            replace = replace_week if "-W" in period else replace_month
            count = replace(conn, profile["person_key"], args.bank, period, entries, args.source, args.source_ref)
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": args.bank, "period": period, "count": count}, ensure_ascii=False))
        elif args.cmd in {"clear-month", "clear-week"}:
            period = selected_period(None, args.week) if args.cmd == "clear-week" else valid_month(args.month)
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            if args.cmd == "clear-week":
                require_alfa_week(bank, period)
            cur = conn.execute(
                "DELETE FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?",
                (profile["person_key"], bank["id"], period),
            )
            set_month_complete(conn, profile["person_key"], bank["id"], period, False)
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "deleted": cur.rowcount, "bank": bank["name"], "period": period}, ensure_ascii=False))
        elif args.cmd in {"mark-complete", "mark-incomplete"}:
            period = valid_month(args.month)
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            set_month_complete(conn, profile["person_key"], bank["id"], period, args.cmd == "mark-complete")
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": bank["name"], "period": period, "complete": args.cmd == "mark-complete"}, ensure_ascii=False))
        elif args.cmd == "list":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            if args.json:
                print(json.dumps(summary_json(conn, profile["person_key"], period), ensure_ascii=False, indent=2))
            else:
                print(format_summary(conn, profile["person_key"], period, args.bank))
        elif args.cmd == "missing":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            missing = []
            if "-W" in period:
                missing = weekly_missing(conn, profile["person_key"], period)
            else:
                for bank in profile_banks(conn, profile["person_key"]):
                    if not month_is_complete(conn, profile["person_key"], bank["id"], period):
                        missing.append(bank["name"])
            print(json.dumps({"person": {"key": profile["person_key"], "name": profile["name"]}, "period": period, "missing": missing, "complete": not missing}, ensure_ascii=False, indent=2))
        elif args.cmd == "daily-sync":
            on_date = date.fromisoformat(args.date) if args.date else datetime.now(TZ).date()
            result = daily_sync(conn, on_date, args.month, person=args.person, notify=args.notify, dry_run=args.dry_run)
            if args.json or result["created_tasks"] or result["completed_tasks"] or result["notified"] or result["weekly_notified"]:
                print(json.dumps(result, ensure_ascii=False))
        elif args.cmd == "task-check":
            on_date = date.fromisoformat(args.date) if args.date else datetime.now(TZ).date()
            result = task_check(conn, on_date, person=args.person, dry_run=args.dry_run)
            if args.json or result.get("action") not in {"none", "exists"}:
                print(json.dumps(result, ensure_ascii=False))

        refresh_web_commands = {
            "init", "bank-add", "bank-reward-type", "bank-enable", "bank-disable", "add", "replace-json",
            "clear-month", "clear-week", "mark-complete", "mark-incomplete", "daily-sync",
        }
        if (
            db_path.resolve() == DEFAULT_DB.resolve()
            and args.cmd in refresh_web_commands
            and not getattr(args, "dry_run", False)
        ):
            try:
                publish_web(conn)
            except Exception as web_exc:
                print(f"WARN: web publish failed: {web_exc}", file=sys.stderr)
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
