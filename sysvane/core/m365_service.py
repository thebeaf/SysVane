"""App-wide Microsoft 365 state: sign-in, a refreshed agenda + inbox snapshot, and meeting reminders.

One instance lives on the AppContext so the Calendar page, the Dashboard card and the reminder
toasts all share the same data and the same five-minute refresh.
"""
from __future__ import annotations

from datetime import date, datetime, time as dtime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from . import m365
from .tasks import run_async


class M365Service(QObject):
    changed = Signal()            # state, account or snapshot changed
    clock = Signal()              # every 30 s, so "in 12 min" countdowns stay current
    reminder = Signal(object)     # m365.Event that starts soon

    REFRESH_MS = 5 * 60 * 1000

    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.state = "unconfigured"   # unconfigured | unavailable | signed_out | signing_in | loading | ready | error
        self.message = ""
        self.auth: m365.Auth | None = None
        self.graph: m365.Graph | None = None
        self.account: dict | None = None
        self.snapshot: m365.Snapshot | None = None
        self.start_day: date | None = None    # None = today
        self.days = max(1, min(int(settings.get("m365_days")), 31))
        self._busy = False
        self._pending = False
        self._reminded: set[tuple[str, str]] = set()
        self._me: dict | None = None

        self.timer = QTimer(self)
        self.timer.setInterval(self.REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.tick = QTimer(self)
        self.tick.setInterval(30_000)
        self.tick.timeout.connect(self._tick)
        self.tick.start()
        self.setup()

    # ------------------------------------------------------------------ configuration
    @property
    def client_id(self) -> str:
        return (self.settings.raw("m365_client_id") or m365.BUILTIN_CLIENT_ID).strip()

    @property
    def tenant(self) -> str:
        return (self.settings.raw("m365_tenant") or "common").strip()

    @property
    def personal(self) -> bool:
        return m365.Auth.is_personal(self.account)

    @property
    def signed_in(self) -> bool:
        return self.account is not None and self.state not in ("signed_out", "unconfigured", "unavailable")

    def configure(self, client_id: str, tenant: str) -> None:
        changed = client_id.strip() != self.client_id or (tenant.strip() or "common") != self.tenant
        self.settings.set_raw("m365_client_id", client_id.strip())
        self.settings.set_raw("m365_tenant", tenant.strip() or "common")
        if changed:
            if self.auth is not None:
                self.auth.sign_out()
            self.setup()

    def setup(self) -> None:
        self.timer.stop()
        self.auth, self.graph, self.account, self.snapshot, self._me = None, None, None, None, None
        if not m365.msal_available():
            self._set("unavailable", "The Microsoft sign-in library isn't installed — run run.bat again.")
            return
        if not self.client_id:
            self._set("unconfigured")
            return
        try:
            self.auth = m365.Auth(self.client_id, self.tenant)
        except m365.M365Error as exc:
            self._set("error", str(exc))
            return
        self.graph = m365.Graph(self.auth.token)
        self._set("loading")
        self._load_account()

    def _load_account(self) -> None:
        """Look up a cached account in the background (MSAL needs the network to start)."""
        auth = self.auth
        if auth is None:
            return

        def found(acct):
            if auth is not self.auth:
                return
            self.account = acct
            self.timer.start()      # keeps retrying if we were offline
            if acct:
                self.refresh()
            else:
                self.timer.stop()
                self._set("signed_out")

        def failed(exc):
            if auth is not self.auth:
                return
            self.timer.start()      # try again at the next refresh tick
            self._set("error", str(exc))

        run_async(auth.account, on_result=found, on_error=failed)

    def _set(self, state: str, message: str = "") -> None:
        self.state, self.message = state, message
        self.changed.emit()

    # ------------------------------------------------------------------ sign in / out
    def sign_in(self, hwnd: int | None = None) -> None:
        if self.auth is None or self.state == "signing_in":
            return
        self._set("signing_in")
        run_async(self.auth.sign_in, hwnd, on_result=self._signed_in, on_error=self._sign_in_failed)

    def _signed_in(self, account: dict) -> None:
        self.account = account or (self.auth.account() if self.auth else None)
        self._me = None
        self._set("loading")
        self.timer.start()
        self.refresh()

    def _sign_in_failed(self, exc: Exception) -> None:
        self._set("signed_out", str(exc))

    def sign_out(self) -> None:
        if self.auth is not None:
            self.auth.sign_out()
        self.timer.stop()
        self.account, self.snapshot, self._me = None, None, None
        self._set("signed_out" if self.auth else self.state)

    # ------------------------------------------------------------------ data
    def window_start(self) -> datetime:
        return datetime.combine(self.start_day or date.today(), dtime()).astimezone()

    def set_window(self, start_day: date | None, days: int) -> None:
        self.start_day = None if start_day in (None, date.today()) else start_day
        self.days = max(1, min(days, 31))
        self.settings.set("m365_days", self.days)
        self.refresh()

    def refresh(self) -> None:
        if self.graph is None:
            return
        if self.account is None:
            if self.state == "error" and self.auth is not None:   # offline at startup: retry
                self._load_account()
            return
        if self._busy:
            self._pending = True
            return
        self._busy = True
        if self.state not in ("ready", "loading"):
            self._set("loading")
        run_async(self._fetch, self.window_start(), self.days, self.personal,
                  bool(self.settings.get("m365_mail")), on_result=self._fetched, on_error=self._fetch_failed)

    def _fetch(self, start: datetime, days: int, personal: bool, want_mail: bool) -> m365.Snapshot:
        if self._me is None:
            self._me = m365.profile(self.graph)
        return m365.fetch_snapshot(self.graph, start, days, personal, want_mail, me=self._me)

    def _done(self) -> None:
        self._busy = False
        if self._pending:
            self._pending = False
            QTimer.singleShot(0, self.refresh)

    def _fetched(self, snap: m365.Snapshot) -> None:
        self.snapshot = snap
        self._set("ready")
        self._done()
        self._tick()

    def _fetch_failed(self, exc: Exception) -> None:
        if isinstance(exc, m365.AuthRequired):
            self.account = None
            self.timer.stop()
            self._set("signed_out", "Your Microsoft 365 sign-in has expired — please sign in again.")
        else:
            self._set("error" if self.snapshot is None else "ready", str(exc))
        self._done()

    def create_event(self, ev: m365.NewEvent, on_done, on_error) -> None:
        def ok(created):
            on_done(created)
            self.refresh()
        run_async(m365.create_event, self.graph, ev, on_result=ok, on_error=on_error)

    def respond(self, event: m365.Event, action: str, on_error) -> None:
        run_async(m365.respond, self.graph, event.id, action,
                  on_result=lambda _r: self.refresh(), on_error=on_error)

    # ------------------------------------------------------------------ derived
    def upcoming(self, now: datetime | None = None, limit: int = 3) -> list[m365.Event]:
        """Timed meetings happening now or later today/tomorrow (not declined) — for Dashboard."""
        snap = self.snapshot
        if snap is None:
            return []
        now = now or datetime.now().astimezone()
        horizon = now + timedelta(hours=36)
        out = [e for e in snap.events
               if not e.all_day and e.response != "declined" and e.end > now and e.start < horizon]
        return out[:limit]

    def _tick(self) -> None:
        lead = int(self.settings.get("m365_remind"))
        self.clock.emit()
        if lead <= 0 or self.snapshot is None:
            return
        now = datetime.now().astimezone()
        for e in self.upcoming(now, limit=10):
            key = (e.id, e.start.isoformat())
            if key in self._reminded or e.show_as == "free":
                continue
            until = (e.start - now).total_seconds()
            if -60 <= until <= lead * 60:
                self._reminded.add(key)
                self.reminder.emit(e)
