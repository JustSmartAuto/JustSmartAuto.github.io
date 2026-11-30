"""以固定频率写入示例数据对，并观察软件是否自动生成叠加图。

先在 SvgOverlayPy 中打开目标目录并启用监听，再运行：
    uv run python tests/watch_auto_overlay.py D:/SvgOverlayWatch
"""

from __future__ import annotations

import argparse
import shutil
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_IMAGE = ROOT / "assets" / "_NG_01246.bmp"
SAMPLE_SVG = ROOT / "assets" / "_NG_01246.svg"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="软件正在监听的目标目录")
    parser.add_argument("--count", type=int, default=10, help="生成数据对数量，默认 10")
    parser.add_argument("--interval", type=float, default=1.0, help="生成间隔秒数，默认 1（1 Hz）")
    parser.add_argument("--timeout", type=float, default=120.0, help="全部合成的最长等待秒数，默认 120")
    parser.add_argument("--prefix", default="watch_test", help="文件名前缀，默认 watch_test")
    args = parser.parse_args()
    if args.count <= 0 or args.interval <= 0 or args.timeout <= 0:
        parser.error("--count、--interval 和 --timeout 必须大于 0")
    return args


def main() -> int:
    args = parse_args()
    target = args.directory.expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    svg_template = SAMPLE_SVG.read_text(encoding="utf-8")
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    outputs: dict[Path, float] = {}
    completed: set[Path] = set()
    started = time.monotonic()

    print(f"监听目录：{target}")
    print(f"计划以 {1 / args.interval:.3g} Hz 生成 {args.count} 对数据；可按 Ctrl+C 提前结束。")
    try:
        for index in range(1, args.count + 1):
            stem = f"{args.prefix}_{run_id}_{index:04d}"
            image = target / f"{stem}.bmp"
            svg = target / f"{stem}.svg"
            shutil.copy2(SAMPLE_IMAGE, image)
            svg.write_text(
                svg_template.replace(SAMPLE_IMAGE.name, image.name), encoding="utf-8"
            )
            outputs[target / f"{stem}_叠加图"] = time.monotonic()
            print(f"[{index:02d}/{args.count}] 已写入 {image.name} + {svg.name}", flush=True)
            if index < args.count:
                next_write = started + index * args.interval
                time.sleep(max(0, next_write - time.monotonic()))

        deadline = time.monotonic() + args.timeout
        while len(completed) < len(outputs) and time.monotonic() < deadline:
            for output_base, created_at in outputs.items():
                if output_base in completed:
                    continue
                output = next(
                    (output_base.with_suffix(f".{extension}") for extension in ("jpg", "bmp", "png")
                     if output_base.with_suffix(f".{extension}").is_file()),
                    None,
                )
                if output is None:
                    continue
                try:
                    size = output.stat().st_size
                except OSError:
                    continue
                if size > 0:
                    completed.add(output_base)
                    elapsed = time.monotonic() - created_at
                    print(f"  自动合成成功：{output.name}（{size / 1024:.0f} KB，{elapsed:.1f} 秒）", flush=True)
            if len(completed) < len(outputs):
                time.sleep(0.2)
    except KeyboardInterrupt:
        print("\n用户中断测试。")

    missing = [path.name for path in outputs if path not in completed]
    elapsed = time.monotonic() - started
    print(f"\n结果：成功 {len(completed)} / {len(outputs)}，耗时 {elapsed:.1f} 秒。")
    if missing:
        print("未检测到自动叠加图：")
        for name in missing:
            print(f"  - {name}")
        print("请确认软件已打开上述目录、启用递归监听，且最大层级包含该目录。")
        return 1
    print("全部数据对均已由监听功能自动合成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
