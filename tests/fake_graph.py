"""A small stand-in for Microsoft Graph, used to test SysVane's Microsoft 365 code without a tenant.

Run on its own to give the UI fake data:  python tests/fake_graph.py   (prints the base URL)
then start SysVane with SYSVANE_GRAPH_URL set to that URL and SYSVANE_FAKE_M365=1.
"""
from __future__ import annotations

import json
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "fake-token"


def _stamp(dt: datetime) -> dict:
    return {"dateTime": dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": "UTC"}


def _allday(d) -> dict:
    return {"dateTime": d.strftime("%Y-%m-%dT00:00:00.0000000"), "timeZone": "UTC"}


def sample_events(now: datetime | None = None) -> list[dict]:
    now = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    today = now.astimezone().date()
    teams = {"joinUrl": "https://teams.microsoft.com/l/meetup-join/19%3ameeting_ABC%40thread.v2/0"}
    org = lambda n, a: {"emailAddress": {"name": n, "address": a}}
    att = [{"emailAddress": {"address": "a@x.com"}}, {"emailAddress": {"address": "b@x.com"}}]
    ev = [
        dict(id="past1", subject="Morning stand-up", start=_stamp(now - timedelta(hours=3)),
             end=_stamp(now - timedelta(hours=2, minutes=45)), onlineMeeting=teams, isOrganizer=False,
             organizer=org("Dana Ortiz", "dana@contoso.test"), responseStatus={"response": "accepted"},
             attendees=att, showAs="busy"),
        dict(id="now1", subject="Cluster cutover planning", start=_stamp(now - timedelta(minutes=10)),
             end=_stamp(now + timedelta(minutes=20)), onlineMeeting=teams, isOrganizer=True,
             organizer=org("Alex Morgan", "alex@contoso.test"), responseStatus={"response": "organizer"},
             attendees=att + att, showAs="busy", bodyPreview="Agenda: node pools, ingress, rollback plan"),
        dict(id="soon1", subject="Vendor call — IoT cellular modules", start=_stamp(now + timedelta(minutes=12)),
             end=_stamp(now + timedelta(minutes=42)), onlineMeeting=teams, isOrganizer=False,
             organizer=org("Priya Nair", "priya@vendor.test"), responseStatus={"response": "notResponded"},
             attendees=att, showAs="tentative"),
        dict(id="later1", subject="1:1 with manager", start=_stamp(now + timedelta(hours=3)),
             end=_stamp(now + timedelta(hours=3, minutes=30)), location={"displayName": "Conference room B"},
             isOrganizer=False, organizer=org("Sam Lee", "sam@contoso.test"),
             responseStatus={"response": "accepted"}, attendees=att[:1], showAs="busy"),
        dict(id="declined1", subject="Lunch & learn: Copilot", start=_stamp(now + timedelta(hours=4)),
             end=_stamp(now + timedelta(hours=5)), onlineMeeting=teams, isOrganizer=False,
             organizer=org("IT Training", "training@contoso.test"), responseStatus={"response": "declined"},
             attendees=att, showAs="free"),
        dict(id="cancel1", subject="Cancelled sync", start=_stamp(now + timedelta(hours=2)),
             end=_stamp(now + timedelta(hours=2, minutes=30)), isCancelled=True),
        dict(id="allday1", subject="Patch Tuesday", isAllDay=True, start=_allday(today),
             end=_allday(today + timedelta(days=1)), showAs="free", isOrganizer=True),
        dict(id="trip", subject="Vacation", isAllDay=True, start=_allday(today + timedelta(days=2)),
             end=_allday(today + timedelta(days=5)), showAs="oof", isOrganizer=True),
        dict(id="tom1", subject="Server room walkthrough", start=_stamp(now + timedelta(days=1, hours=1)),
             end=_stamp(now + timedelta(days=1, hours=2)), location={"displayName": "Building 2"},
             isOrganizer=True, showAs="busy"),
    ]
    for e in ev:
        e.setdefault("webLink", f"https://outlook.office365.com/owa/?itemid={e['id']}")
    return ev


def sample_mail(now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    rows = [("Azure DevOps", "builds@dev.test", "Pipeline k8s-ingress succeeded", 6, "normal", False),
            ("Dana Ortiz", "dana@contoso.test", "Re: alarm thresholds", 38, "high", False),
            ("Microsoft 365", "no-reply@microsoft.test", "Your weekly usage summary", 190, "normal", False),
            ("Sam Lee", "sam@contoso.test", "Budget for new sensors", 1500, "normal", True)]
    return [{"id": f"m{i}", "subject": s, "from": {"emailAddress": {"name": n, "address": a}},
             "receivedDateTime": (now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "bodyPreview": "Preview text…", "webLink": f"https://outlook.office365.com/owa/?ItemID=m{i}",
             "importance": imp, "hasAttachments": att} for i, (n, a, s, m, imp, att) in enumerate(rows)]


class State:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, dict | None]] = []
        self.throttle_once = False
        self.expired = False
        self.created: list[dict] = []
        self.responses: list[tuple[str, str]] = []


def make_handler(state: State):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, obj=None, headers: dict | None = None):
            body = b"" if obj is None else json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _route(self, method: str):
            url = urllib.parse.urlparse(self.path)
            q = dict(urllib.parse.parse_qsl(url.query))
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            state.requests.append((method, url.path, dict(self.headers), body))
            if self.headers.get("Authorization") != "Bearer " + TOKEN or state.expired:
                return self._send(401, {"error": {"code": "InvalidAuthenticationToken", "message": "expired"}})
            if state.throttle_once:
                state.throttle_once = False
                return self._send(429, {"error": {"code": "TooManyRequests"}}, {"Retry-After": "0"})
            p = url.path.replace("/v1.0", "", 1)
            if method == "GET" and p == "/me":
                return self._send(200, {"displayName": "Alex Morgan", "mail": "alex@contoso.test",
                                        "userPrincipalName": "alex@contoso.test"})
            if method == "GET" and p == "/me/calendarView":
                evs = sample_events()
                if q.get("page") == "2":
                    return self._send(200, {"value": evs[5:]})
                nxt = f"http://{self.headers['Host']}/v1.0/me/calendarView?page=2"
                return self._send(200, {"value": evs[:5], "@odata.nextLink": nxt})
            if method == "GET" and p == "/me/mailFolders/inbox":
                return self._send(200, {"unreadItemCount": 37})
            if method == "GET" and p == "/me/mailFolders/inbox/messages":
                return self._send(200, {"value": sample_mail()})
            if method == "POST" and p == "/me/events":
                d = dict(body or {})
                d.update(id="new1", webLink="https://outlook.office365.com/owa/?itemid=new1", isOrganizer=True)
                if d.get("isOnlineMeeting"):
                    d["onlineMeeting"] = {"joinUrl": "https://teams.microsoft.com/l/meetup-join/new"}
                state.created.append(d)
                return self._send(201, d)
            if method == "POST" and p.startswith("/me/events/") and p.count("/") == 4:
                _, _, _, eid, action = p.split("/")
                state.responses.append((urllib.parse.unquote(eid), action))
                return self._send(202)
            if p == "/forbidden":
                return self._send(403, {"error": {"code": "ErrorAccessDenied", "message": "Access is denied."}})
            return self._send(404, {"error": {"code": "NotFound", "message": f"No route {p}"}})

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

    return H


def start(port: int = 0) -> tuple[str, State, ThreadingHTTPServer]:
    state = State()
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}/v1.0", state, srv


if __name__ == "__main__":
    import time
    url, _, _ = start(8765)
    print(url, flush=True)
    while True:
        time.sleep(3600)
