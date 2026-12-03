"""用户设置的持久化。"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    watch_enabled: bool = False
    max_depth: int = 5
    output_subdir: bool = True
    watch_folder: str = ""
    startup_enabled: bool = False
    output_format: str = "jpg"
    jpeg_quality: int = 95
    text_scale: float = 1.0


def config_path() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home())
    return base / "SvgOverlayPy" / "config.json"


def load_settings() -> Settings:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        return Settings(
            watch_enabled=bool(data.get("watch_enabled", False)),
            max_depth=max(0, min(32, int(data.get("max_depth", 5)))),
            output_subdir=bool(data.get("output_subdir", True)),
            watch_folder=str(data.get("watch_folder", "")),
            startup_enabled=bool(data.get("startup_enabled", False)),
            output_format=data.get("output_format", "jpg")
            if data.get("output_format", "jpg") in ("jpg", "bmp", "png") else "jpg",
            jpeg_quality=max(1, min(100, int(data.get("jpeg_quality", 95)))),
            text_scale=max(1.0, min(4.0, float(data.get("text_scale", 1.0)))),
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return Settings()


def save_settings(settings: Settings) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({
        "watch_enabled": settings.watch_enabled,
        "max_depth": settings.max_depth,
        "output_subdir": settings.output_subdir,
        "watch_folder": settings.watch_folder,
        "startup_enabled": settings.startup_enabled,
        "output_format": settings.output_format,
        "jpeg_quality": settings.jpeg_quality,
        "text_scale": settings.text_scale,
    }, ensure_ascii=False, indent=2)
    fd, temp_name = tempfile.mkstemp(prefix="config-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
