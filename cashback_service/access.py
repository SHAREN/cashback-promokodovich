"""OAuth resource-server boundary. Authentication and refresh belong to the IdP."""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit
import jwt
from mcp.server.auth.provider import AccessToken

READ = "cashback:read"
WRITE = "cashback:write"


def api_url(text, resource=False):
    u = urlsplit(text)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username
        or u.password
        or u.fragment
        or u.query
    ):
        raise ValueError("Expected a canonical HTTPS URL")
    if resource and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/mcp", u.path):
        raise ValueError("Resource URL must end in /mcp")
    return text


class Verifier:
    def __init__(self, settings):
        self.issuer = api_url(settings["issuer"])
        self.resource = api_url(settings["resource"], True)
        # Local, operator-provisioned trust material. Never follow a token-supplied URL.
        self.keys = {}
        for key in json.loads(Path(settings["jwks_file"]).read_text("utf-8"))["keys"]:
            if (
                key.get("kty") != "RSA"
                or key.get("use", "sig") != "sig"
                or key.get("alg", "RS256") != "RS256"
            ):
                continue
            if "d" in key or not key.get("kid") or key["kid"] in self.keys:
                raise ValueError("Invalid or duplicate public key")
            pub = jwt.PyJWK.from_dict(key, algorithm="RS256").key
            if pub.key_size < 2048:
                raise ValueError("Invalid issuer public key size")
            self.keys[key["kid"]] = pub
        self.people = settings["subject_profiles"]
        self.clients = settings["client_scopes"]
        if (
            not self.keys
            or not self.people
            or not self.clients
            or not all(isinstance(v, str) and v for v in self.people.values())
        ):
            raise ValueError("Incomplete OAuth trust configuration")
        if not all(
            isinstance(v, list) and READ in v and set(v) <= {READ, WRITE}
            for v in self.clients.values()
        ):
            raise ValueError("Client grants must explicitly allow cashback scopes")

    async def verify_token(self, token):
        try:
            if len(token) > 16384:
                return None
            h = jwt.get_unverified_header(token)
            if (
                str(h.get("typ", "")).lower() not in {"at+jwt", "application/at+jwt"}
                or h.get("alg") != "RS256"
            ):
                return None
            c = jwt.decode(
                token,
                self.keys[h["kid"]],
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.resource,
                options={
                    "require": [
                        "exp",
                        "iat",
                        "sub",
                        "iss",
                        "aud",
                        "client_id",
                        "jti",
                        "scope",
                    ]
                },
            )
            if (
                c["sub"] not in self.people
                or c["client_id"] not in self.clients
                or not isinstance(c["scope"], str)
            ):
                return None
            scopes = sorted(
                set(c["scope"].split()).intersection(self.clients[c["client_id"]])
            )
            return AccessToken(
                token=token,
                client_id=c["client_id"],
                subject=c["sub"],
                resource=self.resource,
                scopes=scopes,
                expires_at=c["exp"],
                claims={"iss": self.issuer},
            )
        except (jwt.PyJWTError, KeyError, ValueError, TypeError, OverflowError):
            return None
