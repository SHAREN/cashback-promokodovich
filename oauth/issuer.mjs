import http from "node:http";
import { readFileSync, writeFileSync, existsSync, unlinkSync } from "node:fs";
import { dirname, join } from "node:path";
import { adapterFor } from "./adapter.mjs";
import {
  scryptSync,
  timingSafeEqual,
  randomBytes,
  createHash,
} from "node:crypto";
import Provider from "oidc-provider";
const cfg = JSON.parse(readFileSync(process.argv[2], "utf8"));
const url = new URL(cfg.issuer),
  prefix = url.pathname,
  origin = url.origin,
  redirect = "https://chatgpt.com/connector_platform_oauth_redirect",
  chatgpt = "https://chatgpt.com/oauth/client.json";
const root = dirname(process.argv[2]),
  accountFile = join(root, "owner-account.json");
const clients = cfg.clients || []; // Operator-registered redirects; production accepts only explicit CIMD allowlist by default.
function account() {
  if (!existsSync(accountFile)) return null;
  return JSON.parse(readFileSync(accountFile, "utf8"));
}
const provider = new Provider(cfg.issuer, {
  adapter: adapterFor(join(root, "oauth-state.sqlite3")),
  jwks: cfg.jwks,
  cookies: {
    keys: cfg.cookieKeys,
    names: {
      session: "_cb_live_session",
      interaction: "_cb_live_interaction",
      resume: "_cb_live_resume",
    },
  },
  clients,
  responseTypes: ["code"],
  scopes: ["openid", "offline_access"],
  pkce: { required: () => true },
  ttl: { Session: 86400, RefreshToken: 2592000, Interaction: 600 },
  rotateRefreshToken: true,
  issueRefreshToken: (_ctx, client) => client.grantTypeAllowed("refresh_token"),
  interactions: { url: (_ctx, i) => prefix + "/interaction/" + i.uid },
  findAccount: async (_ctx, sub) =>
    account() && cfg.subject === sub
      ? { accountId: sub, claims: async () => ({ sub }) }
      : undefined,
  features: {
    devInteractions: { enabled: false },
    resourceIndicators: {
      enabled: true,
      defaultResource: () => cfg.resource,
      useGrantedResource: () => true,
      getResourceServerInfo: (_ctx, id, client) => {
        if (id !== cfg.resource) throw Error("Invalid stage resource");
        return {
          scope: "cashback:read",
          audience: cfg.resource,
          accessTokenFormat: "jwt",
          accessTokenTTL: cfg.accessTokenTTL || 300,
          jwt: { sign: { alg: "RS256" } },
        };
      },
    },
    clientIdMetadataDocument: {
      enabled: true,
      allowFetch: (_ctx, id) => id === chatgpt,
      allowClient: (_ctx, c) =>
        c.clientId === chatgpt &&
        c.redirectUris.length === 1 &&
        c.redirectUris[0] === redirect,
    },
    registration: { enabled: false },
  },
});
provider.proxy = true;
const oidc = provider.callback(),
  pending = new Map();
const page = (res, status, body) => {
  res.writeHead(status, {
    "Content-Type": "text/html; charset=UTF-8",
    "Cache-Control": "no-store",
    "Content-Security-Policy":
      "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
  });
  res.end(
    "<!doctype html><html lang='ru'><meta charset='utf-8'><title>Кэшбэк — защищённый вход</title><body style='font:18px sans-serif;max-width:520px;margin:5vh auto;padding:16px'><h2>Промокодович</h2><p>Личный доступ владельца только на чтение. Пароль вводи только на этой странице.</p>" +
      body +
      "</body></html>",
  );
};
const escape = (s) =>
  String(s).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
async function fields(req) {
  let buf = "";
  for await (const chunk of req) {
    buf += chunk;
    if (buf.length > 8192) throw Error("large");
  }
  return new URLSearchParams(buf);
}
let attempts = 0,
  last = 0;
async function interaction(req, res, id) {
  if (!/^[a-zA-Z0-9_-]{1,128}$/.test(id)) {
    page(res, 404, "Unknown interaction");
    return;
  }
  const details = await provider.interactionDetails(req, res);
  if (details.uid !== id) {
    page(res, 400, "Interaction mismatch");
    return;
  }
  const { prompt, params, session, grantId } = details;
  if (req.method === "GET") {
    if (pending.size > 128) {
      for (const [k, v] of pending) {
        if (Date.now() - v.t > 600000) pending.delete(k);
      }
      if (pending.size > 128) {
        page(res, 429, "Too many active requests");
        return;
      }
    }
    const csrf = randomBytes(32).toString("base64url");
    pending.set(id, { csrf, t: Date.now() });
    const form =
      "<form method='post' action='" +
      prefix +
      "/interaction/" +
      escape(id) +
      "'><input type='hidden' name='csrf' value='" +
      csrf +
      "'>";
    if (prompt.name === "login") {
      page(
        res,
        200,
        form +
          "<p><label>Имя учётной записи <input name='username' value='owner' autocomplete='username' readonly required></label></p><p><label>Пароль <input type='password' name='password' autocomplete='current-password' required></label></p><button>Войти</button></form>",
      );
      return;
    }
    if (prompt.name === "consent") {
      page(
        res,
        200,
        "<p>Клиент: " +
          escape(params.client_id) +
          "</p><p>Запрошено: " +
          escape(params.scope) +
          "</p><p>Разрешить этому клиенту читать личный каталог кэшбэков и автоматически обновлять доступ без повторного входа?</p>" +
          form +
          "<button name='decision' value='allow'>Разрешить</button> <button name='decision' value='deny'>Отказать</button></form>",
      );
      return;
    }
    page(res, 400, "Unsupported request");
    return;
  }
  if (
    req.method !== "POST" ||
    req.headers.origin !== origin ||
    !String(req.headers["content-type"]).startsWith(
      "application/x-www-form-urlencoded",
    )
  ) {
    page(res, 400, "Invalid origin or form");
    return;
  }
  const f = await fields(req),
    p = pending.get(id);
  pending.delete(id);
  if (!p || Date.now() - p.t > 600000 || p.csrf !== f.get("csrf")) {
    page(res, 403, "Form expired");
    return;
  }
  if (prompt.name === "login") {
    if (Date.now() - last > 60000) {
      attempts = 0;
      last = Date.now();
    }
    if (++attempts > 15) {
      page(res, 429, "Too many attempts");
      return;
    }
    const user = f.get("username"),
      pw = f.get("password"),
      record = account();
    const a = record || {
      salt: "00000000000000000000000000000000",
      hash: "0".repeat(64),
    };
    const hash = scryptSync(
      String(pw ?? "").slice(0, 512),
      Buffer.from(a.salt, "hex"),
      32,
    );
    if (
      user !== "owner" ||
      !record ||
      !timingSafeEqual(hash, Buffer.from(a.hash, "hex"))
    ) {
      page(res, 403, "Имя или пароль не подошли. Открой страницу входа снова.");
      return;
    }
    await provider.interactionFinished(
      req,
      res,
      { login: { accountId: cfg.subject } },
      { mergeWithLastSubmission: false },
    );
    return;
  }
  if (prompt.name === "consent") {
    if (f.get("decision") !== "allow") {
      await provider.interactionFinished(
        req,
        res,
        { error: "access_denied", error_description: "Denied by the user" },
        { mergeWithLastSubmission: false },
      );
      return;
    }
    const grant = grantId
      ? await provider.Grant.find(grantId)
      : new provider.Grant({
          accountId: session.accountId,
          clientId: params.client_id,
        });
    if (prompt.details.missingOIDCScope)
      grant.addOIDCScope(prompt.details.missingOIDCScope.join(" "));
    if (prompt.details.missingOIDCClaims)
      grant.addOIDCClaims(prompt.details.missingOIDCClaims);
    if (prompt.details.missingResourceScopes)
      for (const [r, s] of Object.entries(prompt.details.missingResourceScopes))
        grant.addResourceScope(r, s.join(" "));
    await provider.interactionFinished(
      req,
      res,
      { consent: { grantId: await grant.save() } },
      { mergeWithLastSubmission: true },
    );
    return;
  }
  page(res, 400, "Unsupported request");
}
async function setup(req, res) {
  if (account() || Date.now() > cfg.inviteUntil) {
    page(res, 410, "Ссылка уже использована или устарела.");
    return;
  }
  if (req.method === "GET") {
    const nonce = randomBytes(18).toString("base64url");
    res.writeHead(200, {
      "Content-Type": "text/html; charset=UTF-8",
      "Cache-Control": "no-store",
      "Referrer-Policy": "no-referrer",
      "X-Content-Type-Options": "nosniff",
      "Content-Security-Policy":
        "default-src 'none'; script-src 'nonce-" +
        nonce +
        "'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    });
    res.end(
      "<!doctype html><html lang=ru><meta charset=utf-8><title>Создать пароль</title><body style='font:18px sans-serif;max-width:520px;margin:5vh auto;padding:16px'><h2>Настройка владельца Промокодовича</h2><p>Один раз создай собственный пароль (длиннее 16 символов). Не отправляй его в чат. Сохрани в своём менеджере паролей.</p><form method='post'><input name='invite' id='invite' type='hidden'><p><label>Пароль <input required minlength=16 maxlength=128 type=password name=password autocomplete=new-password></label></p><p><label>Повтор <input required minlength=16 maxlength=128 type=password name=repeat autocomplete=new-password></label></p><button>Создать</button></form><script nonce='" +
        nonce +
        "'>document.getElementById('invite').value=location.hash.slice(1);history.replaceState(null,'',location.pathname);</script></body></html>",
    );
    return;
  }
  if (
    req.method !== "POST" ||
    req.headers.origin !== origin ||
    !String(req.headers["content-type"]).startsWith(
      "application/x-www-form-urlencoded",
    )
  ) {
    page(res, 403, "Недопустимый запрос");
    return;
  }
  const f = await fields(req),
    invite = String(f.get("invite") || ""),
    password = f.get("password");
  const hash = createHash("sha256").update(invite).digest();
  if (
    !timingSafeEqual(hash, Buffer.from(cfg.inviteHash, "hex")) ||
    Date.now() > cfg.inviteUntil
  ) {
    page(res, 403, "Проверь одноразовую ссылку");
    return;
  }
  if (
    typeof password !== "string" ||
    password.length < 16 ||
    password.length > 128 ||
    password !== f.get("repeat")
  ) {
    page(
      res,
      400,
      "Пароль должен совпадать и содержать не менее 16 символов; открой исходную ссылку снова.",
    );
    return;
  }
  const salt = randomBytes(16);
  writeFileSync(
    accountFile,
    JSON.stringify({
      salt: salt.toString("hex"),
      hash: scryptSync(password, salt, 32).toString("hex"),
    }),
    { flag: "wx", mode: 0o600 },
  );
  const inviteFile = join(root, "owner-setup.json");
  if (existsSync(inviteFile)) unlinkSync(inviteFile);
  page(
    res,
    200,
    "Пароль создан. Имя пользователя: <strong>owner</strong>. Теперь возвращайся в ChatGPT и подключай Промокодовича обычным входом.",
  );
}
http
  .createServer(async (req, res) => {
    try {
      req.baseUrl = prefix;
      if (
        req.headers.host !== url.host ||
        req.headers["x-forwarded-proto"] !== "https"
      ) {
        res.writeHead(400);
        res.end();
        return;
      }
      if (req.url === "/setup") {
        await setup(req, res);
        return;
      }
      const m = /^\/interaction\/([^/?]+)$/.exec(req.url || "");
      if (m) {
        await interaction(req, res, m[1]);
        return;
      }
      if (
        !/^\/(?:auth(?:\/[^/?]+)?|token|jwks|\.well-known\/(?:oauth-authorization-server|openid-configuration)|session\/end)(?:\?|$)/.test(
          req.url || "",
        )
      ) {
        res.writeHead(404);
        res.end();
        return;
      }
      await oidc(req, res);
    } catch {
      if (!res.headersSent)
        page(
          res,
          400,
          "Request could not be completed. Restart the normal authorization flow.",
        );
      else res.end();
    }
  })
  .listen(cfg.port, "127.0.0.1");
