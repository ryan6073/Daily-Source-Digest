#!/usr/bin/env python3
"""Fetch creator updates, generate daily report, optionally push to WeChat."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import tomli

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "feeds.toml"
PYTHON = ROOT / ".venv" / "bin" / "python"
FETCH = ROOT / "fetch_feeds.py"
REPORT = ROOT / "generate_report.py"
PUSH = ROOT / "push_cc_connect.py"


def run_script(script: Path, extra_args: list[str]) -> int:
    exe = str(PYTHON) if PYTHON.exists() else sys.executable
    result = subprocess.run([exe, str(script), *extra_args], cwd=ROOT)
    return result.returncode


def cc_connect_auto_push() -> bool:
    if not CONFIG_PATH.exists():
        return False
    with CONFIG_PATH.open("rb") as f:
        config = tomli.load(f)
    cc = config.get("settings", {}).get("cc_connect", {})
    return bool(cc.get("enabled", True)) and bool(cc.get("project"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抓取博主更新、生成日报、推送微信")
    parser.add_argument(
        "--platform",
        "-p",
        metavar="NAME",
        help="仅抓取指定平台，逗号分隔，如: zhihu,xiaohongshu",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="生成日报后推送到微信（需在 feeds.toml 配置 token）",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="即使已配置微信也不推送",
    )
    args = parser.parse_args(argv)

    fetch_args: list[str] = []
    if args.platform:
        fetch_args.extend(["--platform", args.platform])

    print("=== 1/3 抓取博主更新 ===")
    code = run_script(FETCH, fetch_args)
    if code != 0:
        print("抓取阶段有错误，仍尝试生成日报 …", file=sys.stderr)

    print("\n=== 2/3 本地模型生成日报 ===")
    report_code = run_script(REPORT, [])
    final_code = report_code if report_code != 0 else code

    should_push = args.push or (cc_connect_auto_push() and not args.no_push)
    if should_push:
        print("\n=== 3/3 推送到微信 (cc-connect) ===")
        push_code = run_script(PUSH, [])
        if push_code != 0:
            final_code = push_code
    else:
        print(
            "\n提示: 配置 settings.cc_connect 并运行 cc-connect 后，"
            "可用 `run_daily.py --push` 推送到微信。见 docs/cc-connect-wechat.md",
        )

    return final_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
