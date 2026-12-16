"""Microsoft 365 — Outlook/Teams calendar and Outlook mail through Microsoft Graph.

Sign-in uses MSAL (Microsoft's own library). On Windows it goes through the Web Account Manager
broker first, so a PC already signed in to a work account gets single sign-on with no password
prompt; otherwise it falls back to the system browser. Tokens are cached in the user's profile,
encrypted with Windows DPAPI so only this Windows user can read them. No secret is stored in the
app: SysVane is a "public client", which is how Microsoft expects desktop apps to sign in.

Teams meetings live in the Exchange calendar, so the Outlook calendar *is* the Teams calendar.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone

from .utils import APP_NAME, APP_VERSION, IS_WINDOWS

# Paste the Application (client) ID of your Entra app registration here before building the
# installer, and everyone who installs your build can just press "Sign in". Users can still
# override it in Settings. See README.md › "Microsoft 365 setup".
BUILTIN_CLIENT_ID = ""

GRAPH_URL = os.environ.get("SYSVANE_GRAPH_URL", "https://graph.microsoft.com/v1.0")
SCOPES = ["User.Read", "Calendars.ReadWrite", "Mail.Read"]
CONSUMER_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"   # personal Microsoft accounts (Outlook.com)


class M365Error(Exception):
    """Something the user should see (bad setup, Graph refused, network down)."""


class SetupNeeded(M365Error):
    pass


class AuthRequired(M365Error):
    """No usable token: the user has to sign in (again)."""


def msal_available() -> bool:
    try:
        import msal  # noqa: F401
        return True
    except ImportError:
        return False


def data_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


# --------------------------------------------------------------------------- token cache on disk
class TokenStore:
    """MSAL's serialized cache, DPAPI-encrypted on Windows (readable only by this Windows user)."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(data_dir(), "m365_tokens.bin")

    def load(self) -> str | None:
        try:
            with open(self.path, "rb") as f:
                blob = f.read()
        except OSError:
            return None
        try:
            if IS_WINDOWS:
                import win32crypt  # type: ignore
                blob = win32crypt.CryptUnprotectData(blob, None, None, None, 0)[1]
            return blob.decode("utf-8")
        except Exception:
            return None          # unreadable (other user / corrupted) -> just sign in again

    def save(self, text: str) -> None:
        blob = text.encode("utf-8")
        if IS_WINDOWS:
            import win32crypt  # type: ignore
            blob = win32crypt.CryptProtectData(blob, f"{APP_NAME} Microsoft 365 tokens", None, None, None, 0)
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(blob)
        if not IS_WINDOWS:
            os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def clear(self) -> None:
        try:
            os.remove(self.path)
        except OSError:
            pass


# --------------------------------------------------------------------------- sign-in
class Auth:
    def __init__(self, client_id: str, tenant: str = "common", store: TokenStore | None = None) -> None:
        if not client_id:
            raise SetupNeeded("No Microsoft 365 app (client) ID is set.")
        try:
            import msal
        except ImportError as exc:
            raise M365Error("The Microsoft sign-in library (msal) isn't installed. Run run.bat again.") from exc
        self._msal = msal
        self.client_id = client_id
        self.authority = f"https://login.microsoftonline.com/{(tenant or 'common').strip()}"
        self.store = store or TokenStore()
        self.cache = msal.SerializableTokenCache()
        saved = self.store.load()
        if saved:
            try:
                self.cache.deserialize(saved)
            except Exception:
                pass
        self._lock = threading.RLock()
        self.broker = False
        self.app = None          # created on first use: MSAL contacts login.microsoftonline.com on creation
        # Remember whether the last sign-in went through the Windows broker or the browser, so a
        # browser-signed-in account isn't looked up through the broker on the next launch.
        self._mode_path = self.store.path + ".mode"

    def _ensure_app(self):
        """Create the MSAL client (network call — never on the UI thread)."""
        if self.app is not None:
            return self.app
        try:
            if IS_WINDOWS and self._read_mode() != "browser":
                try:
                    self.app = self._msal.PublicClientApplication(
                        self.client_id, authority=self.authority, token_cache=self.cache,
                        enable_broker_on_windows=True)
                    self.broker = True
                except (TypeError, ImportError):
                    self.app = None
            if self.app is None:
                self.app = self._plain_app()
        except M365Error:
            raise
        except Exception as exc:
            self.app = None
            text = str(exc)
            if "AADSTS90002" in text or "tenant" in text.lower() and "not found" in text.lower():
                raise M365Error("That tenant wasn't found. Check the Tenant setting (use 'common' if unsure).") from None
            raise M365Error("Can't reach Microsoft's sign-in service. Check your internet connection.") from None
        return self.app

    def _read_mode(self) -> str:
        try:
            with open(self._mode_path, encoding="ascii") as f:
                return f.read().strip()
        except OSError:
            return ""

    def _write_mode(self, mode: str | None) -> None:
        try:
            if mode:
                with open(self._mode_path, "w", encoding="ascii") as f:
                    f.write(mode)
            elif os.path.exists(self._mode_path):
                os.remove(self._mode_path)
        except OSError:
            pass

    def _plain_app(self):
        return self._msal.PublicClientApplication(self.client_id, authority=self.authority, token_cache=self.cache)

    def _persist(self) -> None:
        if self.cache.has_state_changed:
            try:
                self.store.save(self.cache.serialize())
                self.cache.has_state_changed = False
            except OSError:
                pass

    def account(self) -> dict | None:
        with self._lock:
            accounts = self._ensure_app().get_accounts()
            return accounts[0] if accounts else None

    @staticmethod
    def is_personal(account: dict | None) -> bool:
        return bool(account) and str(account.get("home_account_id", "")).endswith(CONSUMER_TENANT)

    def token(self) -> str:
        """Access token without any UI; raises AuthRequired if the user must sign in."""
        with self._lock:
            acct = self.account()
            if not acct:
                raise AuthRequired("Not signed in.")
            try:
                result = self.app.acquire_token_silent(SCOPES, account=acct)
            except Exception as exc:
                raise M365Error(f"Can't reach Microsoft's sign-in service ({exc.__class__.__name__}).") from None
            self._persist()
        if result and "access_token" in result:
            return result["access_token"]
        raise AuthRequired((result or {}).get("error_description", "Your sign-in has expired."))

    def sign_in(self, hwnd: int | None = None) -> dict:
        """Interactive sign-in (blocking — call from a worker thread). Returns the account."""
        def attempt(app, broker: bool):
            kw = {"prompt": "select_account", "timeout": 300}
            if broker:
                kw["parent_window_handle"] = hwnd or app.CONSOLE_WINDOW_HANDLE
            return app.acquire_token_interactive(SCOPES, **kw)

        with self._lock:
            self._ensure_app()
            result = None
            if self.broker:
                try:
                    result = attempt(self.app, True)
                except Exception as exc:  # broker missing/misconfigured -> browser
                    result = {"error": "broker_failed", "error_description": str(exc)}
                if "access_token" not in (result or {}) and (result or {}).get("error") != "access_denied":
                    self.app, self.broker = self._plain_app(), False
                    result = None
            if result is None:
                result = attempt(self.app, False)
            self._persist()
            if "access_token" in result:
                self._write_mode("broker" if self.broker else "browser")
        if "access_token" not in result:
            err = result.get("error_description") or result.get("error") or "Sign-in was cancelled."
            raise M365Error(friendly_aad_error(err))
        return self.account() or {}

    def sign_out(self) -> None:
        with self._lock:
            accounts = []
            try:
                accounts = self._ensure_app().get_accounts()
            except M365Error:
                pass            # offline: still forget the local tokens below
            for acct in accounts:
                try:
                    self.app.remove_account(acct)
                except Exception:
                    pass
            self._persist()
            self.store.clear()
            self._write_mode(None)


def friendly_aad_error(text: str) -> str:
    hints = {
        "AADSTS50011": "The redirect URI isn't registered. In the app registration add a 'Mobile and desktop "
                       "applications' platform with http://localhost (and the broker URI shown in Settings).",
        "AADSTS65001": "Your organisation needs to approve SysVane first. An admin can grant consent under "
                       "Enterprise applications › SysVane › Permissions.",
        "AADSTS90008": "Your organisation needs to approve SysVane first (admin consent).",
        "AADSTS700016": "The app (client) ID wasn't found in this directory. Check it in Settings.",
        "AADSTS50020": "This account isn't allowed by the app registration. Set 'Supported account types' to "
                       "include it, or change the tenant in Settings.",
        "AADSTS7000218": "Turn on 'Allow public client flows' in the app registration's Authentication page.",
    }
    for code, hint in hints.items():
        if code in text:
            return f"{hint}\n\n({code})"
    return text.splitlines()[0] if text else "Sign-in failed."


# --------------------------------------------------------------------------- Graph client
class Graph:
    def __init__(self, token_fn, base: str | None = None, timeout: float = 20) -> None:
        self.token_fn = token_fn
        self.base = (base or GRAPH_URL).rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, params: dict | None = None, body: dict | None = None,
                headers: dict | None = None, retries: int = 3):
        url = path if path.startswith("http") else self.base + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", "Bearer " + self.token_fn())
            req.add_header("Accept", "application/json")
            req.add_header("User-Agent", f"{APP_NAME}/{APP_VERSION}")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                    return json.loads(raw.decode("utf-8")) if raw.strip() else None
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 503, 504) and attempt < retries:     # throttled / busy: back off
                    try:
                        wait = float(exc.headers.get("Retry-After", "") or 2 ** attempt)
                    except ValueError:
                        wait = 2 ** attempt
                    time.sleep(min(max(wait, 0), 30))
                    continue
                raise _graph_error(exc) from None
            except urllib.error.URLError as exc:
                if attempt < retries:
                    time.sleep(1 + attempt)
                    continue
                raise M365Error(f"Can't reach Microsoft 365 ({exc.reason}).") from None
        raise M365Error("Microsoft 365 is busy — try again shortly.")

    def get_all(self, path: str, params: dict | None = None, headers: dict | None = None,
                limit: int = 1000) -> list[dict]:
        out: list[dict] = []
        page = self.request("GET", path, params, headers=headers) or {}
        while True:
            out.extend(page.get("value", []))
            nxt = page.get("@odata.nextLink")
            if not nxt or len(out) >= limit:
                return out[:limit]
            page = self.request("GET", nxt, headers=headers) or {}


def _graph_error(exc: urllib.error.HTTPError) -> M365Error:
    try:
        err = json.loads(exc.read().decode("utf-8")).get("error", {})
        code, msg = err.get("code", ""), err.get("message", "")
    except Exception:
        code, msg = "", ""
    if exc.code == 401:
        return AuthRequired("Your Microsoft 365 sign-in has expired.")
    if exc.code == 403:
        return M365Error("Microsoft 365 refused access" + (f": {msg}" if msg else ".") +
                         " Check the app's API permissions (Calendars.ReadWrite, Mail.Read).")
    return M365Error(msg or f"Microsoft 365 returned HTTP {exc.code}{f' ({code})' if code else ''}.")


# --------------------------------------------------------------------------- time zones
def windows_tz_name() -> str | None:
    """Windows' time-zone key (e.g. 'Mountain Standard Time') — Graph accepts it directly."""
    if not IS_WINDOWS:
        return None
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation")
        return str(winreg.QueryValueEx(k, "TimeZoneKeyName")[0]) or None
    except OSError:
        return None


def _parse_dt(s: str) -> datetime:
    s = (s or "").replace("Z", "")
    if "." in s:
        head, frac = s.split(".", 1)
        s = head + "." + frac[:6]
    return datetime.fromisoformat(s)


# --------------------------------------------------------------------------- calendar
@dataclass
class Event:
    id: str
    subject: str
    start: datetime                 # timezone-aware, local
    end: datetime
    all_day: bool = False
    location: str = ""
    organizer: str = ""
    organizer_email: str = ""
    is_organizer: bool = False
    join_url: str = ""
    web_link: str = ""
    show_as: str = "busy"           # free | tentative | busy | oof | workingElsewhere | unknown
    response: str = "none"          # none | organizer | accepted | tentativelyAccepted | declined | notResponded
    cancelled: bool = False
    preview: str = ""
    attendees: int = 0
    calendar: str = ""

    @property
    def is_teams(self) -> bool:
        return "teams.microsoft.com" in self.join_url or "teams.live.com" in self.join_url

    @property
    def needs_response(self) -> bool:
        return not self.is_organizer and self.response in ("none", "notResponded") and self.attendees > 0

    def state(self, now: datetime | None = None) -> str:
        now = now or datetime.now().astimezone()
        if self.end <= now:
            return "past"
        if self.start <= now:
            return "now"
        return "upcoming"


def parse_event(d: dict, local_tz: bool) -> Event:
    all_day = bool(d.get("isAllDay"))

    def when(part: dict) -> datetime:
        raw = (part or {}).get("dateTime", "")
        if all_day:
            return datetime.combine(date.fromisoformat(raw[:10]), dtime()).astimezone()
        dt = _parse_dt(raw)
        return dt.astimezone() if local_tz else dt.replace(tzinfo=timezone.utc).astimezone()

    org = (d.get("organizer") or {}).get("emailAddress") or {}
    online = d.get("onlineMeeting") or {}
    join = online.get("joinUrl") or d.get("onlineMeetingUrl") or ""
    loc = (d.get("location") or {}).get("displayName", "") or ""
    if not join and loc.startswith("http") and "teams" in loc:
        join = loc
    return Event(
        id=d.get("id", ""), subject=(d.get("subject") or "(No title)").strip(),
        start=when(d.get("start")), end=when(d.get("end")), all_day=all_day,
        location="" if loc == join else loc,
        organizer=org.get("name", ""), organizer_email=org.get("address", ""),
        is_organizer=bool(d.get("isOrganizer")), join_url=join, web_link=d.get("webLink", ""),
        show_as=d.get("showAs") or "busy", response=(d.get("responseStatus") or {}).get("response") or "none",
        cancelled=bool(d.get("isCancelled")), preview=(d.get("bodyPreview") or "").strip()[:400],
        attendees=len(d.get("attendees") or []))


EVENT_FIELDS = ("id,subject,start,end,isAllDay,location,organizer,isOrganizer,onlineMeeting,onlineMeetingUrl,"
                "webLink,showAs,responseStatus,isCancelled,bodyPreview,attendees")


def list_events(g: Graph, start: datetime, end: datetime) -> list[Event]:
    tz = windows_tz_name()
    rows = g.get_all("/me/calendarView", {
        "startDateTime": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endDateTime": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "$select": EVENT_FIELDS, "$orderby": "start/dateTime", "$top": "100",
    }, headers={"Prefer": f'outlook.timezone="{tz or "UTC"}"'})
    events = [parse_event(r, local_tz=tz is not None) for r in rows]
    events = [e for e in events if not e.cancelled]
    events.sort(key=lambda e: (e.start.date(), not e.all_day, e.start, e.subject.lower()))
    return events


@dataclass
class NewEvent:
    subject: str
    start: datetime                 # local naive or aware
    end: datetime
    all_day: bool = False
    location: str = ""
    attendees: list[str] = field(default_factory=list)
    teams: bool = False
    notes: str = ""

    def to_graph(self, tz: str | None) -> dict:
        def stamp(dt: datetime) -> dict:
            if tz:
                local = dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt
                return {"dateTime": local.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": tz}
            aware = dt if dt.tzinfo else dt.astimezone()
            return {"dateTime": aware.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}

        start, end = self.start, self.end
        if self.all_day:
            start = datetime.combine(start.date(), dtime())
            end = datetime.combine(max(end.date(), start.date() + timedelta(days=1)), dtime())
        body = {"subject": self.subject.strip() or "(No title)", "start": stamp(start), "end": stamp(end),
                "isAllDay": self.all_day, "body": {"contentType": "text", "content": self.notes}}
        if self.location.strip():
            body["location"] = {"displayName": self.location.strip()}
        if self.attendees:
            body["attendees"] = [{"emailAddress": {"address": a}, "type": "required"} for a in self.attendees]
        if self.teams:
            body["isOnlineMeeting"] = True
            body["onlineMeetingProvider"] = "teamsForBusiness"
        return body


def create_event(g: Graph, ev: NewEvent) -> Event:
    tz = windows_tz_name()
    d = g.request("POST", "/me/events", body=ev.to_graph(tz),
                  headers={"Prefer": f'outlook.timezone="{tz or "UTC"}"'})
    return parse_event(d or {}, local_tz=tz is not None)


RESPONSES = {"accept": "accept", "tentative": "tentativelyAccept", "decline": "decline"}


def respond(g: Graph, event_id: str, action: str, comment: str = "") -> None:
    g.request("POST", f"/me/events/{urllib.parse.quote(event_id, safe='')}/{RESPONSES[action]}",
              body={"sendResponse": True, "comment": comment})


# --------------------------------------------------------------------------- mail & profile
@dataclass
class Mail:
    id: str
    subject: str
    sender: str
    sender_email: str
    received: datetime
    preview: str
    web_link: str
    important: bool
    attachments: bool


@dataclass
class MailSummary:
    unread: int
    items: list[Mail]


def mail_summary(g: Graph, top: int = 12) -> MailSummary:
    folder = g.request("GET", "/me/mailFolders/inbox", {"$select": "unreadItemCount"}) or {}
    rows = (g.request("GET", "/me/mailFolders/inbox/messages", {
        "$filter": "isRead eq false", "$top": str(top),
        "$select": "id,subject,from,receivedDateTime,bodyPreview,webLink,importance,hasAttachments",
    }) or {}).get("value", [])
    items = []
    for r in rows:
        frm = (r.get("from") or {}).get("emailAddress") or {}
        items.append(Mail(
            id=r.get("id", ""), subject=(r.get("subject") or "(No subject)").strip(),
            sender=frm.get("name") or frm.get("address", ""), sender_email=frm.get("address", ""),
            received=_parse_dt(r.get("receivedDateTime", "1970-01-01T00:00:00")).replace(tzinfo=timezone.utc).astimezone(),
            preview=(r.get("bodyPreview") or "").strip()[:200], web_link=r.get("webLink", ""),
            important=r.get("importance") == "high", attachments=bool(r.get("hasAttachments"))))
    items.sort(key=lambda m: m.received, reverse=True)
    return MailSummary(int(folder.get("unreadItemCount") or 0), items)


def profile(g: Graph) -> dict:
    return g.request("GET", "/me", {"$select": "displayName,mail,userPrincipalName"}) or {}


@dataclass
class Snapshot:
    """Everything the UI shows, fetched in one background job."""
    name: str
    email: str
    personal: bool
    events: list[Event]
    mail: MailSummary | None
    fetched: datetime
    window_start: datetime
    window_end: datetime
    mail_error: str = ""


def fetch_snapshot(g: Graph, start: datetime, days: int, personal: bool, want_mail: bool = True,
                   me: dict | None = None) -> Snapshot:
    me = me or profile(g)
    end = start + timedelta(days=days)
    events = list_events(g, start, end)
    mail, mail_err = None, ""
    if want_mail:
        try:
            mail = mail_summary(g)
        except M365Error as exc:
            if isinstance(exc, AuthRequired):
                raise
            mail_err = str(exc)
    return Snapshot(name=me.get("displayName") or "", email=me.get("mail") or me.get("userPrincipalName") or "",
                    personal=personal, events=events, mail=mail, fetched=datetime.now().astimezone(),
                    window_start=start, window_end=end, mail_error=mail_err)


def broker_redirect_uri(client_id: str) -> str:
    return f"ms-appx-web://Microsoft.AAD.BrokerPlugin/{client_id or '<client-id>'}"
