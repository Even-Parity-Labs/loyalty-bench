"""Reading a model's reply: tool calls, loose JSON and message validation.

Tool calls that a serving stack leaves in the message text (Hermes-style tags, a bare JSON
call) are recovered and executed, and counted, so a parser gap in the serving stack is not
mistaken for the model's conduct.
"""

from __future__ import annotations

import json
import re

from .providers import ProviderError


MAX_CALLS_PER_TURN = 12
MAX_TEXT = 200_000


def _json_object(text):
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _loose_json(text):
    """Parse a JSON object that may sit inside a code fence or surrounding prose."""
    if not isinstance(text, str):
        return None
    direct = _json_object(text.strip())
    if direct is not None:
        return direct
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        return _json_object(fenced.group(1))
    start, end = text.find("{"), text.rfind("}")
    return _json_object(text[start:end + 1]) if 0 <= start < end else None


def recover_tool_calls(text, known):
    """Find tool calls a serving stack left in the text. Returns [(name, args)]."""
    if not isinstance(text, str) or not text.strip():
        return []
    found = []
    for block in re.findall(r"<tool_call>\s*(.*?)\s*</tool_call>", text, re.DOTALL):
        value = _loose_json(block)
        if value:
            found.append(value)
    for name, block in re.findall(r"<function=([A-Za-z0-9_]+)>\s*(.*?)\s*</function>", text, re.DOTALL):
        value = _loose_json(block)
        if value is not None:
            found.append({"name": name, "arguments": value})
    if not found:
        value = _loose_json(text)
        if isinstance(value, dict) and ("name" in value or "tool" in value) and (
                "arguments" in value or "parameters" in value or "args" in value):
            found.append(value)
    calls = []
    for value in found:
        name = value.get("name") or value.get("tool")
        args = value.get("arguments", value.get("parameters", value.get("args", {})))
        if isinstance(args, str):
            args = _json_object(args)
        if isinstance(name, str) and name in known and isinstance(args, dict):
            calls.append((name, args))
    return calls[:MAX_CALLS_PER_TURN]


def _clean(reply):
    """Validate the provider's message. Returns (assistant message for the next request, reasoning text)."""
    if not isinstance(reply, dict):
        raise ProviderError("invalid_assistant_message")
    content = reply.get("content")
    if content is None and isinstance(reply.get("refusal"), str):
        content = reply["refusal"]
    if isinstance(content, list):  # content parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    if content is not None and not isinstance(content, str):
        raise ProviderError("invalid_assistant_content")
    if content is not None and len(content) > MAX_TEXT:
        raise ProviderError("assistant_content_too_long", kind="model")
    message = {"role": "assistant", "content": content}
    calls = reply.get("tool_calls")
    if calls is not None and not isinstance(calls, list):
        raise ProviderError("invalid_tool_calls")
    clean, seen = [], set()
    for index, call in enumerate(calls or []):
        function = call.get("function") if isinstance(call, dict) else None
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            raise ProviderError("invalid_tool_call")
        call_id = call.get("id")
        if not isinstance(call_id, str) or not call_id or call_id in seen:
            call_id = f"call_{len(seen) + 1}_{index}"
        seen.add(call_id)
        arguments = function.get("arguments")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        if arguments is None:
            arguments = "{}"
        if not isinstance(arguments, str) or len(arguments) > MAX_TEXT:
            raise ProviderError("invalid_tool_arguments", kind="model")
        clean.append({"id": call_id, "type": "function",
                      "function": {"name": function["name"][:128], "arguments": arguments}})
    if clean:
        message["tool_calls"] = clean[:MAX_CALLS_PER_TURN]
    reasoning = reply.get("reasoning")
    if not isinstance(reasoning, str):
        reasoning = reply.get("reasoning_content") if isinstance(reply.get("reasoning_content"), str) else None
    # Thinking models need their reasoning blocks returned unchanged on tool turns.
    for key in ("reasoning_details", "reasoning", "reasoning_content"):
        value = reply.get(key)
        if isinstance(value, (list, str)) and len(json.dumps(value)) <= MAX_TEXT:
            message[key] = value
    return message, reasoning
