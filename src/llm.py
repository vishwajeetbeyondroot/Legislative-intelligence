import json
import os
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
last_error = ""


def load_env(path: Path | None = None) -> None:
    env_path = path or (ROOT / ".env")
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def configured() -> bool:
    load_env()
    return bool(_key())


def model_name() -> str:
    load_env()
    return os.environ.get("LLM_MODEL") or "gpt-4o-mini"


def _key() -> str:
    return (
        os.environ.get("LLM_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or os.environ.get("OPEN_API_KEY")
        or ""
    )


def _base() -> str:
    return (os.environ.get("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")


def complete_json(system: str, user: str, max_tokens: int = 900) -> dict | None:
    payload, error = request_json(system, user, max_tokens=max_tokens)
    global last_error
    last_error = error
    return payload


def request_json(system: str, user: str, max_tokens: int = 900) -> tuple[dict | None, str]:
    """Return the parsed object and an error string. Safe to call from worker threads."""
    if not configured():
        return None, "No API key is set."
    try:
        content = _post(system, user, force_json=True, max_tokens=max_tokens)
    except urllib.error.HTTPError as exc:
        if exc.code != 400:
            return None, _http_error(exc)
        try:
            content = _post(system, user, force_json=False, max_tokens=max_tokens)
        except urllib.error.HTTPError as inner:
            return None, _http_error(inner)
        except Exception as inner:
            return None, _failure(inner)
    except urllib.error.URLError as exc:
        if "timed out" in str(getattr(exc, "reason", exc)).lower():
            return None, _failure(exc)
        try:
            content = _post(system, user, force_json=True, max_tokens=max_tokens)
        except Exception as inner:
            return None, _failure(inner)
    except Exception as exc:
        return None, _failure(exc)
    return _parse_json(content)


def _failure(exc: Exception) -> str:
    reason = getattr(exc, "reason", None)
    detail = " ".join(str(reason or exc).split())[:180]
    return f"Model request failed ({exc.__class__.__name__}: {detail})."


def _http_error(exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        detail = " ".join(exc.read().decode("utf-8", "replace").split())[:160]
    except Exception:
        detail = ""
    if detail:
        return f"Model request failed ({exc.code}): {detail}"
    return f"Model request failed ({exc.code})."


def _post(system: str, user: str, force_json: bool, max_tokens: int) -> str:
    body = {
        "model": model_name(),
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if force_json:
        body["response_format"] = {"type": "json_object"}
    payload_bytes = json.dumps(body).encode("utf-8")
    last_error_exc: Exception | None = None
    for _attempt in range(4):
        request = urllib.request.Request(
            f"{_base()}/chat/completions",
            data=payload_bytes,
            headers={"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return payload["choices"][0]["message"]["content"]
        except urllib.error.URLError as exc:
            # Windows sometimes assigns a blocked local port (WinError 10013).
            # The next attempt gets a different port, so retry immediately.
            last_error_exc = exc
            if "10013" not in str(getattr(exc, "reason", exc)):
                raise
    if last_error_exc is not None:
        raise last_error_exc
    raise urllib.error.URLError("Model request failed")


def _parse_json(content: str) -> tuple[dict | None, str]:
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return None, "The model did not return JSON."
        try:
            parsed = json.loads(content[start : end + 1])
        except json.JSONDecodeError:
            return None, "The model did not return JSON."
    if not isinstance(parsed, dict):
        return None, "The model did not return a JSON object."
    return parsed, ""
