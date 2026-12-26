"""Optional real local IdP + MCP consumer test. No public routes, profiles, servers or credentials."""

import asyncio, ipaddress, json, os, re, secrets, socket, ssl, subprocess, sys, tempfile, time
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit
import httpx
from authlib.integrations.httpx_client import AsyncOAuth2Client
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESOURCE = "https://cashback.invalid/mcp"
REDIRECT = "http://127.0.0.1:42177/callback"


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def certificate(root):
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "loopback integration fixture")]
    )
    now = datetime.now(timezone.utc)
    x = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(k.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(k, hashes.SHA256())
    )
    crt = root / "test.crt"
    key = root / "test.key"
    crt.write_bytes(x.public_bytes(serialization.Encoding.PEM))
    fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(
            k.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    return crt, key


@asynccontextmanager
async def child(*argv, env=None):
    p = await asyncio.create_subprocess_exec(
        *map(str, argv),
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        yield p
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


async def ready(client, url, proc):
    for _ in range(200):
        try:
            r = await client.get(url)
            if r.status_code == 200:
                return r.json()
        except httpx.ConnectError:
            pass
        if proc.returncode is not None:
            raise RuntimeError("Fixture process exited")
        await asyncio.sleep(0.05)
    raise RuntimeError("Fixture timeout")


async def login(browser, url, issuer):
    method = "GET"
    data = None
    # Exercise the IdP's own built-in test forms, not a password grant or handcrafted access token.
    for _ in range(15):
        if url.startswith(REDIRECT + "?"):
            return url
        if urlsplit(url).netloc != urlsplit(issuer).netloc:
            raise AssertionError("Unexpected redirect")
        r = await browser.request(method, url, data=data, follow_redirects=False)
        if r.is_redirect:
            url = urljoin(url, r.headers["location"])
            method = "GET"
            data = None
            continue
        if r.status_code != 200:
            raise AssertionError("Login or consent failed: " + str(r.status_code))
        action = re.search(r'<form[^>]+action="([^"]+)"', r.text)
        if not action:
            raise AssertionError("Expected fixture user consent or sign-in form")
        url = urljoin(url, unescape(action[1]))
        method = "POST"
        if 'value="login"' in r.text:
            data = {
                "prompt": "login",
                "login": "fixture-account",
                "password": "synthetic",
            }
        elif 'value="consent"' in r.text:
            data = {"prompt": "consent"}
        else:
            raise AssertionError("Unexpected fixture form")
    raise AssertionError("Too many authorization transitions")


class RefreshableBearer(httpx.Auth):
    def __init__(self, client):
        self.client = client

    async def async_auth_flow(self, request):
        await self.client.ensure_active_token()
        request.headers["Authorization"] = "Bearer " + self.client.token["access_token"]
        yield request


async def scenario(root, stack):
    cert, key = certificate(root)
    tls = ssl.create_default_context(cafile=str(cert))
    ap = port()
    issuer = f"https://127.0.0.1:{ap}"
    idp = await stack.enter_async_context(
        child("node", HERE / "issuer.mjs", cert, key, ap)
    )
    browser = await stack.enter_async_context(
        httpx.AsyncClient(verify=tls, trust_env=False)
    )
    meta = await ready(browser, issuer + "/.well-known/openid-configuration", idp)
    assert (
        meta["issuer"] == issuer and "S256" in meta["code_challenge_methods_supported"]
    )
    jwks = (await browser.get(meta["jwks_uri"])).json()
    (root / "public-keys.json").write_text(json.dumps(jwks))
    mp = port()
    url = f"http://127.0.0.1:{mp}"
    cfg = root / "mcp-private.json"
    cfg.write_text(
        json.dumps(
            {
                "issuer": issuer,
                "resource": RESOURCE,
                "jwks_file": "public-keys.json",
                "port": mp,
                "subject_profiles": {"fixture-account": "primary"},
                "client_scopes": {"fixture-reader": ["cashback:read"]},
            }
        )
    )
    cfg.chmod(0o600)
    env = {k: v for k, v in os.environ.items() if not k.startswith("CASHBACK_")}
    env.update(
        CASHBACK_STATE_DIR=str(root), CASHBACK_HERMES_HOME=str(root / "no-hermes")
    )
    cmd = [sys.executable, "-m", "cashback_service.server", "--config", str(cfg)]
    subprocess.run([*cmd, "--migrate"], cwd=ROOT, env=env, check=True)
    svc = await stack.enter_async_context(child(*cmd, env=env))
    prm = await ready(browser, url + "/.well-known/oauth-protected-resource/mcp", svc)
    assert prm["authorization_servers"] == [issuer] and prm["resource"] == RESOURCE
    updates = []

    async def refreshed(token, **kw):
        updates.append(bool(token.get("access_token")))

    oauth = await stack.enter_async_context(
        AsyncOAuth2Client(
            "fixture-reader",
            token_endpoint_auth_method="none",
            redirect_uri=REDIRECT,
            scope="openid offline_access cashback:read",
            code_challenge_method="S256",
            leeway=0,
            token_endpoint=meta["token_endpoint"],
            update_token=refreshed,
            verify=tls,
            trust_env=False,
        )
    )
    verifier = secrets.token_urlsafe(48)
    auth_url, state = oauth.create_authorization_url(
        meta["authorization_endpoint"],
        code_verifier=verifier,
        resource=RESOURCE,
        prompt="consent",
    )
    callback = await login(browser, auth_url, issuer)
    token = await oauth.fetch_token(
        meta["token_endpoint"],
        authorization_response=callback,
        state=state,
        code_verifier=verifier,
        resource=RESOURCE,
    )
    assert token.get("refresh_token") and token.get("expires_at")
    http = await stack.enter_async_context(
        httpx.AsyncClient(auth=RefreshableBearer(oauth), trust_env=False)
    )
    r, w, _ = await stack.enter_async_context(
        streamable_http_client(url + "/mcp", http_client=http)
    )
    s = await stack.enter_async_context(ClientSession(r, w))
    await s.initialize()

    async def identity():
        answer = await s.call_tool("my_profile", {})
        assert not answer.isError and answer.structuredContent["profile"] == "primary"

    await identity()
    assert not updates
    await asyncio.sleep(max(0, token["expires_at"] - time.time()) + 1.3)
    await identity()
    assert updates == [True]
    print(
        "PASS: local OIDC login + consent + S256 PKCE; MCP identity before/after actual expiry; one refresh grant, no second login"
    )


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        async with AsyncExitStack() as stack:
            await scenario(Path(tmp), stack)


if __name__ == "__main__":
    asyncio.run(main())
