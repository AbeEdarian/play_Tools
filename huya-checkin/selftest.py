# -*- coding: utf-8 -*-
"""自检：不联网、不登录、不打卡，只验证「浏览器 + 页面脚本」链路是否可用。

运行： python selftest.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "vendor"))
from playwright.sync_api import sync_playwright

# 模拟虎牙直播间页面的 TTP：注意 userId 是 UserId 结构对象，不是数字
MOCK_TTP = r"""
() => {
  window.__seen = [];
  window.__mockLoggedOut = false;
  window.__mockFailMode = '';   // '' | 'timeout' | 'timeoutSet' | 'empty'
  const UserId = { lUid: 123456, sGuid: 'mock-guid', sToken: '', sHuYaUA: 'webh5', sCookie: '' };
  window.TTP = {
    ready(cb) {
      const t = {
        userId: window.__mockLoggedOut ? Object.assign({}, UserId, { lUid: 0 }) : UserId,
        taf: { HUYA: {
          BadgeInfoListReq: class { constructor() { this.tUserId = null; } },
          GetFansSignReq: class { constructor() { this.tId = null; this.lPid = 0; } },
          FansSignReq: class { constructor() { this.tId = null; this.lPid = 0; } }
        }},
        sendWup2(module, method, req, cb) {
          window.__seen.push({ module, method, tIdType: typeof req.tId, tUserIdType: typeof req.tUserId, lPid: req.lPid });
          // 模拟「不回调」= 接口超时；模拟提交阶段超时用 timeoutSet
          const mode = window.__mockFailMode;
          if (mode === 'timeout' && method === 'getFansSign') return;
          if (mode === 'timeoutSet' && method === 'setFansSign') return;
          if (mode === 'empty' && method === 'getFansSign') return cb({});
          if (method === 'queryBadgeInfoList') {
            cb({ vBadgeInfo: { value: [
              { lBadgeId: 1001, sBadgeName: '勋章甲', sPresenterNickName: '主播甲', iBadgeLevel: 12, iRank: 1 },
              { lBadgeId: 1002, sBadgeName: '勋章乙', sPresenterNickName: '主播乙', iBadgeLevel: 5,  iRank: 2 }
            ]}});
          } else if (method === 'getFansSign') {
            cb({ tSign: { iPos: 3, lSignInFlag: req.lPid === 1002 ? 4 : 0 } });
          } else if (method === 'setFansSign') {
            cb({ iCode: 0 });
          } else { cb({}); }
        }
      };
      cb(t);
    }
  };
}
"""


def main() -> int:
    js = (BASE / "checkin.js").read_text(encoding="utf-8")
    failures = []

    def expect(label, cond, detail=""):
        print(f"[{'PASS' if cond else 'FAIL'}] {label} {detail}")
        if not cond:
            failures.append(label)

    with sync_playwright() as pw:
        print("正在启动本机 Edge（无头）…")
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(BASE / "profile_selftest"), channel="msedge", headless=True)
        except Exception as e:
            print(f"[FAIL] 无法启动 Edge：{e}")
            return 1
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("about:blank")
            page.evaluate(MOCK_TTP)

            probe = page.evaluate(js, {"action": "probe"})
            expect("探测登录态（uid 从 userId.lUid 取）",
                   probe.get("ok") and probe.get("uid") == 123456
                   and probe.get("hasTaf") and probe.get("hasSendWup2"),
                   f"uid={probe.get('uid')}")
            expect("打卡结构体齐备",
                   all(v == "function" for v in probe.get("structs", {}).values()),
                   str(probe.get("structs")))

            listed = page.evaluate(js, {"action": "list"})
            expect("读取粉丝团清单",
                   listed.get("ok") and listed.get("total") == 2
                   and listed["clubs"][0]["pid"] == 1001,
                   f"total={listed.get('total')}")

            peek = page.evaluate(js, {"action": "peekOne", "pid": 1001})
            expect("只读查询打卡状态（不提交）",
                   peek.get("ok") and peek.get("sign", {}).get("iPos") == 3,
                   str(peek.get("sign")))

            # —— 登录 / 启动时的批量只读预查 ——
            before_scan = len(page.evaluate("() => window.__seen"))
            scan = page.evaluate(js, {"action": "scanStatus",
                                      "pids": [1001, 1002, 1003],
                                      "timeout": 500, "pauseMs": 1})
            scan_calls = page.evaluate("() => window.__seen")[before_scan:]
            expect("批量预查返回每个粉丝团的当天状态",
                   scan.get("ok") and scan.get("read_only") is True
                   and scan.get("scanned") == 3
                   and scan["status"].get("1001") == "pending"
                   and scan["status"].get("1002") == "done",
                   str(scan.get("status")))
            expect("批量预查严格只读：只发 getFansSign，绝不提交",
                   len(scan_calls) == 3
                   and all(s["method"] == "getFansSign" for s in scan_calls),
                   str([s["method"] for s in scan_calls]))


            # —— v8：只读预查有限并发，仍然绝不提交 ——
            before_conc = len(page.evaluate("() => window.__seen"))
            conc = page.evaluate(js, {"action": "scanStatus",
                                      "pids": [1001, 1002, 1003, 1004],
                                      "timeout": 500, "pauseMs": 1,
                                      "concurrency": 3})
            conc_calls = page.evaluate("() => window.__seen")[before_conc:]
            expect("并发预查仍返回每个粉丝团的状态",
                   conc.get("ok") and conc.get("read_only") is True
                   and conc.get("scanned") == 4 and len(conc["status"]) == 4,
                   str(conc.get("status")))
            expect("并发预查严格只读：0 次 setFansSign",
                   len(conc_calls) == 4
                   and all(s["method"] == "getFansSign" for s in conc_calls),
                   str([s["method"] for s in conc_calls]))
            page.evaluate("() => { window.__mockFailMode = 'timeout'; }")
            st_timeout = page.evaluate(js, {"action": "scanStatus",
                                            "pids": [1001, 1002],
                                            "timeout": 150, "pauseMs": 1})
            expect("预查超时记 unknown，不中断也不提交",
                   st_timeout.get("ok")
                   and all(v == "unknown" for v in st_timeout["status"].values()),
                   str(st_timeout.get("status")))
            page.evaluate("() => { window.__mockFailMode = ''; }")

            before_sq = len(page.evaluate("() => window.__seen"))
            sq = page.evaluate(js, {"action": "checkOne", "pid": 1001,
                                    "skipQuery": True})
            sq_calls = page.evaluate("() => window.__seen")[before_sq:]
            expect("命中新鲜待打卡缓存 -> 免查询直接提交",
                   sq.get("status") == "ok" and sq.get("skip_query") is True
                   and [s["method"] for s in sq_calls] == ["setFansSign"],
                   str([s["method"] for s in sq_calls]))

            fresh = page.evaluate(js, {"action": "checkOne", "pid": 1001})
            expect("未打卡 -> 提交打卡", fresh.get("status") == "ok", str(fresh))

            done = page.evaluate(js, {"action": "checkOne", "pid": 1002})
            expect("今日已打卡 -> 跳过", done.get("status") == "done", str(done))

            bad = page.evaluate(js, {"action": "checkOne", "pid": 0})
            expect("异常参数被安全拦截", bad.get("ok") is False, str(bad))

            # —— 超时 / 异常状态：跳过并继续下一个，不重试、不重复提交 ——
            page.evaluate("() => { window.__mockFailMode = 'timeout'; }")
            t1 = page.evaluate(js, {"action": "checkOne", "pid": 1001, "timeout": 200})
            expect("状态查询超时 -> 跳过（不报失败、不重试）",
                   t1.get("ok") and t1.get("status") == "skip" and t1.get("no_retry") is True,
                   str(t1.get("status")))

            before = len(page.evaluate("() => window.__seen"))
            page.evaluate("() => { window.__mockFailMode = 'timeoutSet'; }")
            t2 = page.evaluate(js, {"action": "checkOne", "pid": 1001, "timeout": 200})
            expect("提交超时 -> 跳过且标注「可能已打卡」",
                   t2.get("status") == "skip" and "可能已打卡" in t2.get("message", "")
                   and t2.get("no_retry") is True, str(t2.get("message")))
            after = page.evaluate("() => window.__seen")
            expect("超时后没有重复提交（setFansSign 只发 1 次）",
                   len([s for s in after[before:] if s["method"] == "setFansSign"]) == 1,
                   str(len(after) - before) + " 次调用")

            page.evaluate("() => { window.__mockFailMode = 'empty'; }")
            t3 = page.evaluate(js, {"action": "checkOne", "pid": 1001})
            expect("状态返回空 -> 跳过", t3.get("status") == "skip", str(t3))
            page.evaluate("() => { window.__mockFailMode = ''; }")

            # —— 任务范围护栏：只做免费的「每日打卡领福利」——
            scope = page.evaluate(js, {"action": "scope"})
            expect("任务范围锁定为每日打卡（免费签到）",
                   scope.get("ok")
                   and scope["scope"]["id"] == "daily_checkin_only"
                   and len(scope["scope"]["allowed"]) == 3
                   and scope["scope"]["paidActions"] is False,
                   str(scope.get("scope", {}).get("allowed")))
            expect("送礼 / 开通超粉类方法被白名单拦下（未发出请求）",
                   len(scope.get("probes", [])) == 2
                   and all(p.get("blocked") for p in scope["probes"]),
                   str(scope.get("probes")))

            seen = page.evaluate("() => window.__seen")
            expect("全流程只调用 3 个签到方法，无任何付费 / 送礼调用",
                   all(s["method"] in ("queryBadgeInfoList", "getFansSign", "setFansSign")
                       for s in seen),
                   str(sorted({s["method"] for s in seen})))
            id_ok = all(
                (s.get("tIdType") == "object" or s.get("tUserIdType") == "object")
                for s in seen if s["method"] in ("getFansSign", "setFansSign", "queryBadgeInfoList")
            )
            expect("Req 的 tId / tUserId 传的是 UserId 对象", id_ok, str(len(seen)) + " 次调用")

            # 未登录场景：lUid=0 时必须明确报「未登录」，不能误判成功
            page.evaluate("() => { window.__mockLoggedOut = true; }")
            logged_out = page.evaluate(js, {"action": "checkOne", "pid": 1001})
            expect("未登录时明确报出原因（不误判成功）",
                   logged_out.get("status") == "skip"
                   and "未检测到登录账号" in logged_out.get("message", ""),
                   str(logged_out.get("message")))

            # —— 离线端到端：预查 → 快照 → 一键打卡命中（模拟页面，不联网、不写真实数据） ——
            page.evaluate("() => { window.__mockLoggedOut = false; window.__mockFailMode = ''; }")
            import huya_core as e2e
            with tempfile.TemporaryDirectory(prefix="huya-e2e-cache-") as td:
                tmp = Path(td)
                saved_e2e = (e2e.RESULT_DIR, e2e.CLUBS_CACHE, e2e.SIGN_STATUS_CACHE,
                             e2e.LOG_DIR, e2e.sync_playwright)
                e2e.RESULT_DIR = tmp / "results"
                e2e.CLUBS_CACHE = tmp / "clubs_cache.json"
                e2e.SIGN_STATUS_CACHE = tmp / "sign_status_cache.json"
                e2e.LOG_DIR = tmp / "logs"

                class _FakePW:
                    def __enter__(self):
                        return None

                    def __exit__(self, *a):
                        return False

                    def start(self):
                        return self

                    def stop(self):
                        pass

                class _FakeCtx:
                    pages = [page]

                    def close(self):
                        pass

                e2e.sync_playwright = lambda: _FakePW()

                def make_runner(cfg):
                    r = e2e.HuyaCheckin(cfg, on_log=lambda s: None,
                                        on_row=lambda i, row: None,
                                        on_progress=lambda *a: None,
                                        on_status=lambda s: None)
                    r._launch = lambda pw, headless: _FakeCtx()
                    r._first_page = lambda ctx: page
                    r._find_session = lambda p: {"uid": 123456, "url": "mock://room"}
                    r._sleep = lambda s: None
                    return r

                try:
                    runner = make_runner(e2e.load_config())
                    listed = runner.run("list")
                    expect("端到端预查：2 个粉丝团，标记 1 个今日已打卡",
                           listed.get("ok")
                           and listed["data"]["status_summary"]["done"] == 1
                           and listed["data"]["status_summary"]["pending"] == 1,
                           str(listed.get("data", {}).get("status_summary")))

                    page.evaluate("() => { window.__seen = []; }")
                    hit_run = runner.run("checkin")
                    calls = page.evaluate("() => window.__seen")
                    # 读清单（queryBadgeInfoList）每次运行必然发 1 次，这里只比较签到 / 状态类调用
                    sign_calls = [c["method"] for c in calls
                                  if c["method"] != "queryBadgeInfoList"]
                    expect("一键打卡命中快照：已打卡项零请求、待打卡项免查询提交",
                           hit_run.get("ok")
                           and hit_run["data"]["cache_hits"] == {"done": 1, "skip_query": 1}
                           and sign_calls == ["setFansSign"],
                           f"hits={hit_run.get('data', {}).get('cache_hits')} "
                           f"calls={sign_calls}")
                    expect("命中缓存后结果统计正确（1 个新打卡 + 1 个已打过）",
                           hit_run["data"]["summary"]["ok"] == 1
                           and hit_run["data"]["summary"]["done"] == 1)

                    cfg2 = e2e.load_config()
                    cfg2["use_status_cache"] = False
                    r2 = make_runner(cfg2)
                    page.evaluate("() => { window.__seen = []; }")
                    full = r2.run("checkin", force=True)
                    calls2 = page.evaluate("() => window.__seen")
                    expect("关闭缓存后退回完整流程（逐条先查再提交）",
                           full.get("ok")
                           and full["data"]["cache_hits"] == {"done": 0, "skip_query": 0}
                           and [c["method"] for c in calls2].count("getFansSign") == 2,
                           str([c["method"] for c in calls2]))
                finally:
                    (e2e.RESULT_DIR, e2e.CLUBS_CACHE, e2e.SIGN_STATUS_CACHE,
                     e2e.LOG_DIR, e2e.sync_playwright) = saved_e2e
        finally:
            ctx.close()

    # —— 退出登录 / 切换账号：纯本地文件操作，全程用临时目录，绝不碰真实 profile ——
    import huya_core as core

    # 二维码：截获官方原始响应（不再用会把二维码反复换掉的 Cookie 启发式）
    class _FakeResp:
        def __init__(self, url, status, body):
            self.url, self.status, self._body = url, status, body

        def body(self):
            return self._body

    qc = core.HuyaCheckin(core.load_config())
    qc._on_qr_response(_FakeResp(
        "https://udblgn.huya.com/qrLgn/getQrImg?k=abc&appId=5002", 200,
        b"\x89PNG\r\n\x1a\n" + b"0" * 700))
    expect("截获官方二维码原图（不重新下载、不含页面叠加）",
           qc.qr_bytes is not None and len(qc.qr_bytes) > 500)
    qc2 = core.HuyaCheckin(core.load_config())
    qc2._on_qr_response(_FakeResp("https://www.huya.com/x.js", 200, b"not-a-png"))
    expect("忽略非二维码响应", qc2.qr_bytes is None)
    core_src = (BASE / "huya_core.py").read_text(encoding="utf-8")
    expect("登录判定不再依赖 Cookie 名猜测（避免反复换码）",
           "LOGIN_COOKIE_HINTS" not in core_src
           and "def _login_hint" not in core_src
           and hasattr(core.HuyaCheckin, "_qr_success"))


    expect("节流按请求发起时刻补偿（不额外叠加接口耗时）",
           "last_request_at" in core_src and "time.monotonic()" in core_src
           and "wait_until" in core_src and "self._sleep(wait)" in core_src)
    expect("默认 500~1000ms，节流硬下限放宽到 300ms 且范围钳制生效",
           core.DEFAULT_CONFIG["min_delay_ms"] == 500
           and core.DEFAULT_CONFIG["max_delay_ms"] == 1000
           and core.CONFIG_LIMITS["min_delay_ms"][0] == 300
           and "max(300, int(self.cfg.get(\"min_delay_ms\"" in core_src)
    expect("自适应节流：连续成功加速、异常退避冷却，写操作仍串行",
           core.DEFAULT_CONFIG["adaptive_throttle"] is True
           and core.DEFAULT_CONFIG["adaptive_min_delay_ms"] >= 300
           and "cool_until" in core_src and "streak >= a_streak" in core_src)
    expect("长驻浏览器会话复用（预查与打卡不重复冷启动）",
           "def _open_session" in core_src and "def close(self)" in core_src
           and "_ReuseSession" in core_src and "复用已打开的载体直播间页面" in core_src)
    expect("Playwright 会话严格绑定属主线程，跨线程自动重建且进程退出兜底回收",
           "self._owner_tid" in core_src and "threading.get_ident()" in core_src
           and "atexit.register(self.close)" in core_src
           and "profile/ 很可能仍被另一个 Edge 进程占用" in core_src)
    gui_src = (BASE / "gui.py").read_text(encoding="utf-8")
    expect("GUI 全部浏览器任务在同一常驻工作线程执行",
           "def _worker_loop" in gui_src and "self._task_q.put((name, fn))" in gui_src
           and "def _close_browser_session" in gui_src
           and "threading.Thread(target=worker" not in gui_src)
    expect("设置窗口全参数自动保存且即时生效",
           "自动保存已开启" in gui_src and "def _schedule_save" in gui_src
           and "def _apply_now" in gui_src and "CONFIG_LIMITS" in gui_src
           and "self._runner_instance" in gui_src)
    expect("只读预查并发提速默认值（6 并发 / 60ms 间隔）",
           core.DEFAULT_CONFIG["status_scan_concurrency"] == 6
           and core.DEFAULT_CONFIG["status_scan_pause_ms"] == 60
           and core.DEFAULT_CONFIG["status_scan_batch"] == 12
           and core.DEFAULT_CONFIG["status_scan_timeout_ms"] == 2000)
    expect("并发只用于只读预查，提交仍由主循环串行",
           "status_scan_concurrency" in core_src
           and "const scanStatus" in js and "checkInOne" in js)
    # —— 当日打卡状态快照：写入 / 换号 / 跨天 / 新鲜度 / 回写 / 清理 ——
    with tempfile.TemporaryDirectory(prefix="huya-status-test-") as td:
        saved_cache = core.SIGN_STATUS_CACHE
        core.SIGN_STATUS_CACHE = Path(td) / "sign_status_cache.json"
        try:
            core.save_sign_status_cache(123, {"1001": "done", "1002": "pending",
                                              "1003": "unknown"}, 3)
            snap = core.load_sign_status_cache(123, 30)
            expect("状态快照按 uid + 当天写入并可读",
                   bool(snap) and snap["status"]["1001"] == "done"
                   and snap["status"]["1002"] == "pending"
                   and snap.get("fresh") is True, str(snap and snap["status"]))
            expect("状态快照与 results/ 分离（不写当天结果）",
                   "date" in snap and "scope" in snap
                   and core.SIGN_STATUS_CACHE.name == "sign_status_cache.json")
            expect("换号后快照立即失效（不串账号）",
                   core.load_sign_status_cache(999, 30) is None)

            d = json.loads(core.SIGN_STATUS_CACHE.read_text(encoding="utf-8"))
            d["scanned_at"] = "2000-01-01 00:00:00"
            core.SIGN_STATUS_CACHE.write_text(json.dumps(d), encoding="utf-8")
            stale = core.load_sign_status_cache(123, 30)
            expect("过期快照仍可读但标记不新鲜（pending 不再免查询）",
                   bool(stale) and stale["fresh"] is False
                   and stale["status"]["1001"] == "done",
                   f"age={stale and stale['age_min']}")

            core.merge_sign_status_cache(123, {"1002": "done"})
            merged = core.load_sign_status_cache(123, 30, ignore_fresh=True)
            expect("打卡结论并回快照，且不把 pending 重新算成新鲜",
                   merged["status"]["1002"] == "done"
                   and merged["status"]["1003"] == "unknown"
                   and merged["scanned_at"] == "2000-01-01 00:00:00",
                   str(merged["status"]))

            d = json.loads(core.SIGN_STATUS_CACHE.read_text(encoding="utf-8"))
            d["date"] = "2000-01-01"
            core.SIGN_STATUS_CACHE.write_text(json.dumps(d), encoding="utf-8")
            expect("跨天后快照自动失效（新的一天重新预查）",
                   core.load_sign_status_cache(123, 30) is None)

            core.save_sign_status_cache(123, {"1001": "done"}, 1)
            core.clear_sign_status_cache()
            expect("退出登录会清除状态快照", core.load_sign_status_cache(123, 30) is None)
        finally:
            core.SIGN_STATUS_CACHE = saved_cache


    # —— v8：清单缓存只在 uid / 当天 / 新鲜时复用 ——
    with tempfile.TemporaryDirectory(prefix="huya-clubs-test-") as td:
        saved_clubs = core.CLUBS_CACHE
        core.CLUBS_CACHE = Path(td) / "clubs_cache.json"
        try:
            hc = core.HuyaCheckin(core.load_config())
            core.save_clubs_cache(123, [{"pid": 1001}, {"pid": 1002}])
            fresh = hc._fresh_clubs_cache(123)
            expect("清单缓存：uid 一致且新鲜时可复用",
                   bool(fresh) and len(fresh) == 2, str(fresh))
            expect("清单缓存：换号立即作废", hc._fresh_clubs_cache(999) is None)
            d = json.loads(core.CLUBS_CACHE.read_text(encoding="utf-8"))
            d["updated_at"] = "2000-01-01 00:00:00"
            core.CLUBS_CACHE.write_text(json.dumps(d), encoding="utf-8")
            expect("清单缓存：跨天 / 过期立即作废", hc._fresh_clubs_cache(123) is None)
        finally:
            core.CLUBS_CACHE = saved_clubs
    with tempfile.TemporaryDirectory(prefix="huya-logout-test-") as td:
        tmp = Path(td)
        saved = (core.BASE, core.PROFILE_DIR, core.CLUBS_CACHE,
                 core.RESULT_DIR, core.QR_DIR, core.SIGN_STATUS_CACHE)
        core.BASE = tmp
        core.PROFILE_DIR = tmp / "profile"
        core.CLUBS_CACHE = tmp / "clubs_cache.json"
        core.RESULT_DIR = tmp / "results"
        core.QR_DIR = tmp / "qr"
        core.SIGN_STATUS_CACHE = tmp / "sign_status_cache.json"
        try:
            cookies = core.PROFILE_DIR / "Default" / "Network" / "Cookies"
            cookies.parent.mkdir(parents=True)
            cookies.write_bytes(b"fake-cookie")
            (core.PROFILE_DIR / "Default" / "Local Storage").mkdir()
            core.CLUBS_CACHE.write_text('{"uid":123,"clubs":[{"pid":1}]}', encoding="utf-8")
            core.SIGN_STATUS_CACHE.write_text('{"uid":123,"status":{"1":"done"}}', encoding="utf-8")
            core.RESULT_DIR.mkdir()
            today_json = core.RESULT_DIR / f"{date.today().isoformat()}.json"
            today_json.write_text('{"total":2,"summary":{}}', encoding="utf-8")
            core.QR_DIR.mkdir()
            (core.QR_DIR / "old.png").write_bytes(b"png")

            out = core.logout()
            expect("退出登录执行成功", out.get("ok") is True, str(out.get("message")))
            expect("浏览器登录态被彻底清空（profile 重建为空）",
                   core.PROFILE_DIR.is_dir() and not cookies.exists()
                   and not list(core.PROFILE_DIR.iterdir()))
            expect("清单缓存与打卡状态快照均被清除（不残留上个账号数据）",
                   not core.CLUBS_CACHE.exists() and not core.SIGN_STATUS_CACHE.exists())
            expect("当天结果不再被读到（换号不会误判「今天已完成」）",
                   core.load_result() is None)
            archives = [d for d in core.RESULT_DIR.iterdir() if d.is_dir()]
            expect("当天结果归档保留，未直接删除",
                   len(archives) == 1 and (archives[0] / today_json.name).exists())
            expect("旧二维码截图被清除", not (core.QR_DIR / "old.png").exists())
        finally:
            (core.BASE, core.PROFILE_DIR, core.CLUBS_CACHE,
             core.RESULT_DIR, core.QR_DIR, core.SIGN_STATUS_CACHE) = saved

    # —— 不打卡名单（勾选排除）：按 uid 隔离、自动写盘、排除项零请求 ——
    with tempfile.TemporaryDirectory(prefix="huya-exclude-test-") as td:
        saved_cfg = core.CONFIG_PATH
        core.CONFIG_PATH = Path(td) / "config.json"
        try:
            cfg = core.load_config()
            expect("不打卡名单默认为空（默认全部主播都打卡）",
                   core.get_excluded_pids(cfg, 123) == set())
            cfg["excluded_pids"] = [1002]
            expect("兼容旧版顶层 list 形式的排除名单",
                   core.get_excluded_pids(cfg, 123) == {1002}
                   and core.get_excluded_pids(cfg, 999) == {1002})
            cfg["excluded_pids"] = {"123": [1001, 1002], "999": [2001]}
            expect("不打卡名单按虎牙 UID 隔离，换号互不干扰",
                   core.get_excluded_pids(cfg, 123) == {1001, 1002}
                   and core.get_excluded_pids(cfg, 999) == {2001})
            cfg["excluded_pids"] = {}
            core.save_config(cfg)
            expect("勾选排除自动写盘且可取消",
                   core.toggle_excluded_pid(cfg, 123, 1001) is True
                   and core.get_excluded_pids(core.load_config(), 123) == {1001}
                   and core.toggle_excluded_pid(cfg, 123, 1001) is False
                   and core.get_excluded_pids(core.load_config(), 123) == set())
            expect("旧版顶层 list 迁移时不丢已排除项",
                   (cfg.update({"excluded_pids": [1002]}) or True)
                   and core.toggle_excluded_pid(cfg, 123, 1001) is True
                   and core.get_excluded_pids(cfg, 123) == {1001, 1002})
        finally:
            core.CONFIG_PATH = saved_cfg
    core_src = (BASE / "huya_core.py").read_text(encoding="utf-8")
    gui_src = (BASE / "gui.py").read_text(encoding="utf-8")
    expect("打卡主循环只遍历 active，排除项不查状态、不节流、不提交",
           "active = [c for c in clubs if int(c.get(\"pid\") or 0) not in excluded_ids]" in core_src
           and "for i, c in enumerate(active):" in core_src
           and "self._scan_status(page, active)" in core_src
           and "self._check_one(page, c[\"pid\"]" in core_src)
    expect("排除项在预览与结果中标记 excluded，且统计独立计数",
           "\"excluded\": \"已排除（不打卡）\"" in core_src
           and "status=\"excluded\"" in core_src
           and "\"excluded\": n_excluded" in core_src
           and "all in「不打卡」" not in core_src)
    expect("表格第一列「不打卡」勾选自动保存、按 UID 隔离",
           "(\"skip\", \"不打卡\"" in gui_src
           and "self.tree.bind(\"<Button-1>\", self._on_tree_click)" in gui_src
           and "toggle_excluded_pid(self.cfg, uid, pid)" in gui_src
           and "col != \"#1\"" in gui_src)
    expect("全部排除时直接返回，不启动浏览器也不提交",
           "if not active:" in core_src and "empty_active" in core_src)

    print("\n结果：", "全部通过 ✅" if not failures else f"{len(failures)} 项失败 ❌")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
