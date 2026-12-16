"""Bootable USB creator, inspired by Rufus."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout)

from ..core import usbwrite as U
from ..core.tasks import run_async
from ..core.unattend import WinOptions, build
from ..core.utils import IS_WINDOWS, fmt_bytes, is_admin
from ..ui.widgets import Banner, Card, button, label
from .base import Page

PHASES = {"write": "Writing", "verify": "Verifying", "copy": "Copying files", "split": "Splitting install.wim",
          "badblocks-write": "Bad-block check: writing", "badblocks-read": "Bad-block check: reading back"}


class UsbCreatorPage(Page):
    title = "USB creator"
    subtitle = "Make bootable USB drives from Windows and Linux ISOs, disk images and virtual disks — or just format one."
    scrollable = True

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.image: U.ImageInfo | None = None
        self.drives: list[U.UsbDrive] = []
        self.cancel: threading.Event | None = None
        self.mode = "dd"
        self.setAcceptDrops(True)
        self.can_write = IS_WINDOWS and is_admin()
        if IS_WINDOWS and not is_admin():
            b = Banner("Writing to USB drives needs Administrator mode. You can pick an image and look at it, "
                       "but Start stays disabled.")
            b.add_button(button("Switch to Administrator", on_click=ctx.request_admin))
            self.content.addWidget(b)

        cols = QHBoxLayout()
        cols.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(16)
        right = QVBoxLayout()
        right.setSpacing(16)
        cols.addLayout(left, 3)
        cols.addLayout(right, 2)
        self.content.addLayout(cols)

        # ---- drive
        dc = Card("Drive")
        row = QHBoxLayout()
        self.drive_box = QComboBox()
        self.drive_box.setMinimumWidth(320)
        self.drive_box.currentIndexChanged.connect(self._sync)
        row.addWidget(self.drive_box, 1)
        row.addWidget(button("Refresh", on_click=self.load_drives))
        dc.body.addLayout(row)
        self.show_all = QCheckBox("Also list USB hard drives and other external disks")
        self.show_all.toggled.connect(self.load_drives)
        dc.body.addWidget(self.show_all)
        dc.body.addWidget(label("The disk Windows runs from is never listed.", "Faint"))
        left.addWidget(dc)

        # ---- image
        ic = Card("Boot selection")
        row = QHBoxLayout()
        self.boot_box = QComboBox()
        self.boot_box.addItem("Disk or ISO image", "image")
        self.boot_box.addItem("Non-bootable (just format)", "format")
        self.boot_box.currentIndexChanged.connect(self._boot_changed)
        row.addWidget(self.boot_box)
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.path_edit.setPlaceholderText("Choose an image… (or drop one onto this page)")
        row.addWidget(self.path_edit, 1)
        self.btn_select = button("Select…", "Primary", on_click=self.pick_image)
        row.addWidget(self.btn_select)
        ic.body.addLayout(row)
        self.img_summary = label("", "SectionTitle", wrap=True)
        self.img_notes = label("", "Muted", wrap=True)
        ic.body.addWidget(self.img_summary)
        ic.body.addWidget(self.img_notes)
        ir = QHBoxLayout()
        self.btn_hash = button("Checksums", on_click=self.checksums)
        self.btn_hash.setEnabled(False)
        ir.addWidget(self.btn_hash)
        ir.addStretch(1)
        ic.body.addLayout(ir)
        left.addWidget(ic)

        # ---- options
        oc = Card("Options")
        g = QGridLayout()
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(10)
        g.setColumnStretch(1, 1)
        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.seg_iso = self._segment("ISO mode — copy files", "iso")
        self.seg_dd = self._segment("DD mode — write image", "dd")
        seg.addWidget(self.seg_iso)
        seg.addWidget(self.seg_dd)
        seg.addStretch(1)
        g.addWidget(label("Write mode", "Muted"), 0, 0)
        g.addLayout(seg, 0, 1)
        self.scheme = QComboBox()
        self.scheme.addItem("MBR — boots on BIOS and UEFI PCs", "MBR")
        self.scheme.addItem("GPT — UEFI PCs only", "GPT")
        g.addWidget(label("Partition scheme", "Muted"), 1, 0)
        g.addWidget(self.scheme, 1, 1)
        self.fs = QComboBox()
        self.fs.addItems(["FAT32", "NTFS", "exFAT"])
        self.fs.currentTextChanged.connect(self._sync)
        g.addWidget(label("File system", "Muted"), 2, 0)
        g.addWidget(self.fs, 2, 1)
        self.label_edit = QLineEdit()
        g.addWidget(label("Volume label", "Muted"), 3, 0)
        g.addWidget(self.label_edit, 3, 1)
        self.data_part = QCheckBox("Use the space above 32 GB as a data partition")
        self.data_fs = QComboBox()
        self.data_fs.addItems(["exFAT", "NTFS"])
        dp = QHBoxLayout()
        dp.addWidget(self.data_part)
        dp.addWidget(self.data_fs)
        dp.addStretch(1)
        g.addLayout(dp, 4, 1)
        self.verify = QCheckBox("Verify after writing")
        self.verify.setChecked(True)
        self.badblocks = QCheckBox("Check the drive for bad blocks and fake capacity first (slow)")
        g.addWidget(self.verify, 5, 1)
        g.addWidget(self.badblocks, 6, 1)
        oc.body.addLayout(g)
        self.opt_note = label("", "Faint", wrap=True)
        oc.body.addWidget(self.opt_note)
        left.addWidget(oc)
        left.addStretch(1)

        # ---- Windows options
        self.win_card = Card("Windows installation options")
        self.win_card.body.addWidget(label("Written to the stick as autounattend.xml — Windows Setup reads it "
                                           "automatically.", "Faint", wrap=True))
        self.w_req = QCheckBox("Remove the requirement for TPM 2.0, Secure Boot and 4 GB+ RAM")
        self.w_req.setChecked(True)
        self.w_acct = QCheckBox("Remove the requirement for an online Microsoft account")
        self.w_acct.setChecked(True)
        self.w_local = QCheckBox("Create a local account named")
        self.w_local_name = QLineEdit(os.environ.get("USERNAME", "") or "User")
        self.w_local_name.setMaximumWidth(160)
        lr = QHBoxLayout()
        lr.addWidget(self.w_local)
        lr.addWidget(self.w_local_name)
        lr.addStretch(1)
        self.w_region = QCheckBox(f"Use this PC's regional settings ({QLocale.system().name().replace('_', '-')})")
        self.w_privacy = QCheckBox("Turn off data collection (skip the privacy questions)")
        self.w_bitlocker = QCheckBox("Turn off automatic BitLocker device encryption")
        for w in (self.w_req, self.w_acct):
            self.win_card.body.addWidget(w)
        self.win_card.body.addLayout(lr)
        for w in (self.w_region, self.w_privacy, self.w_bitlocker):
            self.win_card.body.addWidget(w)
        self.win_card.body.addWidget(label("On Windows 11 24H2 and later, if setup still complains about the "
                                           "requirements, choose “Previous version of Setup” on its first screen.",
                                           "Faint", wrap=True))
        right.addWidget(self.win_card)

        # ---- status
        sc = Card("Status")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.state = label("Ready.", "MidValue")
        self.state_sub = label("", "Muted", wrap=True)
        sc.body.addWidget(self.state)
        sc.body.addWidget(self.state_sub)
        sc.body.addWidget(self.bar)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(170)
        sc.body.addWidget(self.log)
        br = QHBoxLayout()
        br.addStretch(1)
        self.btn_cancel = button("Cancel", on_click=self.stop)
        self.btn_cancel.setEnabled(False)
        self.btn_start = button("Start", "Primary", on_click=self.start)
        self.btn_start.setMinimumWidth(130)
        br.addWidget(self.btn_cancel)
        br.addWidget(self.btn_start)
        sc.body.addLayout(br)
        right.addWidget(sc)
        right.addStretch(1)
        self.content.addStretch(1)
        self._boot_changed()

    def _segment(self, text: str, mode: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("Segment")
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: self.set_mode(mode))
        return b

    # ----------------------------------------------------------------- data
    def load(self) -> None:
        self.load_drives()

    def load_drives(self) -> None:
        current = self.drive_box.currentData()

        def done(drives):
            self.drives = drives
            self.drive_box.blockSignals(True)
            self.drive_box.clear()
            for d in drives:
                self.drive_box.addItem(d.title + ("" if d.bus.upper() in ("USB", "SD", "MMC") else f"  [{d.bus}]"), d.number)
            if not drives:
                self.drive_box.addItem("No USB drives found — plug one in and click Refresh", None)
            idx = self.drive_box.findData(current)
            self.drive_box.setCurrentIndex(max(idx, 0))
            self.drive_box.blockSignals(False)
            self._sync()

        run_async(U.list_drives, self.show_all.isChecked(), on_result=done,
                  on_error=lambda e: self.log.appendPlainText(f"Couldn't list drives: {e}"))

    def drive(self) -> U.UsbDrive | None:
        num = self.drive_box.currentData()
        return next((d for d in self.drives if d.number == num), None)

    # ----------------------------------------------------------------- image
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls and os.path.isfile(urls[0]):
            self.set_image(urls[0])

    def pick_image(self) -> None:
        start = os.path.join(os.path.expanduser("~"), "Downloads")
        path, _ = QFileDialog.getOpenFileName(self, "Choose an image", start, U.IMAGE_FILTER)
        if path:
            self.set_image(path)

    def set_image(self, path: str) -> None:
        self.boot_box.setCurrentIndex(0)
        self.path_edit.setText(path)
        self.img_summary.setText("Inspecting image…")
        self.img_notes.setText("")
        self.btn_hash.setEnabled(True)

        def done(info: U.ImageInfo):
            self.image = info
            self.img_summary.setText(info.summary)
            size = f"{fmt_bytes(info.size)}" + (f" → {fmt_bytes(info.data_size)} unpacked" if info.compression and info.data_size else "")
            label_txt = f"Label “{info.label}” · " if info.label else ""
            self.img_notes.setText(label_txt + size + ("<br>" + "<br>".join(info.notes) if info.notes else ""))
            self.label_edit.setText(U.sanitize_label(info.label or os.path.splitext(os.path.basename(path))[0],
                                                     "FAT32"))
            self.set_mode(info.recommended)
            if info.os == "windows":
                self.scheme.setCurrentIndex(0)
                self.fs.setCurrentText("FAT32")
            elif info.efi_boot and not info.bios_boot:
                self.scheme.setCurrentIndex(1)
            self._sync()

        def failed(exc):
            self.image = None
            self.img_summary.setText("Couldn't read this file")
            self.img_notes.setText(str(exc))
            self._sync()

        run_async(U.analyze, path, on_result=done, on_error=failed)

    def _boot_changed(self) -> None:
        fmt = self.boot_box.currentData() == "format"
        self.path_edit.setEnabled(not fmt)
        self.btn_select.setEnabled(not fmt)
        if fmt:
            self.set_mode("format")
            if not self.label_edit.text():
                self.label_edit.setText("USB")
            d = self.drive()
            self.fs.setCurrentText("FAT32" if d and d.size <= U.FAT32_MAX_FORMAT else "exFAT")
        elif self.image:
            self.set_mode(self.image.recommended)
        self._sync()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.seg_iso.setChecked(mode == "iso")
        self.seg_dd.setChecked(mode == "dd")
        self._sync()

    def _sync(self, *_a) -> None:
        img, d, mode = self.image, self.drive(), self.mode
        fmt = mode == "format"
        modes = img.modes if (img and not fmt) else []
        self.seg_iso.setEnabled("iso" in modes)
        self.seg_dd.setEnabled("dd" in modes)
        filecopy = mode in ("iso", "format")
        for w in (self.scheme, self.fs, self.label_edit):
            w.setEnabled(filecopy)
        self.verify.setEnabled(mode == "dd")
        big = d is not None and d.size > U.FAT32_MAX_FORMAT + 64 * U.MiB
        fat = self.fs.currentText() == "FAT32"
        self.data_part.setVisible(filecopy and fat and big)
        self.data_fs.setVisible(filecopy and fat and big)
        self.win_card.setVisible(bool(img and img.os == "windows" and mode == "iso"))
        notes = []
        if mode == "dd":
            notes.append("DD mode copies the image byte-for-byte — the drive will look exactly like the image, "
                         "and Windows may show only a small partition afterwards. Use “Non-bootable” to restore it.")
        if filecopy and fat and big:
            notes.append("Windows can only format FAT32 up to 32 GB, so the boot partition is 32 GB.")
        if mode == "iso" and img and img.os == "linux":
            notes.append("Some Linux distributions only boot from DD mode; if this stick doesn't boot, write it again in DD mode.")
        if mode == "iso" and self.fs.currentText() == "NTFS":
            notes.append("NTFS sticks boot on BIOS PCs, but most UEFI PCs can't start from NTFS. FAT32 is safer.")
        self.opt_note.setText("  ".join(notes))
        ready = d is not None and (fmt or img is not None) and self.cancel is None
        self.btn_start.setEnabled(ready and self.can_write)
        if not IS_WINDOWS:
            self.btn_start.setToolTip("Writing drives is only possible on Windows.")

    # ----------------------------------------------------------------- actions
    def checksums(self) -> None:
        path = self.path_edit.text()
        if not path:
            return
        self.state.setText("Calculating checksums…")
        self.bar.setValue(0)

        def done(h):
            self.state.setText("Ready.")
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Checksums — {os.path.basename(path)}")
            lay = QVBoxLayout(dlg)
            txt = "\n".join(f"{k:8} {v}" for k, v in h.items())
            ed = QPlainTextEdit(txt)
            ed.setReadOnly(True)
            ed.setMinimumSize(640, 110)
            lay.addWidget(ed)
            lay.addWidget(label("Compare these with the values published on the download page.", "Faint"))
            r = QHBoxLayout()
            r.addStretch(1)
            r.addWidget(button("Copy", on_click=lambda: QGuiApplication.clipboard().setText(txt)))
            r.addWidget(button("Close", "Primary", on_click=dlg.accept))
            lay.addLayout(r)
            dlg.exec()

        run_async(U.checksums, path, on_progress=lambda d: self.bar.setValue(int(d["fraction"] * 1000)),
                  on_result=done, on_error=lambda e: self.state.setText(f"Checksum failed: {e}"))

    def _unattend(self) -> str:
        if not (self.image and self.image.os == "windows" and self.mode == "iso"):
            return ""
        o = WinOptions(self.w_req.isChecked(), self.w_acct.isChecked(),
                       self.w_local_name.text().strip() if self.w_local.isChecked() else "",
                       self.w_privacy.isChecked(), self.w_bitlocker.isChecked(),
                       QLocale.system().name().replace("_", "-") if self.w_region.isChecked() else "",
                       "arm64" if self.image.arch == "arm64" else "amd64")
        return build(o) if o.any else ""

    def start(self) -> None:
        d = self.drive()
        if d is None:
            return
        fmt = self.mode == "format"
        what = "format it" if fmt else f"write {os.path.basename(self.image.path)}" if self.image else ""
        if not self.confirm("Erase drive", f"ALL DATA on this drive will be destroyed:\n\n{d.title}\n\n"
                            f"SysVane will {what}. Continue?", "Erase and continue", danger=True):
            return
        job = U.Job(None if fmt else self.image, d, self.mode, self.scheme.currentData(), self.fs.currentText(),
                    self.label_edit.text(), self.data_fs.currentText() if (self.data_part.isVisible() and
                                                                            self.data_part.isChecked()) else "",
                    self.verify.isChecked(), self.badblocks.isChecked(), self._unattend())
        self.cancel = threading.Event()
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.log.clear()
        self.state.setText("Working…")
        self.bar.setValue(0)

        def on_progress(ev):
            if "log" in ev:
                self.log.appendPlainText(ev["log"])
                return
            ph = PHASES.get(ev.get("phase", ""), "Working")
            frac = ev.get("fraction")
            if frac is None:
                self.bar.setRange(0, 0)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(frac * 1000))
            bits = [f"{frac * 100:.0f}%" if frac is not None else ""]
            if ev.get("bytes"):
                bits.append(fmt_bytes(ev["bytes"]))
            if ev.get("rate"):
                bits.append(f"{fmt_bytes(ev['rate'])}/s")
            if ev.get("current"):
                bits.append(ev["current"])
            self.state.setText(ph + "…")
            self.state_sub.setText("  ·  ".join(b for b in bits if b))

        def work(progress):
            return U.run_job(job, lambda m: progress({"log": m}), progress, self.cancel)

        def finish():
            self.cancel = None
            self.btn_cancel.setEnabled(False)
            self.bar.setRange(0, 1000)
            self._sync()
            self.load_drives()

        def done(msg):
            self.state.setText("Done ✓")
            self.state_sub.setText(msg)
            self.bar.setValue(1000)
            self.log.appendPlainText(msg)
            finish()

        def failed(exc):
            cancelled = isinstance(exc, U.Cancelled)
            self.state.setText("Cancelled" if cancelled else "Failed")
            self.state_sub.setText("" if cancelled else str(exc))
            self.log.appendPlainText("Cancelled." if cancelled else f"Error: {exc}")
            finish()

        run_async(work, on_progress=on_progress, on_result=done, on_error=failed)

    def stop(self) -> None:
        if self.cancel is not None:
            self.cancel.set()
            self.state.setText("Cancelling…")
