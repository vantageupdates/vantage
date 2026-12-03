"""Exercise the shared theme and real native tray/menu wiring."""
import os
from pathlib import Path
import subprocess
import sys


def test_native_palette_and_tray_grouping():
    root = Path(__file__).resolve().parents[1]
    code = r'''
from native_audit_fixture import isolate
isolate()
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget
from vantage.helpers.application import VantageApp
app = VantageApp([])
ordinary = QWidget()
layout = QVBoxLayout(ordinary)
layout.addWidget(QLabel("Reference text"))
scroll = QScrollArea()
scroll.setWidgetResizable(True)
scroll.setWidget(ordinary)
scroll.resize(240, 110)
scroll.show()
app.processEvents()
canvas = scroll.grab().toImage()
assert canvas.pixelColor(12, 15).lightness() < 90
assert ordinary.palette().color(QPalette.ColorRole.WindowText).lightness() > 180
def choose(menu):
    sub = next(a.menu() for a in menu.actions() if a.text() == "Open tool window")
    combat = next(a for a in sub.actions() if a.text() == "Combat Parser")
    assert combat.isCheckable()
    assert any(a.text() == "Market & guild" for a in sub.actions())
    return combat
app._run_tray_menu = choose
calls = []
app._parsers_dict["combat"].toggle = lambda: calls.append("combat")
app._menu(None)
assert calls == ["combat"]
logs = app._parsers_dict["log_searcher"]
app.select_logs_folder = lambda parent=None: calls.append(parent) or True
logs.refresh_index = lambda *, user_initiated=False: calls.append(user_initiated)
logs.connect_logs_button.click()
assert calls[-2:] == [logs, True]
boats = app._parsers_dict["boats"]
boats.show()
app.processEvents()
assert boats.paused_notice.isVisible()
assert not boats.scroll_area.isVisible()
boats.monitoring_toggle.setChecked(True)
app.processEvents()
assert not boats.paused_notice.isVisible()
assert boats.scroll_area.isVisible()
app.quit()
'''
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (root / "src", root / "tests")))}
    result = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
