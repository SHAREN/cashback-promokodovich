"""Local protocol + shared-data regression; no Hermes, real IdP, phone or hosted Dot."""

import asyncio, json, os, socket, sqlite3, subprocess, sys, tempfile, time, unittest
from contextlib import AsyncExitStack, asynccontextmanager, closing
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
import httpx, jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cashback_service.access import READ, WRITE


class MCPIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {
            k: v for k, v in os.environ.items() if not k.startswith("CASHBACK_")
        }
        self.env.update(
            CASHBACK_STATE_DIR=str(self.root),
            CASHBACK_HERMES_HOME=str(self.root / "no-hermes"),
            PYTHONUTF8="1",
        )
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        public.update(kid="fixture", alg="RS256", use="sig")
        (self.root / "keys.json").write_text(json.dumps({"keys": [public]}))
        self.config = {
            "issuer": "https://issuer.invalid",
            "resource": "https://cashback.invalid/stage-test/mcp",
            "jwks_file": "keys.json",
            "port": self.port,
            "subject_profiles": {"A": "primary", "B": "secondary"},
            "client_scopes": {"one": [READ, WRITE], "two": [READ]},
        }
        conf = self.root / "mcp-private.json"
        conf.write_text(json.dumps(self.config))
        conf.chmod(0o600)
        self.cmd = [
            sys.executable,
            "-m",
            "cashback_service.server",
            "--config",
            str(conf),
        ]
        subprocess.run([*self.cmd, "--migrate"], cwd=ROOT, env=self.env, check=True)
        self.db = self.root / "cashback.sqlite3"
        with closing(sqlite3.connect(self.db)) as con, con:
            # Give the second profile an independently scoped Alfa enrollment and private selection.
            bank_id = con.execute("select id from banks where slug='alfa'").fetchone()[
                0
            ]
            con.execute(
                "insert into profile_banks(person_key,bank_id,created_at,updated_at) values(?,?,?,?)",
                ("secondary", bank_id, "test", "test"),
            )
            con.execute(
                """INSERT INTO cashbacks(person_key,bank_id,period,category,category_key,cashback,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?)""",
                (
                    "secondary",
                    bank_id,
                    "2030-01",
                    "Only B",
                    "only b",
                    "9%",
                    "test",
                    "test",
                ),
            )
            con.execute(
                "INSERT INTO bank_month_status(person_key,bank_id,period,complete,updated_at) VALUES(?,?,?,?,?)",
                ("secondary", bank_id, "2030-01", 1, "test"),
            )
        rules = self.root / "calendar.json"
        rules.write_text('{"alfa":"Synthetic window only"}')
        subprocess.run(
            [*self.cmd, "--calendar", str(rules)], cwd=ROOT, env=self.env, check=True
        )
        self.proc = subprocess.Popen(
            self.cmd,
            cwd=ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def stop():
            if self.proc.poll() is None:
                self.proc.terminate()
            self.proc.wait(timeout=10)

        self.addCleanup(stop)
        self.http = httpx.AsyncClient(base_url=self.url, trust_env=False, timeout=5)
        self.addAsyncCleanup(self.http.aclose)
        for _ in range(100):
            try:
                if (
                    await self.http.get(
                        "/.well-known/oauth-protected-resource/stage-test/mcp"
                    )
                ).status_code == 200:
                    break
            except httpx.ConnectError:
                pass
            if self.proc.poll() is not None:
                self.fail("MCP startup failed")
            await asyncio.sleep(0.05)
        else:
            self.fail("MCP did not become ready")
        self.writes = []

    def token(self, *, typ="at+jwt", **changes):
        now = int(time.time())
        claims = {
            "iss": self.config["issuer"],
            "aud": self.config["resource"],
            "sub": "A",
            "client_id": "one",
            "jti": str(uuid4()),
            "iat": now,
            "exp": now + 600,
            "scope": READ + " " + WRITE,
            **changes,
        }
        return jwt.encode(
            claims, self.key, algorithm="RS256", headers={"kid": "fixture", "typ": typ}
        )

    @asynccontextmanager
    async def session(self, token, approval="accept"):
        async def answer(ctx, params):
            self.writes.append(params.message)
            return types.ElicitResult(
                action=approval,
                content={"approve": True} if approval == "accept" else None,
            )

        async with httpx.AsyncClient(
            headers={"Authorization": "Bearer " + token}, trust_env=False
        ) as http:
            async with streamable_http_client(
                self.url + "/stage-test/mcp", http_client=http
            ) as (
                r,
                w,
                sid,
            ):
                async with ClientSession(
                    r,
                    w,
                    elicitation_callback=answer,
                    read_timeout_seconds=timedelta(seconds=8),
                ) as session:
                    await session.initialize()
                    yield session, sid

    async def call(self, s, name, args=None, *, error=False):
        result = await s.call_tool(name, args or {})
        self.assertEqual(bool(result.isError), error, (name, result.content))
        if not error:
            data = result.structuredContent
            return data.get("result", data) if data else None

    async def test_boundaries_and_clients(self):
        m = await self.http.get("/.well-known/oauth-protected-resource/stage-test/mcp")
        self.assertEqual(set(m.json()["scopes_supported"]), {READ, WRITE})
        self.assertEqual(m.json()["resource"], self.config["resource"])
        self.assertEqual(m.json()["authorization_servers"], [self.config["issuer"]])
        for value in [
            None,
            "invalid",
            self.token(sub="other"),
            self.token(aud="https://other.invalid/mcp"),
            self.token(typ="JWT"),
            self.token(exp=int(time.time()) - 1),
            self.token(iss="https://bad.invalid"),
        ]:
            r = await self.http.post(
                "/stage-test/mcp",
                headers={"Authorization": "Bearer " + value} if value else {},
            )
            self.assertEqual(r.status_code, 401)
            self.assertIn("resource_metadata", r.headers["www-authenticate"])
        self.assertEqual(
            (
                await self.http.post(
                    "/stage-test/mcp",
                    headers={"Authorization": "Bearer " + self.token(scope=WRITE)},
                )
            ).status_code,
            403,
        )
        async with self.session(self.token()) as (s, sid):
            self.assertEqual(len((await s.list_tools()).tools), 8)
            self.assertEqual((await self.call(s, "my_profile"))["profile"], "primary")
            await self.call(s, "my_profile", {"person": "secondary"}, error=True)
            self.assertEqual(len(await self.call(s, "list_banks")), 4)
            self.assertTrue(
                any(
                    row["rule"] == "Synthetic window only"
                    for row in await self.call(s, "selection_calendar")
                )
            )
            # Session IDs must not become bearer surrogates across profiles.
            stolen = await self.http.post(
                "/stage-test/mcp",
                headers={
                    "authorization": "Bearer " + self.token(sub="B"),
                    "Mcp-Session-Id": sid(),
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 99, "method": "tools/list"},
            )
            self.assertGreaterEqual(stolen.status_code, 400)
            q = {"bank": "alfa", "period": "2030-01"}
            initial = await self.call(s, "get_categories", q)
            self.assertEqual(initial["selected"], [])
            entries = [
                {
                    "category": "Synthetic fuel",
                    "cashback": "7%",
                    "conditions": "fixture",
                }
            ]
            req = {**q, "revision": initial["revision"], "entries": entries}
            self.assertTrue((await self.call(s, "save_offer_draft", req))["saved"])
            after = await self.call(s, "get_categories", q)
            self.assertEqual(after["selected"], [])
            self.assertEqual(after["available"][0]["category"], "Synthetic fuel")
            await self.call(s, "confirm_categories", req, error=True)  # stale snapshot
            req["revision"] = after["revision"]
            async with self.session(self.token(), approval="decline") as (denied, _):
                self.assertFalse(
                    (await self.call(denied, "confirm_categories", req))["saved"]
                )
            async with self.session(self.token(client_id="two")) as (readonly, _):
                await self.call(readonly, "confirm_categories", req, error=True)
            self.assertTrue(
                (await self.call(s, "confirm_categories", req))["published"]
            )
            week = {"bank": "alfa", "period": "2030-W02"}
            prev = await self.call(s, "get_categories", week)
            await self.call(
                s,
                "confirm_categories",
                {**week, "revision": prev["revision"], "entries": entries * 2},
                error=True,
            )
            await self.call(
                s,
                "confirm_categories",
                {
                    **week,
                    "revision": prev["revision"],
                    "entries": [{"category": "Synthetic fuel", "cashback": "10%"}],
                },
            )
            hits = await self.call(
                s, "find_cards", {"category": "Synthetic fuel", "on_date": "2030-01-08"}
            )
            self.assertEqual([x["cashback"] for x in hits], ["10%", "7%"])
            self.assertEqual(
                set(await self.call(s, "list_periods", {"bank": "alfa"})),
                {"2030-01", "2030-W02"},
            )
            await self.call(
                s, "get_categories", {"bank": "vtb", "period": "2030-W02"}, error=True
            )
            async with self.session(self.token(sub="B")) as (other, _):
                self.assertEqual(
                    (await self.call(other, "get_categories", q))["selected"][0][
                        "category"
                    ],
                    "Only B",
                )
                await self.call(
                    other,
                    "get_categories",
                    {"bank": "vtb", "period": "2030-01"},
                    error=True,
                )
                await self.call(
                    other,
                    "confirm_categories",
                    {**req, "person_key": "primary"},
                    error=True,
                )
        # A separately implemented Node MCP client with a distinct IdP client_id shares the catalog.
        p = await asyncio.create_subprocess_exec(
            "node",
            str(ROOT / "tests/mcp_reader.mjs"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(
            p.communicate(
                json.dumps(
                    {
                        "port": self.port,
                        "path": "/stage-test/mcp",
                        "token": self.token(client_id="two"),
                        "expected": "Synthetic fuel",
                    }
                ).encode()
            ),
            timeout=15,
        )
        self.assertEqual(p.returncode, 0, err.decode(errors="replace"))
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM daily_notifications").fetchone()[0], 0
            )
        self.assertTrue((self.root / "data.json").exists())
        self.assertGreaterEqual(len(self.writes), 4)

    async def test_preview_has_only_six_read_tools_on_old_database(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("DROP TABLE offer_drafts")
            con.execute("DROP TABLE selection_calendar")
            con.execute("DROP TABLE weekly_banks")
        self.config.update(
            read_only=True,
            catalog_db_path=str(self.db),
            only_profile="primary",
            subject_profiles={"A": "primary"},
            client_scopes={"one": [READ]},
        )
        (self.root / "mcp-private.json").write_text(json.dumps(self.config))
        self.proc = subprocess.Popen(
            self.cmd,
            cwd=ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            try:
                r = await self.http.get(
                    "/.well-known/oauth-protected-resource/stage-test/mcp"
                )
                if r.status_code == 200:
                    break
            except httpx.ConnectError:
                pass
            if self.proc.poll() is not None:
                self.fail("Preview startup failed")
            await asyncio.sleep(0.05)
        else:
            self.fail("Preview did not become ready")
        self.assertEqual(r.json()["scopes_supported"], [READ])
        async with self.session(self.token()) as (s, _):
            self.assertEqual(len((await s.list_tools()).tools), 6)
            data = await self.call(
                s, "get_categories", {"bank": "alfa", "period": "2030-01"}
            )
            self.assertFalse(data["weekly_supported"])
            self.assertFalse(data["offers_supported"])
            await self.call(s, "confirm_categories", {}, error=True)
        r = await self.http.post(
            "/stage-test/mcp",
            headers={"Authorization": "Bearer " + self.token(sub="B")},
        )
        self.assertEqual(r.status_code, 401)
