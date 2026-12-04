"""Cover the preference and real shell links on an isolated Desktop."""

import base64
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from vantage.helpers import config, desktop_shortcut


def test_shortcut_preference_defaults_on_and_persists_off(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "data", {"general": {"update_check": False}})
    monkeypatch.setattr(config, "_filename", str(tmp_path / "settings.json"))
    config.verify_settings()
    assert config.data["general"]["maintain_desktop_shortcut"] is True
    config.data["general"]["maintain_desktop_shortcut"] = False
    config.save()
    config.load(config._filename)
    config.verify_settings()
    assert config.data["general"]["maintain_desktop_shortcut"] is False


@pytest.mark.parametrize("enabled,platform,frozen,expected", [
    (True, "win32", True, True), (False, "win32", True, False),
    (True, "linux", True, False), (True, "win32", False, False),
])
def test_schedule_only_for_enabled_windows_executable(
        monkeypatch, tmp_path, enabled, platform, frozen, expected):
    from types import SimpleNamespace
    fake_exe = tmp_path / "Vantage.exe"
    fake_exe.touch()
    monkeypatch.setattr(desktop_shortcut, "sys", SimpleNamespace(
        platform=platform, frozen=frozen, executable=str(fake_exe)))
    calls = []

    def fake_thread(*, target, args, **kwargs):
        return SimpleNamespace(start=lambda: calls.append((target, args)))

    monkeypatch.setattr(desktop_shortcut.threading, "Thread", fake_thread)
    desktop_shortcut.schedule_desktop_shortcut(enabled)
    assert calls == ([(desktop_shortcut._maintain_shortcut, (fake_exe,))]
                     if expected else [])


def _read_target(link):
    cmd = "(New-Object -ComObject WScript.Shell).CreateShortcut($env:TEST_LINK).TargetPath"
    encoded = base64.b64encode(cmd.encode("utf-16le")).decode("ascii")
    output = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-EncodedCommand", encoded],
        env={**os.environ, "TEST_LINK": str(link)}, text=True, timeout=15)
    return Path(output.strip())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Shell links")
def test_real_windows_link_is_created_unchanged_and_repaired(tmp_path):
    desktop = tmp_path / "Redirected Desktop"
    desktop.mkdir()
    old = tmp_path / "Vantage old.exe"
    new = tmp_path / "Vantage's new.exe"
    for executable in (old, new):
        shutil.copyfile(sys.executable, executable)
    link = desktop / "Vantage.lnk"
    desktop_shortcut._maintain_shortcut(old, _test_desktop=desktop)
    assert _read_target(link) == old
    stamp = link.stat().st_mtime_ns
    desktop_shortcut._maintain_shortcut(old, _test_desktop=desktop)
    assert link.stat().st_mtime_ns == stamp
    desktop_shortcut._maintain_shortcut(new, _test_desktop=desktop)
    assert _read_target(link) == new
    assert list(desktop.glob("*.lnk")) == [link]
    link.unlink()
    desktop_shortcut._maintain_shortcut(new, _test_desktop=desktop)
    assert _read_target(link) == new


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Shell links")
def test_foreign_shortcut_is_preserved(tmp_path):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    foreign = desktop / "Vantage.lnk"
    foreign.write_bytes(b"not ours")
    target = tmp_path / "Vantage.exe"
    shutil.copyfile(sys.executable, target)
    desktop_shortcut._maintain_shortcut(target, _test_desktop=desktop)
    assert foreign.read_bytes() == b"not ours"
    assert _read_target(desktop / "Vantage Companion.lnk") == target
