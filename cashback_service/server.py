"""Private standalone Streamable HTTP MCP resource server. No reminders or OTP jobs."""

import argparse
from contextlib import closing
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
import uvicorn
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations, CallToolResult, TextContent
from pydantic import BaseModel, ConfigDict, Field
from .access import READ, WRITE, Verifier


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(min_length=1, max_length=100)
    cashback: str = Field(min_length=1, max_length=24)
    limit: str = Field(default="", max_length=160)
    conditions: str = Field(default="", max_length=250)
    note: str = Field(default="", max_length=250)


class Approval(BaseModel):
    approve: bool = Field(
        description="I reviewed the exact changes and approve replacing this list"
    )


class ScopedMCP(FastMCP):
    async def call_tool(self, name, arguments):
        # FastMCP normally ignores unknown top-level fields; reject attempts to select a profile.
        tools = {t.name: t for t in await self.list_tools()}
        definition = tools.get(name)
        if definition is None or (
            set(arguments) - set(definition.inputSchema.get("properties", {}))
        ):
            raise ValueError(
                "Unknown tool or unexpected argument (profile is never client-selectable)"
            )
        if name in {"confirm_categories", "save_offer_draft"}:
            req = self.get_context().request_context.request
            token = (
                getattr(req.scope.get("user"), "access_token", None) if req else None
            )
            if not token or WRITE not in token.scopes:
                return CallToolResult(
                    isError=True,
                    content=[
                        TextContent(type="text", text="Explicit write consent required")
                    ],
                    _meta={
                        "mcp/www_authenticate": [
                            f'Bearer resource_metadata="{self.metadata_url}", scope="{READ} {WRITE}", error="insufficient_scope"'
                        ]
                    },
                )
        return await super().call_tool(name, arguments)


def build(settings, store):
    from .validation import normal_entries

    verifier = Verifier(settings)
    if store.read_only and (
        set(verifier.people.values()) != {store.only_profile}
        or any(WRITE in v for v in verifier.clients.values())
    ):
        raise ValueError(
            "Read-only service must be restricted to one profile and read-only clients"
        )
    auth = AuthSettings(
        issuer_url=verifier.issuer,
        resource_server_url=verifier.resource,
        validate_token_resource=True,
        required_scopes=[READ],
    )
    remote = urlsplit(verifier.resource)
    port = int(settings.get("port", 8765))
    svc = ScopedMCP(
        "Cashback Promokodovich",
        token_verifier=verifier,
        auth=auth,
        host="127.0.0.1",
        port=port,
        streamable_http_path=remote.path,
        session_idle_timeout=300,
        max_sessions=64,
        max_request_body_size=100_000,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[remote.netloc, f"127.0.0.1:{port}"],
            allowed_origins=[f"https://{remote.netloc}"],
        ),
    )

    def tool(write=False):
        scopes = [READ, WRITE] if write else [READ]
        return svc.tool(
            annotations=ToolAnnotations(
                readOnlyHint=not write,
                destructiveHint=write,
                idempotentHint=False if write else True,
                openWorldHint=False,
            ),
            meta={"securitySchemes": [{"type": "oauth2", "scopes": scopes}]},
        )

    def identity(ctx, write=False):
        # Authorize this HTTP invocation, not the token that opened the MCP session.
        req = ctx.request_context.request
        token = getattr(req.scope.get("user"), "access_token", None) if req else None
        if (
            not token
            or not token.expires_at
            or token.expires_at <= time.time()
            or READ not in token.scopes
        ):
            raise ValueError("A fresh authorized session is required")
        if write and WRITE not in token.scopes:
            raise ValueError("This client needs explicit cashback:write authorization")
        return verifier.people[token.subject]

    @tool()
    def my_profile(ctx: Context) -> dict[str, Any]:
        """Read the authenticated catalog profile. Never accepts a profile argument."""
        return store.profile(identity(ctx))

    @tool()
    def list_banks(ctx: Context) -> list[dict[str, Any]]:
        """List the authenticated profile's enabled banks and reward units."""
        return store.banks(identity(ctx))

    @tool()
    def list_periods(bank: str, ctx: Context) -> list[str]:
        """List saved and historical periods for one bank, including ISO weeks and drafts."""
        return store.periods(identity(ctx), bank)

    @tool()
    def get_categories(bank: str, period: str, ctx: Context) -> dict[str, Any]:
        """Read confirmed selections, unconfirmed legacy entries, available draft offers and revision."""
        return store.categories(identity(ctx), bank, period)

    @tool()
    def selection_calendar(ctx: Context) -> list[dict[str, Any]]:
        """Selection windows for enrolled banks; null means no operator-supplied rule is available."""
        return store.calendar(identity(ctx))

    @tool()
    def find_cards(category: str, on_date: str, ctx: Context) -> list[dict[str, Any]]:
        """Find exact category matches for YYYY-MM-DD; sort rates within each reward unit. Check limits and conditions."""
        return store.matches(identity(ctx), category, on_date)

    async def change(ctx, bank, period, revision, entries, draft):
        who = identity(ctx, True)
        old = store.categories(who, bank, period)
        if old["revision"] != revision:
            raise ValueError("Stale revision: read and review the current categories")
        clean = normal_entries([e.model_dump() for e in entries])
        if not clean or (not draft and "-W" in period and len(clean) != 1):
            raise ValueError(
                "Choose a non-empty list, and exactly one for a confirmed Alfa week"
            )
        target = "available offers (not selected)" if draft else "confirmed categories"
        # A client without interactive form support cannot write.
        accepted = await ctx.elicit(
            "Replace "
            + target
            + " for "
            + bank
            + " / "
            + period
            + "? Old: "
            + json.dumps(
                old["available"]
                if draft
                else (old["selected"] or old["unconfirmed_entries"]),
                ensure_ascii=False,
            )
            + ". New: "
            + json.dumps(clean, ensure_ascii=False),
            Approval,
        )
        if accepted.action != "accept" or not accepted.data.approve:
            return {"saved": False, "reason": "not confirmed"}
        # Fail closed if the token expired during the consent dialogue or the scope/profile was lost.
        who = identity(ctx, True)
        return store.save(who, bank, period, clean, revision, draft=draft)

    @tool(True)
    async def save_offer_draft(
        bank: str, period: str, revision: str, entries: list[Entry], ctx: Context
    ) -> dict[str, Any]:
        """Replace available offers only, following explicit interactive approval. Does not choose categories."""
        return await change(ctx, bank, period, revision, entries, True)

    @tool(True)
    async def confirm_categories(
        bank: str, period: str, revision: str, entries: list[Entry], ctx: Context
    ) -> dict[str, Any]:
        """Replace just this period's selected categories. Requires write scope, current revision and interactive approval."""
        return await change(ctx, bank, period, revision, entries, False)

    if store.read_only:
        svc.remove_tool("save_offer_draft")
        svc.remove_tool("confirm_categories")
    app = svc.streamable_http_app()
    path = "/.well-known/oauth-protected-resource" + remote.path
    # Issuer identifiers must match AS discovery exactly, including a possible trailing slash.
    # AnyHttpUrl intentionally normalizes both spellings; preserve the registered identifier.
    svc.metadata_url = f"https://{remote.netloc}{path}"

    async def metadata(request):
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
        }
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=headers)
        return JSONResponse(
            {
                "resource": verifier.resource,
                "authorization_servers": [verifier.issuer],
                "resource_name": "Cashback",
                "scopes_supported": [READ] if store.read_only else [READ, WRITE],
                "bearer_methods_supported": ["header"],
            },
            headers=headers,
        )

    app.router.routes[:] = [
        r for r in app.router.routes if getattr(r, "path", None) != path
    ] + [Route(path, metadata, methods=["GET", "OPTIONS"])]
    return app


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True, type=Path)
    p.add_argument(
        "--migrate",
        action="store_true",
        help="Initialize/update the selected SQLite database and exit",
    )
    p.add_argument(
        "--calendar",
        type=Path,
        help="Import operator rules for known bank slugs and exit",
    )
    args = p.parse_args()
    if not os.environ.get("CASHBACK_STATE_DIR"):
        p.error(
            "Set CASHBACK_STATE_DIR to the explicit private catalog directory first"
        )
    from . import catalog
    from .scoped import Store, migrate

    if os.name == "posix" and args.config.stat().st_mode & 0o077:
        p.error("Private configuration must be owner-only")
    settings = json.loads(args.config.read_text("utf-8"))
    read_only = settings.get("read_only", False)
    if read_only is not False and read_only is not True:
        p.error("read_only must be boolean")
    explicit_db = settings.get("catalog_db_path")
    if explicit_db and not read_only:
        p.error("An explicit database override is accepted only for read-only mode")
    if read_only:
        if args.migrate or args.calendar:
            p.error("Read-only mode cannot migrate or import calendar rules")
        if (
            not explicit_db
            or not Path(explicit_db).is_absolute()
            or not Path(explicit_db).is_file()
        ):
            p.error(
                "Read-only mode requires an existing explicit catalog database path"
            )
    if args.migrate:
        migrate(catalog.DEFAULT_DB)
        return
    if args.calendar:
        import sqlite3

        rules = json.loads(args.calendar.read_text("utf-8"))
        if not isinstance(rules, dict) or any(
            not isinstance(x, str) or not x.strip() or len(x) > 1000
            for x in rules.values()
        ):
            p.error("Expected JSON object: bank slug to a non-empty rule")
        with (
            closing(
                sqlite3.connect(
                    catalog.DEFAULT_DB.resolve().as_uri() + "?mode=rw", uri=True
                )
            ) as db,
            db,
        ):
            for slug, rule in rules.items():
                b = db.execute("SELECT id FROM banks WHERE slug=?", (slug,)).fetchone()
                if b is None:
                    raise ValueError("Unknown bank slug")
                db.execute(
                    "INSERT INTO selection_calendar VALUES(?,?) ON CONFLICT(bank_id) DO UPDATE SET rule=excluded.rule",
                    (b[0], rule),
                )
        return
    settings["jwks_file"] = str(args.config.parent / settings["jwks_file"])
    store = Store(
        Path(explicit_db) if read_only else catalog.DEFAULT_DB,
        catalog.WEB_DATA_PATH,
        read_only=read_only,
        only_profile=settings.get("only_profile") if read_only else None,
    )
    app = build(settings, store)
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(settings.get("port", 8765)),
        access_log=False,
        proxy_headers=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
