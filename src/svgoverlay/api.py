"""pywebview JS API：扫描文件夹、预览载荷、批量生成。

生成流程（每对数据）：
    Python 准备载荷（全分辨率底图 + 重写后的 SVG）
      → 在 WebView2 内 drawImage 到 3× 尺寸 canvas
      → canvas.toDataURL('image/jpeg', 0.95) 回传
      → 写入 {文件名}_叠加图.jpg
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import webview
from PIL import Image

from svgoverlay import VERSION
from svgoverlay.config import load_settings, save_settings
from svgoverlay.overlay import build_export_payload, build_preview_payload
from svgoverlay.pairs import Pair, scan_folder
from svgoverlay.startup import set_startup

SUBDIR_NAME = "叠加图"

logger = logging.getLogger(__name__)


class Renderer:
    """驱动窗口内 canvas 合成并等待 JPEG 数据回传。"""

    TIMEOUT = 180

    def __init__(self, window: webview.Window) -> None:
        self._window = window
        self._pending: dict[str, tuple[threading.Event, dict]] = {}
        self._lock = threading.Lock()

    def deliver(self, token: str, data_url: str | None, error: str | None) -> None:
        with self._lock:
            entry = self._pending.get(token)
        if entry is None:
            return
        event, holder = entry
        holder["data"] = data_url
        holder["error"] = error
        event.set()

    def render(self, payload: dict) -> bytes:
        token = uuid.uuid4().hex
        event = threading.Event()
        holder: dict = {}
        with self._lock:
            self._pending[token] = (event, holder)
        try:
            script = (
                "window.SVGOV.renderAndEncode("
                f"{json.dumps(payload, ensure_ascii=False)}, {json.dumps(token)});"
            )
            self._window.evaluate_js(script)
            if not event.wait(self.TIMEOUT):
                raise TimeoutError("浏览器渲染超时")
            if holder.get("error"):
                raise RuntimeError(str(holder["error"]))
            data_url = holder.get("data") or ""
            if not data_url.startswith(("data:image/jpeg;base64,", "data:image/png;base64,")):
                raise RuntimeError("浏览器未返回有效的图片数据")
            return base64.b64decode(data_url.split(",", 1)[1])
        finally:
            with self._lock:
                self._pending.pop(token, None)


class OverlayApi:
    """暴露给网页的接口（window.pywebview.api.*）。"""

    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._renderer: Renderer | None = None
        self._folder: Path | None = None
        self._pairs: list[Pair] = []
        self._stats: dict = {}
        self._initial_folder: str = ""
        self._to_subdir = False
        self._busy = False
        self._cancel = threading.Event()
        self._settings = load_settings()
        self._initial_folder = self._settings.watch_folder
        self._watch_stop = threading.Event()
        self._watch_wake = threading.Event()
        self._watch_thread: threading.Thread | None = None
        self._watch_state = "已关闭"
        self._compose_state = "空闲"
        self._stable: dict[str, tuple[int, int]] = {}
        self._state_lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._log_hour = ""

    # —— 初始化 / 扫描 ————————————————————————————————

    def init(self) -> dict:
        self._renderer = Renderer(self._window)  # type: ignore[arg-type]
        self._start_watcher()
        return {
            "version": VERSION,
            "settings": {
                "watch_enabled": self._settings.watch_enabled,
                "max_depth": self._settings.max_depth,
                "output_subdir": self._settings.output_subdir,
                "watch_folder": self._settings.watch_folder,
                "startup_enabled": self._settings.startup_enabled,
                "output_format": self._settings.output_format,
                "jpeg_quality": self._settings.jpeg_quality,
                "text_scale": self._settings.text_scale,
            },
            # 拖放导航恢复主界面后会重新 init，返回当前文件夹让 UI 自动恢复列表
            "folder": str(self._folder) if self._folder else self._initial_folder,
            "ready": True,
        }

    def choose_folder(self) -> dict:
        if self._busy:
            return {"error": "正在生成中，请稍候"}
        selected = self._window.create_file_dialog(webview.FOLDER_DIALOG)  # type: ignore[union-attr]
        if not selected:
            return {"cancelled": True}
        return self.load_folder(selected[0])

    def scan_folder(self, folder: str) -> dict:
        if self._busy:
            return {"error": "正在生成中，请稍候"}
        return self.load_folder(folder)

    def load_folder(self, folder: str) -> dict:
        path = Path(folder).expanduser()
        if not path.is_dir():
            return {"error": f"不是有效的文件夹：{folder}"}
        path = path.resolve()
        pairs, stats = scan_folder(
            path,
            recursive=self._settings.watch_enabled,
            max_depth=self._settings.max_depth,
        )
        with self._state_lock:
            self._folder, self._pairs, self._stats = path, pairs, stats
        self._settings.watch_folder = str(path)
        try:
            save_settings(self._settings)
        except OSError as exc:
            logger.warning("保存监听目录失败：%s", exc)
        self._stable.clear()
        self._watch_wake.set()
        self._push_watch_status()
        logger.info("扫描 %s：%s 对有效数据", path, stats["pairs"])
        return {
            "folder": str(path),
            "pairs": [self._row(p) for p in pairs],
            "stats": stats,
        }

    def _row(self, pair: Pair) -> dict:
        return {
            "key": pair.key,
            "stem": pair.stem,
            "imageName": pair.image.name,
            "svgName": pair.svg.name,
            "format": pair.fmt,
            "size": f"{pair.width}×{pair.height}",
            "outputName": self._output_path(pair, False).name,
            "outputExists": pair.output_exists,
        }

    # —— 预览 ————————————————————————————————————————

    def preview(self, key: str) -> dict:
        pair = next((p for p in self._pairs if p.key == key), None)
        if pair is None:
            return {"error": f"未找到数据：{key}"}
        try:
            payload = build_preview_payload(pair)
            payload["textScale"] = self._settings.text_scale
            payload["outputName"] = self._output_path(pair, False).name
            payload["outputExists"] = pair.output_exists
            return payload
        except Exception as exc:  # noqa: BLE001
            logger.exception("预览失败：%s", pair.stem)
            return {"error": f"预览失败：{exc}"}

    # —— 批量生成 ————————————————————————————————————

    def generate(self, to_subdir: bool = False) -> dict:
        if self._busy:
            return {"error": "正在生成中"}
        if not self._pairs:
            return {"error": "当前文件夹没有有效数据（图片需有同名 SVG）"}
        self._busy = True
        self._to_subdir = bool(to_subdir)
        self._cancel.clear()
        pairs = list(self._pairs)
        threading.Thread(
            target=self._generate_worker, args=(pairs, self._to_subdir), daemon=True
        ).start()
        return {"started": True, "total": len(pairs), "subdir": self._to_subdir}

    def cancel(self) -> dict:
        if self._busy:
            self._cancel.set()
            self._log("已请求取消，等待当前文件完成…")
        return {"ok": True}

    def _generate_worker(
        self, pairs: list[Pair], to_subdir: bool, automatic: bool = False
    ) -> None:
        total = len(pairs)
        written = 0
        failed = 0
        cancelled = False
        started = time.monotonic()
        try:
            self._compose_state = "自动生成中" if automatic else "手动生成中"
            self._push_watch_status()
            if to_subdir and self._folder is not None:
                subdir = self._folder / SUBDIR_NAME
                try:
                    subdir.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    self._log(f"无法创建「{SUBDIR_NAME}」目录：{exc}")
            for index, pair in enumerate(pairs, 1):
                if self._cancel.is_set():
                    cancelled = True
                    break
                self._push("onProgress", {
                    "index": index, "total": total, "stem": pair.stem, "key": pair.key,
                    "state": "生成中", "output": pair.output.name,
                })
                try:
                    if self._renderer is None:
                        raise RuntimeError("渲染器未初始化")
                    payload = build_export_payload(pair)
                    payload["format"] = self._settings.output_format
                    payload["quality"] = self._settings.jpeg_quality / 100
                    payload["textScale"] = self._settings.text_scale
                    data = self._renderer.render(payload)
                    if self._settings.output_format == "bmp":
                        with Image.open(io.BytesIO(data)) as rendered:
                            buffer = io.BytesIO()
                            rendered.convert("RGB").save(buffer, format="BMP")
                            data = buffer.getvalue()
                    output = self._output_path(pair, to_subdir)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    temp = output.with_name(output.name + ".part")
                    temp.write_bytes(data)
                    os.replace(temp, output)
                    written += 1
                    self._push("onProgress", {
                        "index": index, "total": total, "stem": pair.stem, "key": pair.key,
                        "state": "已生成", "output": output.name,
                        "bytes": len(data), "written": True,
                    })
                    self._log(f"{pair.stem} → {output.name}（{len(data) / 1024:.0f} KB）")
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    logger.exception("生成失败：%s", pair.stem)
                    self._push("onProgress", {
                        "index": index, "total": total, "stem": pair.stem, "key": pair.key,
                        "state": "失败",
                    })
                    self._log(f"失败 {pair.stem}：{exc}")
        finally:
            elapsed = time.monotonic() - started
            self._busy = False
            self._compose_state = "空闲"
            self._push_watch_status()
            self._push("onDone", {
                "automatic": automatic,
                "total": total,
                "written": written,
                "failed": failed,
                "cancelled": cancelled,
                "folder": str(self._folder) if self._folder else "",
                "elapsed": round(elapsed, 1),
            })

    def _output_path(self, pair: Pair, to_subdir: bool) -> Path:
        """输出路径：勾选时输出到所选文件夹下的「叠加图」子目录。"""
        output = pair.output_for(self._settings.output_format)
        if to_subdir and self._folder is not None:
            return self._folder / SUBDIR_NAME / Path(pair.key).parent / output.name
        return output

    # —— 递归监听与自动合成 ————————————————————————————

    def update_watch_settings(self, enabled: bool, max_depth: int) -> dict:
        try:
            depth = max(0, min(32, int(max_depth)))
            self._settings.watch_enabled = bool(enabled)
            self._settings.max_depth = depth
            save_settings(self._settings)
        except (OSError, ValueError, TypeError) as exc:
            return {"error": f"保存设置失败：{exc}"}
        self._stable.clear()
        self._watch_state = "监听中" if enabled and self._folder else "已关闭"
        if enabled and not self._folder:
            self._watch_state = "等待目录"
        self._watch_wake.set()
        self._push_watch_status()
        if self._folder and not self._busy:
            result = self.load_folder(str(self._folder))
            self._push("onScanResult", result)
        return {"ok": True, "watch_enabled": bool(enabled), "max_depth": depth}

    def update_output_setting(self, to_subdir: bool) -> dict:
        self._settings.output_subdir = bool(to_subdir)
        try:
            save_settings(self._settings)
        except OSError as exc:
            return {"error": f"保存设置失败：{exc}"}
        return {"ok": True}

    def update_format_settings(self, output_format: str, jpeg_quality: int) -> dict:
        if output_format not in ("jpg", "bmp", "png"):
            return {"error": "不支持的输出格式"}
        try:
            self._settings.output_format = output_format
            self._settings.jpeg_quality = max(1, min(100, int(jpeg_quality)))
            save_settings(self._settings)
        except (OSError, ValueError, TypeError) as exc:
            return {"error": f"保存输出设置失败：{exc}"}
        if self._folder and not self._busy:
            result = self.load_folder(str(self._folder))
            self._push("onScanResult", result)
        return {
            "ok": True,
            "output_format": output_format,
            "jpeg_quality": self._settings.jpeg_quality,
        }

    def update_text_scale(self, text_scale: float) -> dict:
        previous = self._settings.text_scale
        try:
            self._settings.text_scale = max(0.1, min(4.0, float(text_scale)))
            save_settings(self._settings)
        except (OSError, ValueError, TypeError) as exc:
            self._settings.text_scale = previous
            return {"error": f"保存文字倍率失败：{exc}"}
        return {"ok": True, "text_scale": self._settings.text_scale}

    def update_startup_setting(self, enabled: bool) -> dict:
        previous = self._settings.startup_enabled
        try:
            set_startup(bool(enabled))
            self._settings.startup_enabled = bool(enabled)
            save_settings(self._settings)
        except (OSError, subprocess.SubprocessError) as exc:
            self._settings.startup_enabled = previous
            logger.exception("设置开机启动失败")
            return {"error": f"设置开机启动失败：{exc}", "enabled": previous}
        return {"ok": True, "enabled": bool(enabled)}

    def _start_watcher(self) -> None:
        if self._watch_thread and self._watch_thread.is_alive():
            return
        self._watch_stop.clear()
        self._watch_thread = threading.Thread(target=self._watch_worker, daemon=True)
        self._watch_thread.start()

    def _watch_worker(self) -> None:
        while not self._watch_stop.is_set():
            self._watch_wake.wait(2)
            self._watch_wake.clear()
            if self._watch_stop.is_set():
                break
            folder = self._folder
            if not self._settings.watch_enabled or folder is None:
                self._watch_state = "等待目录" if self._settings.watch_enabled else "已关闭"
                self._push_watch_status()
                continue
            self._watch_state = "监听中"
            self._push_watch_status()
            if self._busy:
                continue
            try:
                pairs, _ = scan_folder(
                    folder, recursive=True, max_depth=self._settings.max_depth
                )
                pending = []
                for pair in pairs:
                    signature = self._pair_signature(pair)
                    if signature is None:
                        continue
                    if self._stable.get(pair.key) != signature:
                        self._stable[pair.key] = signature
                        continue
                    output = self._output_path(pair, False)
                    if output.exists() and output.stat().st_mtime >= max(
                        pair.image.stat().st_mtime, pair.svg.stat().st_mtime
                    ):
                        continue
                    pending.append(pair)
                self._stable = {
                    pair.key: self._stable[pair.key]
                    for pair in pairs if pair.key in self._stable
                }
                if pending and not self._busy:
                    self._busy = True
                    self._cancel.clear()
                    self._push("onAutoStarted", {"total": len(pending)})
                    self._generate_worker(pending, False, automatic=True)
            except Exception as exc:  # noqa: BLE001
                logger.exception("监听扫描失败")
                self._watch_state = "监听异常"
                self._log(f"监听失败：{exc}")
                self._push_watch_status()

    @staticmethod
    def _pair_signature(pair: Pair) -> tuple[int, int] | None:
        try:
            image = pair.image.stat()
            svg = pair.svg.stat()
            return (image.st_size + svg.st_size, image.st_mtime_ns + svg.st_mtime_ns)
        except OSError:
            return None

    def _push_watch_status(self) -> None:
        free_mb = None
        if self._folder is not None:
            try:
                free_mb = shutil.disk_usage(self._folder).free // (1024 * 1024)
            except OSError:
                pass
        self._push("onWatchStatus", {
            "watch": self._watch_state,
            "compose": self._compose_state,
            "free_mb": free_mb,
        })

    # —— 浏览器回调 ————————————————————————————————

    def render_result(self, token: str, data_url: str | None, error: str | None) -> dict:
        if self._renderer is not None:
            self._renderer.deliver(token, data_url, error)
        return {"ok": True}

    # —— 其他 ————————————————————————————————————————

    def open_output_folder(self) -> dict:
        if self._folder is None or not self._folder.is_dir():
            return {"error": "尚未选择文件夹"}
        subdir = self._folder / SUBDIR_NAME
        target = subdir if subdir.is_dir() else self._folder
        try:
            os.startfile(str(target))  # noqa: S606 - Windows 打开资源管理器
        except OSError as exc:
            return {"error": f"打开目录失败：{exc}"}
        return {"ok": True}

    def quit(self) -> dict:
        self._watch_stop.set()
        self._watch_wake.set()
        if self._window is not None:
            self._window.destroy()
        return {"ok": True}

    # —— 拖入文件夹（WebView2 导航 / tkinterdnd2 窗口回调） ——————

    def open_drop_window(self) -> dict:
        """打开原生拖放小窗口（tkinterdnd2），拖入文件夹后载入。"""
        from svgoverlay.dropwindow import open_drop_window

        open_drop_window(self.handle_drop)
        return {"ok": True}

    def handle_drop(self, paths: list[str]) -> None:
        if isinstance(paths, str):  # 回调可能传单个字符串，避免被逐字符遍历
            paths = [paths]
        target: Path | None = None
        for raw in paths:
            candidate = Path(raw)
            target = candidate if candidate.is_dir() else candidate.parent
            if target.is_dir():
                break
        if target is None:
            return
        self._log(f"拖入：{target}")
        threading.Thread(target=self._drop_worker, args=(target,), daemon=True).start()

    def _drop_worker(self, folder: Path) -> None:
        result = self.load_folder(str(folder))
        self._push("onScanResult", result)

    def _log(self, text: str) -> None:
        now = datetime.now()
        hour = now.strftime("%Y%m%d_%H")
        with self._log_lock:
            reset = bool(self._log_hour and self._log_hour != hour)
            self._log_hour = hour
            if self._folder is not None:
                try:
                    log_dir = self._folder / "log"
                    log_dir.mkdir(parents=True, exist_ok=True)
                    line = f"{now.strftime('%Y-%m-%d %H:%M:%S')} {text}\n"
                    with (log_dir / f"SvgOverlayPy_{hour}.log").open("a", encoding="utf-8") as stream:
                        stream.write(line)
                except OSError as exc:
                    logger.warning("写入运行日志失败：%s", exc)
        self._push("onLog", {"text": text, "reset": reset, "hour": hour})

    def _push(self, function: str, payload: dict) -> None:
        if self._window is None:
            return
        try:
            script = (
                f"window.SVGOV && window.SVGOV.{function}("
                f"{json.dumps(payload, ensure_ascii=False)});"
            )
            self._window.evaluate_js(script)
        except Exception:  # noqa: BLE001 - 窗口关闭时忽略
            logger.debug("推送 %s 失败", function, exc_info=True)
