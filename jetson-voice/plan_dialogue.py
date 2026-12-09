"""Text dialogue using the user's authorized ChatGPT plan."""
import json
from pathlib import Path

import requests

from plan_auth import RESOURCE, PlanAuthError, access_token
from service_errors import ServiceFailure
from voice_settings import read_profile


def failure(status, code):
    if status == 429 or "usage_limit" in code or code in ("rate_limit_exceeded", "insufficient_quota"):
        return ServiceFailure("chat", "limit")
    if status in (401, 403) or code in ("invalid_token", "insufficient_scope"):
        return ServiceFailure("chat", "access")
    if status in (408, 502, 503, 504):
        return ServiceFailure("chat", "network")
    return ServiceFailure("chat", "service")


def read_reply(events, checkpoint=None):
    parts = []
    for line in events:
        if checkpoint:
            checkpoint()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if not data or data == b"[DONE]":
            continue
        event = json.loads(data)
        kind = event.get("type")
        if kind == "response.output_text.delta":
            parts.append(event["delta"])
        elif kind in ("response.failed", "response.incomplete", "error"):
            error = (event.get("response") or {}).get("error") or event.get("error") or event
            raise failure(0, str(error.get("code", "")))
        elif kind == "response.completed":
            text = "".join(parts).strip()
            if text:
                return {"role": "assistant", "content": text}
            raise ServiceFailure("chat", "service")
    raise ServiceFailure("chat", "network")


def request_plan_reply(question, history, instructions, model_file, *, checkpoint=None):
    try:
        model, effort = read_profile(Path(model_file))
    except (FileNotFoundError, ValueError) as exc:
        raise ServiceFailure("chat", "access") from exc
    return request_text(question, history, instructions, model, effort, checkpoint=checkpoint)


def request_text(question, history, instructions, model, effort=None, *, checkpoint=None):
    messages = [{"role": m["role"], "content": m["content"]} for m in [*history, question]]
    body = {"model": model, "instructions": instructions, "input": messages,
            "store": False, "stream": True}
    if effort is not None:
        body["reasoning"] = {"effort": effort}
    try:
        token = access_token()
        if checkpoint:
            checkpoint()
        def use_plan(request):
            # Explicit auth also prevents requests from substituting ~/.netrc credentials.
            request.headers["Authorization"] = "Bearer " + token
            return request

        with requests.post(RESOURCE + "/responses", json=body, stream=True, auth=use_plan,
                           allow_redirects=False, timeout=(10, 75)) as response:
            if response.status_code != 200:
                try:
                    code = response.json().get("error", {}).get("code") or ""
                except (ValueError, AttributeError):
                    code = ""
                raise failure(response.status_code, code)
            return read_reply(response.iter_lines(), checkpoint)
    except PlanAuthError as exc:
        raise ServiceFailure("chat", "access") from exc
    except requests.RequestException as exc:
        raise ServiceFailure("chat", "network") from exc
