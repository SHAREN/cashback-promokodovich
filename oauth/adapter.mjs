import { DatabaseSync } from "node:sqlite";
import { errors } from "oidc-provider";
// Durable, single-process adapter for oidc-provider. It stores OAuth state only, never cashback.
export function adapterFor(path) {
  const db = new DatabaseSync(path);
  db.exec(`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;
 CREATE TABLE IF NOT EXISTS oidc_objects(model TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,
 expires INTEGER,grant_id TEXT,uid TEXT,user_code TEXT,PRIMARY KEY(model,id));
 CREATE INDEX IF NOT EXISTS oidc_uid ON oidc_objects(model,uid);
 CREATE INDEX IF NOT EXISTS oidc_code ON oidc_objects(model,user_code);
 CREATE INDEX IF NOT EXISTS oidc_grant ON oidc_objects(grant_id);
 CREATE INDEX IF NOT EXISTS oidc_exp ON oidc_objects(expires);`);
  const now = () => Math.floor(Date.now() / 1000);
  const cleanup = setInterval(
    () =>
      db
        .prepare(
          "DELETE FROM oidc_objects WHERE expires IS NOT NULL AND expires<=?",
        )
        .run(now()),
    60000,
  );
  cleanup.unref();
  const grantable = new Set([
    "AccessToken",
    "AuthorizationCode",
    "RefreshToken",
    "DeviceCode",
    "BackchannelAuthenticationRequest",
    "PreAuthorizedCode",
  ]);
  return class Adapter {
    constructor(name) {
      this.name = name;
    }
    async upsert(id, payload, expiresIn) {
      const exp = typeof expiresIn === "number" ? now() + expiresIn + 5 : null;
      db.prepare(
        `INSERT INTO oidc_objects VALUES(?,?,?,?,?,?,?) ON CONFLICT(model,id) DO UPDATE SET
    payload=excluded.payload,expires=excluded.expires,grant_id=excluded.grant_id,uid=excluded.uid,user_code=excluded.user_code`,
      ).run(
        this.name,
        id,
        JSON.stringify(payload),
        exp,
        grantable.has(this.name) ? (payload.grantId ?? null) : null,
        payload.uid ?? null,
        payload.userCode ?? null,
      );
    }
    get(key, value) {
      if (!["id", "uid", "user_code"].includes(key)) throw Error("bad lookup");
      const row = db
        .prepare(
          "SELECT payload FROM oidc_objects WHERE model=? AND " +
            key +
            "=? AND (expires IS NULL OR expires>?)",
        )
        .get(this.name, value, now());
      return row ? JSON.parse(row.payload) : undefined;
    }
    async find(id) {
      return this.get("id", id);
    }
    async findByUid(uid) {
      return this.get("uid", uid);
    }
    async findByUserCode(code) {
      return this.get("user_code", code);
    }
    async destroy(id) {
      db.prepare("DELETE FROM oidc_objects WHERE model=? AND id=?").run(
        this.name,
        id,
      );
    }
    async consume(id) {
      const r = db
        .prepare(
          "UPDATE oidc_objects SET payload=json_set(payload,'$.consumed',?) WHERE model=? AND id=? AND json_type(payload,'$.consumed') IS NULL AND (expires IS NULL OR expires>?)",
        )
        .run(now(), this.name, id, now());
      if (r.changes !== 1)
        throw new errors.InvalidGrant("grant is expired or already used");
    }
    async revokeByGrantId(grant) {
      db.prepare("DELETE FROM oidc_objects WHERE grant_id=?").run(grant);
    }
  };
}
