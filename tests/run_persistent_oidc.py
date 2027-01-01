import sys, asyncio, json, re, time, os, secrets, tempfile, subprocess, ssl, socket, threading, http.client, hashlib
from pathlib import Path
from urllib.parse import urlsplit, urljoin, parse_qs
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from contextlib import ExitStack
import httpx
from authlib.integrations.httpx_client import OAuth2Client

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / "oauth"
sys.path.insert(0, str(REPO / "tests" / "oidc_fixture"))
from check import certificate


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    with tempfile.TemporaryDirectory() as td, ExitStack() as stack:
        d = Path(td)
        crt, key = certificate(d)
        tls = ssl.create_default_context(cafile=str(crt))
        rp = port()
        ap = port()
        BASE = f"https://127.0.0.1:{rp}"
        ISS = BASE + "/idp"
        RES = "https://synthetic.invalid/mcp"
        REDIRECT = "http://127.0.0.1:42177/callback"

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.forward()

            def do_POST(self):
                self.forward()

            def forward(self):
                target = self.path.removeprefix("/idp")
                if not target.startswith("/"):
                    self.send_error(404)
                    return
                c = http.client.HTTPConnection("127.0.0.1", ap, timeout=8)
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                headers = {
                    k: v
                    for k, v in self.headers.items()
                    if k.lower() not in ("connection", "host")
                }
                headers.update(
                    {"Host": f"127.0.0.1:{rp}", "X-Forwarded-Proto": "https"}
                )
                try:
                    c.request(self.command, target, body=body, headers=headers)
                    r = c.getresponse()
                    content = r.read()
                    self.send_response(r.status)
                    for k, v in r.getheaders():
                        if k.lower() not in (
                            "connection",
                            "transfer-encoding",
                            "content-length",
                        ):
                            self.send_header(k, v)
                    self.send_header("Content-Length", str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)
                finally:
                    c.close()

        web = ThreadingHTTPServer(("127.0.0.1", rp), Proxy)
        ctxt = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctxt.load_cert_chain(crt, key)
        web.socket = ctxt.wrap_socket(web.socket, server_side=True)
        thread = threading.Thread(target=web.serve_forever, daemon=True)
        thread.start()
        stack.callback(web.server_close)
        stack.callback(web.shutdown)
        subprocess.run(
            ["node", str(ROOT / "prepare-key.mjs"), td, ISS, RES],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        conf = d / "issuer-private.json"
        cfg = json.loads(conf.read_text())
        cfg.update(
            port=ap,
            accessTokenTTL=8,
            clients=[
                {
                    "client_id": "fixture-client",
                    "application_type": "native",
                    "token_endpoint_auth_method": "none",
                    "redirect_uris": [REDIRECT],
                    "response_types": ["code"],
                    "grant_types": ["authorization_code", "refresh_token"],
                }
            ],
        )
        conf.write_text(json.dumps(cfg))

        def start():
            p = subprocess.Popen(
                ["node", str(ROOT / "issuer.mjs"), str(conf)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            def close():
                if p.poll() is None:
                    p.terminate()
                p.wait()

            stack.callback(close)
            for _ in range(80):
                try:
                    with httpx.Client(verify=tls, trust_env=False, timeout=2) as c:
                        r = c.get(ISS + "/.well-known/openid-configuration")
                        if r.status_code == 200:
                            return p, r.json()
                except (OSError, httpx.HTTPError):
                    pass
                if p.poll() is not None:
                    raise ValueError("persistent issuer startup")
                time.sleep(0.1)
            raise ValueError("issuer ready")

        p, meta = start()
        with httpx.Client(verify=tls, trust_env=False, timeout=5) as browser:
            invite = json.loads((d / "owner-setup.json").read_text())["setup"].split(
                "#"
            )[1]
            pw = secrets.token_urlsafe(20)
            assert browser.get(ISS + "/setup").status_code == 200
            assert (
                browser.post(
                    ISS + "/setup",
                    data={"invite": invite, "password": pw, "repeat": pw},
                    headers={"Origin": BASE},
                ).status_code
                == 200
            )
            assert (
                browser.post(
                    ISS + "/setup",
                    data={"invite": invite, "password": pw, "repeat": pw},
                    headers={"Origin": BASE},
                ).status_code
                == 410
            )
            print("One-time owner setup and password hash: PASS", flush=True)
            with OAuth2Client(
                "fixture-client",
                token_endpoint_auth_method="none",
                redirect_uri=REDIRECT,
                scope="openid offline_access cashback:read",
                code_challenge_method="S256",
                verify=tls,
                trust_env=False,
            ) as oauth:
                v = secrets.token_urlsafe(48)
                u, state = oauth.create_authorization_url(
                    meta["authorization_endpoint"],
                    code_verifier=v,
                    resource=RES,
                    prompt="consent",
                )
                method = "GET"
                data = None
                for _ in range(15):
                    if u.startswith(REDIRECT + "?"):
                        break
                    r = browser.request(
                        method,
                        u,
                        data=data,
                        headers={"Origin": BASE} if method == "POST" else {},
                        follow_redirects=False,
                    )
                    if r.is_redirect:
                        u = urljoin(u, r.headers["location"])
                        method = "GET"
                        data = None
                        continue
                    assert r.status_code == 200
                    u = urljoin(
                        u, re.search(r"<form[^>]+action=['\"]([^'\"]+)", r.text)[1]
                    )
                    csrf = re.search(
                        r"name=['\"]csrf['\"] value=['\"]([^'\"]+)", r.text
                    )[1]
                    data = {
                        "csrf": csrf,
                        **(
                            {"username": "owner", "password": pw}
                            if "name='password'" in r.text
                            else {"decision": "allow"}
                        ),
                    }
                    method = "POST"
                assert parse_qs(urlsplit(u).query).get("iss") == [ISS]
                token = oauth.fetch_token(
                    meta["token_endpoint"],
                    authorization_response=u,
                    state=state,
                    code_verifier=v,
                    resource=RES,
                )
                assert token["refresh_token"]
                old = token["refresh_token"]
                p.terminate()
                p.wait()
                p, newMeta = start()
                time.sleep(9)
                refreshed = oauth.refresh_token(
                    meta["token_endpoint"], refresh_token=old, resource=RES
                )
                assert (
                    refreshed["refresh_token"] != old
                    and refreshed["access_token"] != token["access_token"]
                )
                replay = browser.post(
                    meta["token_endpoint"],
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": old,
                        "client_id": "fixture-client",
                        "resource": RES,
                    },
                )
                assert replay.status_code == 400
                print(
                    "Real login, PKCE, restart, rotated refresh from durable storage, replay rejected: PASS",
                    flush=True,
                )


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:
        print(
            "FAILED:",
            type(e).__name__,
            "line",
            __import__("traceback").extract_tb(e.__traceback__)[-1].lineno,
        )
        raise SystemExit(1)
