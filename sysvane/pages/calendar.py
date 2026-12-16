"""Calendar & mail: the Outlook/Teams calendar and the Outlook inbox from Microsoft 365."""
from __future__ import annotations

import re
from datetime import date, datetime, time as dtime, timedelta

from PySide6.QtCore import QDate, Qt, QTime, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCalendarWidget, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLineEdit, QMenu,
                               QPlainTextEdit, QScrollArea, QStackedWidget, QTimeEdit, QVBoxLayout, QWidget)

from ..core import m365
from ..core.utils import open_url
from ..ui import theme
from ..ui.widgets import Banner, Card, button, label
from .base import Page

SHOW_AS_COLOR = {"busy": "ACCENT", "tentative": "WARN", "oof": "MEM", "workingElsewhere": "GOOD",
                 "free": "TEXT_3", "unknown": "TEXT_3"}
RESPONSE_TEXT = {"tentativelyAccepted": "Tentative", "declined": "Declined", "notResponded": "Not responded",
                 "none": "Not responded"}
ENTRA_URL = "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
EMAIL_RE = re.compile(r"^[^@\s;,]+@[^@\s;,]+\.[^@\s;,]+$")


def fmt_time(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def fmt_until(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "starting now"
    if m < 60:
        return f"in {m} min"
    h, m = divmod(m, 60)
    return f"in {h}h {m}m" if m else f"in {h}h"


def day_title(d: date) -> str:
    today = date.today()
    if d == today:
        return "Today · " + d.strftime("%A %B %d").replace(" 0", " ")
    if d == today + timedelta(days=1):
        return "Tomorrow · " + d.strftime("%A %B %d").replace(" 0", " ")
    return d.strftime("%A %B %d").replace(" 0", " ")


def fmt_age(dt: datetime) -> str:
    secs = (datetime.now().astimezone() - dt).total_seconds()
    if secs < 3600:
        return f"{max(int(secs // 60), 1)} min ago"
    if dt.date() == date.today():
        return fmt_time(dt)
    if secs < 7 * 86400:
        return dt.strftime("%a ") + fmt_time(dt)
    return dt.strftime("%b %d").replace(" 0", " ")


def copy_text(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


# ====================================================================== rows
class ColorBar(QWidget):
    def __init__(self, key: str, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self.setFixedWidth(4)

    def paintEvent(self, e) -> None:
        from PySide6.QtGui import QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor(self.key))
        p.drawRoundedRect(self.rect(), 2, 2)
        p.end()


class EventRow(QFrame):
    def __init__(self, ev: m365.Event, page: "CalendarPage", parent=None) -> None:
        super().__init__(parent)
        self.ev, self.page = ev, page
        self.setObjectName("EventRow")
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 9, 10, 9)
        lay.setSpacing(12)
        lay.addWidget(ColorBar(SHOW_AS_COLOR.get(ev.show_as, "ACCENT")))

        times = QVBoxLayout()
        times.setSpacing(1)
        if ev.all_day:
            self.t1 = label("All day")
            self.t2 = label(self._span_days(), "Faint")
        else:
            self.t1 = label(fmt_time(ev.start))
            self.t2 = label(fmt_time(ev.end), "Faint")
        self.t1.setStyleSheet("font-weight: 600;")
        self.countdown = label("", "Faint")
        for w in (self.t1, self.t2, self.countdown):
            times.addWidget(w)
        times.addStretch(1)
        tw = QWidget()
        tw.setLayout(times)
        tw.setFixedWidth(92)
        lay.addWidget(tw)

        mid = QVBoxLayout()
        mid.setSpacing(3)
        title = label(ev.subject, wrap=True)
        title.setStyleSheet("font-weight: 600;" + (" text-decoration: line-through;"
                                                  if ev.response == "declined" else ""))
        mid.addWidget(title)
        meta = []
        if ev.location:
            meta.append(ev.location)
        if ev.organizer and not ev.is_organizer:
            meta.append(f"Organizer: {ev.organizer}")
        elif ev.is_organizer and ev.attendees:
            meta.append(f"You organised · {ev.attendees} invited")
        if meta:
            mid.addWidget(label("  ·  ".join(meta), "Faint", wrap=True))
        chips = QHBoxLayout()
        chips.setSpacing(6)
        if ev.is_teams:
            chips.addWidget(label("Teams meeting", "ChipTeams"))
        elif ev.join_url:
            chips.addWidget(label("Online meeting", "ChipTeams"))
        if ev.needs_response or ev.response in ("tentativelyAccepted", "declined"):
            chips.addWidget(label(RESPONSE_TEXT.get(ev.response, ""), "ChipWarn" if ev.needs_response else "Chip"))
        if ev.show_as == "oof":
            chips.addWidget(label("Out of office", "Chip"))
        if chips.count():
            chips.addStretch(1)
            mid.addLayout(chips)
        lay.addLayout(mid, 1)

        right = QVBoxLayout()
        right.setSpacing(6)
        self.join = None
        if ev.join_url:
            self.join = button("Join", on_click=lambda: open_url(ev.join_url),
                               tooltip="Join the meeting in Teams")
            self.join.setFixedWidth(84)
            right.addWidget(self.join)
        more = button("•••", "IconButton", tooltip="More actions")
        more.setFixedWidth(84 if ev.join_url else 44)
        more.clicked.connect(lambda: self._menu(more.mapToGlobal(more.rect().bottomLeft())))
        right.addWidget(more)
        right.addStretch(1)
        lay.addLayout(right)
        self.setToolTip(ev.preview or ev.subject)
        self.update_clock(datetime.now().astimezone())

    def _span_days(self) -> str:
        days = (self.ev.end.date() - self.ev.start.date()).days
        return f"{days} days" if days > 1 else ""

    def update_clock(self, now: datetime) -> None:
        state = self.ev.state(now)
        self.setObjectName("EventRowNow" if state == "now" and not self.ev.all_day else "EventRow")
        self.style().unpolish(self)
        self.style().polish(self)
        if state == "past" and not self.ev.all_day:
            eff = QGraphicsOpacityEffect(self)
            eff.setOpacity(0.5)
            self.setGraphicsEffect(eff)
            self.countdown.setText("")
            if self.join:
                self.join.setObjectName("")
                self.join.setText("Rejoin" if (now - self.ev.end) < timedelta(minutes=15) else "Join")
        elif state == "now" and not self.ev.all_day:
            self.countdown.setText("Now")
            self.countdown.setObjectName("Good")
        elif not self.ev.all_day:
            until = (self.ev.start - now).total_seconds()
            self.countdown.setText(fmt_until(until) if until < 3 * 3600 else "")
            self.countdown.setObjectName("Warn" if until <= 15 * 60 else "Faint")
        self.countdown.style().unpolish(self.countdown)
        self.countdown.style().polish(self.countdown)
        if self.join and state != "past":
            soon = state == "now" or (self.ev.start - now) <= timedelta(minutes=10)
            self.join.setObjectName("Primary" if soon else "")
            self.join.style().unpolish(self.join)
            self.join.style().polish(self.join)

    def _menu(self, pos) -> None:
        ev, m = self.ev, QMenu(self)
        if ev.web_link:
            m.addAction("Open in Outlook", lambda: open_url(ev.web_link))
        if ev.join_url:
            m.addAction("Join meeting", lambda: open_url(ev.join_url))
            m.addAction("Copy meeting link", lambda: copy_text(ev.join_url))
        m.addAction("Copy details", lambda: copy_text(self.page.describe(ev)))
        if not ev.is_organizer and ev.attendees:
            m.addSeparator()
            for text, action, current in (("Accept", "accept", "accepted"),
                                          ("Tentative", "tentative", "tentativelyAccepted"),
                                          ("Decline", "decline", "declined")):
                a = m.addAction(text, lambda act=action: self.page.respond(ev, act))
                a.setCheckable(True)
                a.setChecked(ev.response == current)
        m.exec(pos)

    def contextMenuEvent(self, e) -> None:
        self._menu(e.globalPos())

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.ev.web_link:
            open_url(self.ev.web_link)


class MailRow(QFrame):
    def __init__(self, mail: m365.Mail, parent=None) -> None:
        super().__init__(parent)
        self.mail = mail
        self.setObjectName("MailRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(mail.preview or mail.subject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(1)
        top = QHBoxLayout()
        who = label(("! " if mail.important else "") + mail.sender)
        who.setStyleSheet("font-weight: 600;")
        top.addWidget(who, 1)
        top.addWidget(label(fmt_age(mail.received), "Faint"))
        lay.addLayout(top)
        subj = label(mail.subject + ("  📎" if mail.attachments else ""))
        subj.setMinimumWidth(10)
        lay.addWidget(subj)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.mail.web_link:
            open_url(self.mail.web_link)


# ====================================================================== dialogs
class NewEventDialog(QDialog):
    DURATIONS = [(15, "15 minutes"), (30, "30 minutes"), (45, "45 minutes"), (60, "1 hour"),
                 (90, "1.5 hours"), (120, "2 hours"), (180, "3 hours"), (240, "4 hours")]

    def __init__(self, personal: bool, day: date | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New event")
        self.setMinimumWidth(500)
        self.result_event: m365.NewEvent | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        g.setColumnStretch(1, 1)

        self.subject = QLineEdit()
        self.subject.setPlaceholderText("Add a title")
        g.addWidget(label("Title"), 0, 0)
        g.addWidget(self.subject, 0, 1, 1, 3)

        now = datetime.now()
        start = (now + timedelta(minutes=30 - now.minute % 30)).replace(second=0, microsecond=0)
        if day and day != date.today():
            start = datetime.combine(day, dtime(9, 0))
        self.date = QDateEdit(QDate(start.year, start.month, start.day))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("ddd MMM d, yyyy")
        self.time = QTimeEdit(QTime(start.hour, start.minute))
        self.time.setDisplayFormat("h:mm AP")
        self.duration = QComboBox()
        for mins, text in self.DURATIONS:
            self.duration.addItem(text, mins)
        self.duration.setCurrentIndex(1)
        self.all_day = QCheckBox("All day")
        self.all_day.toggled.connect(lambda v: (self.time.setEnabled(not v), self.duration.setEnabled(not v)))
        g.addWidget(label("When"), 1, 0)
        g.addWidget(self.date, 1, 1)
        g.addWidget(self.time, 1, 2)
        g.addWidget(self.duration, 1, 3)
        g.addWidget(self.all_day, 2, 1)

        self.attendees = QLineEdit()
        self.attendees.setPlaceholderText("name@company.com; another@company.com")
        g.addWidget(label("Invite"), 3, 0)
        g.addWidget(self.attendees, 3, 1, 1, 3)
        self.location = QLineEdit()
        self.location.setPlaceholderText("Room or address (optional)")
        g.addWidget(label("Location"), 4, 0)
        g.addWidget(self.location, 4, 1, 1, 3)
        self.teams = QCheckBox("Teams meeting")
        self.teams.setChecked(not personal)
        if personal:
            self.teams.setEnabled(False)
            self.teams.setToolTip("Teams meeting links need a work or school account.")
        g.addWidget(self.teams, 5, 1, 1, 3)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Notes or agenda (optional)")
        self.notes.setFixedHeight(90)
        g.addWidget(label("Notes"), 6, 0, Qt.AlignTop)
        g.addWidget(self.notes, 6, 1, 1, 3)
        lay.addLayout(g)
        self.err = label("", "Hot", wrap=True)
        self.err.hide()
        lay.addWidget(self.err)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("Save", QDialogButtonBox.AcceptRole)
        self.ok.setObjectName("Primary")
        bb.addButton("Cancel", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.subject.setFocus()

    def _accept(self) -> None:
        if not self.subject.text().strip():
            return self._fail("Give the event a title.")
        people = [a.strip() for a in re.split(r"[;,\s]+", self.attendees.text()) if a.strip()]
        bad = [a for a in people if not EMAIL_RE.match(a)]
        if bad:
            return self._fail("These don't look like email addresses: " + ", ".join(bad))
        d = self.date.date().toPython()
        start = datetime.combine(d, self.time.time().toPython().replace(second=0, microsecond=0))
        end = start + timedelta(minutes=int(self.duration.currentData()))
        if self.all_day.isChecked():
            start, end = datetime.combine(d, dtime()), datetime.combine(d + timedelta(days=1), dtime())
        self.result_event = m365.NewEvent(
            subject=self.subject.text().strip(), start=start, end=end, all_day=self.all_day.isChecked(),
            location=self.location.text().strip(), attendees=people,
            teams=self.teams.isChecked() and self.teams.isEnabled(), notes=self.notes.toPlainText().strip())
        self.accept()

    def _fail(self, text: str) -> None:
        self.err.setText(text)
        self.err.show()


# ====================================================================== page
class CalendarPage(Page):
    title = "Calendar & mail"
    subtitle = "Your Outlook and Teams calendar and Outlook inbox from Microsoft 365."

    RANGES = [(1, "Day"), (3, "3 days"), (7, "Week"), (14, "2 weeks")]

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.svc = ctx.m365
        self.rows: list[EventRow] = []
        self._shown_snapshot = None
        self._flash_text = ""
        self._next = None

        self.who = label("", "Chip")
        self.who.hide()
        self.refresh_btn = button("Refresh", on_click=self.svc.refresh)
        self.new_btn = button("New event", "Primary", on_click=self.new_event)
        self.out_btn = button("Sign out", "Link", on_click=self.sign_out)
        for w in (self.who, self.refresh_btn, self.new_btn, self.out_btn):
            self.header.add_action(w)

        self.banner = Banner("", "warn")
        self.banner.hide()
        self.content.addWidget(self.banner)

        self.stack = QStackedWidget()
        self.content.addWidget(self.stack, 1)
        self.setup_view = self._build_setup()
        self.signin_view = self._build_signin()
        self.main_view = self._build_main()
        for w in (self.setup_view, self.signin_view, self.main_view):
            self.stack.addWidget(w)

        self.svc.changed.connect(self.sync)
        self.svc.clock.connect(self._clock)
        self.sync()

    # ------------------------------------------------------------------ views
    def _build_setup(self) -> QWidget:
        host = QScrollArea()
        host.setWidgetResizable(True)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 0, 0)
        card = Card("Connect Microsoft 365")
        card.body.addWidget(label(
            "SysVane talks to Microsoft 365 through Microsoft Graph, the same service Outlook and Teams use. "
            "Microsoft requires every app to be registered once in Entra ID (Azure AD). It's free and takes "
            "about five minutes. Do it once, and paste the Application (client) ID below. If you build "
            "SysVane for other people, put the ID in sysvane/core/m365.py (BUILTIN_CLIENT_ID) and they "
            "can skip this step.", "Muted", wrap=True))
        steps = label("", wrap=True)
        steps.setTextFormat(Qt.RichText)
        steps.setText(
            "<ol style='margin-left:-18px'>"
            "<li>Open <b>Entra admin center › App registrations › New registration</b>. Name it <b>SysVane</b>.</li>"
            "<li><b>Supported account types:</b> “Accounts in any organizational directory and personal Microsoft "
            "accounts” (or only your organisation, if it's just for work).</li>"
            "<li><b>Redirect URI:</b> choose <i>Public client/native (mobile &amp; desktop)</i> and enter "
            "<code>http://localhost</code>. Register.</li>"
            "<li>Under <b>Authentication</b>, add the broker redirect URI shown below (gives Windows single "
            "sign-on).</li>"
            "<li>Under <b>API permissions › Microsoft Graph › Delegated</b>, add <b>Calendars.ReadWrite</b> and "
            "<b>Mail.Read</b> (User.Read is already there). For a work tenant, press "
            "<b>Grant admin consent</b>.</li>"
            "<li>Copy the <b>Application (client) ID</b> from Overview into the box below.</li></ol>")
        card.body.addWidget(steps)
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        g.setColumnStretch(1, 1)
        self.cid = QLineEdit(self.ctx.settings.raw("m365_client_id"))
        self.cid.setPlaceholderText("00000000-0000-0000-0000-000000000000")
        self.cid.textChanged.connect(self._update_broker_uri)
        self.tenant = QLineEdit(self.ctx.settings.raw("m365_tenant") or "common")
        self.tenant.setToolTip("common = work and personal accounts · organizations = work accounts only · "
                               "or your tenant ID / domain to allow only your organisation")
        self.broker_uri = QLineEdit()
        self.broker_uri.setReadOnly(True)
        g.addWidget(label("Application (client) ID"), 0, 0)
        g.addWidget(self.cid, 0, 1)
        g.addWidget(label("Tenant"), 1, 0)
        g.addWidget(self.tenant, 1, 1)
        g.addWidget(label("Broker redirect URI"), 2, 0)
        g.addWidget(self.broker_uri, 2, 1)
        g.addWidget(button("Copy", on_click=lambda: copy_text(self.broker_uri.text())), 2, 2)
        card.body.addLayout(g)
        row = QHBoxLayout()
        row.addWidget(button("Open Entra app registrations", "Link", on_click=lambda: open_url(ENTRA_URL)))
        row.addStretch(1)
        row.addWidget(button("Save and continue", "Primary", on_click=self._save_setup))
        card.body.addLayout(row)
        self._update_broker_uri()
        v.addWidget(card)
        v.addStretch(1)
        host.setWidget(inner)
        return host

    def _update_broker_uri(self) -> None:
        self.broker_uri.setText(m365.broker_redirect_uri(self.cid.text().strip()))

    def _save_setup(self) -> None:
        cid = self.cid.text().strip()
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", cid):
            self._banner("That doesn't look like an Application (client) ID — it's a 36-character GUID "
                         "from the app registration's Overview page.", "warn")
            return
        self.svc.configure(cid, self.tenant.text())

    def _build_signin(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        card = Card("Sign in")
        card.body.addWidget(label(
            "Sign in with your work, school or personal Microsoft account. On a PC that's already signed in "
            "to your work account, Windows signs you in without asking for a password. SysVane asks only to "
            "read and update your calendar and to read your inbox. Your sign-in is stored encrypted, and "
            "only your Windows account can read it.", "Muted", wrap=True))
        row = QHBoxLayout()
        self.signin_btn = button("Sign in with Microsoft", "Primary", on_click=self._sign_in)
        row.addWidget(self.signin_btn)
        row.addWidget(button("Change app registration", "Link", on_click=self._show_setup))
        row.addStretch(1)
        card.body.addLayout(row)
        v.addWidget(card)
        v.addStretch(1)
        return w

    def _build_main(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(16)

        agenda = Card("Agenda")
        self.prev_btn = button("◀", on_click=lambda: self._shift(-1), tooltip="Earlier")
        self.today_btn = button("Today", on_click=lambda: self._go_day(date.today()))
        self.next_btn = button("▶", on_click=lambda: self._shift(1), tooltip="Later")
        for b in (self.prev_btn, self.next_btn):
            b.setMinimumWidth(0)
            b.setFixedWidth(38)
        self.range_box = QComboBox()
        for days, text in self.RANGES:
            self.range_box.addItem(text, days)
        idx = self.range_box.findData(self.svc.days)
        self.range_box.setCurrentIndex(idx if idx >= 0 else 2)
        self.range_box.currentIndexChanged.connect(
            lambda: self.svc.set_window(self.svc.start_day, int(self.range_box.currentData())))
        self.span_label = label("", "Faint")
        agenda.header.addWidget(self.span_label)
        agenda.header.addSpacing(8)
        for b in (self.prev_btn, self.today_btn, self.next_btn, self.range_box):
            agenda.header.addWidget(b)
        self.agenda_area = QScrollArea()
        self.agenda_area.setWidgetResizable(True)
        self.agenda_area.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        self.agenda_lay = QVBoxLayout(host)
        self.agenda_lay.setContentsMargins(0, 0, 6, 0)
        self.agenda_lay.setSpacing(6)
        self.agenda_area.setWidget(host)
        agenda.body.addWidget(self.agenda_area, 1)
        h.addWidget(agenda, 3)

        side = QVBoxLayout()
        side.setSpacing(16)
        self.next_card = Card("Next up")
        self.next_title = label("", "MidValue", wrap=True)
        self.next_when = label("", "Muted", wrap=True)
        self.next_join = button("Join Teams meeting", "Primary")
        self.next_join.clicked.connect(self._join_next)
        self.next_join.hide()
        for x in (self.next_title, self.next_when, self.next_join):
            self.next_card.body.addWidget(x)
        side.addWidget(self.next_card)

        cal_card = Card(None, padding=8)
        self.cal = QCalendarWidget()
        self.cal.setGridVisible(False)
        self.cal.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.cal.setHorizontalHeaderFormat(QCalendarWidget.SingleLetterDayNames)
        self.cal.setFirstDayOfWeek(Qt.Sunday)
        self.cal.setMinimumHeight(250)
        self.cal.clicked.connect(lambda qd: self._go_day(qd.toPython()))
        self._style_calendar()
        theme.signals.changed.connect(lambda _n: self._style_calendar())
        cal_card.body.addWidget(self.cal)
        side.addWidget(cal_card)

        self.mail_card = Card("Inbox")
        self.unread = label("", "Chip")
        self.mail_card.header.addWidget(self.unread)
        self.mail_card.header.addWidget(button("Open Outlook", "Link", on_click=self._open_outlook))
        self.mail_area = QScrollArea()
        self.mail_area.setWidgetResizable(True)
        self.mail_area.setFrameShape(QFrame.NoFrame)
        mh = QWidget()
        self.mail_lay = QVBoxLayout(mh)
        self.mail_lay.setContentsMargins(0, 0, 4, 0)
        self.mail_lay.setSpacing(1)
        self.mail_area.setWidget(mh)
        self.mail_card.body.addWidget(self.mail_area, 1)
        side.addWidget(self.mail_card, 1)

        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(372)
        side.setContentsMargins(0, 0, 0, 0)
        h.addWidget(sw)
        return w

    def _style_calendar(self) -> None:
        """Weekends in normal text colour (Qt's default is red) and today in the accent colour."""
        from PySide6.QtGui import QTextCharFormat
        fmt = QTextCharFormat()
        fmt.setForeground(theme.qcolor("TEXT"))
        for d in (Qt.Saturday, Qt.Sunday):
            self.cal.setWeekdayTextFormat(d, fmt)
        self.cal.setDateTextFormat(QDate(), QTextCharFormat())
        today = QTextCharFormat()
        today.setForeground(theme.qcolor("ACCENT"))
        today.setFontWeight(700)
        self.cal.setDateTextFormat(QDate.currentDate(), today)

    # ------------------------------------------------------------------ state
    def sync(self) -> None:
        st, svc = self.svc.state, self.svc
        signed = svc.account is not None and st in ("loading", "ready", "error")
        self.refresh_btn.setVisible(signed)
        self.new_btn.setVisible(signed and svc.snapshot is not None)
        self.out_btn.setVisible(signed)
        self.who.setVisible(signed and bool(svc.snapshot))
        if svc.snapshot:
            s = svc.snapshot
            self.who.setText((s.name or s.email) + ("  ·  personal" if s.personal else ""))
            self.who.setToolTip(s.email)

        msg = svc.message
        if st == "unavailable":
            self.stack.setCurrentWidget(self.signin_view)
            self.signin_btn.setEnabled(False)
        elif st == "unconfigured" or (st == "error" and svc.auth is None):
            self.stack.setCurrentWidget(self.setup_view)
        elif st in ("signed_out", "signing_in"):
            self.stack.setCurrentWidget(self.signin_view)
            self.signin_btn.setEnabled(st != "signing_in")
            self.signin_btn.setText("Waiting for sign-in…" if st == "signing_in" else "Sign in with Microsoft")
        else:
            self.stack.setCurrentWidget(self.main_view)
            if st == "loading" and svc.snapshot is None:
                self._agenda_message("Loading your calendar…")
            if svc.snapshot is not None and svc.snapshot is not self._shown_snapshot:
                self._show(svc.snapshot)
        if msg and st != "unconfigured":
            self._banner(msg, "warn")
        elif self._flash_text:
            self._banner(self._flash_text, "info")
        else:
            self.banner.hide()

    def _banner(self, text: str, kind: str) -> None:
        name = "Banner" if kind == "warn" else "BannerInfo"
        if self.banner.objectName() != name:
            self.banner.setObjectName(name)
            self.banner.style().unpolish(self.banner)
            self.banner.style().polish(self.banner)
        self.banner.set_text(text)
        self.banner.show()

    def _clear(self, lay) -> None:
        while lay.count():
            item = lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear(item.layout())

    def _agenda_message(self, text: str) -> None:
        self._clear(self.agenda_lay)
        self.rows = []
        self.agenda_lay.addWidget(label(text, "Muted", wrap=True))
        self.agenda_lay.addStretch(1)

    def _show(self, snap: m365.Snapshot) -> None:
        self._shown_snapshot = snap
        first = snap.window_start.date()
        last = (snap.window_end - timedelta(seconds=1)).date()
        span = first.strftime("%b %d").replace(" 0", " ")
        if last != first:
            span += " – " + last.strftime("%b %d").replace(" 0", " ")
        self.span_label.setText(span)
        self.cal.setSelectedDate(QDate(first.year, first.month, first.day))

        self._clear(self.agenda_lay)
        self.rows = []
        by_day: dict[date, list[m365.Event]] = {}
        for ev in snap.events:
            d = max(ev.start.date(), first)
            if ev.all_day:      # multi-day all-day events show on each day they cover
                cur = d
                while cur < ev.end.date() and cur <= last:
                    by_day.setdefault(cur, []).append(ev)
                    cur += timedelta(days=1)
            else:
                by_day.setdefault(d, []).append(ev)
        day = first
        while day <= last:
            evs = by_day.get(day, [])
            if evs or day == date.today() or snap.window_end - snap.window_start <= timedelta(days=3):
                self.agenda_lay.addWidget(label(day_title(day), "DayHeader"))
                if not evs:
                    self.agenda_lay.addWidget(label("Nothing scheduled.", "Faint"))
                for ev in evs:
                    row = EventRow(ev, self)
                    self.rows.append(row)
                    self.agenda_lay.addWidget(row)
            day += timedelta(days=1)
        if not snap.events:
            self.agenda_lay.addWidget(label("No events in this period.", "Muted"))
        self.agenda_lay.addStretch(1)
        self._show_mail(snap)
        self._update_next()

    def _show_mail(self, snap: m365.Snapshot) -> None:
        self._clear(self.mail_lay)
        if not self.ctx.settings.get("m365_mail"):
            self.mail_card.hide()
            return
        self.mail_card.show()
        if snap.mail is None:
            self.unread.setText("")
            self.mail_lay.addWidget(label(snap.mail_error or "Inbox unavailable.", "Muted", wrap=True))
        else:
            self.unread.setText(f"{snap.mail.unread:,} unread")
            if not snap.mail.items:
                self.mail_lay.addWidget(label("You're all caught up.", "Muted"))
            for mail in snap.mail.items:
                self.mail_lay.addWidget(MailRow(mail))
        self.mail_lay.addStretch(1)

    def _clock(self) -> None:
        if not self.isVisible():
            return
        now = datetime.now().astimezone()
        for row in self.rows:
            row.update_clock(now)
        self._update_next()

    def _update_next(self) -> None:
        now = datetime.now().astimezone()
        up = self.svc.upcoming(now, limit=1)
        self._next = up[0] if up else None
        if not self._next:
            self.next_title.setText("Nothing else today")
            self.next_when.setText("No more meetings in the next 36 hours." if self.svc.start_day is None
                                   else "Go back to Today to see what's next.")
            self.next_join.hide()
            return
        e = self._next
        self.next_title.setText(e.subject)
        day = "" if e.start.date() == date.today() else ("Tomorrow, " if e.start.date() == date.today() +
                                                         timedelta(days=1) else e.start.strftime("%a, "))
        when = f"{day}{fmt_time(e.start)} – {fmt_time(e.end)}"
        state = e.state(now)
        when += "  ·  happening now" if state == "now" else f"  ·  {fmt_until((e.start - now).total_seconds())}"
        if e.location:
            when += f"\n{e.location}"
        self.next_when.setText(when)
        self.next_join.setVisible(bool(e.join_url))
        self.next_join.setText("Join Teams meeting" if e.is_teams else "Join meeting")

    # ------------------------------------------------------------------ actions
    def _sign_in(self) -> None:
        self.banner.hide()
        self.svc.sign_in(int(self.window().winId()))

    def sign_out(self) -> None:
        if self.confirm("Sign out", "Sign out of Microsoft 365 on this PC? Your calendar and mail will stop "
                        "showing in SysVane until you sign in again.", ok="Sign out"):
            self.svc.sign_out()
            self._shown_snapshot = None

    def _show_setup(self) -> None:
        self.stack.setCurrentWidget(self.setup_view)

    def _go_day(self, d: date) -> None:
        self.svc.set_window(d, int(self.range_box.currentData()))

    def _shift(self, direction: int) -> None:
        days = int(self.range_box.currentData())
        start = (self.svc.start_day or date.today()) + timedelta(days=direction * days)
        self.svc.set_window(start, days)

    def _join_next(self) -> None:
        if getattr(self, "_next", None) and self._next.join_url:
            open_url(self._next.join_url)

    def _open_outlook(self) -> None:
        open_url("https://outlook.live.com/mail/" if self.svc.personal else "https://outlook.office.com/mail/")

    def new_event(self) -> None:
        dlg = NewEventDialog(self.svc.personal, self.svc.start_day, self)
        if dlg.exec() != QDialog.Accepted or dlg.result_event is None:
            return
        self.new_btn.setEnabled(False)
        self.new_btn.setText("Saving…")

        def done(created):
            self.new_btn.setEnabled(True)
            self.new_btn.setText("New event")
            extra = " Invitations were sent." if dlg.result_event.attendees else ""
            self._flash(f"“{created.subject}” was added to your calendar.{extra}")

        def failed(exc):
            self.new_btn.setEnabled(True)
            self.new_btn.setText("New event")
            self.error("Couldn't create the event", exc)

        self.svc.create_event(dlg.result_event, done, failed)

    def _flash(self, text: str) -> None:
        self._flash_text = text
        self._banner(text, "info")
        QTimer.singleShot(8000, self._end_flash)

    def _end_flash(self) -> None:
        self._flash_text = ""
        self.sync()

    def respond(self, ev: m365.Event, action: str) -> None:
        self.svc.respond(ev, action, on_error=lambda exc: self.error("Couldn't send your response", exc))

    @staticmethod
    def describe(ev: m365.Event) -> str:
        if ev.all_day:
            when = ev.start.strftime("%A %B %d") + " (all day)"
        else:
            when = ev.start.strftime("%A %B %d, ") + f"{fmt_time(ev.start)} – {fmt_time(ev.end)}"
        lines = [ev.subject, when]
        if ev.location:
            lines.append(ev.location)
        if ev.join_url:
            lines.append(ev.join_url)
        return "\n".join(lines)
