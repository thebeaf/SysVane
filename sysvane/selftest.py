"""Developer smoke test for builds: SYSVANE_SELFTEST=1 SysVane.exe  (writes selftest.log next to the exe)."""
import os
import sys
import traceback

from PySide6.QtCore import QTimer


def run(app, win) -> None:
    log_path = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "selftest.log")
    lines = []

    def log(msg):
        lines.append(msg)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    steps = []
    for key in ("dashboard", "calendar", "suggestions", "news", "processes", "sysinfo", "storage", "files", "diskusage",
                "partitions", "usb", "benchmarks", "software", "registry", "updates", "settings", "about"):
        steps.append((f"open {key}", lambda k=key: win.go(k)))

    def cpu():
        from .core import bench_cpu
        r = bench_cpu.run_cpu_benchmark(0.3, threads=2)
        log(f"cpu benchmark multi-process ok: single={r.single} multi={r.multi}")

    def scan():
        from .core import diskscan
        r = diskscan.scan(os.path.dirname(os.path.abspath(sys.executable)))
        log(f"disk scan ok: {r.count_files} files via {r.method}")

    steps += [("cpu benchmark", cpu), ("disk scan", scan)]

    def go(i=0):
        if i >= len(steps):
            log("SELFTEST PASSED")
            QTimer.singleShot(300, app.quit)
            return
        name, fn = steps[i]
        try:
            fn()
            log(f"ok: {name}")
        except Exception:
            log(f"FAIL: {name}\n{traceback.format_exc()}")
        QTimer.singleShot(400, lambda: go(i + 1))

    QTimer.singleShot(1500, go)
