"""A fake Etsy proxy (the etsy_proxy bridge) for local end-to-end testing.

The integration's proxy mode talks to this server instead of the real bridge.
It serves the bridge's /api/v1 routes in Etsy API v3 shapes, checks every
request's HMAC signature the way the real bridge does, and keeps its data in
memory so tests can replace it at any time through the /_admin endpoints.
Standard library only. Every shop, listing, order and buyer in it is invented.

Data is a list of shops. Each shop is
    {"shop": {...}, "listings": [...], "receipts": [...]}
in Etsy's shapes. A receipt may carry a "_payment" object (Etsy's payment
shape); the fake serves it at /receipts/{id}/payments and strips it from the
receipt itself.

Dates may use relative tokens so a scenario stays valid on any day:

    "{{now-3d}}"               Unix timestamp (an int) three days ago
    "{{now+2h|%Y-%m-%d}}"      a string, formatted with strftime

Units: m (minutes), h (hours), d (days). A string that is exactly one token
without a format becomes an int, as Etsy's *_timestamp fields are.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCENARIO_DIR = Path(os.environ.get("FAKE_ETSY_SCENARIOS", Path(__file__).parent.parent / "scenarios"))
# Invented credentials; qa.toml's config flow answers use the same values.
API_KEY = os.environ.get("FAKE_ETSY_API_KEY", "qa-fake-api-key")
HMAC_SECRET = os.environ.get("FAKE_ETSY_HMAC_SECRET", "qa-fake-hmac-secret")
CHECK_HMAC = os.environ.get("FAKE_ETSY_CHECK_HMAC", "1") != "0"
TIMESTAMP_TOLERANCE = 300  # seconds, as in etsy_proxy's hmac_auth.py

TOKEN = re.compile(r"\{\{now(?:([+-]\d+)([mhd]))?(?:\|([^}]*))?\}\}")
WHOLE_TOKEN = re.compile(r"^\{\{now(?:[+-]\d+[mhd])?\}\}$")
UNITS = {"m": "minutes", "h": "hours", "d": "days"}

ROUTES = [
    ("shops", re.compile(r"^/api/v1/shops$")),
    ("shop", re.compile(r"^/api/v1/shops/(?P<shop>\d+)$")),
    ("listings", re.compile(r"^/api/v1/shops/(?P<shop>\d+)/listings/active$")),
    ("receipts", re.compile(r"^/api/v1/shops/(?P<shop>\d+)/receipts$")),
    ("payments", re.compile(r"^/api/v1/shops/(?P<shop>\d+)/receipts/(?P<receipt>\d+)/payments$")),
    ("transactions", re.compile(r"^/api/v1/shops/(?P<shop>\d+)/transactions$")),
]

_lock = threading.Lock()
# fail: list of {"status": int, "endpoint": str | None, "remaining": int | None}
_state: dict = {"shops": [], "scenario": None, "requests": [], "fail": []}


def _moment(offset: str | None, unit: str | None) -> datetime:
    moment = datetime.now(timezone.utc)
    if offset:
        moment += timedelta(**{UNITS[unit]: int(offset)})
    return moment


def render(value):
    """Replace relative-date tokens anywhere in a JSON value."""
    if isinstance(value, str):
        if WHOLE_TOKEN.match(value):
            offset, unit, _ = TOKEN.match(value).groups()
            return int(_moment(offset, unit).timestamp())

        def sub(match: re.Match) -> str:
            offset, unit, fmt = match.groups()
            moment = _moment(offset, unit)
            return str(int(moment.timestamp())) if not fmt else moment.strftime(fmt)

        return TOKEN.sub(sub, value)
    if isinstance(value, list):
        return [render(v) for v in value]
    if isinstance(value, dict):
        return {k: render(v) for k, v in value.items()}
    return value


def load_scenario(name: str) -> tuple[list, list]:
    """A scenario's shops, and its "qa_expect" list: what the integration should
    show for this data. The bridge never serves qa_expect; the agent gets it."""
    path = SCENARIO_DIR / f"{name}.json"
    if not path.resolve().is_relative_to(SCENARIO_DIR.resolve()) or not path.exists():
        raise FileNotFoundError(name)
    data = json.loads(path.read_text())
    if isinstance(data, list):
        return data, []
    return data["shops"], data.get("qa_expect", [])


def expected_signature(method: str, path: str, timestamp: str, api_key: str) -> str:
    """The bridge's signature for a request without a body (all the integration sends)."""
    message = "|".join([method.upper(), path, timestamp, api_key, ""])
    digest = hmac.new(HMAC_SECRET.encode(), message.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def _truthy(value: str | None) -> bool | None:
    if value is None:
        return None
    return value.lower() in ("true", "1", "yes")


def _is_canceled(receipt: dict) -> bool:
    return str(receipt.get("status") or "").lower() in ("canceled", "cancelled")


class Handler(BaseHTTPRequestHandler):
    server_version = "FakeEtsyProxy/1"

    def _send(self, status: int, body, headers: dict | None = None) -> None:
        raw = json.dumps(body, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        return json.loads(raw or b"null")

    def _record(self, endpoint: str | None, path: str, query: dict, status: int, auth: str) -> None:
        with _lock:
            _state["requests"].append(
                {
                    "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "method": self.command,
                    "path": path,
                    "query": {k: v[0] for k, v in query.items()},
                    "endpoint": endpoint,
                    "status": status,
                    "auth": auth,
                }
            )
            del _state["requests"][:-300]

    def log_message(self, fmt, *args):  # one short line per request
        sys.stderr.write(f"{self.command} {self.path} -> {args[1] if len(args) > 1 else ''}\n")

    # Bridge API ---------------------------------------------------------

    def _check_auth(self, path: str) -> tuple[int, str, str] | None:
        """Return (status, auth, detail) when the request must be refused."""
        bearer = self.headers.get("Authorization") or ""
        if not bearer.startswith("Bearer ") or bearer[7:] != API_KEY:
            return 401, "bad_api_key", "Invalid API key"
        signature = self.headers.get("X-HA-Signature")
        timestamp = self.headers.get("X-HA-Timestamp")
        if not signature or not timestamp:
            return 403, "missing_signature", "Missing authentication signature"
        if not CHECK_HMAC:
            return None
        try:
            skew = abs(int(time.time()) - int(timestamp))
        except ValueError:
            return 403, "bad_timestamp", "Invalid timestamp format"
        if skew > TIMESTAMP_TOLERANCE:
            return 403, "expired_timestamp", "Request timestamp expired"
        if not hmac.compare_digest(signature, expected_signature(self.command, path, timestamp, bearer[7:])):
            return 403, "bad_signature", "Invalid authentication signature"
        return None

    def _forced_failure(self, endpoint: str) -> int | None:
        with _lock:
            for rule in _state["fail"]:
                if rule["endpoint"] in (None, endpoint):
                    if rule["remaining"] is not None:
                        rule["remaining"] -= 1
                        if rule["remaining"] <= 0:
                            _state["fail"].remove(rule)
                    return rule["status"]
        return None

    def do_GET(self):
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        if path.startswith("/_admin"):
            return self._admin_get(path)
        if path in ("/health", "/api/v1/health"):
            return self._send(200, {"status": "ok"})

        endpoint, match = next(((n, m) for n, r in ROUTES if (m := r.match(path))), (None, None))
        refused = self._check_auth(path)
        if refused:
            status, auth, detail = refused
            self._record(endpoint, path, query, status, auth)
            return self._send(status, {"detail": detail})
        if endpoint is None:
            self._record(None, path, query, 404, "ok")
            return self._send(404, {"detail": "Not Found"})

        forced = self._forced_failure(endpoint)
        if forced:
            self._record(endpoint, path, query, forced, "ok")
            headers = {"Retry-After": "60"} if forced == 429 else None
            return self._send(forced, {"detail": f"fake failure {forced}"}, headers)

        status, body = self._serve(endpoint, match, query)
        self._record(endpoint, path, query, status, "ok")
        return self._send(status, body)

    def _serve(self, endpoint: str, match: re.Match, query: dict) -> tuple[int, object]:
        with _lock:
            shops = copy.deepcopy(_state["shops"])
        if endpoint == "shops":
            # The bridge returns a bare list here, not {"results": [...]}.
            return 200, [{"shop_id": s["shop"]["shop_id"], "shop_name": s["shop"].get("shop_name")} for s in shops]

        shop = next((s for s in shops if str(s["shop"]["shop_id"]) == match["shop"]), None)
        if shop is None:
            return 404, {"detail": f"Shop {match['shop']} not found"}
        limit = int(query.get("limit", ["25"])[0])
        offset = int(query.get("offset", ["0"])[0])

        if endpoint == "shop":
            return 200, shop["shop"]
        if endpoint == "listings":
            active = [l for l in shop.get("listings", []) if l.get("state", "active") == "active"]
            return 200, {"count": len(active), "results": active[offset:offset + limit]}
        if endpoint == "receipts":
            receipts = shop.get("receipts", [])
            for key, field in (("was_paid", "is_paid"), ("was_shipped", "is_shipped")):
                want = _truthy(query.get(key, [None])[0])
                if want is not None:
                    receipts = [r for r in receipts if bool(r.get(field)) == want]
            want_canceled = _truthy(query.get("was_canceled", [None])[0])
            if want_canceled is not None:
                receipts = [r for r in receipts if _is_canceled(r) == want_canceled]
            if "min_created" in query:
                floor = int(query["min_created"][0])
                receipts = [r for r in receipts if int(r.get("created_timestamp") or 0) >= floor]
            # Etsy's default order isn't documented; serve them as stored.
            page = [{k: v for k, v in r.items() if k != "_payment"} for r in receipts[offset:offset + limit]]
            return 200, {"count": len(receipts), "results": page}
        if endpoint == "payments":
            receipt = next((r for r in shop.get("receipts", []) if str(r.get("receipt_id")) == match["receipt"]), None)
            if receipt is None:
                return 404, {"detail": "Receipt not found"}
            payment = receipt.get("_payment")
            return 200, {"count": 1 if payment else 0, "results": [payment] if payment else []}
        if endpoint == "transactions":
            txns = [t for r in shop.get("receipts", []) for t in (r.get("transactions") or [])]
            return 200, {"count": len(txns), "results": txns[offset:offset + limit]}
        return 404, {"detail": "Not Found"}

    # Admin --------------------------------------------------------------

    def _admin_get(self, path: str):
        with _lock:
            if path == "/_admin/data":
                return self._send(200, {"scenario": _state["scenario"], "shops": _state["shops"],
                                        "fail": _state["fail"]})
            if path == "/_admin/requests":
                return self._send(200, _state["requests"])
        if path == "/_admin/scenarios":
            out = {}
            for p in sorted(SCENARIO_DIR.glob("*.json")):
                data = json.loads(p.read_text())
                out[p.stem] = data.get("description", "") if isinstance(data, dict) else ""
            return self._send(200, out)
        if path == "/_admin/credentials":
            return self._send(200, {"api_key": API_KEY, "check_hmac": CHECK_HMAC})
        return self._send(404, {"error": "unknown admin path"})

    def _admin_post(self, path: str, body):
        if path == "/_admin/data":
            shops = body["shops"] if isinstance(body, dict) else body
            if not isinstance(shops, list) or not all(isinstance(s, dict) and "shop" in s for s in shops):
                raise ValueError('expected a list of {"shop": {...}, "listings": [...], "receipts": [...]}')
            with _lock:
                _state["shops"] = render(shops)
                _state["scenario"] = "custom"
            return self._send(200, {"ok": True, "shops": len(shops)})
        if path.startswith("/_admin/scenario/"):
            name = path.rsplit("/", 1)[1]
            shops, expected = load_scenario(name)
            shops = render(shops)
            with _lock:
                _state["shops"] = shops
                _state["scenario"] = name
            return self._send(200, {"ok": True, "scenario": name, "shops": len(shops), "expected": expected})
        if path == "/_admin/fail":
            # {"status": 429, "endpoint": "listings", "times": 2}; {"status": null} clears all
            body = body or {}
            with _lock:
                if not body.get("status"):
                    _state["fail"] = []
                else:
                    endpoint = body.get("endpoint") or None
                    if endpoint and endpoint not in {n for n, _ in ROUTES}:
                        raise ValueError(f"unknown endpoint {endpoint}; one of {[n for n, _ in ROUTES]}")
                    _state["fail"] = [r for r in _state["fail"] if r["endpoint"] != endpoint]
                    _state["fail"].append({"status": int(body["status"]), "endpoint": endpoint,
                                           "remaining": body.get("times")})
                return self._send(200, {"ok": True, "fail": _state["fail"]})
        if path == "/_admin/requests/clear":
            with _lock:
                _state["requests"].clear()
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "unknown admin path"})

    def do_POST(self):
        path = urlparse(self.path).path
        if not path.startswith("/_admin"):
            # The integration only reads; a write would be a finding.
            self._record(None, path, {}, 405, "write")
            return self._send(405, {"detail": "the fake bridge is read-only"})
        try:
            return self._admin_post(path, self._body())
        except FileNotFoundError as err:
            return self._send(404, {"error": f"no scenario {err}"})
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as err:
            return self._send(400, {"error": str(err)})


def main() -> None:
    initial = os.environ.get("FAKE_ETSY_SCENARIO", "default")
    try:
        _state["shops"] = render(load_scenario(initial)[0])
        _state["scenario"] = initial
    except FileNotFoundError:
        pass
    port = int(os.environ.get("PORT", "8000"))
    print(f"Fake Etsy proxy on :{port}, scenario={_state['scenario']}, hmac={'on' if CHECK_HMAC else 'off'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
