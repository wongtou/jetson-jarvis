"""Sign in with ChatGPT for one local Jetson installation."""
import argparse
import base64
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import jwt
import requests

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = "openid profile email offline_access resource.invoke " + PLAN_SCOPE
DIRECTORY = Path.home() / ".config/jetson-voice/chatgpt-plan"
SESSION = DIRECTORY / "session.json"


class PlanAuthError(RuntimeError):
    pass


def save(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(data, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def lock():
    DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(DIRECTORY / "session.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as locked:
        fcntl.flock(locked, fcntl.LOCK_EX)
        yield


def exchange(data):
    response = requests.post(ISSUER + "/api/accounts/oauth/token", data=data,
                             allow_redirects=False, timeout=20)
    if response.status_code != 200:
        raise PlanAuthError(f"Token exchange failed (HTTP {response.status_code})")
    return response.json()


def record(client_id, subject, tokens, previous=None):
    previous = previous or {}
    scopes = tokens["scope"].split() if "scope" in tokens else previous.get("scopes", [])
    if PLAN_SCOPE not in scopes or "resource.invoke" not in scopes:
        raise PlanAuthError("ChatGPT plan usage permission was not granted")
    if tokens.get("token_type", "").lower() != "bearer" or not tokens.get("access_token"):
        raise PlanAuthError("Invalid OAuth token response")
    refresh = tokens.get("refresh_token") or previous.get("refresh_token")
    if not refresh:
        raise PlanAuthError("Missing renewable authorization")
    return dict(client_id=client_id, subject=subject, scopes=scopes, refresh_token=refresh,
                access_token=tokens["access_token"], expires_at=time.time() + int(tokens["expires_in"]))


def access_token():
    with lock():
        if not SESSION.is_file():
            raise PlanAuthError("ChatGPT authorization required")
        saved = json.loads(SESSION.read_text())
        if PLAN_SCOPE not in saved["scopes"]:
            raise PlanAuthError("Missing ChatGPT plan permission")
        if time.time() >= saved["expires_at"] - 90:
            tokens = exchange(dict(grant_type="refresh_token", client_id=saved["client_id"],
                                   refresh_token=saved["refresh_token"], resource=RESOURCE))
            saved = record(saved["client_id"], saved["subject"], tokens, saved)
            save(SESSION, saved)
        return saved["access_token"]


def verified_subject(id_token, client_id, nonce):
    keys = requests.get(ISSUER + "/.well-known/jwks.json", timeout=15)
    keys.raise_for_status()
    header = jwt.get_unverified_header(id_token)
    key = next((j for j in keys.json()["keys"] if j.get("kid") == header.get("kid")
                and j.get("kty") == "RSA" and j.get("use", "sig") == "sig"), None)
    if not key:
        raise PlanAuthError("Unknown identity signing key")
    public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(key))
    claims = jwt.decode(id_token, public_key, algorithms=["RS256"], issuer=ISSUER,
                        audience=client_id, options={"require": ["exp", "sub", "nonce"]})
    if not hmac.compare_digest(claims["nonce"], nonce):
        raise PlanAuthError("Identity nonce mismatch")
    return claims["sub"]


def sign_in(port):
    with lock():
        host = DIRECTORY / "host.json"
        if not host.exists():
            save(host, {"id": "urn:uuid:" + str(uuid4())})
        host_id = json.loads(host.read_text())["id"]
        previous = json.loads(SESSION.read_text()) if SESSION.exists() else {}
    verifier = secrets.token_urlsafe(48)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    origin = f"127.0.0.1:{port}"
    redirect = f"http://{origin}/auth/callback"
    params = dict(client_id=previous.get("client_id", "dynamic_agent_client"),
                  ext_agent_host_id=host_id, response_type="code", redirect_uri=redirect,
                  scope=SCOPES, resource=RESOURCE, state=state, nonce=nonce,
                  code_challenge_method="S256", code_challenge=challenge)
    if not previous:
        params["agent_name_hint"] = "Jetson Jarvis"
    finished = False
    authorized = False

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Callback URLs contain one-time credentials.

        def do_GET(self):
            nonlocal finished, authorized
            path = urlsplit(self.path)
            if self.headers.get("Host") != origin:
                return self.send_error(400)
            if path.path == "/start":
                self.send_response(302)
                self.send_header("Location", ISSUER + "/api/accounts/authorize?" + urlencode(params))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            q = parse_qs(path.query)
            if path.path != "/auth/callback" or q.get("state") != [state]:
                return self.send_error(404)
            finished = True
            try:
                if "error" in q or len(q.get("code", [])) != 1:
                    raise PlanAuthError("Authorization declined or incomplete")
                client = q.get("client_id", [previous.get("client_id")])[0]
                if not client or client == "dynamic_agent_client" or (previous and client != previous["client_id"]):
                    raise PlanAuthError("Invalid client registration")
                tokens = exchange(dict(grant_type="authorization_code", code=q["code"][0],
                                       code_verifier=verifier, client_id=client,
                                       redirect_uri=redirect, resource=RESOURCE))
                subject = verified_subject(tokens["id_token"], client, nonce)
                if previous and subject != previous["subject"]:
                    raise PlanAuthError("Unexpected account")
                session = record(client, subject, tokens)
                with lock():
                    save(SESSION, session)
                authorized = True
                message = "授权成功，可以关闭这个页面，返回贾维斯。"
            except Exception as exc:
                print(str(exc) if isinstance(exc, PlanAuthError) else type(exc).__name__, flush=True)
                message = "授权未完成，请返回贾维斯重试。"
            self.send_response(200 if authorized else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(message.encode())

    with HTTPServer(("127.0.0.1", port), Callback) as server:
        server.timeout = 2
        print(f"Open http://{origin}/start for Jetson Jarvis sign-in.", flush=True)
        end = time.monotonic() + 900
        while not finished and time.monotonic() < end:
            server.handle_request()
    return authorized


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18455)
    raise SystemExit(0 if sign_in(parser.parse_args().port) else 1)
