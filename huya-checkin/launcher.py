# -*- coding: utf-8 -*-
"""huya助手粉丝团签到 · 统一启动入口

exe 与 start.bat 都从这里进入：
- 捕获模块级 import / GUI 构造期的异常，写入 logs/error.log 并弹窗提示
  （--windowed 打包后没有控制台，否则出错会静默退出）；
- 业务代码仍在 gui.py / huya_core.py，本文件只做兜底。
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def _data_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _fatal(text: str) -> None:
    try:
        d = _data_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        (d / "error.log").write_text(text, encoding="utf-8")
    except Exception:
        pass
    # 无人值守自检时不弹窗，否则没有控制台会一直卡在对话框上
    if os.environ.get("HUYA_SMOKE") == "1":
        return
    try:
        from tkinter import messagebox
        messagebox.showerror(
            "huya助手粉丝团签到 · 启动失败",
            "程序启动失败，详细信息已写入 logs\\error.log。\n\n" + text[-1200:],
        )
    except Exception:
        pass


def main() -> None:
    try:
        import gui
        gui.main()
    except BaseException:  # 含 SystemExit / ImportError，打包后无控制台也要留痕
        _fatal(traceback.format_exc())


if __name__ == "__main__":
    main()
