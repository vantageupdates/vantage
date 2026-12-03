"""Clean-profile UI coverage for the Gear catalog fallback."""
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def test_cold_start_gear_search_survives_unverified_remote_index():
    script = r'''
from native_audit_fixture import isolate
isolate()
from types import SimpleNamespace
from PySide6.QtNetwork import QNetworkReply
from vantage.helpers.application import VantageApp
from vantage.parsers.market import _gear_cache_file, load_bundled_gear_items
import gzip

catalog = load_bundled_gear_items()
assert len(catalog) == 12122
app = VantageApp([])
panel = app._parsers_dict["market"]
panel._refresh_timer.stop()
panel.tabs.setCurrentIndex(panel._gear_tab_index)
panel.gear_search.setText("Jade Mace")
assert panel.gear_table.model().rowCount() == 1
assert not _gear_cache_file().exists()
assert panel.gear_status.text().startswith("Bundled")
reply = SimpleNamespace(
    error=lambda: QNetworkReply.NetworkError.NoError,
    readAll=lambda: gzip.compress(b"not the published catalog"),
    property=lambda _name: "0" * 64,
    deleteLater=lambda: None,
)
panel._gear_db_finished(reply)
assert not _gear_cache_file().exists()
assert panel.gear_table.model().rowCount() == 1
assert "refresh deferred" in panel.gear_status.text()
'''
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (ROOT / "src", ROOT / "tests")))}
    proc = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
