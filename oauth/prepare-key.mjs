import { randomBytes, generateKeyPairSync, createHash } from "node:crypto";
import { writeFileSync } from "node:fs";
const [root, issuer, resource, port = "8766"] = process.argv.slice(2);
if (!root || !issuer || !resource || !/^\d+$/.test(port))
  throw new Error(
    "Usage: prepare-key.mjs PRIVATE_DIR HTTPS_ISSUER HTTPS_RESOURCE PORT",
  );
const key = generateKeyPairSync("rsa", { modulusLength: 3072 }),
  privateKey = key.privateKey.export({ format: "jwk" }),
  publicKey = key.publicKey.export({ format: "jwk" });
for (const k of [privateKey, publicKey])
  Object.assign(k, {
    kid: randomBytes(8).toString("hex"),
    alg: "RS256",
    use: "sig",
  });
publicKey.kid = privateKey.kid;
const sub = randomBytes(24).toString("hex"),
  secret = randomBytes(32).toString("base64url");
const write = (file, value) =>
  writeFileSync(root + "/" + file, JSON.stringify(value), {
    flag: "wx",
    mode: 0o600,
  });
write("issuer-private.json", {
  issuer,
  resource,
  port: Number(port),
  jwks: { keys: [privateKey] },
  cookieKeys: [randomBytes(32).toString("hex")],
  subject: sub,
  inviteHash: createHash("sha256").update(secret).digest("hex"),
  inviteUntil: Date.now() + 3600000,
});
write("issuer-public.json", { keys: [publicKey], subject: sub });
write("owner-setup.json", {
  issuer,
  resource,
  setup: issuer + "/setup#" + secret,
  expires_utc: new Date(Date.now() + 3600000).toISOString(),
});
