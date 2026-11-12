# -*- coding: utf-8 -*-
"""环境诊断：只读检查载体页 TTP、登录 uid、打卡结构体、Cookie。

不登录、不打卡。运行： python diagnose.py
"""
from __future__ import annotations

from huya_core import HuyaCheckin, load_config

LOGIN_COOKIES = ("udb_uid", "yyuid", "udb_passport", "username", "udb_cred", "udb_status")


def main() -> int:
    cfg = load_config()
    print("=" * 68)
    print("虎牙每日打卡 · 环境诊断（只读，不会打卡）")
    print("=" * 68)
    print("载体直播间 :", cfg.get("carrier_room") or "(使用内置兜底)")
    print("兜底房间   :", ", ".join(cfg.get("fallback_rooms", [])) or "(无)")
    print("\n正在启动浏览器检查，请稍候…\n")

    r = HuyaCheckin(cfg, on_log=lambda s: None).diagnose()
    if not r.get("ok"):
        print("[失败]", r.get("message", "诊断未能完成"))
        return 1

    data = r["data"]
    session_ok = False
    uid = 0
    for i, s in enumerate(data.get("steps", []), 1):
        print(f"[{i}] {s.get('url')}")
        if not s.get("hasTTP"):
            print("    TTP        : ❌ 未加载（这个页面不是可用的载体页）")
            print("    说明       :", s.get("message", ""))
            continue
        structs = s.get("structs", {})
        struct_ok = bool(structs) and all(v == "function" for v in structs.values())
        uid = s.get("uid", 0)
        session_ok = bool(s.get("hasTaf") and s.get("hasSendWup2") and struct_ok)
        print(f"    TTP        : ✅ 就绪   sendWup2: {'✅' if s.get('hasSendWup2') else '❌'}")
        print(f"    登录 uid   : {uid if uid else '❌ 0（未登录）'}")
        print(f"    打卡结构体 : {'✅' if struct_ok else '❌'}  {structs}")
        if session_ok and uid > 0:
            break

    cookies = data.get("cookies", [])
    found = [c for c in LOGIN_COOKIES if c in cookies]
    print(f"\nCookie      : 共 {len(cookies)} 项；登录标识 {', '.join(found) if found else '未发现'}")

    print("\n" + "=" * 68)
    if session_ok and uid > 0:
        print("结论：✅ 一切正常，登录态有效，可以直接点「一键打卡全部」。")
    elif session_ok:
        print("结论：⚠️ 载体页正常，但未检测到登录账号。请点「① 扫码登录」。")
    else:
        print("结论：❌ 没有可用的载体页。请检查网络，或在设置里换一个真实直播间房间号。")
    print("=" * 68)
    return 0 if session_ok and uid > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
