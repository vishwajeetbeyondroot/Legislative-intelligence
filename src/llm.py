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


def complete_json(system: str, user: str) -> dict | None:
    global last_error
    last_error = ""
    if not configured():
        last_error = "No API key is set."
        return None
    try:
        content = _post(system, user, force_json=True)
    except urllib.error.HTTPError as exc:
        if exc.code != 400:
            last_error = f"Model request failed ({exc.code})."
            return None
        try:
            content = _post(system, user, force_json=False)
        except urllib.error.HTTPError as inner:
            last_error = f"Model request failed ({inner.code})."
            return None
        except Exception as inner:
            last_error = f"Model request failed ({inner.__class__.__name__})."
            return None
    except Exception as exc:
        last_error = f"Model request failed ({exc.__class__.__name__})."
        return None
    return _parse_json(content)


def _post(system: str, user: str, force_json: bool) -> str:
    body = {
        "model": model_name(),
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if force_json:
        body["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(
        f"{_base()}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload["choices"][0]["message"]["content"]


def _parse_json(content: str) -> dict | None:
    global last_error
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            last_error = "The model did not return JSON."
            return None
        try:
            parsed = json.loads(content[start : end + 1])
        except json.JSONDecodeError:
            last_error = "The model did not return JSON."
            return None
    if not isinstance(parsed, dict):
        last_error = "The model did not return a JSON object."
        return None
    return parsed
