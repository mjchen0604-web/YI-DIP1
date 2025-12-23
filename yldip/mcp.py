from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional

from flask import Blueprint, Response, jsonify, request

from .mcp_settings import load_mcp_settings
from .mcp_translate import ProviderError, translate_text


mcp_bp = Blueprint("mcp", __name__, url_prefix="/mcp")

_SESSIONS: Dict[str, "_SseSession"] = {}
_SESSIONS_LOCK = threading.Lock()
_SESSION_TTL = 60 * 60


class _SseSession:
    def __init__(self, session_id: str) -> None:
        self.id = session_id
        self.queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self.created = time.time()


def _cleanup_sessions() -> None:
    now = time.time()
    stale = []
    with _SESSIONS_LOCK:
        for sid, session in _SESSIONS.items():
            if now - session.created > _SESSION_TTL:
                stale.append(sid)
        for sid in stale:
            _SESSIONS.pop(sid, None)


def _register_session() -> _SseSession:
    session_id = uuid.uuid4().hex
    session = _SseSession(session_id)
    with _SESSIONS_LOCK:
        _SESSIONS[session_id] = session
    _cleanup_sessions()
    return session


def _get_session(session_id: str) -> Optional[_SseSession]:
    with _SESSIONS_LOCK:
        return _SESSIONS.get(session_id)


def _remove_session(session_id: str) -> None:
    with _SESSIONS_LOCK:
        _SESSIONS.pop(session_id, None)


def _jsonrpc_error(code: int, message: str, req_id: Any = None) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _tool_schemas() -> List[Dict[str, Any]]:
    return [
        {
            "name": "translate",
            "description": "Translate text using a configured provider.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to translate."},
                    "target": {"type": "string", "description": "Target language, e.g. 'zh', 'en'."},
                    "source": {"type": "string", "description": "Source language, optional."},
                    "provider": {"type": "string", "description": "Provider id configured in the control panel."},
                    "model": {"type": "string", "description": "Override model name (optional)."},
                    "temperature": {"type": "number", "description": "Sampling temperature (optional)."},
                },
                "required": ["text", "target"],
            },
        },
        {
            "name": "list_providers",
            "description": "List configured providers (safe metadata only).",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]


def _safe_provider_list() -> Dict[str, Any]:
    settings = load_mcp_settings()
    providers = settings.get("providers") if isinstance(settings.get("providers"), list) else []
    default_provider = settings.get("default_provider")
    safe: List[Dict[str, Any]] = []
    for p in providers:
        if not isinstance(p, dict):
            continue
        safe.append(
            {
                "id": p.get("id"),
                "label": p.get("label"),
                "model": p.get("model"),
                "base_url": p.get("base_url"),
                "endpoint_url": p.get("endpoint_url"),
                "enabled": p.get("enabled", True),
                "is_default": p.get("id") == default_provider,
            }
        )
    return {"default_provider": default_provider, "providers": safe}


def _handle_initialize(params: Any) -> Dict[str, Any]:
    protocol = "2024-11-05"
    if isinstance(params, dict):
        req_proto = params.get("protocolVersion")
        if isinstance(req_proto, str) and req_proto.strip():
            protocol = req_proto.strip()
    return {
        "protocolVersion": protocol,
        "serverInfo": {"name": "yl-dip-mcp", "version": "0.1.0"},
        "capabilities": {"tools": {"list": True}},
    }


def _handle_tools_call(params: Any) -> Dict[str, Any]:
    if not isinstance(params, dict):
        raise ProviderError("Invalid params for tools/call.")
    name = params.get("name")
    if not isinstance(name, str) or not name:
        raise ProviderError("Missing tool name.")
    args = params.get("arguments")
    if not isinstance(args, dict):
        args = {}

    if name == "translate":
        result = translate_text(
            text=args.get("text") or "",
            target=args.get("target") or "",
            source=args.get("source") if isinstance(args.get("source"), str) else None,
            provider_id=args.get("provider") if isinstance(args.get("provider"), str) else None,
            model_override=args.get("model") if isinstance(args.get("model"), str) else None,
            temperature=args.get("temperature") if isinstance(args.get("temperature"), (int, float)) else None,
        )
        return {
            "content": [
                {
                    "type": "text",
                    "text": result.get("text") or "",
                }
            ]
        }
    if name == "list_providers":
        info = _safe_provider_list()
        return {"content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]}

    raise ProviderError(f"Unknown tool: {name}")


def _handle_rpc_message(message: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(message, dict):
        return _jsonrpc_error(-32600, "Invalid Request", None)
    if message.get("jsonrpc") != "2.0":
        return _jsonrpc_error(-32600, "Invalid Request", message.get("id"))

    req_id = message.get("id")
    method = message.get("method")
    params = message.get("params")

    if not isinstance(method, str):
        return _jsonrpc_error(-32600, "Invalid Request", req_id)

    if method.startswith("notifications/"):
        return None

    try:
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": req_id, "result": _handle_initialize(params)}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _tool_schemas()}}
        if method == "tools/call":
            result = _handle_tools_call(params)
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}
        if method == "prompts/get":
            return _jsonrpc_error(-32601, "Prompt not found", req_id)
        return _jsonrpc_error(-32601, "Method not found", req_id)
    except ProviderError as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
        }
    except Exception:
        return _jsonrpc_error(-32000, "Server error", req_id)


def _handle_rpc_payload(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        responses: List[Dict[str, Any]] = []
        for item in payload:
            resp = _handle_rpc_message(item)
            if resp is not None:
                responses.append(resp)
        return responses
    resp = _handle_rpc_message(payload)
    return [resp] if resp is not None else []


@mcp_bp.route("", methods=["GET"], strict_slashes=False)
@mcp_bp.route("/", methods=["GET"], strict_slashes=False)
def info() -> Response:
    return jsonify(
        {
            "name": "yl-dip-mcp",
            "sse": "/mcp/sse",
            "streamable_http": "/mcp",
        }
    )


@mcp_bp.route("/sse", methods=["GET"], strict_slashes=False)
def sse() -> Response:
    session = _register_session()

    def _stream() -> Iterable[str]:
        try:
            endpoint = f"/mcp/messages/{session.id}"
            yield f"event: endpoint\ndata: {endpoint}\n\n"
            while True:
                try:
                    item = session.queue.get(timeout=15)
                except queue.Empty:
                    yield ": keepalive\n\n"
                    continue
                if item is None:
                    break
                payload = json.dumps(item, ensure_ascii=False)
                yield f"event: message\ndata: {payload}\n\n"
        finally:
            _remove_session(session.id)

    headers = {"Cache-Control": "no-cache", "Connection": "keep-alive"}
    return Response(_stream(), mimetype="text/event-stream", headers=headers)


@mcp_bp.route("/messages/<session_id>", methods=["POST"], strict_slashes=False)
def sse_messages(session_id: str) -> Response:
    session = _get_session(session_id)
    if session is None:
        return jsonify({"error": "session not found"}), 404

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(_jsonrpc_error(-32700, "Parse error", None)), 400

    responses = _handle_rpc_payload(payload)
    for resp in responses:
        session.queue.put(resp)

    return jsonify({"ok": True})


@mcp_bp.route("", methods=["POST"], strict_slashes=False)
@mcp_bp.route("/", methods=["POST"], strict_slashes=False)
def streamable_http() -> Response:
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(_jsonrpc_error(-32700, "Parse error", None)), 400

    responses = _handle_rpc_payload(payload)
    wants_stream = "text/event-stream" in (request.headers.get("Accept") or "")

    if wants_stream:
        def _stream() -> Iterable[str]:
            for resp in responses:
                payload_text = json.dumps(resp, ensure_ascii=False)
                yield f"data: {payload_text}\n\n"
        headers = {"Cache-Control": "no-cache", "Connection": "keep-alive"}
        return Response(_stream(), mimetype="text/event-stream", headers=headers)

    if not responses:
        return Response(status=204)
    if isinstance(payload, list):
        return jsonify(responses)
    return jsonify(responses[0])
