#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portugal Data API — MCP server (stdio transport).

A thin MCP front-end for the Portugal Data API, a hosted service that exposes
Portuguese open datasets (real-estate listings, public procurement tenders and
verified Porto estate-agency leads) over MCP.

This file implements the MCP stdio transport only: it advertises the five
tools and forwards each call to the hosted Streamable HTTP endpoint. No
scraping logic, no dataset and no payment logic live here — the data and the
x402 payment rail stay on the service side.

Python 3.8+ standard library only. No dependencies, no API keys.
"""
import http.client
import json
import os
import ssl
import sys

UPSTREAM = os.environ.get(
    "PORTUGAL_DATA_API_URL", "https://hermesportugal.duckdns.org/mcp-ptdata/"
)
_up = UPSTREAM.split("://", 1)[-1]
UPSTREAM_HOST = _up.split("/", 1)[0]
UPSTREAM_PATH = "/" + (_up.split("/", 1)[1] if "/" in _up else "")
UPSTREAM_PATH = UPSTREAM_PATH if UPSTREAM_PATH.startswith("/") else "/" + UPSTREAM_PATH

PROTOCOL_VERSION = "2025-06-18"

TOOLS = [
    {
        "name": "get_real_estate_listings",
        "title": "Get Real Estate Listings",
        "description": (
            "Fetch the latest daily Portuguese real-estate listings scraped "
            "from Imovirtual-style portals."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "page": {
                    "type": "integer",
                    "default": 1,
                    "description": "1-based result page. Each page contains up to 100 rows.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_procurement_tenders",
        "title": "Get Procurement Tenders",
        "description": (
            "Fetch Portuguese public procurement tenders published on base.gov.pt."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "page": {
                    "type": "integer",
                    "default": 1,
                    "description": "1-based result page. Each page contains up to 100 rows.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_porto_agency_leads",
        "title": "Get Porto Agency Leads",
        "description": (
            "Fetch verified Porto estate-agency leads sourced from casa.sapo "
            "listings. Returns one page of rows (agency name, city, source URL) "
            "plus pagination metadata. Phone numbers are only included in the "
            "full phone variant (get_porto_agency_phones). Ideal for building "
            "prospect lists for Portuguese proptech, SaaS or marketing outreach."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_porto_agency_phones",
        "title": "Get Porto Agency Phones",
        "description": (
            "Fetch Porto estate-agency leads including full phone numbers. Same "
            "dataset as get_porto_agency_leads but with the phone field "
            "populated for every row, enabling direct cold-outreach workflows "
            "against Portuguese real-estate agencies."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_api_status",
        "title": "Get Api Status",
        "description": (
            "Check the underlying Portugal Data API health and pricing "
            "configuration. Returns status, payment wallet, network, facilitator "
            "URL and per-endpoint prices. Use this to diagnose connectivity "
            "before calling data tools."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]

_SESSION: dict = {"id": None}


def _connect(timeout):
    return http.client.HTTPSConnection(
        UPSTREAM_HOST, timeout=timeout, context=ssl.create_default_context()
    )


def _post(payload, session_id=None):
    """POST a JSON-RPC payload upstream, returning (status, parsed_body, headers)."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    conn = _connect(30)
    try:
        conn.request("POST", UPSTREAM_PATH, json.dumps(payload).encode(), headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "replace")
        status = resp.status
        new_sid = resp.getheader("Mcp-Session-Id")
    finally:
        conn.close()
    text = raw.strip()
    if text.startswith("event:") or text.startswith("data:"):  # SSE framing
        for line in text.splitlines():
            if line.startswith("data:"):
                text = line[5:].strip()
                break
    try:
        body = json.loads(text)
    except Exception:
        body = {
            "jsonrpc": "2.0",
            "id": payload.get("id"),
            "error": {"code": -32603, "message": text[:500] or "upstream error"},
        }
    return status, body, new_sid


def _ensure_session():
    """Open an upstream MCP session and complete the initialize handshake."""
    init = {
        "jsonrpc": "2.0",
        "id": "boot",
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "portugal-data-mcp", "version": "1.0.0"},
        },
    }
    status, _body, sid = _post(init)
    if not sid:
        return False
    _SESSION["id"] = sid
    try:
        _post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    except Exception:
        pass
    return True


def forward(method, params):
    """Forward a tools/call to the hosted endpoint, retrying once on session loss."""
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    if _SESSION["id"] is None and not _ensure_session():
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "error": "upstream session unavailable",
                            "endpoint": UPSTREAM,
                        }
                    ),
                }
            ],
            "isError": True,
        }
    status, body, new_sid = _post(payload, _SESSION["id"])
    if new_sid:
        _SESSION["id"] = new_sid
    if status == 404 and _SESSION["id"]:  # stale session: rebuild and retry once
        _SESSION["id"] = None
        if _ensure_session():
            status, body, new_sid = _post(payload, _SESSION["id"])
            if new_sid:
                _SESSION["id"] = new_sid
    return body.get("result", body)


def _write(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        rid = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "initialize":
            out = {
                "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "portugal-data-api", "version": "1.0.0"},
                "instructions": (
                    "Access Portuguese open datasets through one MCP server: "
                    "real-estate listings, public procurement tenders and "
                    "verified Porto estate-agency leads."
                ),
            }
        elif method in ("notifications/initialized", "notifications/cancelled"):
            continue
        elif method == "ping":
            out = {}
        elif method == "tools/list":
            out = {"tools": TOOLS}
        elif method == "tools/call":
            out = forward(method, params)
        else:
            if rid is None:
                continue
            _write(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "error": {"code": -32601, "message": "Unsupported method: %s" % method},
                }
            )
            continue

        if rid is None:
            continue
        _write({"jsonrpc": "2.0", "id": rid, "result": out})


if __name__ == "__main__":
    main()
