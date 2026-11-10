"""Writers for the status message: a template (no network), DeepSeek and Claude (HTTPS, standard library only).

Network calls live here and are used only by the separate reporter tool, never by `python -m etl.eric` or the Checker.
Claude is called over plain HTTPS instead of the Anthropic SDK because the SDK needs a newer Python than the 3.8 this project
targets. Keys are read from environment variables on the machine that runs the reporter, and are never written to a file,
a log or an error message. Model names and endpoints are settings (environment variables), not code.

    DEEPSEEK_API_KEY, ERIC_DEEPSEEK_MODEL (default deepseek-chat; on Azure, the deployment name),
    ERIC_DEEPSEEK_URL (default https://api.deepseek.com; a full URL that already contains /chat/completions is used as is),
    ERIC_DEEPSEEK_AUTH (bearer, the default, or api-key for Azure)
    ANTHROPIC_API_KEY, ERIC_CLAUDE_MODEL (default claude-opus-5-5)
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from watch.report import SYSTEM_PROMPT, build_user_prompt, template_report

Transport = Callable[[str, Dict[str, str], bytes, float], bytes]

DEFAULT_TIMEOUT_S = 30.0
MAX_ERROR_CHARS = 160


class ProviderError(Exception):
    """A call failed. The message never contains the key."""


def urllib_transport(url: str, headers: Dict[str, str], body: bytes, timeout: float) -> bytes:
    if not url.startswith("https://"):
        raise ProviderError("refusing a non-HTTPS endpoint")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (scheme checked above)
            data: bytes = resp.read()
            return data
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError("network error: " + type(exc).__name__) from None


class Writer:
    name = "writer"
    tokens_in = 0
    tokens_out = 0

    def available(self) -> bool:
        return True

    def prompts(self, payload: Dict[str, Any]) -> Tuple[str, str]:
        return SYSTEM_PROMPT, build_user_prompt(payload)

    def write(self, payload: Dict[str, Any], timeout: float = DEFAULT_TIMEOUT_S) -> str:
        raise NotImplementedError

    def complete(self, system: str, user: str, timeout: float = DEFAULT_TIMEOUT_S) -> str:
        """Free-form completion for a system and user prompt (used by the Operator's chooser)."""
        raise NotImplementedError


class TemplateWriter(Writer):
    name = "template"

    def write(self, payload: Dict[str, Any], timeout: float = DEFAULT_TIMEOUT_S) -> str:
        return template_report(payload)


class _HttpWriter(Writer):
    key_env = ""

    def __init__(self, env: Optional[Mapping[str, str]] = None, transport: Transport = urllib_transport) -> None:
        self.env: Mapping[str, str] = os.environ if env is None else env
        self.transport = transport
        self.tokens_in = 0
        self.tokens_out = 0

    def _key(self) -> str:
        return self.env.get(self.key_env, "").strip()

    def available(self) -> bool:
        return bool(self._key())

    def _call(self, url: str, headers: Dict[str, str], body: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        key = self._key()
        if not key:
            raise ProviderError("no key set in " + self.key_env)
        try:
            raw = self.transport(url, headers, json.dumps(body).encode("utf-8"), timeout)
            out = json.loads(raw.decode("utf-8"))
        except ProviderError as exc:
            raise ProviderError(str(exc).replace(key, "***")[:MAX_ERROR_CHARS]) from None
        except ValueError:
            raise ProviderError("reply was not JSON") from None
        if not isinstance(out, dict):
            raise ProviderError("unexpected reply shape")
        return out


class DeepSeekWriter(_HttpWriter):
    name = "deepseek"
    key_env = "DEEPSEEK_API_KEY"

    def write(self, payload: Dict[str, Any], timeout: float = DEFAULT_TIMEOUT_S) -> str:
        system, user = self.prompts(payload)
        return self.complete(system, user, timeout)

    def complete(self, system: str, user: str, timeout: float = DEFAULT_TIMEOUT_S) -> str:
        base = self.env.get("ERIC_DEEPSEEK_URL", "https://api.deepseek.com").strip()
        url = base if "/chat/completions" in base else base.rstrip("/") + "/chat/completions"
        if self.env.get("ERIC_DEEPSEEK_AUTH", "bearer").lower() == "api-key":
            auth = {"api-key": self._key()}
        else:
            auth = {"Authorization": "Bearer " + self._key()}
        out = self._call(
            url,
            {"Content-Type": "application/json", **auth},
            {
                "model": self.env.get("ERIC_DEEPSEEK_MODEL", "deepseek-chat"),
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_tokens": 400,
                "stream": False,
            },
            timeout,
        )
        try:
            text = out["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("unexpected reply shape") from None
        usage = out.get("usage") or {}
        self.tokens_in += int(usage.get("prompt_tokens", 0) or 0)
        self.tokens_out += int(usage.get("completion_tokens", 0) or 0)
        if not isinstance(text, str):
            raise ProviderError("reply had no text")
        return text.strip()


class ClaudeWriter(_HttpWriter):
    name = "claude"
    key_env = "ANTHROPIC_API_KEY"

    def write(self, payload: Dict[str, Any], timeout: float = DEFAULT_TIMEOUT_S) -> str:
        system, user = self.prompts(payload)
        return self.complete(system, user, timeout)

    def complete(self, system: str, user: str, timeout: float = DEFAULT_TIMEOUT_S) -> str:
        base = self.env.get("ERIC_CLAUDE_URL", "https://api.anthropic.com").rstrip("/")
        out = self._call(
            base + "/v1/messages",
            {
                "Content-Type": "application/json",
                "x-api-key": self._key(),
                "anthropic-version": "2026-10-21",
            },
            {
                "model": self.env.get("ERIC_CLAUDE_MODEL", "claude-opus-5-5"),
                "max_tokens": 2000,
                "system": system,
                "messages": [{"role": "user", "content": user}],
                "output_config": {"effort": "low"},
            },
            timeout,
        )
        blocks = out.get("content")
        if not isinstance(blocks, list):
            raise ProviderError("unexpected reply shape")
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        usage = out.get("usage") or {}
        self.tokens_in += int(usage.get("input_tokens", 0) or 0)
        self.tokens_out += int(usage.get("output_tokens", 0) or 0)
        if not text.strip():
            raise ProviderError("reply had no text")
        return text.strip()
