# -*- coding: utf-8 -*-
"""重新打包 exe：在本目录执行 `python build_exe.py`

产物「huya助手粉丝团签到.exe」直接生成在项目根目录，
与 profile/ config.json checkin.js vendor/ 同级，双击即可运行。
Playwright 从同目录 vendor/ 加载，不塞进 exe，也不打包登录态。
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
NAME = "huya助手粉丝团签到"


def _playwright_stdlib_imports() -> list[str]:
    """Playwright 从外部 vendor/ 加载，但它 import 的标准库必须打进 exe。

    PyInstaller 静态分析看不到 vendor 里的包，默认 bundle 里连 asyncio 都没有；
    这里扫描 playwright 源码的 import，把用到的标准库模块补成 hidden-import。
    """
    stdlib = set(sys.stdlib_module_names)
    skip = {"__future__", "site", "encodings"}
    mods: set[str] = set()
    for p in (BASE / "vendor" / "playwright").rglob("*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods.update(a.name.split(".")[0] for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                mods.add(n.module.split(".")[0])
    return sorted(m for m in mods & stdlib if m not in skip)


# shutil 在 huya_core.logout() 里用于清理登录态目录，显式打进 bundle 更稳妥
HIDDEN = ["huya_core", "shutil"] + _playwright_stdlib_imports()

cmd = [
    sys.executable, "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", NAME,
    "--icon", str(BASE / "icon.ico"),
    "--add-data", f"{BASE / 'checkin.js'};.",
    *[a for m in HIDDEN for a in ("--hidden-import", m)],
    "--distpath", str(BASE),
    "--workpath", str(BASE / "build"),
    "--specpath", str(BASE),
    str(BASE / "launcher.py"),
]

print(f"打包中（约 1 分钟）… 已补齐 {len(HIDDEN) - 1} 个标准库依赖")
r = subprocess.run(cmd, cwd=str(BASE))
if r.returncode != 0:
    raise SystemExit(f"打包失败，退出码 {r.returncode}")
exe = BASE / f"{NAME}.exe"
print(f"完成：{exe}  ({exe.stat().st_size / 1024 / 1024:.1f} MB)")
