async (opts) => {
  // 只在虎牙直播间页面自身的上下文里运行，调用页面已加载好的 WUP 能力。
  // 等价于手动点击「每日打卡领福利」按钮：不构造 HTTP 请求、不伪造签名、不读取或导出 Cookie。
  //
  // 重要：TTP.ready 回调参数 t.userId 是一个 UserId 结构对象，不是数字：
  //   { lUid, sGuid, sToken, sHuYaUA, sCookie, iTokenType, sDeviceInfo, sQIMEI }
  // 登录 uid = t.userId.lUid；Req 的 tId / tUserId 字段要传整个 UserId 对象。
  const o = opts || {};
  const action = o.action || 'probe';

  // ===================== 任务范围硬护栏 =====================
  // 本工具唯一执行的任务是「每日打卡领福利」——免费签到，额外亲密度 +5。
  // 下面三个 WUP 方法就是这项任务的全部动作，除此之外一律拒绝：
  //   liveui/queryBadgeInfoList  读取名下粉丝团（粉丝勋章）清单
  //   wupui/getFansSign          查询当天是否已经打卡
  //   wupui/setFansSign          对未打卡的提交打卡
  //
  // 明确不执行（这些是要花钱 / 要送礼的，且本工具没有任何调用入口）：
  //   · 每周首送加成（送礼物）
  //   · 成为超粉 / 开通超粉（付费开通）
  //   · 任何礼物、支付、下单、开通、续费类方法
  // 白名单在 sendWup2 之前校验，越权方法连网络请求都不会发出去。
  // =========================================================
  const SCOPE_ID = 'daily_checkin_only';
  const SCOPE_NAME = '每日打卡领福利（免费签到）';
  const SCOPE_EXCLUDED = ['每周首送加成（需送礼）', '成为超粉（付费开通）'];
  const ALLOWED_WUP = Object.freeze({
    'liveui:queryBadgeInfoList': true,
    'wupui:getFansSign': true,
    'wupui:setFansSign': true
  });

  const withTimeout = (p, ms, label) =>
    new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(label + ' 超时')), ms);
      p.then(
        (v) => { clearTimeout(timer); resolve(v); },
        (e) => { clearTimeout(timer); reject(e); }
      );
    });

  const wupCall = (module, method, buildReq, timeout = 12000) =>
    new Promise((resolve, reject) => {
      let done = false;
      let timer = null;
      const finish = (fn, v) => {
        if (done) return;
        done = true;
        if (timer) clearTimeout(timer);
        fn(v);
      };
      timer = setTimeout(() => finish(reject, new Error(method + ' 超时')), timeout);
      // 【护栏】非白名单方法在发送前直接拒绝，绝不调用 t.sendWup2
      if (!Object.prototype.hasOwnProperty.call(ALLOWED_WUP, module + ':' + method)) {
        return finish(reject, new Error(
          '方法 ' + module + '/' + method + ' 不在任务白名单内，已拒绝（本工具只做' + SCOPE_NAME + '）'));
      }
      try {
        const TTP = window.TTP;
        if (!TTP || typeof TTP.ready !== 'function') {
          return finish(reject, new Error('TTP 未就绪（当前不是虎牙直播间页面）'));
        }
        TTP.ready((t) => {
          try {
            const req = buildReq(t);
            t.sendWup2(module, method, req, (rsp) => {
              if (!rsp) return finish(reject, new Error('接口无响应'));
              if ('iCode' in rsp && rsp.iCode !== 0) {
                return finish(reject, new Error(rsp.sMsg || ('iCode ' + rsp.iCode)));
              }
              finish(resolve, rsp);
            });
          } catch (e) {
            finish(reject, e);
          }
        });
      } catch (e) {
        finish(reject, e);
      }
    });

  const uidOf = (t) => {
    const raw = t && t.userId;
    if (typeof raw === 'number') return raw;
    if (typeof raw === 'string') return Number(raw) || 0;
    if (raw && typeof raw === 'object') return Number(raw.lUid || raw.uid || 0) || 0;
    return 0;
  };

  // 返回 UserId 结构对象（TAF 结构体要求），顺带校验确实已登录
  const requireUserId = (t) => {
    if (uidOf(t) <= 0) throw new Error('未检测到登录账号（userId.lUid = 0），请重新扫码登录');
    return t.userId;
  };

  const struct = (t, name) => {
    const S = t && t.taf && t.taf.HUYA && t.taf.HUYA[name];
    if (!S) throw new Error('页面缺少结构体 HUYA.' + name + '（虎牙页面结构可能已更新）');
    return S;
  };

  const scopeInfo = () => ({
    id: SCOPE_ID,
    name: SCOPE_NAME,
    allowed: Object.keys(ALLOWED_WUP),
    excluded: SCOPE_EXCLUDED,
    paidActions: false
  });

  const snapshot = (t) => {
    const H = (t && t.taf && t.taf.HUYA) || {};
    return {
      ok: true,
      uid: uidOf(t),
      hasTaf: !!(t && t.taf && t.taf.HUYA),
      hasSendWup2: typeof (t && t.sendWup2) === 'function',
      structs: {
        BadgeInfoListReq: typeof H.BadgeInfoListReq,
        GetFansSignReq: typeof H.GetFansSignReq,
        FansSignReq: typeof H.FansSignReq
      },
      scope: scopeInfo(),
      url: location.href
    };
  };

  const ready = () =>
    withTimeout(
      new Promise((resolve, reject) => {
        const TTP = window.TTP;
        if (!TTP || typeof TTP.ready !== 'function') {
          return reject(new Error('TTP 未就绪（当前不是虎牙直播间页面）'));
        }
        TTP.ready((t) => resolve(t));
      }),
      12000,
      'TTP 初始化'
    );

  // 名下全部粉丝团（粉丝勋章）：lBadgeId 就是打卡要用的 pid
  const myFansClubs = () =>
    wupCall(
      'liveui',
      'queryBadgeInfoList',
      (t) => {
        const Req = struct(t, 'BadgeInfoListReq');
        const req = new Req();
        req.tUserId = requireUserId(t);
        return req;
      },
      15000
    ).then((rsp) => {
      const v = rsp.vBadgeInfo;
      const arr = v && Array.isArray(v.value) ? v.value : [];
      return arr
        .map((b) => ({
          pid: Number(b.lBadgeId) || 0,
          badge: String(b.sBadgeName || ''),
          nick: String(b.sPresenterNickName || ''),
          level: Number(b.iBadgeLevel) || 0,
          rank: Number(b.iRank) || 0
        }))
        .filter((b) => b.pid > 0);
    });

  // getFansSign 的状态解码（iPos / lSignInFlag 位图），两处共用避免逻辑漂移：
  //   done    今天已经打过卡
  //   pending 今天还没打卡
  //   unknown 返回空 / 结构异常，无法判断
  const decodeSign = (state) => {
    const sign = state && state.tSign;
    if (!sign) return 'unknown';
    const pos = Number(sign.iPos) || 0;
    const flag = Number(sign.lSignInFlag) || 0;
    if (pos > 0 && ((1 << (pos - 1)) & flag)) return 'done';
    return 'pending';
  };

  // 只读批量预查：有限并发地调 getFansSign，绝不调用 setFansSign。
  // concurrency 限制同一批内最多同时几个请求；pauseMs 是每个 worker 相邻两次
  // 请求之间的间隔，两者一起避免短时间打满只读接口。deadline 到期后剩下的
  // 记 unknown，这些粉丝团在打卡时会退回完整流程重新查一次。
  // 并发只用于「只读查询」；提交打卡始终是串行的，绝不并发写。
  const scanStatus = async (pids, timeout, pauseMs, deadlineMs, concurrency) => {
    const out = {};
    const deadline = Date.now() + Math.max(1000, deadlineMs || 40000);
    const limit = Math.max(1, Math.min(8, Number(concurrency) || 1));
    const buildReq = (pid) => (t) => {
      const Req = struct(t, 'GetFansSignReq');
      const req = new Req();
      req.tId = requireUserId(t);
      req.lPid = pid;
      return req;
    };
    let cursor = 0;
    const worker = async () => {
      while (true) {
        const i = cursor++;
        if (i >= pids.length) break;
        const pid = pids[i];
        if (Date.now() >= deadline) {
          out[pid] = 'unknown';
          continue;
        }
        try {
          const state = await wupCall('wupui', 'getFansSign', buildReq(pid), timeout);
          out[pid] = decodeSign(state);
        } catch (e) {
          out[pid] = 'unknown';
        }
        if (pauseMs > 0 && i + limit < pids.length) {
          await new Promise((r) => setTimeout(r, pauseMs));
        }
      }
    };
    const workers = [];
    for (let i = 0; i < Math.min(limit, pids.length); i++) workers.push(worker());
    await Promise.all(workers);
    return out;
  };

  // 只做「每日打卡领福利」：先读当天状态，未打卡才提交。
  // FansSignReq 只设置 tId 与 lPid 两个字段，不含任何礼物 / 数量 / 金额 / 开通字段。
  //
  // skipQuery：外层在登录/启动时已预查过「今天未打卡」且缓存仍新鲜，
  // 此时不再重复发 getFansSign，直接提交，省掉一次网络往返。
  //
  // 返回 { status, message }：
  //   ok    本次提交成功
  //   done  今天已经打过卡
  //   skip  查询/提交超时、返回空、返回了无法识别的状态 —— 直接跳过，继续下一个
  //
  // 重要：部分粉丝团（尤其是今天已经打过卡的）会出现接口超时或返回异常状态。
  // 超时可能发生在「服务端其实已经写入」之后，重试等于重复提交，所以这里
  // 一律不重试，只记下原因，由外层继续遍历下一个粉丝团。
  const checkInOne = async (pid, timeout, skipQuery) => {
    let phase = 'getFansSign';
    try {
      if (!skipQuery) {
        const state = await wupCall('wupui', 'getFansSign', (t) => {
          const Req = struct(t, 'GetFansSignReq');
          const req = new Req();
          req.tId = requireUserId(t);
          req.lPid = pid;
          return req;
        }, timeout);
        const known = decodeSign(state);
        if (known === 'unknown') return { status: 'skip', message: '状态返回空，已跳过' };
        if (known === 'done') return { status: 'done', message: '' };
      }
      phase = 'setFansSign';
      await wupCall('wupui', 'setFansSign', (t) => {
        const Req = struct(t, 'FansSignReq');
        const req = new Req();
        req.tId = requireUserId(t);
        req.lPid = pid;
        return req;
      }, timeout);
      return { status: 'ok', message: '' };
    } catch (e) {
      const reason = e && e.message ? String(e.message) : String(e);
      const prefix = phase === 'setFansSign'
        ? '提交超时/异常（可能已打卡，不重试）：'
        : '状态查询超时/异常（已跳过）：';
      return { status: 'skip', message: prefix + reason, phase, no_retry: true };
    }
  };

  try {
    if (action === 'probe' || action === 'diagnose') {
      const t = await ready();
      const s = snapshot(t);
      if (action === 'diagnose') {
        s.hasTTP = !!window.TTP;
        s.structsAll = Object.keys((t && t.taf && t.taf.HUYA) || {}).length;
      }
      return s;
    }

    if (action === 'scope') {
      // 护栏自检：尝试调用「送礼 / 开通」类方法名，必须在 sendWup2 之前被白名单拦下。
      // 这些方法名只是字符串，用于验证拦截器，不会发出任何网络请求。
      const probes = [];
      for (const [mod, meth] of [['wupui', 'sendGift'], ['wupui', 'openSuperFans']]) {
        try {
          await wupCall(mod, meth, () => ({}));
          probes.push({ method: meth, blocked: false });
        } catch (e) {
          probes.push({ method: meth, blocked: true });
        }
      }
      return { ok: true, scope: scopeInfo(), probes };
    }

    if (action === 'uid') {
      const t = await ready();
      return { ok: true, uid: uidOf(t) };
    }

    if (action === 'list') {
      const t = await ready();
      const clubs = await myFansClubs();
      return { ok: true, uid: uidOf(t), total: clubs.length, clubs, scope: scopeInfo() };
    }

    if (action === 'scanStatus') {
      // 硬性只读：这一支只可能走 wupui/getFansSign，没有任何提交 / 送礼 / 开通入口
      const pids = (Array.isArray(o.pids) ? o.pids : [])
        .map((n) => Number(n)).filter((n) => n > 0);
      if (!pids.length) return { ok: true, status: {}, scanned: 0, read_only: true };
      const st = await scanStatus(
        pids,
        Number(o.timeout) || 3000,
        Math.max(0, Number(o.pauseMs) || 0),
        Number(o.batchDeadlineMs) || 40000,
        Number(o.concurrency) || 1
      );
      return {
        ok: true, status: st, scanned: pids.length,
        read_only: true, scope: SCOPE_ID
      };
    }

    if (action === 'peekOne') {
      // 只读：查询当天打卡状态，不提交，用于验证接口连通性
      const pid = Number(o.pid);
      if (!pid) return { ok: false, message: 'pid 无效' };
      const state = await wupCall('wupui', 'getFansSign', (t) => {
        const Req = struct(t, 'GetFansSignReq');
        const req = new Req();
        req.tId = requireUserId(t);
        req.lPid = pid;
        return req;
      });
      const sign = state && state.tSign;
      return {
        ok: true,
        sign: sign ? { iPos: Number(sign.iPos) || 0, lSignInFlag: Number(sign.lSignInFlag) || 0 } : null
      };
    }

    if (action === 'checkOne') {
      const pid = Number(o.pid);
      if (!pid) return { ok: false, status: 'skip', message: 'pid 无效，已跳过', no_retry: true };
      const r = await checkInOne(pid, Number(o.timeout) || 10000, !!o.skipQuery);
      return {
        ok: true, status: r.status, message: r.message || '',
        skip_query: !!o.skipQuery,
        no_retry: r.status === 'skip', scope: SCOPE_ID
      };
    }

    return { ok: false, message: '未知 action: ' + action };
  } catch (e) {
    return { ok: false, status: 'fail', message: e && e.message ? String(e.message) : String(e) };
  }
}
