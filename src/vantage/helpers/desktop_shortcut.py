"""Maintain the Windows desktop launcher for the current portable EXE."""

from __future__ import annotations

import base64
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading


_LOG = logging.getLogger(__name__)
# Use the Windows per-user Desktop known folder, including OneDrive/enterprise
# redirection. Values come from the child environment, never its command text.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$target = $env:VANTAGE_SHORTCUT_TARGET
$desktop = $env:VANTAGE_SHORTCUT_TEST_DESKTOP
if (-not $desktop) {
    $desktop = [Environment]::GetFolderPath(
        [Environment+SpecialFolder]::DesktopDirectory)
}
if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
    exit 0
}
$names = @('Vantage.lnk', 'Vantage Companion.lnk', 'Vantage Companion (Current).lnk')
$marker = 'Vantage Companion (managed desktop shortcut)'
$shell = New-Object -ComObject WScript.Shell
$available = $null
$managed = $null
foreach ($name in $names) {
    $path = Join-Path $desktop $name
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if (-not $item) {
        if (-not $available) { $available = $path }
        continue
    }
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        continue
    }
    try { $link = $shell.CreateShortcut($path) } catch { continue }
    if ([string]::Equals($link.TargetPath, $target, [StringComparison]::OrdinalIgnoreCase) -and
        -not $link.Arguments -and ($link.Description -ne $marker -or
        ($link.WorkingDirectory -eq [IO.Path]::GetDirectoryName($target) -and
         $link.IconLocation -eq ($target + ',0')))) {
        exit 0
    }
    if (-not $managed -and $link.Description -eq $marker) { $managed = $path }
}
if ($managed) { $destination = $managed }
elseif ($available) { $destination = $available }
else { exit 0 }
$link = $shell.CreateShortcut($destination)
$link.TargetPath = $target
$link.Arguments = ''
$link.WorkingDirectory = [IO.Path]::GetDirectoryName($target)
$link.IconLocation = $target + ',0'
$link.Description = $marker
$link.Save()
"""


def _maintain_shortcut(target: Path, *, _test_desktop: Path | None = None) -> None:
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    powershell = system / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    env = os.environ.copy()
    env["VANTAGE_SHORTCUT_TARGET"] = str(target)
    env["VANTAGE_SHORTCUT_TEST_DESKTOP"] = str(_test_desktop or "")
    encoded = base64.b64encode(_SCRIPT.encode("utf-16le")).decode("ascii")
    try:
        subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
             "-EncodedCommand", encoded],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=15, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        # A redirected or locked desktop must never prevent Vantage opening.
        _LOG.debug("Could not maintain the Vantage desktop shortcut", exc_info=True)


def schedule_desktop_shortcut(enabled: bool) -> None:
    """On normal frozen Windows startup, check once without delaying Qt."""
    if not enabled or sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    target = Path(sys.executable)
    if target.suffix.casefold() != ".exe" or not target.is_file():
        return
    threading.Thread(
        target=_maintain_shortcut, args=(target,), daemon=True,
        name="Vantage desktop shortcut",
    ).start()
