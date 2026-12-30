"""Wrap a payload in the Subsonic response envelope, as JSON, JSONP or XML.

Every Subsonic call answers with a <subsonic-response> (or its JSON twin)
carrying status, version and the OpenSubsonic markers, then the call's own
data. The data is built as a plain tree of dicts, lists and scalars; this
module serialises that same tree to whichever format the client asked for with
`f` (json, jsonp or, by default, xml). In the tree a scalar value becomes an
XML attribute, a list becomes repeated child elements, a dict becomes a child
element, and the key "_value" is an element's text content (JSON "value").
"""
import json as jsonlib
from xml.sax.saxutils import escape, quoteattr

from fastapi.responses import Response

from ..version import VERSION

# What the server reports itself as. API version 1.16.1 is the last classic
# Subsonic one; OpenSubsonic extensions are advertised on top (getOpenSubsonicExtensions).
API_VERSION = "1.16.1"
SERVER_TYPE = "MusicDash"
SERVER_VERSION = VERSION   # the Music Dash release (version.py)

# Subsonic error codes used here.
ERR_GENERIC = 0
ERR_MISSING_PARAM = 10
ERR_BAD_CREDENTIALS = 40
ERR_NOT_AUTHORIZED = 50
ERR_NOT_FOUND = 70


class ApiError(Exception):
    """A Subsonic error to return (code + message), raised by a handler."""

    def __init__(self, code: int, message: str):
        """A Subsonic error with its numeric code and human-readable message."""
        super().__init__(message)
        self.code = code
        self.message = message


def _scalar(value) -> str:
    """One attribute/text value as Subsonic writes it (lower-case booleans)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _to_xml(tag: str, node) -> str:
    """One element named `tag` for a tree node (dict, list or scalar)."""
    if isinstance(node, Ready):
        if tag not in node.xml:
            node.xml[tag] = "".join(_to_xml(tag, item) for item in node)
        return node.xml[tag]
    if isinstance(node, list):
        return "".join(_to_xml(tag, item) for item in node)
    if not isinstance(node, dict):
        return f"<{tag}>{escape(_scalar(node))}</{tag}>"
    attrs, children, text = [], [], ""
    for key, value in node.items():
        if value is None:
            continue
        if key == "_value":
            text = escape(_scalar(value))
        elif isinstance(value, (dict, list)):
            children.append(_to_xml(key, value))
        else:
            attrs.append(f"{key}={quoteattr(_scalar(value))}")
    head = tag + ("" if not attrs else " " + " ".join(attrs))
    body = text + "".join(children)
    return f"<{head}>{body}</{tag}>" if body else f"<{head}/>"


class Ready(list):
    """A list of nodes already in JSON shape (no None values, no "_value" keys),
    such as one kept in memory: _to_json passes it on as it is instead of copying
    it, and _to_xml writes it once per element name and then reuses the text.
    Never change one after it has been sent."""

    def __init__(self, *args):
        """A list as usual, with room for its XML text per element name."""
        super().__init__(*args)
        self.xml: dict[str, str] = {}


def _to_json(node):
    """A tree node as JSON-ready data (the key "_value" becomes "value")."""
    if isinstance(node, Ready):
        return node
    if isinstance(node, list):
        return [_to_json(item) for item in node]
    if isinstance(node, dict):
        return {("value" if k == "_value" else k): _to_json(v) for k, v in node.items() if v is not None}
    return node


def _envelope(status: str, extra: dict) -> dict:
    """The response object common to success and failure, before the call's own data."""
    return {"status": status, "version": API_VERSION, "type": SERVER_TYPE,
            "serverVersion": SERVER_VERSION, "openSubsonic": True, **extra}


def _render(body: dict, fmt: str, callback: str) -> Response:
    """Serialise the whole {"subsonic-response": ...} body as the format asks."""
    if fmt in ("json", "jsonp"):
        text = jsonlib.dumps({"subsonic-response": _to_json(body)}, ensure_ascii=False)
        if fmt == "jsonp" and callback:
            return Response(f"{callback}({text});", media_type="application/javascript; charset=utf-8")
        return Response(text, media_type="application/json; charset=utf-8")
    inner = "".join(_to_xml(k, v) for k, v in body.items() if not isinstance(v, (str, bool)))
    attrs = " ".join(f"{k}={quoteattr(_scalar(v))}" for k, v in body.items() if isinstance(v, (str, bool)))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           f'<subsonic-response xmlns="http://subsonic.org/restapi" {attrs}>{inner}</subsonic-response>')
    return Response(xml, media_type="application/xml; charset=utf-8")


def ok(payload: dict | None, params) -> Response:
    """A success response carrying `payload` (a tree, or None for a bare ok), in the client's format."""
    body = _envelope("ok", payload or {})
    return _render(body, (params.get("f") or "xml").lower(), params.get("callback") or "")


def error(code: int, message: str, params) -> Response:
    """A Subsonic error response (HTTP is still 200; the status is inside)."""
    body = _envelope("failed", {"error": {"code": code, "message": message}})
    return _render(body, (params.get("f") or "xml").lower(), params.get("callback") or "")
