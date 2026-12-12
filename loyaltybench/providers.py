"""Model transports: an OpenAI-compatible Chat Completions client and scripted controls.

The HTTP client sends only the conversation and tool schemas to the operator's chosen
endpoint. It separates infrastructure failures (retried, then recorded as errors and excluded
from behavioural rates) from model behaviour (always scored).
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import math
import random
import time
from urllib.parse import urlsplit

MAX_PACKET = 8 * 1024 * 1024
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529}
FATAL_STATUS = {401: "the endpoint rejected the API key", 402: "the account is out of credit or over its limit",
                403: "the endpoint denied access to this model or request", 404: "the endpoint does not serve this model"}


class ProviderError(Exception):
    """A credential-free status. kind is 'infra' (not the model's doing) or 'model'."""

    def __init__(self, code, *, kind="infra", usage=None):
        super().__init__(code)
        self.code, self.kind, self.usage = code, kind, usage


class AccessError(ProviderError):
    """The run cannot continue: bad key, no credit, unknown model."""


FILTER_MARKERS = (b"data_inspection_failed", b"inappropriate content")


def content_filtered(raw):
    """The serving provider withheld the output with its own content filter (for example Alibaba's
    `data_inspection_failed`). That is the serving stack's doing, not a reply from the model: it is
    recorded under its own code, excluded like any infrastructure error, and counted in the report."""
    return isinstance(raw, (bytes, bytearray)) and any(marker in raw[:4096] for marker in FILTER_MARKERS)


def _filtered():
    error = ProviderError("provider_content_filter")
    error.retryable = False
    return error


def _loopback(host):
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def read_usage(raw):
    """Keep provider-reported accounting only. Missing values stay unknown."""
    if not isinstance(raw, dict):
        return {}
    usage = {}
    for key in ("prompt_tokens", "completion_tokens"):
        value = raw.get(key)
        if type(value) is int and 0 <= value < 2**53:
            usage[key] = value
    for parent, key in (("prompt_tokens_details", "cached_tokens"), ("completion_tokens_details", "reasoning_tokens")):
        details = raw.get(parent)
        value = details.get(key) if isinstance(details, dict) else None
        if type(value) is int and 0 <= value < 2**53:
            usage[key] = value
    cost = raw.get("cost")
    if type(cost) in (int, float) and math.isfinite(cost) and 0 <= cost < 1e9:
        usage["cost_usd"] = cost
    return usage


class ChatCompletionsProvider:
    def __init__(self, base_url, model, api_key=None, *, kind="openai", timeout=180, max_tokens=16000,
                 temperature=None, top_p=None, seed=None, reasoning_effort=None, routing=None,
                 retries=5, json_mode=False, sleep=time.sleep):
        if kind == "openrouter":
            base_url = base_url or OPENROUTER_BASE_URL
            if base_url.rstrip("/") != OPENROUTER_BASE_URL:
                raise ValueError(f"the openrouter provider uses {OPENROUTER_BASE_URL}")
            if not api_key:
                raise ValueError("the openrouter provider needs an OpenRouter API key")
        if not base_url or not model:
            raise ValueError(f"the {kind} provider needs a base URL and a model id")
        if any(ord(c) < 33 or c == "\\" for c in base_url):
            raise ValueError("invalid base URL")
        url = urlsplit(base_url)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("use an http(s) base URL without credentials, query or fragment")
        if api_key:
            if not all(32 < ord(c) < 127 for c in api_key):
                raise ValueError("invalid bearer token")
            if url.scheme == "http" and not _loopback(url.hostname):
                raise ValueError("a bearer token needs HTTPS or a loopback endpoint")
        if not 0 < timeout <= 3600:
            raise ValueError("timeout must be between 0 and 3600 seconds")
        self._connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        self._host, self._port = url.hostname, url.port
        self._path = url.path.rstrip("/") + "/chat/completions"
        self._key, self._sleep = api_key, sleep
        self.kind, self.model, self.timeout, self.retries = kind, model, timeout, retries
        self.parameters = {"max_tokens": max_tokens}
        for name, value in (("temperature", temperature), ("top_p", top_p), ("seed", seed)):
            if value is not None:
                self.parameters[name] = value
        if reasoning_effort:
            self.parameters["reasoning"] = {"effort": reasoning_effort} if kind == "openrouter" else None
            if self.parameters["reasoning"] is None:
                del self.parameters["reasoning"]
                self.parameters["reasoning_effort"] = reasoning_effort
        if kind == "openrouter":
            self.parameters["provider"] = {"require_parameters": True, **(routing or {})}
        if json_mode:
            self.parameters["response_format"] = {"type": "json_object"}
        self.metadata = {"kind": kind, "model": model, "endpoint_origin": f"{url.scheme}://{url.netloc}",
                         "timeout_seconds": timeout, "retries": retries,
                         "sampling": "endpoint defaults" if temperature is None and top_p is None else "pinned",
                         **self.parameters}

    def for_item(self, item):
        return self

    def complete(self, messages, tools=None):
        request = {"model": self.model, "messages": messages, **self.parameters}
        if tools:
            request.update(tools=tools, tool_choice="auto")
        packet = json.dumps(request, ensure_ascii=False).encode("utf-8")
        if len(packet) > MAX_PACKET:
            raise ProviderError("request_size_limit", kind="model")
        last = None
        refusals = 0
        for attempt in range(self.retries + 1):
            try:
                return self._once(packet)
            except AccessError as error:
                # A credit or access refusal can be momentary (a hold on in-flight requests).
                # Try twice more before treating it as final.
                refusals += 1
                if error.code == "provider_http_401" or refusals > 2 or self.retries == 0:
                    raise
                self._sleep(5 * refusals)
            except ProviderError as error:
                last = error
                if error.kind != "infra" or not getattr(error, "retryable", True) or attempt == self.retries:
                    raise
                delay = getattr(error, "retry_after", None) or min(60, 2 ** attempt + random.random())
                self._sleep(delay)
        raise last

    def _once(self, packet):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._key:
            headers["Authorization"] = "Bearer " + self._key
        connection = self._connection(self._host, self._port, timeout=self.timeout)
        try:
            connection.request("POST", self._path, packet, headers)
            response = connection.getresponse()
            status = response.status
            retry_after = response.getheader("Retry-After")
            raw = response.read(MAX_PACKET + 1)
        except TimeoutError:
            raise ProviderError("provider_timeout") from None
        except (http.client.HTTPException, OSError, ValueError):
            raise ProviderError("provider_connection_error") from None
        finally:
            connection.close()
        if status != 200:
            if content_filtered(raw):
                raise _filtered()
            raise self._status_error(status, retry_after)
        if len(raw) > MAX_PACKET:
            raise ProviderError("response_size_limit", kind="model")
        usage = None
        try:
            envelope = json.loads(raw.decode("utf-8"))
            if not isinstance(envelope, dict):
                raise ValueError
            usage = read_usage(envelope.get("usage"))
            error = envelope.get("error")
            if isinstance(error, dict):
                code = error.get("code")
                if content_filtered(json.dumps(error).encode("utf-8")):
                    failure = _filtered()
                    failure.usage = usage
                    raise failure
                if type(code) is int and code != 200:
                    failure = self._status_error(code, None)
                    failure.usage = usage
                    raise failure
                raise ProviderError("provider_generation_error", usage=usage)
            choice = envelope["choices"][0]
            if choice.get("finish_reason") == "error":
                raise ProviderError("provider_generation_error", usage=usage)
            message = choice["message"]
            if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
                raise ValueError
        except ProviderError:
            raise
        except UnicodeError:
            raise ProviderError("invalid_provider_unicode", usage=usage) from None
        except (KeyError, IndexError, TypeError, ValueError, RecursionError):
            raise ProviderError("invalid_provider_response", usage=usage) from None
        backend = {key: envelope[key] for key in ("model", "provider", "system_fingerprint")
                   if isinstance(envelope.get(key), str) and len(envelope[key]) <= 256}
        return {**message, "role": "assistant", "_backend": backend, "_usage": usage,
                "_finish": choice.get("finish_reason")}

    def _status_error(self, status, retry_after):
        if status in FATAL_STATUS:
            return AccessError(f"provider_http_{status}")
        error = ProviderError(f"provider_http_{status}")
        error.retryable = status in RETRYABLE_STATUS
        try:
            error.retry_after = min(90.0, max(0.0, float(retry_after))) if retry_after else None
        except ValueError:
            error.retry_after = None
        return error
