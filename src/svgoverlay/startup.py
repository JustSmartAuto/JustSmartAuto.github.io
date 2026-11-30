"""通过 Windows 启动目录快捷方式管理开机静默启动。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from svgoverlay import APP_NAME


def shortcut_path() -> Path:
    startup = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return startup / f"{APP_NAME}.lnk"


def set_startup(enabled: bool) -> None:
    path = shortcut_path()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        target = Path(sys.executable).resolve()
        arguments = "--silent"
        working_directory = target.parent
    else:
        target = Path(sys.executable).resolve().with_name("pythonw.exe")
        if not target.exists():
            target = Path(sys.executable).resolve()
        arguments = f'"{Path(__file__).resolve().parents[1] / "svgoverlay" / "app.py"}" --silent'
        working_directory = Path(__file__).resolve().parents[2]
    command = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:SVGOV_SHORTCUT); "
        "$s.TargetPath = $env:SVGOV_TARGET; $s.Arguments = $env:SVGOV_ARGUMENTS; "
        "$s.WorkingDirectory = $env:SVGOV_WORKDIR; $s.WindowStyle = 7; $s.Save()"
    )
    env = os.environ.copy()
    env.update({
        "SVGOV_SHORTCUT": str(path),
        "SVGOV_TARGET": str(target),
        "SVGOV_ARGUMENTS": arguments,
        "SVGOV_WORKDIR": str(working_directory),
    })
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        check=True,
        capture_output=True,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
