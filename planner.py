"""Private planner state keyed by (profile, bank, period) in the catalog database."""
import hashlib
import json


class Conflict(ValueError):
    pass


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS offer_drafts (
 person_key TEXT NOT NULL REFERENCES profiles(person_key),
 bank_id INTEGER NOT NULL REFERENCES banks(id), period TEXT NOT NULL,
 entries_json TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(person_key,bank_id,period));
CREATE TABLE IF NOT EXISTS planner_bank_plans (
 person_key TEXT NOT NULL REFERENCES profiles(person_key),
 bank_id INTEGER NOT NULL REFERENCES banks(id), period TEXT NOT NULL,
 state_json TEXT NOT NULL, revision INTEGER NOT NULL,
 PRIMARY KEY(person_key,bank_id,period));
CREATE TABLE IF NOT EXISTS planner_changes (
 id INTEGER PRIMARY KEY, person_key TEXT NOT NULL REFERENCES profiles(person_key),
 bank_id INTEGER NOT NULL REFERENCES banks(id), period TEXT NOT NULL,
 action TEXT NOT NULL, changed_at TEXT NOT NULL, state_json TEXT NOT NULL);
"""


def ensure_schema(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='planner_changes'").fetchone():
        conn.executescript("BEGIN IMMEDIATE;\n"+SCHEMA+"\nCOMMIT;")


UNIT_LABEL = {"points": "Начисление: баллами.", "rubles": "Начисление: рублями."}


def put_actual(conn, cat, key, entry, source_type, ref):
    """Keep row-specific units readable even to unmodified Hermes/old PWA clients.
    In existing row provenance the suffix records that this writer added the label;
    an ordinary user-authored note that happens to say the same is never stripped.
    """
    unit = entry.get("reward_type")
    if unit in UNIT_LABEL:
        entry = {**entry, "note": (UNIT_LABEL[unit] + " " + str(entry.get("note", ""))).strip()}
        ref += "/unit/" + unit
    cat.upsert_cashback(conn, *key, entry, source_type, ref)


def read_actual(row):
    d = dict(row)
    src = str(d.pop("source_ref") or "")
    prefix, sep, unit = src.rpartition("/unit/")
    if sep and (prefix in ("pwa-planner","pwa-editor") or prefix.startswith("copy:")) and unit in UNIT_LABEL:
        d["reward_type"] = unit
        d["note"] = d["note"].removeprefix(UNIT_LABEL[unit]).lstrip()
    else:
        d["reward_type"] = None
    return d


def canon(conn, key):
    where = " WHERE person_key=? AND bank_id=? AND period=?"
    entries = [read_actual(r) for r in conn.execute(
        'SELECT category,cashback,limit_text AS "limit",conditions,note,source_ref FROM cashbacks'
        + where + " ORDER BY category_key", key)]
    status = conn.execute("SELECT complete FROM bank_month_status" + where, key).fetchone()
    unit = conn.execute("""SELECT COALESCE(p.reward_type,b.reward_type) FROM banks b
        LEFT JOIN profile_banks p ON b.id=p.bank_id AND p.person_key=? WHERE b.id=?""", key[:2]).fetchone()[0]
    complete = bool(status and status[0])
    return entries, complete, digest([entries, complete, unit]) if entries or status else "new"


def state(conn, cat, person, bank, period):
    key = (person, bank["id"], period)
    tail = " WHERE person_key=? AND bank_id=? AND period=?"
    pool = conn.execute("SELECT entries_json FROM offer_drafts" + tail, key).fetchone()
    plan = conn.execute("SELECT state_json,revision FROM planner_bank_plans" + tail, key).fetchone()
    entries, complete, current = canon(conn, key)
    # #4's available-offer pool uses the same table; tolerate basic MCP offers.
    unit = bank["effective_reward_type"]
    offers = [{**x, "limit": x.get("limit", x.get("limit_text", "")),
               "reward_type": x.get("reward_type", unit), "automatic": x.get("automatic", False)}
              for x in (json.loads(pool[0]) if pool else [])]
    s = json.loads(plan[0]) if plan else {}
    names = {cat.norm(x["category"]): x for x in offers}
    selected = [k for k in s.get("selected", []) if k in names and not names[k]["automatic"]]
    return {"slug": bank["slug"], "name": bank["name"], "reward_type": unit,
            "period": period, "offers": offers, "slots": 1 if "-W" in period else s.get("slots"),
            "pool_complete": s.get("pool_complete", False) and s.get("pool_digest") == digest(offers), "selected": selected,
            "actual": entries, "confirmed": complete, "actual_revision": current,
            "revision": digest([plan[1] if plan else 0, offers, current, unit])}


def sanitize(cat, normalize, raw, default_unit):
    if not isinstance(raw, list) or len(raw) > 40:
        raise ValueError("Допустимо до 40 предложений на банк")
    cleaned = []
    for r in raw:
        if not isinstance(r, dict):
            raise ValueError("Некорректное предложение")
        unit = r.get("reward_type", default_unit)
        auto = r.get("automatic", False)
        if unit not in ("rubles", "points", "unknown") or type(auto) is not bool:
            raise ValueError("Проверьте тип начисления и признак автоматической категории")
        # A missing rate is legitimate while researching an offer, never guess it.
        unknown = r.get("cashback") in (None, "")
        item = normalize([{**r, "cashback": "0" if unknown else r["cashback"]}])[0]
        if unknown:
            item["cashback"] = ""
        cleaned.append({**item, "reward_type": unit, "automatic": auto})
    if len({cat.norm(i["category"]) for i in cleaned}) != len(cleaned):
        raise ValueError("Названия предложений в одном банке не должны повторяться")
    return cleaned


def picks(cat, items, names, slots, *, automatic=False):
    if not isinstance(names, list) or len(names) > 40 or not all(isinstance(n, str) for n in names):
        raise ValueError("Некорректный выбор")
    keys = [cat.norm(n) for n in names]
    by_key = {cat.norm(i["category"]): i for i in items}
    if len(keys) != len(set(keys)) or any(k not in by_key for k in keys):
        raise ValueError("Проверьте выбор по списку доступных предложений")
    chosen = [by_key[k] for k in keys]
    count = sum(not i["automatic"] for i in chosen)
    if not automatic and count != len(keys):
        raise ValueError("Автоматические категории не занимают мест и не выбираются")
    if slots is not None and count > slots:
        raise ValueError(f"Доступно мест: {slots}. Снимите лишние категории")
    return keys, chosen


def write(conn, cat, normalize, person, bank, period, data):
    key = (person, bank["id"], period)
    old = state(conn, cat, person, bank, period)
    op = data.get("action")
    if data.get("revision") != old["revision"]:
        raise Conflict("Данные изменились. Обновите план и проверьте свой выбор")
    if op == "draft":
        offers = sanitize(cat, normalize, data.get("offers"), old["reward_type"])
        slots = data.get("slots")
        complete = data.get("pool_complete")
        if type(complete) is not bool or not (slots is None or type(slots) is int and 0 <= slots <= 40):
            raise ValueError("Места: от 0 до 40 или неизвестно; укажите полноту списка")
        if "-W" in period and (slots != 1 or any(x["automatic"] for x in offers)):
            raise ValueError("У Альфы недельный выбор отдельный: одна обычная категория")
        keys, _ = picks(cat, offers, data.get("selected"), slots)
        meta = {"slots": slots, "pool_complete": complete, "selected": keys}
        if all(old[k] == v for k, v in meta.items()) and offers == old["offers"]:
            return old
        conn.execute("""INSERT INTO offer_drafts(person_key,bank_id,period,entries_json,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(person_key,bank_id,period) DO UPDATE SET
            entries_json=excluded.entries_json,updated_at=excluded.updated_at""",
            (*key, encode(offers), cat.now_iso()))
    elif op == "confirm":
        if data.get("manually_confirmed") is not True:
            raise ValueError("Сначала отметьте фактический выбор в приложении банка")
        _, actual = picks(cat, old["offers"], data.get("actual"), old["slots"], automatic=True)
        if not actual or ("-W" in period and len(actual) != 1):
            raise ValueError("Укажите фактически подключённые категории")
        if any(not x.get("cashback") or x.get("reward_type") == "unknown" for x in actual):
            raise ValueError("Для подтверждения уточните процент и тип начисления выбранных категорий")
        meta = {k: old[k] for k in ("slots", "pool_complete", "selected")}
        conn.execute("DELETE FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?", key)
        for entry in actual:
            put_actual(conn, cat, key, entry, "manual", "pwa-planner")
        cat.set_month_complete(conn, *key, True)
    else:
        raise ValueError("Неизвестное действие планировщика")
    meta["pool_digest"] = digest(offers if op == "draft" else old["offers"])
    conn.execute("""INSERT INTO planner_bank_plans VALUES(?,?,?,?,1)
        ON CONFLICT(person_key,bank_id,period) DO UPDATE SET state_json=excluded.state_json,
        revision=planner_bank_plans.revision+1""", (*key, encode(meta)))
    new = state(conn, cat, person, bank, period)
    conn.execute("INSERT INTO planner_changes(person_key,bank_id,period,action,changed_at,state_json) VALUES(?,?,?,?,?,?)",
                 (*key, op, cat.now_iso(), encode(new)))
    return new
