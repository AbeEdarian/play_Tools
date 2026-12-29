# -*- coding: utf-8 -*-
"""虎牙每日打卡小工具 · 核心执行层

设计原则：
1. 完全本地运行，不上传任何数据；
2. 不修改、不注入虎牙桌面客户端，不抓包伪造请求、不破解签名；
3. 只在你自己已登录的虎牙网页会话里，调用页面自身已加载的能力；
4. 【任务范围硬约束】只做「每日打卡领福利」（免费签到），
   绝不执行「每周首送加成」（需送礼）或「成为超粉」（付费开通）等任何付费 / 送礼动作；
5. 节流可在设置里调整（默认每个粉丝团之间随机 0.5~1.0 秒，快速档）；
   等待按「上次请求发起时刻」补偿，不会额外叠加接口耗时。串行提交、不并发，可随时中止。

关键事实（2026-11 实测）：
- window.TTP 只在「真实直播间页面」加载，首页 / i.huya.com 没有；
- TTP.ready(t => ...) 里 t.userId 是 UserId 结构对象，登录 uid = t.userId.lUid；
- Req 的 tId / tUserId 需要传整个 UserId 对象，不是数字；
- 官方登录 iframe 是 aq.huya.com/p/udb_login.html，二维码节点 #qr-image。
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import random
import shutil
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path


def _resolve_base() -> Path:
    """定位「数据目录」：脚本同目录，或打包成 exe 后 exe 所在目录。

    profile / config.json / checkin.js / vendor 都放在这个目录里。
    允许用环境变量 HUYA_HOME 覆盖；不做任何固定安装路径猜测。
    """
    env = os.environ.get("HUYA_HOME")
    if env and Path(env).is_dir():
        return Path(env).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = _resolve_base()
VENDOR = BASE / "vendor"
if VENDOR.exists() and str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

try:
    from playwright.sync_api import sync_playwright
except ImportError as exc:  # pragma: no cover
    # 打包成 exe 后没有控制台，把定位信息写进日志，方便排查依赖问题
    try:
        _d = BASE / "logs"
        _d.mkdir(parents=True, exist_ok=True)
        (_d / "import_error.log").write_text(
            f"BASE={BASE}\nVENDOR={VENDOR}\nVENDOR_EXISTS={VENDOR.exists()}\n"
            f"PLAYWRIGHT_INIT={(VENDOR / 'playwright' / '__init__.py').exists()}\n"
            f"frozen={getattr(sys, 'frozen', False)}\n"
            f"meipass={getattr(sys, '_MEIPASS', None)}\n"
            f"sys.path={list(sys.path)}\n"
            f"exc={type(exc).__name__}: {exc}\n", encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(f"缺少 Playwright 依赖，请先运行 setup.bat（{exc}）") from exc

PROFILE_DIR = BASE / "profile"
LOG_DIR = BASE / "logs"
RESULT_DIR = BASE / "results"
QR_DIR = BASE / "qr"
CONFIG_PATH = BASE / "config.json"
JS_PATH = BASE / "checkin.js"
if not JS_PATH.exists() and getattr(sys, "frozen", False):
    # 单文件 exe 被单独拷走时，退回到解包目录里的副本
    _bundle_js = Path(getattr(sys, "_MEIPASS", BASE)) / "checkin.js"
    if _bundle_js.exists():
        JS_PATH = _bundle_js
CLUBS_CACHE = BASE / "clubs_cache.json"
# 当天各粉丝团「是否已打卡」的状态快照，只用于跳过重复查询，不参与结果判定
SIGN_STATUS_CACHE = BASE / "sign_status_cache.json"

# == 任务范围：不可通过配置扩展的硬约束 ==
# 只做免费的「每日打卡领福利」。下面两项是付费 / 送礼任务，本工具没有任何调用入口。
TASK_SCOPE = "daily_checkin_only"
SCOPE_TITLE = "每日打卡领福利（免费签到）"
SCOPE_EXCLUDED = ("每周首送加成（需送礼）", "成为超粉（付费开通）")

DEFAULT_CONFIG = {
    # 相邻两次「真正发网络请求」之间的间隔。快速档 0.5~1.0 秒；
    # 想更保守可在设置里改 800~1600（均衡）或 1500~3500（保守档），
    # 关注数很多时可选「极速 0.3~0.5s」并开启自适应节流。
    # 硬下限 300ms 在设置窗口与 load_config 里都会校验。
    "min_delay_ms": 500,
    "max_delay_ms": 1000,
    # 自适应节流：连续成功达到阈值后把间隔压向 adaptive_min_delay_ms，
    # 一旦出现超时/异常立即退回保守间隔并冷却，写操作始终严格串行。
    "adaptive_throttle": True,
    "adaptive_min_delay_ms": 300,
    "adaptive_streak": 8,
    "adaptive_cooldown_ms": 2000,
    "retry": 1,
    "headless": True,          # 默认后台无窗口运行
    "auto_daily": False,
    "daily_time": "09:30",
    # 载体页只用来加载 TTP；默认留空走公开兜底房间，避免写入任何个人常用房间号
    "carrier_room": "",
    "fallback_rooms": ["880214"],
    "skip_if_done_today": True,
    "risk_acknowledged": False,
    "task_scope": TASK_SCOPE,
    "scope_confirm": True,
    # 单个接口超时（毫秒）。超时一律跳过、不重试，避免「服务端已写入但客户端超时」造成重复提交。
    "call_timeout_ms": 10000,
    # 运行日志字号（中文用微软雅黑 UI，避免回退到宋体小字发虚）
    "log_font_size": 11,
    # —— 登录 / 启动时预查当天打卡状态 ——
    # 预查只调 getFansSign（只读），结果按 uid + 当天缓存；一键打卡命中即可跳过重复查询。
    "prefetch_on_login": True,
    "use_status_cache": True,
    # pending（未打卡）会随你在别处手动打卡而变化，只在缓存足够新鲜时才敢跳过查询直接提交
    "status_cache_max_age_min": 30,
    # 只读预查：批内有限并发（只用于 getFansSign，提交永远串行）
    "status_scan_timeout_ms": 2000,   # 预查时单个粉丝团的状态查询超时
    "status_scan_pause_ms": 60,       # 每个并发 worker 相邻两次查询之间的间隔
    "status_scan_batch": 12,          # 每批交给页面多少个，便于显示进度和响应中止
    "status_scan_concurrency": 6,     # 批内最多同时几个只读查询（1 = 退回串行）
    # 打卡时复用「启动预查刚写下的」粉丝团清单，省掉一次清单查询；
    # 只在 uid 匹配、当天、且缓存足够新鲜时复用，过期就重新读，避免漏掉新勋章。
    "reuse_clubs_cache": True,
    "clubs_cache_max_age_min": 10,
    # 「不打卡名单」：默认全部主播都打卡；用户可在清单表格里勾选某些主播排除。
    # 按虎牙 UID 隔离保存 {uid: [pid, ...]}，换号互不干扰；兼容顶层 list（对所有号生效）。
    "excluded_pids": {},
}

# 各时间 / 性能参数的合法区间（设置窗口与 load_config 共用，避免手改配置写坏）
CONFIG_LIMITS = {
    "min_delay_ms": (300, 10000),
    "max_delay_ms": (300, 15000),
    "adaptive_min_delay_ms": (300, 5000),
    "adaptive_streak": (2, 50),
    "adaptive_cooldown_ms": (500, 15000),
    "call_timeout_ms": (1500, 60000),
    "status_scan_timeout_ms": (500, 15000),
    "status_scan_pause_ms": (0, 2000),
    "status_scan_batch": (1, 20),
    "status_scan_concurrency": (1, 8),
    "status_cache_max_age_min": (1, 240),
    "clubs_cache_max_age_min": (1, 120),
    "log_font_size": (9, 20),
}


EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

STATUS_LABEL = {
    "ok": "打卡成功",
    "done": "今日已打卡",
    "skip": "跳过（超时/状态异常）",
    "fail": "失败",
    "list": "待打卡",
    "excluded": "已排除（不打卡）",
}

# 注意：不要用「新增 Cookie 名」猜登录成功。登录页自身就会写 token/session 类
# Cookie，历史上因此每 2 秒误判一次、把二维码反复换掉，用户根本来不及扫。
# 唯一权威信号是真实直播间里 TTP 的 userId.lUid。
# 旧版默认预查参数：用户没手动调过时，自动迁移到新的提速默认值
LEGACY_SCAN_DEFAULTS = {
    "status_scan_timeout_ms": (2500, 2000),
    "status_scan_pause_ms": (150, 60),
    "status_scan_batch": (8, 12),
    "status_scan_concurrency": (3, 6),
}


def clamp_config(cfg: dict) -> dict:
    """把配置里的数值参数钳到合法区间；供 load_config 与设置窗口共用。"""
    for key, (lo, hi) in CONFIG_LIMITS.items():
        default = DEFAULT_CONFIG[key]
        try:
            val = int(cfg.get(key, default))
        except (TypeError, ValueError):
            val = default
        cfg[key] = max(lo, min(hi, val))
    cfg["max_delay_ms"] = max(cfg["min_delay_ms"], cfg["max_delay_ms"])
    cfg["adaptive_min_delay_ms"] = max(300, cfg["adaptive_min_delay_ms"])
    return cfg


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_PATH.exists():
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            cfg.update(saved)
    except Exception:
        pass
    # 任务范围是硬约束：无论 config.json 被改成什么，都不允许扩展到付费 / 送礼任务
    cfg["task_scope"] = TASK_SCOPE
    # 迁移旧版默认预查参数（用户若是自己调过的值则保留）
    for key, (old, new) in LEGACY_SCAN_DEFAULTS.items():
        if cfg.get(key) == old:
            cfg[key] = new
    # 节流硬下限 300ms：不允许通过手改配置把请求压得更密
    clamp_config(cfg)
    # 迁移旧版配置：早期把首页/个人中心当载体页，实测它们不加载 TTP
    if "carrier_urls" in cfg:
        cfg.pop("carrier_urls", None)
    if not cfg.get("fallback_rooms"):
        cfg["fallback_rooms"] = list(DEFAULT_CONFIG["fallback_rooms"])
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _pid_set(value) -> set[int]:
    """把配置里的 pid 列表规整成 int 集合，忽略非法项。"""
    out: set[int] = set()
    if isinstance(value, (list, tuple, set)):
        items = value
    elif isinstance(value, dict):
        items = []
        for v in value.values():
            if isinstance(v, (list, tuple, set)):
                items.extend(v)
    else:
        return out
    for x in items:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            out.add(n)
    return out


def get_excluded_pids(cfg: dict, uid: int | str) -> set[int]:
    """取某个虎牙账号的「不打卡名单」pid 集合。

    兼容：顶层 excluded_pids 若是 list，视为对所有账号生效；
    正常格式是按 uid 分组的 dict，换号互不干扰。
    """
    raw = (cfg or {}).get("excluded_pids") or {}
    ids = _pid_set(raw) if isinstance(raw, (list, tuple, set)) else set()
    if isinstance(raw, dict):
        ids |= _pid_set(raw.get(str(uid)))
    return ids


def toggle_excluded_pid(cfg: dict, uid: int | str, pid: int) -> bool:
    """切换某个主播的不打卡状态，返回切换后是否处于「不打卡」。同时写盘。"""
    uid_key = str(int(uid or 0))
    pid = int(pid or 0)
    if pid <= 0:
        return False
    raw = cfg.get("excluded_pids")
    if not isinstance(raw, dict):
        # 迁移旧版顶层 list：归到当前账号名下，不丢已排除项
        raw = {uid_key: sorted(_pid_set(raw))} if raw else {}
        cfg["excluded_pids"] = raw
    cur = _pid_set(raw.get(uid_key))
    if pid in cur:
        cur.discard(pid)
        excluded = False
    else:
        cur.add(pid)
        excluded = True
    if cur:
        raw[uid_key] = sorted(cur)
    else:
        raw.pop(uid_key, None)
    save_config(cfg)
    return excluded


def result_path(day: str | None = None) -> Path:
    return RESULT_DIR / f"{day or date.today().isoformat()}.json"


def load_result(day: str | None = None) -> dict | None:
    p = result_path(day)
    try:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def save_result(data: dict) -> Path:
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    p = result_path()
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def save_clubs_cache(uid: int, clubs: list[dict]) -> None:
    """缓存「上次预览的粉丝团清单」，只用于界面启动时直接显示，不参与打卡结果判断。

    刻意与 results/ 分开：写进 results/ 会让「今天已完成就跳过」误判。
    """
    try:
        CLUBS_CACHE.write_text(json.dumps({
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "uid": uid,
            "total": len(clubs),
            "clubs": clubs,
            "scope": TASK_SCOPE,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def load_clubs_cache() -> dict | None:
    try:
        if CLUBS_CACHE.exists():
            d = json.loads(CLUBS_CACHE.read_text(encoding="utf-8"))
            if d.get("clubs"):
                return d
    except Exception:
        pass
    return None


# ---------------- 当日打卡状态快照 ----------------
# 目的：登录成功 / 程序启动时只读查一遍状态，一键打卡时就不必对每个粉丝团
# 再发一次 getFansSign。快照刻意与 results/ 分开——它只是「查询加速缓存」，
# 绝不能用来判断「今天是否全部完成」，也绝不会触发任何提交动作。
def _write_sign_status_cache(uid: int, status: dict[str, str], total: int,
                             scanned_at: str | None = None) -> None:
    try:
        SIGN_STATUS_CACHE.write_text(json.dumps({
            "uid": int(uid),
            "date": date.today().isoformat(),
            "scanned_at": scanned_at or datetime.now().isoformat(timespec="seconds"),
            "total": int(total),
            "status": {str(k): str(v) for k, v in status.items()},
            "scope": TASK_SCOPE,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def save_sign_status_cache(uid: int, status_map: dict[str, str], total: int) -> None:
    """写入一次完整预查结果（会刷新新鲜度时间戳）。"""
    _write_sign_status_cache(uid, status_map, total)


def merge_sign_status_cache(uid: int, updates: dict[str, str]) -> None:
    """打卡结束后把「已打卡」结论并回快照。

    刻意保留原 scanned_at：不能因为刚打完卡就把整个快照重新算成「新鲜」，
    否则那些提交超时的 pending 项下次会被直接重复提交。
    """
    cur = load_sign_status_cache(uid, ignore_fresh=True) or {}
    status = dict(cur.get("status") or {})
    status.update({str(k): str(v) for k, v in updates.items()})
    _write_sign_status_cache(uid, status,
                             max(int(cur.get("total") or 0), len(status)),
                             scanned_at=cur.get("scanned_at"))


def load_sign_status_cache(uid: int, max_age_min: int | None = None,
                           ignore_fresh: bool = False) -> dict | None:
    """读取当天快照。跨天、uid 不符、范围被改、文件损坏一律当作没有缓存。

    done    当天有效，不受新鲜度限制（「今天已打卡」这个事实当天不会倒退）
    pending 只有 fresh 时才允许跳过查询直接提交；过期就退回完整流程重新查，
            避免「预查后又在手机 / 网页手动打过卡」导致重复提交。
    """
    try:
        if not SIGN_STATUS_CACHE.exists():
            return None
        d = json.loads(SIGN_STATUS_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return None
    if d.get("date") != date.today().isoformat():
        return None
    if int(d.get("uid") or 0) != int(uid or 0):
        return None
    if not isinstance(d.get("status"), dict):
        return None
    if d.get("scope") not in (None, TASK_SCOPE):
        return None
    try:
        ts = datetime.fromisoformat(d.get("scanned_at") or "")
        age = max(0.0, (datetime.now() - ts).total_seconds() / 60.0)
    except Exception:
        age = 10 ** 6
    limit = max(1, int(max_age_min if max_age_min is not None else 30))
    d["age_min"] = round(age, 2)
    d["fresh"] = bool(ignore_fresh or age <= limit)
    return d


def clear_sign_status_cache() -> None:
    try:
        SIGN_STATUS_CACHE.unlink(missing_ok=True)
    except OSError:
        pass


# Chromium 持久用户目录里与「登录态」直接相关的数据。
# 正常路径是整体删掉 profile/；只有在浏览器进程仍占用目录、无法重命名时才逐项清。
_LOGIN_FILES = (
    "Local State",
    "Default/Cookies", "Default/Cookies-journal",
    "Default/Web Data", "Default/Web Data-journal",
    "Default/Login Data", "Default/Login Data-journal",
    "Default/Preferences", "Default/Secure Preferences",
    "Default/Network Persistent State",
    "Default/Trust Tokens", "Default/Trust Tokens-journal",
)
_LOGIN_DIRS = (
    "Default/Network", "Default/Local Storage", "Default/Session Storage",
    "Default/IndexedDB", "Default/Service Worker", "Default/Sessions",
    "Default/Storage", "Default/File System", "Default/Shared Dictionary",
)


def _clear_login_state_inplace() -> int:
    """浏览器仍占用 profile 时的兜底：就地删除登录态文件/目录，返回成功清理的项数。"""
    n = 0
    for rel in _LOGIN_FILES:
        p = PROFILE_DIR / rel
        try:
            if p.is_file():
                p.unlink()
                n += 1
        except OSError:
            pass
    for rel in _LOGIN_DIRS:
        p = PROFILE_DIR / rel
        try:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                n += 1
        except OSError:
            pass
    return n


def logout() -> dict:
    """退出登录：清除本机保存的虎牙登录态，让下次启动必须重新扫码。

    只处理本项目自建的 profile/、clubs_cache.json、二维码截图与当天结果文件；
    不碰系统浏览器的用户数据，不接触账号密码，也不上传任何信息。
    历史打卡结果归档保留（避免换号后当天被误判为「已经打过卡」）。
    """
    notes: list[str] = []
    occupied = False

    # 1) 登录态目录：先改名再删，避免中途失败留下「半清空」目录被当成有效会话
    if PROFILE_DIR.exists():
        trash = BASE / "_profile_logout_tmp"
        if trash.exists():
            shutil.rmtree(trash, ignore_errors=True)
        try:
            PROFILE_DIR.rename(trash)
            shutil.rmtree(trash, ignore_errors=True)
            if trash.exists():
                raise OSError("临时目录未能清空")
            notes.append("已整体清除浏览器登录态 profile/")
        except OSError as e:
            occupied = True
            n = _clear_login_state_inplace()
            if n == 0:
                return {
                    "ok": False,
                    "message": f"登录态目录正被浏览器占用（{e}）。请先点「中止」结束任务，"
                               "或完全关闭工具后重试。",
                }
            notes.append(f"浏览器目录被占用，已就地清除 {n} 项登录态数据；建议重启工具后再扫码")
    else:
        notes.append("本地没有已保存的登录态")
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    # 2) 清单缓存 + 打卡状态快照都属于上一个账号，留着会显示别人的数据 / 误跳过
    try:
        CLUBS_CACHE.unlink(missing_ok=True)
        clear_sign_status_cache()
        notes.append("已清空上一个账号的粉丝团清单与打卡状态缓存")
    except OSError as e:
        notes.append(f"清单缓存清理失败：{e}")

    # 3) 当天结果会让 run() 判断「今天已全部打卡完成」而直接跳过新账号
    archived = ""
    today_file = result_path()
    if today_file.is_file():
        archive = RESULT_DIR / f"logout-{datetime.now():%Y%m%d-%H%M%S}"
        try:
            archive.mkdir(parents=True, exist_ok=True)
            today_file.rename(archive / today_file.name)
            archived = str(archive)
            notes.append(f"当天打卡记录已归档到 results/{archive.name}/，换号后不会被误判为已完成")
        except OSError as e:
            notes.append(f"当天结果归档失败：{e}")

    # 4) 旧二维码截图已无意义
    try:
        if QR_DIR.is_dir():
            for p in QR_DIR.glob("*.png"):
                try:
                    p.unlink()
                except OSError:
                    pass
    except OSError:
        pass

    return {
        "ok": True,
        "message": "已退出登录。现在可以点「① 扫码登录」登录其他账号（本机登录态已清除）",
        "data": {"notes": notes, "occupied": occupied, "archived": archived},
    }


class _ReuseSession:
    """让 run() 沿用原有 with 结构，但退出时不关闭长驻浏览器上下文。"""

    def __init__(self, runner, headless: bool):
        self.runner = runner
        self.headless = headless

    def __enter__(self):
        _, ctx, _ = self.runner._open_session(self.headless)
        return ctx

    def __exit__(self, *exc):
        return False


class HuyaCheckin:
    def __init__(
        self,
        config: dict | None = None,
        on_log=None,
        on_progress=None,
        on_status=None,
        on_row=None,
        stop_event: threading.Event | None = None,
        login_event: threading.Event | None = None,
        refresh_event: threading.Event | None = None,
    ):
        self.cfg = config or load_config()
        self.on_log = on_log
        self.on_progress = on_progress
        self.on_status = on_status
        self.on_row = on_row
        self.stop_event = stop_event or threading.Event()
        self.login_event = login_event
        self.refresh_event = refresh_event
        self.js = JS_PATH.read_text(encoding="utf-8")
        # 二维码：保存浏览器「实际加载的那一份」原始 PNG 字节。
        # getQrImg 接口每次请求都会返回不同的二维码，绝不能重新下载；
        # canvas 导出又被跨域污染挡住，因此唯一可靠来源是响应到达时截获。
        self.qr_bytes: bytes | None = None
        self.qr_src: str = ""
        self._qr_expired_notified = False
        # 长驻浏览器会话：启动预查与随后的一键打卡复用同一个 Edge 实例和载体页，
        # 省掉一次完整的浏览器冷启动 + 直播间导航（实测约 10 秒）。
        # 重要：Playwright 同步 API 的 greenlet/事件循环严格绑定在调用 start() 的线程上，
        # 跨线程复用同一 pw/ctx/page 会直接导致 TargetClosedError，因此记录属主线程并强制校验。
        self._pw = None
        self._ctx = None
        self._ctx_headless: bool | None = None
        self._owner_tid: int | None = None
        self._ctx_lock = threading.RLock()
        # 进程退出兜底：确保 Playwright driver 与 Edge 子进程被回收，不留下占用 profile 的孤儿进程
        atexit.register(self.close)

    # ---------- 基础回调 ----------
    def log(self, msg: str, level: str = "INFO") -> None:
        line = f"[{datetime.now():%H:%M:%S}] [{level}] {msg}"
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with (LOG_DIR / f"{date.today().isoformat()}.log").open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
        if self.on_log:
            self.on_log(line)

    def _status(self, text: str) -> None:
        if self.on_status:
            self.on_status(text)

    def _progress(self, cur: int, total: int, text: str = "") -> None:
        if self.on_progress:
            self.on_progress(cur, total, text)

    def _row(self, idx: int, row: dict) -> None:
        if self.on_row:
            self.on_row(idx, row)

    def _stopped(self) -> bool:
        return self.stop_event.is_set()

    def _sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            if self._stopped():
                raise InterruptedError("已中止")
            time.sleep(min(0.25, max(0.01, end - time.time())))

    # ---------- 浏览器 ----------
    @staticmethod
    def _find_browser():
        for name, paths in (("msedge", EDGE_PATHS), ("chrome", CHROME_PATHS)):
            for p in paths:
                if Path(p).is_file():
                    return name, p
        return None, None

    def _launch(self, pw, headless: bool):
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        common = dict(
            user_data_dir=str(PROFILE_DIR),
            headless=headless,
            viewport={"width": 1180, "height": 820},
            locale="zh-CN",
            args=[
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        try:
            return pw.chromium.launch_persistent_context(channel="msedge", **common)
        except Exception as e1:
            self.log(f"以 channel 方式启动 Edge 失败，尝试本机路径：{e1}", "WARN")
            _, path = self._find_browser()
            if not path:
                raise RuntimeError("未在本机找到 Edge 或 Chrome 浏览器")
            try:
                return pw.chromium.launch_persistent_context(executable_path=path, **common)
            except Exception as e2:
                raise RuntimeError(
                    "无法启动 Edge 浏览器：本机登录态目录 profile/ 很可能仍被另一个 Edge 进程占用"
                    "（上一次未完全退出）。请完全关闭本工具及残留的 msedge.exe 后重试，"
                    "不需要修改直播间房间号"
                ) from e2

    def close(self) -> None:
        """关闭长驻浏览器会话（程序退出时调用）。"""
        with self._ctx_lock:
            for attr in ("_ctx", "_pw"):
                obj = getattr(self, attr, None)
                if obj is not None:
                    try:
                        obj.close() if attr == "_ctx" else obj.stop()
                    except Exception:
                        pass
                    setattr(self, attr, None)
            self._ctx_headless = None
            self._owner_tid = None

    def _open_session(self, headless: bool):
        """返回 (pw, ctx, page)；上下文失效、headless 切换或跨线程时重建。

        Playwright 同步 API 不能在创建它的线程之外使用，否则 page.goto 会抛
        TargetClosedError。GUI 侧用单一常驻工作线程执行全部任务；这里再做一层
        线程归属校验，作为命令行 / 其他调用路径的兜底。
        """
        tid = threading.get_ident()
        with self._ctx_lock:
            need_new = (self._pw is None or self._ctx is None
                        or self._ctx_headless != headless or self._owner_tid != tid)
            if not need_new:
                try:
                    pages = self._ctx.pages
                    need_new = (not pages) or pages[0].is_closed()
                except Exception:
                    need_new = True
            if need_new:
                self.close()
                pw_factory = sync_playwright()
                # 兼容只实现 with 协议的替身（离线自检），正常环境都有 start()
                if not hasattr(pw_factory, "start"):
                    return None, self._launch(None, headless), None
                self._pw = pw_factory.start()
                self._ctx = self._launch(self._pw, headless)
                self._ctx_headless = headless
                self._owner_tid = tid
            return self._pw, self._ctx, self._first_page(self._ctx)

    def _carrier_urls(self) -> list[str]:
        """载体页必须是真实直播间：只有那里才加载 TTP。"""
        rooms: list[str] = []
        own = str(self.cfg.get("carrier_room", "")).strip()
        if own.isdigit():
            rooms.append(own)
        for r in self.cfg.get("fallback_rooms", []):
            s = str(r).strip()
            if s.isdigit() and s not in rooms:
                rooms.append(s)
        return [f"https://www.huya.com/{r}" for r in rooms]

    @staticmethod
    def _first_page(ctx):
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_navigation_timeout(30000)
        page.set_default_timeout(20000)
        return page

    def _safe_goto(self, page, url: str) -> None:
        # 虎牙首页偶发 domcontentloaded 长时间不触发，用 commit + 后续轮询
        try:
            page.goto(url, wait_until="commit", timeout=30000)
        except Exception as e:
            self.log(f"打开 {url} 时提示：{type(e).__name__}（继续探测）", "WARN")

    def _wait_ttp(self, page, seconds: int = 20) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self._stopped():
                raise InterruptedError("已中止")
            try:
                if page.evaluate("() => !!(window.TTP && typeof window.TTP.ready === 'function')"):
                    return True
            except Exception:
                pass
            time.sleep(0.6)
        return False

    def _probe_session(self, page, url: str) -> dict | None:
        self._safe_goto(page, url)
        if not self._wait_ttp(page, 20):
            self.log(f"  · {url} 未加载 TTP（不是有效的直播间载体页）", "WARN")
            return None
        try:
            return page.evaluate(self.js, {"action": "probe"})
        except Exception as e:
            self.log(f"  · {url} 探测失败：{e}", "WARN")
            return None

    def _find_session(self, page, reuse_current: bool = True) -> dict | None:
        urls = self._carrier_urls()
        # 长驻会话里若当前页已经是有效的载体直播间且登录态在位，直接复用，
        # 不再重新导航（省掉一次 3~8 秒的页面加载与 TTP 初始化）。
        if reuse_current:
            try:
                cur = (page.url or "").rstrip("/")
                if cur and any(cur.startswith(u) for u in urls):
                    info = page.evaluate(self.js, {"action": "probe"})
                    if (info and info.get("ok") and info.get("hasTaf")
                            and info.get("hasSendWup2") and info.get("uid", 0) > 0):
                        self.log(f"复用已打开的载体直播间页面：{cur}")
                        return info
            except Exception:
                pass
        for url in urls:
            if self._stopped():
                raise InterruptedError("已中止")
            info = self._probe_session(page, url)
            if info and info.get("ok") and info.get("hasTaf") and info.get("hasSendWup2"):
                return info
        return None

    # ---------- 登录：内嵌二维码 ----------
    @staticmethod
    def _click_login(page) -> bool:
        for sel in ("div[class*='Login--']", "a[class*='LoginHd--']", "a[class*='btn--']"):
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=4000)
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    def _login_frame(page):
        # page.frames 是本地快照；先做一次轻量通信让 Playwright 刷新它
        try:
            page.evaluate("() => 1")
        except Exception:
            pass
        for fr in page.frames:
            if "aq.huya.com/p/udb_login" in (fr.url or ""):
                return fr
        return None

    def _open_login_page(self, page, seconds: int = 22) -> bool:
        """让虎牙官方登录 iframe 出现。

        路径 A：未登录时打开个人中心，会自动加载登录 iframe（最稳）。
        路径 B：若没出现，退回直播间点击「登录」按钮触发。
        """
        # A
        self._safe_goto(page, "https://i.huya.com/")
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self._stopped():
                raise InterruptedError("已中止")
            if self._login_frame(page):
                return True
            page.wait_for_timeout(800)
        # B
        self.log("个人中心未出现登录框，改从直播间触发登录", "WARN")
        self._safe_goto(page, self._carrier_urls()[0])
        self._wait_ttp(page, 15)
        self._click_login(page)
        deadline = time.time() + 15
        while time.time() < deadline:
            if self._stopped():
                raise InterruptedError("已中止")
            if self._login_frame(page):
                return True
            page.wait_for_timeout(800)
        return False

    # ---------- 二维码 ----------
    def _on_qr_response(self, resp) -> None:
        """截获虎牙官方二维码图片的原始响应（300×300 PNG）。

        关键：`getQrImg?k=...` 每次请求都会返回**不同的二维码**，所以不能用
        `page.request.get()` 重新下载，否则图片跟页面当前登录会话对不上，
        扫了也不会登录。这里拿的是浏览器已经加载的那一份，绝对一致，
        且是原始位图，不含任何 DOM 叠加装饰。
        """
        url = resp.url or ""
        if "qrLgn/getQrImg" not in url or resp.status != 200:
            return
        try:
            body = resp.body()
        except Exception:
            return
        if body[:8] == b"\x89PNG\r\n\x1a\n" and len(body) > 500:
            self.qr_bytes = body
            self.qr_src = url
            self._qr_expired_notified = False
            self.log(f"已获取官方二维码原图（{len(body)} 字节，300×300，无页面叠加元素）")

    @staticmethod
    def _qr_state(fr) -> dict:
        try:
            return fr.evaluate("""() => {
              const e = document.querySelector('#qr-image');
              if (!e) return {ready:false, invalid:false, nw:0};
              const vis = x => !!x && getComputedStyle(x).display !== 'none'
                                  && getComputedStyle(x).visibility !== 'hidden';
              return {
                ready: e.complete && e.naturalWidth >= 100
                       && !vis(document.querySelector('.qr-loading')),
                invalid: vis(document.querySelector('#qr-invalid')),
                nw: e.naturalWidth
              };
            }""")
        except Exception:
            return {"ready": False, "invalid": False, "nw": 0}

    def _wait_qr_ready(self, page, fr, seconds: int = 20) -> bool:
        """等二维码真正加载完成，避免截到 loading 占位图或失效遮罩。"""
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self._stopped():
                raise InterruptedError("已中止")
            st = self._qr_state(fr)
            if st.get("invalid"):
                return False
            if st.get("ready") and self.qr_bytes:
                return True
            page.wait_for_timeout(500)
        return bool(self.qr_bytes)

    def _capture_qr(self, page) -> Path | None:
        """把当前二维码存成 PNG 并返回路径。

        主路径：写回截获的原始 300×300 PNG —— 分辨率接近页面显示区的 2 倍，
        三个定位角完整、四周有白色静区、没有红色「扫码领金币」标签遮挡。
        兜底：只在截获失败时做元素截图，并临时恢复 img 原始尺寸、隐藏装饰层，
        否则又会拿到 160×160 的缩小图。
        """
        QR_DIR.mkdir(parents=True, exist_ok=True)
        path = QR_DIR / "login_qr.png"
        fr = self._login_frame(page)
        if not fr:
            return None

        if not self._wait_qr_ready(page, fr):
            self.log("二维码加载超时或已失效，请点「刷新二维码」重新获取", "WARN")
        if self.qr_bytes:
            try:
                path.write_bytes(self.qr_bytes)
                return path
            except OSError as e:
                self.log(f"写入二维码原图失败：{e}", "WARN")

        # 兜底：仍只截官方 img 元素，但先去掉 CSS 缩放和盖在上面的装饰层
        for sel in ("#qr-image", "img[src*='getQrImg']", ".qr-image"):
            try:
                loc = fr.locator(sel).first
                if not loc.count():
                    continue
                loc.wait_for(state="visible", timeout=6000)
                fr.evaluate("""() => {
                  const e = document.querySelector('#qr-image');
                  if (!e) return;
                  const n = e.naturalWidth || 300;
                  e.dataset.huyaOldStyle = e.getAttribute('style') || '';
                  e.style.setProperty('width', n + 'px', 'important');
                  e.style.setProperty('height', n + 'px', 'important');
                  e.style.setProperty('position', 'relative', 'important');
                  e.style.setProperty('z-index', '99999', 'important');
                  const s = document.createElement('style');
                  s.id = 'huya-qr-clean';
                  s.textContent = '.qr-invalid,.qr-loading,.qr-list > div:not(.qr-area)'
                                + '{display:none !important}';
                  document.head.appendChild(s);
                }""")
                try:
                    loc.screenshot(path=str(path), timeout=10000)
                finally:
                    fr.evaluate("""() => {
                      const e = document.querySelector('#qr-image');
                      if (e) e.setAttribute('style', e.dataset.huyaOldStyle || '');
                      const s = document.getElementById('huya-qr-clean');
                      if (s) s.remove();
                    }""")
                if path.exists() and path.stat().st_size > 200:
                    self.log("已用元素截图兜底获取二维码（建议检查清晰度）", "WARN")
                    return path
            except Exception as e:
                self.log(f"二维码元素截图失败：{type(e).__name__}", "WARN")
        return None

    def _qr_success(self, page) -> bool:
        """登录 iframe 是否显示「扫码成功」提示（页面内唯一可信的提示信号）。

        登录是否真的成功，一律以独立标签页里直播间的 TTP uid 为准。
        """
        fr = self._login_frame(page)
        if not fr:
            return False
        try:
            return bool(fr.evaluate("""() => {
              const vis = e => !!e && !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)
                && getComputedStyle(e).display !== 'none' && getComputedStyle(e).visibility !== 'hidden';
              return vis(document.querySelector('.qr-success'));
            }"""))
        except Exception:
            return False

    def _uid_now(self, page) -> int:
        try:
            r = page.evaluate(self.js, {"action": "uid"})
            return int(r.get("uid", 0) or 0)
        except Exception:
            return 0

    def login_embedded(self, on_qr=None, on_status=None, timeout: int = 300) -> dict:
        """在工具界面内显示虎牙官方登录二维码，扫码后自动验证登录态。

        二维码来自未登录状态下「个人中心」自动加载的官方登录 iframe，
        工具不弹额外浏览器窗口，也不接触账号密码。
        """
        notify = on_status or (lambda s: self.log(s))
        # 登录/诊断会独立启动浏览器并使用同一 profile/，必须先释放长驻会话，
        # 否则两个 Edge 实例争抢同一 user-data-dir（表现为启动即退出、exitCode=21）
        self.close()
        with sync_playwright() as pw:
            ctx = self._launch(pw, headless=True)
            try:
                page = self._first_page(ctx)
                room_url = self._carrier_urls()[0]
                # 必须在打开登录页之前挂监听：二维码图片的原始响应只到这一次
                page.on("response", self._on_qr_response)

                # 1) 先看是不是已经登录了（登录态保存在本地 profile）
                self._safe_goto(page, room_url)
                if self._wait_ttp(page, 20):
                    uid = self._uid_now(page)
                    if uid > 0:
                        return {"ok": True, "uid": uid, "message": f"已处于登录状态（UID {uid}），无需重新扫码"}
                else:
                    self.log("直播间页面暂未加载 TTP，仍可先完成登录；稍后可用「环境诊断」确认载体页", "WARN")

                # 2) 个人中心会自动加载官方登录 iframe（比在直播间点登录按钮稳定）
                notify("正在打开虎牙官方登录页…")
                if not self._open_login_page(page):
                    return {"ok": False, "message": "没能打开虎牙登录页，可点「浏览器登录」用官方页面登录"}

                def grab_qr() -> bool:
                    p = self._capture_qr(page)
                    if p and on_qr:
                        on_qr(str(p))
                    return bool(p)

                if not grab_qr():
                    return {"ok": False, "message": "没能取到登录二维码，可点「浏览器登录」用官方页面登录"}
                notify("二维码已显示，请用虎牙 App 扫码并在手机上确认")

                def verify_login() -> int:
                    """用独立标签页读直播间 TTP uid。

                    绝对不能把当前的登录页导航到直播间再验证 —— 那样二维码 iframe
                    就没了，重开登录页会换一张新码，用户扫到一半就失效。
                    """
                    probe = None
                    try:
                        probe = ctx.new_page()
                        self._safe_goto(probe, room_url)
                        self._wait_ttp(probe, 12)
                        return self._uid_now(probe)
                    except Exception:
                        return 0
                    finally:
                        if probe is not None:
                            try:
                                probe.close()
                            except Exception:
                                pass

                deadline = time.time() + timeout
                last_probe = time.time()
                while time.time() < deadline:
                    if self._stopped():
                        raise InterruptedError("已中止")
                    if self.refresh_event and self.refresh_event.is_set():
                        self.refresh_event.clear()
                        notify("正在刷新二维码…")
                        self.qr_bytes = None          # 强制等新一张，别把旧图再显示一遍
                        self._qr_expired_notified = False
                        self._open_login_page(page)
                        grab_qr()
                        last_probe = time.time()
                    # 过期只提醒、不自动换码，避免用户正对着手机时二维码突然变了
                    fr_now = self._login_frame(page)
                    if fr_now and self._qr_state(fr_now).get("invalid"):
                        if not self._qr_expired_notified:
                            self._qr_expired_notified = True
                            notify("二维码已失效，请点「刷新二维码」重新获取")
                    forced = bool(self.login_event and self.login_event.is_set())
                    if forced:
                        self.login_event.clear()
                    success_hint = self._qr_success(page)
                    now = time.time()
                    # 只有「用户手动确认 / 页面显示扫码成功 / 每 8 秒兜底」才验证；
                    # 验证失败也不重开登录页，二维码在整个等待期间保持同一张。
                    if forced or success_hint or now - last_probe >= 8:
                        last_probe = now
                        uid = verify_login()
                        if uid > 0:
                            return {"ok": True, "uid": uid, "message": f"登录成功（UID {uid}）"}
                        if forced:
                            notify("还没验证到登录态，如已完成扫码请点「我已完成登录」")
                    self._sleep(1.0)
                return {"ok": False, "message": "等待扫码超时，可点「刷新二维码」后重试"}
            except InterruptedError:
                return {"ok": False, "aborted": True, "message": "已中止"}
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass

    def login_in_browser(self, timeout: int = 300) -> dict:
        """兜底：打开有头浏览器，用虎牙官方登录页（扫码 / 密码 / 短信均可），工具不接触密码。"""
        self._status("等待浏览器中完成登录…")
        self.close()
        with sync_playwright() as pw:
            ctx = self._launch(pw, headless=False)
            try:
                page = self._first_page(ctx)
                room_url = self._carrier_urls()[0]
                self._safe_goto(page, room_url)
                self.log("已打开浏览器，请在虎牙官方登录页完成登录（扫码 / 账号密码 / 短信均可）")
                deadline = time.time() + timeout
                while time.time() < deadline:
                    if self._stopped():
                        raise InterruptedError("已中止")
                    forced = bool(self.login_event and self.login_event.wait(2.0))
                    if forced:
                        self.login_event.clear()
                        self._safe_goto(page, room_url)
                        self._wait_ttp(page, 15)
                        uid = self._uid_now(page)
                        if uid > 0:
                            return {"ok": True, "uid": uid, "message": f"登录成功（UID {uid}）"}
                    # 页面自己跳转后也可能已登录，每 10 秒轻检一次
                    if int(time.time()) % 10 < 2 and self._uid_now(page) > 0:
                        uid = self._uid_now(page)
                        return {"ok": True, "uid": uid, "message": f"登录成功（UID {uid}）"}
                return {"ok": False, "message": "等待登录超时"}
            finally:
                ctx.close()

    # ---------- 环境诊断 ----------
    def diagnose(self) -> dict:
        steps = []
        self.close()
        with sync_playwright() as pw:
            ctx = self._launch(pw, headless=True)
            try:
                page = self._first_page(ctx)
                for url in self._carrier_urls():
                    self._safe_goto(page, url)
                    has = self._wait_ttp(page, 15)
                    info = page.evaluate(self.js, {"action": "diagnose"}) if has else {"ok": False, "message": "TTP 未加载"}
                    steps.append({"url": url, "hasTTP": has, **info})
                cookies = sorted({c["name"] for c in ctx.cookies()})
            finally:
                ctx.close()
        return {"ok": True, "data": {"steps": steps, "cookies": cookies}}

    # ---------- 清单缓存：只用来跳过一次重复的清单查询 ----------
    def _fresh_clubs_cache(self, uid: int) -> list[dict] | None:
        """仅在 uid 匹配、当天、且足够新鲜时复用启动预查写下的清单。

        过期 / 换号 / 跨天一律重新调 queryBadgeInfoList，避免漏掉新获得的勋章。
        缓存不参与「今天是否已完成」的判断，也不会触发任何提交。
        """
        try:
            d = load_clubs_cache()
            if not d or int(d.get("uid") or 0) != int(uid):
                return None
            if d.get("scope") != TASK_SCOPE:
                return None
            ts = datetime.strptime(d.get("updated_at", ""), "%Y-%m-%d %H:%M:%S")
            if ts.date() != date.today():
                return None
            age_min = (datetime.now() - ts).total_seconds() / 60.0
            if age_min > max(1, int(self.cfg.get("clubs_cache_max_age_min", 10))):
                return None
            clubs = [c for c in (d.get("clubs") or []) if int(c.get("pid") or 0) > 0]
            return clubs or None
        except Exception:
            return None

    # ---------- 单个打卡（超时 / 异常一律跳过，绝不重试） ----------
    def _check_one(self, page, pid: int, skip_query: bool = False) -> tuple[str, str]:
        """返回 (status, message)。status ∈ ok / done / skip / fail。

        skip_query：状态快照里该项是「今天未打卡」且缓存仍新鲜，跳过
        getFansSign 直接提交，省掉一次重复查询。

        关键约束：超时可能发生在服务端已写入之后，重试会造成重复提交，
        因此任何异常都不重试，只记录原因，由主循环继续下一个粉丝团。
        """
        if self._stopped():
            raise InterruptedError("已中止")
        timeout = max(2000, int(self.cfg.get("call_timeout_ms", 10000)))
        try:
            r = page.evaluate(self.js, {"action": "checkOne", "pid": pid,
                                        "timeout": timeout, "skipQuery": bool(skip_query)})
        except Exception as e:
            # 页面跳转 / TTP 掉线 / evaluate 超时：无法判断服务端是否已写入，直接跳过
            return "skip", f"页面执行异常（{type(e).__name__}），已跳过"
        if r.get("ok"):
            return r.get("status", "ok"), r.get("message", "")
        # 兜底：任何未识别的失败都按「跳过」处理，循环不会中断
        return "skip", r.get("message") or "返回了未识别的状态，已跳过"

    # ---------- 只读批量预查当天打卡状态 ----------
    def _scan_status(self, page, clubs: list[dict]) -> dict[str, str]:
        """分批调页面只读接口查一遍状态，返回 {pid 字符串: done/pending/unknown}。

        一批一次 evaluate，避免逐个 Python↔JS 往返；单个失败只记 unknown，
        绝不中断、绝不调用 setFansSign。unknown 项在打卡时会退回完整流程。
        """
        pids = [int(c["pid"]) for c in clubs if int(c.get("pid") or 0) > 0]
        result: dict[str, str] = {}
        if not pids:
            return result
        timeout = max(800, int(self.cfg.get("status_scan_timeout_ms", 2500)))
        pause = max(0, int(self.cfg.get("status_scan_pause_ms", 150)))
        batch = max(1, min(20, int(self.cfg.get("status_scan_batch", 8))))
        # 并发只作用于只读的 getFansSign；setFansSign 仍由主循环严格串行提交
        conc = max(1, min(8, int(self.cfg.get("status_scan_concurrency", 3))))
        total = len(pids)
        for start in range(0, total, batch):
            if self._stopped():
                raise InterruptedError("已中止")
            chunk = pids[start:start + batch]
            try:
                r = page.evaluate(self.js, {
                    "action": "scanStatus",
                    "pids": chunk,
                    "timeout": timeout,
                    "pauseMs": pause,
                    "concurrency": conc,
                    "batchDeadlineMs": (len(chunk) // conc + 1) * (timeout + pause) + 3000,
                })
                part = (r or {}).get("status") or {}
            except Exception as e:
                self.log(f"批量状态预查失败（{type(e).__name__}），这一批打卡时会重新查询", "WARN")
                part = {}
            for pid in chunk:
                result[str(pid)] = str(part.get(str(pid)) or "unknown")
            self._progress(min(start + len(chunk), total), total, "正在预查今日打卡状态")
            if start + batch < total:
                self._sleep(0.15)
        return result

    def prefetch_status(self) -> dict:
        """登录成功 / 程序启动时调用：只读预查一遍今天各粉丝团的打卡状态。

        与「预览粉丝团清单」共用同一套逻辑：读清单 → 批量查状态 → 写当天快照
        → 把带状态的行推给界面。全程不提交打卡、不写 results/、不产生消费。
        """
        self.log("正在预查今日打卡状态（只读查询，不打卡）…")
        r = self.run("list")
        if r.get("ok"):
            r["prefetched"] = True
        return r

    # ---------- 主流程 ----------
    def run(self, mode: str = "checkin", force: bool = False, headless: bool | None = None) -> dict:
        # 任务范围硬校验：配置里若被改成别的值，宁可拒绝执行也不越界
        if self.cfg.get("task_scope", TASK_SCOPE) != TASK_SCOPE:
            return {"ok": False, "message": "任务范围配置被改动，已拒绝执行（本工具只做每日打卡领福利）"}
        self.log(f"任务范围：仅「{SCOPE_TITLE}」；不执行 " + " / ".join(SCOPE_EXCLUDED))

        if mode == "checkin" and not force and self.cfg.get("skip_if_done_today", True):
            prev = load_result()
            s = prev.get("summary", {}) if prev else {}
            # 有失败或「跳过」都不算全部完成：下次仍会再试这些粉丝团
            if prev and prev.get("total", 0) > 0 and s.get("fail", 0) == 0 and s.get("skip", 0) == 0:
                return {
                    "ok": True, "skipped": True,
                    "message": "今天已全部打卡完成，已跳过（如需重跑请勾选「强制重跑」）",
                    "data": prev,
                }

        use_headless = bool(self.cfg.get("headless", False)) if headless is None else headless
        self._status("正在启动浏览器…")
        with _ReuseSession(self, use_headless) as ctx:
            try:
                page = self._first_page(ctx)
                info = self._find_session(page)
                if not info:
                    return {
                        "ok": False, "need_carrier": True,
                        "message": "找不到可用的虎牙直播间页面（TTP 未加载）。请在设置里填一个有效的直播间房间号，或点「环境诊断」查看。",
                    }
                if info.get("uid", 0) <= 0:
                    # 再刷新一次，排除登录态刚写入但页面未刷新的情况
                    self._safe_goto(page, info.get("url") or self._carrier_urls()[0])
                    self._wait_ttp(page, 15)
                    info = page.evaluate(self.js, {"action": "probe"})
                    if info.get("uid", 0) <= 0:
                        return {
                            "ok": False, "need_login": True,
                            "message": "页面接口正常，但未检测到登录账号（userId.lUid = 0）。请点「扫码登录」完成登录。",
                        }
                uid = info["uid"]
                self.log(f"已登录 UID {uid}；载体页面：{info.get('url', '')}")
                self._status("正在读取粉丝团清单…")

                # 启动预查刚写过清单缓存时，打卡没必要再查一次完整清单；
                # 只在 uid 一致、当天、且缓存足够新鲜时复用，否则老老实实重新读。
                clubs = None
                if mode == "checkin" and self.cfg.get("reuse_clubs_cache", True):
                    clubs = self._fresh_clubs_cache(uid)
                    if clubs:
                        self.log(f"复用启动预查的清单缓存（{len(clubs)} 个，"
                                 f"{self.cfg.get('clubs_cache_max_age_min', 10)} 分钟内），"
                                 "跳过一次清单查询")
                if clubs is None:
                    listed = page.evaluate(self.js, {"action": "list"})
                    if not listed.get("ok"):
                        return {"ok": False, "message": "读取粉丝团列表失败：" + (listed.get("message") or "未知原因")}
                    clubs = listed.get("clubs", [])
                self.log(f"名下共 {len(clubs)} 个粉丝团（粉丝勋章）")

                # 「不打卡名单」：默认全部打卡，只过滤用户在清单里勾选排除的主播。
                # 排除项不查状态、不节流、不提交，也不进状态快照。
                excluded_ids = get_excluded_pids(self.cfg, uid)
                active = [c for c in clubs if int(c.get("pid") or 0) not in excluded_ids]
                excluded_clubs = [c for c in clubs if int(c.get("pid") or 0) in excluded_ids]
                n_excluded = len(excluded_clubs)
                if n_excluded:
                    names = "、".join(
                        (c.get("nick") or c.get("badge") or str(c["pid"]))
                        for c in excluded_clubs[:6])
                    self.log(f"不打卡名单：{n_excluded} 个已排除（{names}"
                             f"{'…' if n_excluded > 6 else ''}），本次不查询、不提交")
                if not active:
                    rows = [dict(c, status="excluded", message="已勾选「不打卡」") for c in clubs]
                    for i, row in enumerate(rows, 1):
                        self._row(i, row)
                    return {
                        "ok": True, "skipped": True, "empty_active": True,
                        "message": f"名下 {len(clubs)} 个粉丝团全部在「不打卡」名单里，本次无需打卡",
                        "data": {
                            "uid": uid, "total": len(clubs), "results": rows,
                            "summary": {"ok": 0, "done": 0, "skip": 0, "fail": 0,
                                        "excluded": n_excluded},
                            "excluded_pids": sorted(excluded_ids),
                            "list_only": mode in ("list", "login_check"),
                        },
                    }

                if mode in ("list", "login_check"):
                    # 预览 = 清单 + 当天打卡状态快照（只读预查，不提交、不写 results/）。
                    # 状态快照供「一键打卡」跳过重复查询；界面直接显示哪些今天已打过卡。
                    self._status("正在预查今日打卡状态…")
                    status_map = self._scan_status(page, active)
                    save_sign_status_cache(uid, status_map, len(active))
                    n_done = sum(1 for v in status_map.values() if v == "done")
                    n_pending = sum(1 for v in status_map.values() if v == "pending")
                    n_unknown = len(status_map) - n_done - n_pending
                    preview = []
                    for c in clubs:
                        pid = int(c.get("pid") or 0)
                        if pid in excluded_ids:
                            preview.append(dict(c, status="excluded",
                                                message="已勾选「不打卡」"))
                            continue
                        st = status_map.get(str(pid), "unknown")
                        if st == "done":
                            preview.append(dict(c, status="done", message=""))
                        elif st == "pending":
                            preview.append(dict(c, status="list", message=""))
                        else:
                            preview.append(dict(c, status="list",
                                                message="状态未查到，打卡时会重新查询"))
                    for i, row in enumerate(preview, 1):
                        self._row(i, row)
                    save_clubs_cache(uid, clubs)
                    self.log(f"状态预查完成：共 {len(clubs)} 个，今日已打卡 {n_done} 个、"
                             f"待打卡 {n_pending} 个、未查到 {n_unknown} 个"
                             + (f"、不打卡 {n_excluded} 个" if n_excluded else "")
                             + "（本步只查询，不打卡、不产生任何消费）")
                    return {
                        "ok": True, "prefetched": True,
                        "data": {"uid": uid, "total": len(clubs), "clubs": clubs,
                                 "results": preview, "summary": {}, "list_only": True,
                                 "excluded_pids": sorted(excluded_ids),
                                 "status_summary": {"done": n_done, "pending": n_pending,
                                                    "unknown": n_unknown,
                                                    "excluded": n_excluded},
                                 "status_map": status_map},
                        "message": (f"已读取 {len(clubs)} 个粉丝团 · 今日已打卡 {n_done} 个"
                                    + (f" · 不打卡 {n_excluded} 个" if n_excluded else "")
                                    + "（仅查询状态，未打卡）"),
                    }
                if not clubs:
                    return {
                        "ok": True,
                        "data": {"uid": uid, "total": 0, "results": [],
                                 "summary": {"ok": 0, "done": 0, "skip": 0, "fail": 0}},
                        "message": "名下没有粉丝勋章，没有可打卡的目标",
                    }

                self._status(f"开始打卡，共 {len(active)} 个"
                             + (f"（另有 {n_excluded} 个不打卡）" if n_excluded else "") + "…")
                lo = max(300, int(self.cfg.get("min_delay_ms", 500)))
                hi = max(lo, int(self.cfg.get("max_delay_ms", 1000)))
                # 自适应节流：连续成功足够多次后把间隔压向 adaptive_min_delay_ms；
                # 一旦出现超时/异常立刻退回设定间隔并强制冷却，避免触发平台限流。
                adaptive = bool(self.cfg.get("adaptive_throttle", True))
                a_lo = max(300, int(self.cfg.get("adaptive_min_delay_ms", 300)))
                a_streak = max(2, int(self.cfg.get("adaptive_streak", 8)))
                cooldown_s = max(500, int(self.cfg.get("adaptive_cooldown_ms", 2000))) / 1000.0
                streak = 0
                cool_until = 0.0
                accelerated_n = 0
                backoffs = 0
                results: list[dict] = []
                tally = {"ok": 0, "done": 0, "skip": 0, "fail": 0,
                         "excluded": n_excluded}

                # 登录 / 启动时预查的当天状态快照：
                #   done            → 零请求、零等待直接跳过
                #   新鲜 pending    → 免查询直接提交
                #   其余 / 无缓存   → 退回「先查再提交」的完整流程
                cache = None
                use_cache = bool(self.cfg.get("use_status_cache", True))
                if use_cache:
                    cache = load_sign_status_cache(
                        uid, int(self.cfg.get("status_cache_max_age_min", 30)))
                if cache:
                    hit_done = sum(1 for v in cache["status"].values() if v == "done")
                    self.log(f"已载入今日状态快照（{cache.get('scanned_at')}，距今 "
                             f"{cache['age_min']} 分钟）：已打卡 {hit_done} 个将直接跳过，不再重复查询")
                elif use_cache and self.cfg.get("prefetch_on_login", True) and active:
                    # 命令行 / 计划任务没有「启动时预查」这一步，这里补一次批量只读预查，
                    # 之后同样能跳过已打卡项，不必逐条发 getFansSign。
                    self.log("本次没有状态快照，先批量只读预查一次（不打卡）…")
                    self._status("正在预查今日打卡状态…")
                    fresh_map = self._scan_status(page, active)
                    save_sign_status_cache(uid, fresh_map, len(active))
                    cache = load_sign_status_cache(
                        uid, int(self.cfg.get("status_cache_max_age_min", 30)))
                    n_done = sum(1 for v in fresh_map.values() if v == "done")
                    self.log(f"状态预查完成：今日已打卡 {n_done} 个，本次打卡直接复用")
                else:
                    self.log("状态缓存已关闭，逐条查询后打卡")
                status_map = (cache or {}).get("status") or {}
                hits = {"done": 0, "skip_query": 0}
                last_network = False
                last_request_at = 0.0  # time.monotonic()：上次真正发请求的时刻
                idx_by_pid = {int(c.get("pid") or 0): k
                              for k, c in enumerate(clubs, 1)}

                for i, c in enumerate(active):
                    if self._stopped():
                        raise InterruptedError("已中止")
                    known = status_map.get(str(c["pid"]))
                    hit_note = ""
                    if known == "done":
                        # 今天已打过卡，连 getFansSign 都不用再发，直接跳过
                        status, message = "done", ""
                        hits["done"] += 1
                        hit_note = " · 命中状态快照，未发请求"
                    else:
                        # 强制重跑时仍跳过已打卡项（done 当天不会倒退），
                        # 但未打卡项一律重新查询，不用免查询提交。
                        skip_query = bool(known == "pending" and not force
                                          and cache and cache.get("fresh"))
                        if skip_query:
                            hits["skip_query"] += 1
                            hit_note = " · 命中状态快照，免查询直接提交"
                        # 只在确实要发网络请求时节流；连续缓存命中之间不必等待。
                        # 补偿式：设定的间隔是「两次请求发起时刻」之差，接口本身
                        # 的往返耗时算在里面，不再额外叠加（频率不变、少等一段）。
                        if last_network:
                            eff_lo, eff_hi = lo, hi
                            if adaptive and streak >= a_streak:
                                eff_lo = a_lo
                                eff_hi = max(a_lo, min(hi, a_lo + 200))
                                accelerated_n += 1
                            gap = random.uniform(eff_lo, eff_hi) / 1000.0
                            wait_until = max(last_request_at + gap, cool_until)
                            wait = wait_until - time.monotonic()
                            if wait > 0:
                                self._sleep(wait)
                        last_request_at = time.monotonic()
                        status, message = self._check_one(page, c["pid"], skip_query=skip_query)
                        last_network = True
                        if adaptive:
                            if status in ("ok", "done"):
                                streak += 1
                            else:
                                streak = 0
                                cool_until = time.monotonic() + cooldown_s
                                backoffs += 1
                    row = dict(c, status=status, message=message)
                    results.append(row)
                    tally[status] = tally.get(status, 0) + 1
                    name = c.get("nick") or c.get("badge") or str(c["pid"])
                    label = STATUS_LABEL.get(status, status)
                    self.log(f"{i + 1}/{len(active)} {name}：{label}{hit_note}"
                             f"{('（' + message + '）') if message else ''}")
                    self._progress(i + 1, len(active), f"{name} · {label}")
                    self._row(idx_by_pid.get(int(c.get("pid") or 0), i + 1), row)

                # 排除项也保留在结果里（状态 excluded），便于界面与 results/*.json 追溯；
                # 它们从未发过任何请求、也没有参与节流与统计的成功/失败。
                for k, c in enumerate(excluded_clubs, 1):
                    results.append(dict(c, status="excluded",
                                        message="已勾选「不打卡」"))
                    self._row(idx_by_pid.get(int(c.get("pid") or 0), k),
                              dict(c, status="excluded", message="已勾选「不打卡」"))

                data = {
                    "date": date.today().isoformat(),
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "uid": uid, "total": len(clubs), "active_total": len(active),
                    "summary": tally, "results": results,
                    "excluded_pids": sorted(excluded_ids),
                    "scope": TASK_SCOPE, "scope_title": SCOPE_TITLE,
                    "excluded_tasks": list(SCOPE_EXCLUDED),
                    "cache_hits": hits, "status_cache_used": bool(cache),
                }
                save_result(data)
                # 把「本次确认已打卡」的结论并回快照：done 当天不会倒退，
                # 下次运行（含强制重跑）依然能跳过这些项，且不会刷新 pending 的新鲜度。
                if self.cfg.get("use_status_cache", True):
                    updates = {str(r["pid"]): "done" for r in results
                               if r.get("status") in ("ok", "done")}
                    if updates:
                        merge_sign_status_cache(uid, updates)
                msg = (f"完成：新打卡 {tally['ok']} 个，今日已打过 {tally['done']} 个，"
                       f"跳过 {tally['skip']} 个（超时/状态异常），失败 {tally['fail']} 个"
                       + (f"，不打卡 {n_excluded} 个" if n_excluded else ""))
                if hits["done"] or hits["skip_query"]:
                    msg += (f"；其中 {hits['done']} 个已打卡直接跳过、"
                            f"{hits['skip_query']} 个免查询提交")
                if adaptive:
                    msg += f"；自适应节流：加速 {accelerated_n} 次、异常退避 {backoffs} 次"
                self.log(msg)
                return {"ok": True, "data": data, "message": msg}
            except InterruptedError:
                self.log("任务被用户中止", "WARN")
                return {"ok": False, "aborted": True, "message": "任务已中止"}
            except Exception as e:
                self.log(f"运行异常：{type(e).__name__}: {e}", "ERROR")
                return {"ok": False, "message": f"运行异常：{type(e).__name__}: {e}"}
            # 不关闭 ctx：供启动预查 → 一键打卡、以及后续任务复用同一个浏览器实例


def main() -> int:
    ap = argparse.ArgumentParser(
        description="虎牙每日打卡（命令行模式）｜仅执行免费的「每日打卡领福利」，不送礼、不开通超粉")
    ap.add_argument("--once", action="store_true", help="执行一次打卡后退出（供计划任务调用）")
    ap.add_argument("--list", action="store_true", help="只列出粉丝团清单，不打卡")
    ap.add_argument("--diagnose", action="store_true", help="输出环境诊断信息")
    ap.add_argument("--login", action="store_true", help="打开浏览器用官方页面登录（支持账号密码/短信）")
    ap.add_argument("--headless", action="store_true", help="后台无窗口运行")
    ap.add_argument("--force", action="store_true", help="忽略「今日已完成」跳过逻辑")
    args = ap.parse_args()

    cfg = load_config()
    runner = HuyaCheckin(cfg, on_log=print)
    print(f"任务范围：{SCOPE_TITLE}（不执行 {' / '.join(SCOPE_EXCLUDED)}）")

    if args.diagnose:
        import pprint
        pprint.pp(runner.diagnose())
        return 0
    if args.login:
        r = runner.login_in_browser()
    elif args.list:
        r = runner.run("list", headless=args.headless)
    else:
        r = runner.run("checkin", force=args.force, headless=args.headless or args.once)

    print("\n" + str(r.get("message", "")))
    for c in r.get("data", {}).get("clubs", []):
        print(f"  - {c.get('nick') or c.get('badge')} (pid={c['pid']}, Lv.{c.get('level', 0)})")
    for row in r.get("data", {}).get("results", []):
        print(f"  [{STATUS_LABEL.get(row['status'], row['status'])}] "
              f"{row.get('nick') or row.get('badge')} {row.get('message', '')}")
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
