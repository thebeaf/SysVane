from __future__ import annotations


from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout

from ..core.sensors import find_lhm_dlls, pawnio_installed
from ..core.utils import IS_WINDOWS, is_admin, open_url
from ..ui.widgets import Card, button, label
from .base import Page


class SettingsPage(Page):
    title = "Settings"
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        s = ctx.settings

        look = Card("Appearance")
        lg = QGridLayout()
        lg.setHorizontalSpacing(24)
        lg.setColumnStretch(2, 1)
        self.theme_box = QComboBox()
        for text, mode in (("System default", "system"), ("Light", "light"), ("Dark", "dark")):
            self.theme_box.addItem(text, mode)
        self.theme_box.setFixedWidth(260)
        self.theme_box.setCurrentIndex(max(self.theme_box.findData(s.get("theme")), 0))
        self.theme_box.currentIndexChanged.connect(lambda: ctx.apply_theme(self.theme_box.currentData()))
        lg.addWidget(label("Theme"), 0, 0)
        lg.addWidget(self.theme_box, 0, 1)
        lg.addWidget(label("System default follows Windows' light/dark setting and switches with it.", "Faint"), 1, 1, 1, 2)
        look.body.addLayout(lg)
        self.content.addWidget(look)

        general = Card("General")
        g = QGridLayout()
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(12)
        g.setColumnStretch(2, 1)

        self.unit = QComboBox()
        self.unit.addItem("Celsius (°C)", "C")
        self.unit.addItem("Fahrenheit (°F)", "F")
        self.unit.setFixedWidth(260)
        self.unit.setCurrentIndex(0 if s.temp_unit == "C" else 1)
        self.unit.currentIndexChanged.connect(lambda: s.set("temp_unit", self.unit.currentData()))
        g.addWidget(label("Temperature unit (also weather)"), 0, 0)
        g.addWidget(self.unit, 0, 1)

        self.interval = QComboBox()
        for ms, text in ((1000, "Every second"), (2000, "Every 2 seconds"), (5000, "Every 5 seconds")):
            self.interval.addItem(text, ms)
        self.interval.setFixedWidth(260)
        self.interval.setCurrentIndex(max(self.interval.findData(s.refresh_ms), 0))
        self.interval.currentIndexChanged.connect(self._interval)
        g.addWidget(label("Live refresh rate"), 1, 0)
        g.addWidget(self.interval, 1, 1)

        self.admin_start = QCheckBox("Always start as administrator (needed for CPU temperatures)")
        self.admin_start.setChecked(s.start_as_admin)
        self.admin_start.toggled.connect(lambda v: s.set("start_as_admin", v))
        self.admin_start.setEnabled(IS_WINDOWS)
        g.addWidget(self.admin_start, 2, 0, 1, 3)
        general.body.addLayout(g)
        self.content.addWidget(general)

        loc = Card("Location (News & weather)")
        lc = QGridLayout()
        lc.setHorizontalSpacing(24)
        lc.setColumnStretch(2, 1)
        self.loc_box = QComboBox()
        for text, mode in (("Automatic — Windows location, then IP address", "auto"),
                           ("IP address only", "ip"), ("A city I choose", "manual")):
            self.loc_box.addItem(text, mode)
        self.loc_box.setFixedWidth(360)
        self.loc_box.setCurrentIndex(max(self.loc_box.findData(s.get("loc_mode")), 0))
        self.loc_box.currentIndexChanged.connect(self._loc_mode)
        lc.addWidget(label("Find my location by"), 0, 0)
        lc.addWidget(self.loc_box, 0, 1)
        lc.addWidget(label("Precise Windows location needs Location services on and “Let desktop apps access your "
                           "location” allowed in Windows Settings › Privacy. Choose the city on the News & weather "
                           "page with “Change location”.", "Faint", wrap=True), 1, 0, 1, 3)
        loc.body.addLayout(lc)
        self.content.addWidget(loc)

        self._build_m365(ctx)

        sensors = Card("Temperature sensors")
        dlls = find_lhm_dlls()
        rows = [
            ("LibreHardwareMonitor library", f"Installed ({len(dlls)} files in vendor\\lhm)" if dlls
             else "Not installed — run setup_sensors.ps1"),
            ("PawnIO driver", "Installed" if pawnio_installed() else "Not installed" if IS_WINDOWS else "n/a"),
            ("Running as administrator", "Yes" if is_admin() else "No"),
            ("Active source", ctx.sensors.hub.status.source),
        ]
        sg = QGridLayout()
        sg.setHorizontalSpacing(24)
        sg.setVerticalSpacing(6)
        sg.setColumnStretch(1, 1)
        self.values = []
        for r, (k, v) in enumerate(rows):
            sg.addWidget(label(k, "Muted"), r, 0)
            val = label(v)
            self.values.append(val)
            sg.addWidget(val, r, 1)
        sensors.body.addLayout(sg)
        sensors.body.addWidget(label(
            "Full CPU core temperatures come from LibreHardwareMonitor, which needs the signed PawnIO driver "
            "and administrator rights. Without them SysVane falls back to Windows' ACPI thermal zones, which "
            "many desktops report coarsely or not at all.", "Faint", wrap=True))
        sensors.header.addWidget(button("Get PawnIO", "Link", on_click=lambda: open_url("https://pawnio.eu")))
        self.content.addWidget(sensors)

        self.content.addStretch(1)

    def _build_m365(self, ctx) -> None:
        from PySide6.QtWidgets import QLineEdit
        from ..core import m365
        svc = ctx.m365
        card = Card("Microsoft 365 (Calendar & mail)")
        g = QGridLayout()
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(10)
        g.setColumnStretch(2, 1)
        self.m365_status = label("")
        g.addWidget(label("Status"), 0, 0)
        g.addWidget(self.m365_status, 0, 1, 1, 2)
        self.m365_cid = QLineEdit(ctx.settings.raw("m365_client_id"))
        self.m365_cid.setPlaceholderText(m365.BUILTIN_CLIENT_ID or "Application (client) ID from Entra ID")
        self.m365_cid.setFixedWidth(360)
        self.m365_tenant = QLineEdit(ctx.settings.raw("m365_tenant") or "common")
        self.m365_tenant.setFixedWidth(360)
        self.m365_tenant.setToolTip("common = work and personal accounts · organizations = work only · "
                                    "or a tenant ID/domain for one organisation")
        g.addWidget(label("App (client) ID"), 1, 0)
        g.addWidget(self.m365_cid, 1, 1)
        g.addWidget(label("Tenant"), 2, 0)
        g.addWidget(self.m365_tenant, 2, 1)
        g.addWidget(button("Save", on_click=self._save_m365), 2, 2, Qt.AlignLeft)
        self.remind = QComboBox()
        for mins, text in ((0, "Off"), (1, "1 minute before"), (5, "5 minutes before"),
                           (10, "10 minutes before"), (15, "15 minutes before")):
            self.remind.addItem(text, mins)
        self.remind.setFixedWidth(260)
        self.remind.setCurrentIndex(max(self.remind.findData(ctx.settings.get("m365_remind")), 0))
        self.remind.currentIndexChanged.connect(lambda: ctx.settings.set("m365_remind", self.remind.currentData()))
        g.addWidget(label("Meeting reminders"), 3, 0)
        g.addWidget(self.remind, 3, 1)
        self.mail_box = QCheckBox("Show my unread Outlook mail on the Calendar page")
        self.mail_box.setChecked(ctx.settings.get("m365_mail"))
        self.mail_box.toggled.connect(self._mail_toggled)
        g.addWidget(self.mail_box, 4, 0, 1, 3)
        card.body.addLayout(g)
        card.body.addWidget(label(
            "Reminders appear as Windows notifications while SysVane is running; click one to join the meeting. "
            "Sign-in tokens are stored encrypted with Windows DPAPI in your user profile.", "Faint", wrap=True))
        self.m365_out = button("Sign out", "Link", on_click=svc.sign_out)
        card.header.addWidget(self.m365_out)
        card.header.addWidget(button("Open Calendar", "Link", on_click=lambda: ctx.navigate("calendar")))
        self.content.addWidget(card)
        svc.changed.connect(self._m365_status)
        self._m365_status()

    def _save_m365(self) -> None:
        self.ctx.m365.configure(self.m365_cid.text(), self.m365_tenant.text())

    def _mail_toggled(self, on: bool) -> None:
        self.ctx.settings.set("m365_mail", on)
        self.ctx.m365.refresh()

    def _m365_status(self) -> None:
        svc = self.ctx.m365
        snap = svc.snapshot
        text = {
            "unavailable": "Sign-in library missing — run run.bat again",
            "unconfigured": "Not set up — enter your app (client) ID",
            "signed_out": "Not signed in",
            "signing_in": "Signing in…",
            "loading": "Signed in — loading",
            "ready": f"Signed in as {snap.name or snap.email} ({snap.email})" if snap else "Signed in",
            "error": svc.message or "Error",
        }.get(svc.state, svc.state)
        self.m365_status.setText(text)
        self.m365_out.setVisible(svc.account is not None)

    def _loc_mode(self) -> None:
        mode = self.loc_box.currentData()
        self.ctx.settings.set("loc_mode", mode)
        if mode == "manual" and not self.ctx.settings.get("loc_manual"):
            self.ctx.navigate("news")
            page = self.ctx.window.pages.get("news")
            if page is not None:
                page.change_location()

    def on_shown(self) -> None:
        st = self.ctx.sensors.hub.status
        self.values[3].setText(st.source + (f" — {st.message}" if st.message else ""))

    def _interval(self) -> None:
        ms = self.interval.currentData()
        self.ctx.settings.set("refresh_ms", ms)
        self.ctx.apply_refresh(ms)
