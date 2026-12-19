# -*- coding: utf-8 -*-
"""用本机 Chrome（无头 + 虚拟麦克风）验证网页界面与实时变声。

用法：
    python tools/web_browser_check.py [base_url] [--chrome PATH] [--shots DIR]
前置：网页服务已启动；本机有 Chrome。
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import warnings

warnings.filterwarnings("ignore", category=DeprecationWarning)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pylibs"))

from websockets.sync.client import connect  # noqa: E402

args = [a for a in sys.argv[1:]]
BASE = "http://127.0.0.1:8000"
if args and not args[0].startswith("--"):
    BASE = args.pop(0).rstrip("/")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
SHOTS = os.path.join(tempfile.gettempdir(), "wb_webcheck_shots")
i = 0
while i < len(args):
    if args[i] == "--chrome" and i + 1 < len(args):
        CHROME = args[i + 1]
        i += 2
    elif args[i] == "--shots" and i + 1 < len(args):
        SHOTS = args[i + 1]
        i += 2
    else:
        i += 1
os.makedirs(SHOTS, exist_ok=True)
PORT = 9333
FAILED = []
ERRORS = []


def check(name, cond, extra=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + ((" | " + str(extra)) if extra != "" else ""))
    if not cond:
        FAILED.append(name)


class Tab:
    def __init__(self, ws_url):
        self.ws = connect(ws_url, max_size=None, open_timeout=15)
        self.nid = 0

    def call(self, method, params=None, timeout=40):
        self.nid += 1
        mid = self.nid
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise TimeoutError(method)
            msg = json.loads(self.ws.recv(timeout=left))
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("%s: %s" % (method, msg["error"]))
                return msg.get("result", {})
            self._event(msg)

    def _event(self, msg):
        m = msg.get("method")
        p = msg.get("params", {})
        if m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            txt = " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))
            ERRORS.append("console.%s: %s" % (p.get("type"), txt[:500]))
        elif m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            desc = (d.get("exception") or {}).get("description") or d.get("text")
            ERRORS.append("exception: " + str(desc)[:500])
        elif m == "Log.entryAdded" and p.get("entry", {}).get("level") == "error":
            e = p["entry"]
            txt = "%s %s" % (e.get("text", ""), e.get("url", ""))
            # 忽略浏览器自身的网络探测噪音（若有）
            ERRORS.append("log: " + txt[:500])

    def js(self, expr, timeout=40):
        r = self.call("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True,
            "userGesture": True,
        }, timeout=timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            desc = (d.get("exception") or {}).get("description") or d.get("text")
            raise RuntimeError("JS 异常: %s\n表达式: %s" % (desc, expr[:200]))
        return r.get("result", {}).get("value")

    def shot(self, name, full=True):
        params = {"format": "png", "fromSurface": True}
        if full:
            m = self.call("Page.getLayoutMetrics")
            cs = m.get("cssContentSize") or m.get("contentSize")
            params["clip"] = {"x": 0, "y": 0, "width": cs["width"], "height": min(cs["height"], 3600), "scale": 1}
            params["captureBeyondViewport"] = True
        r = self.call("Page.captureScreenshot", params, timeout=60)
        path = os.path.join(SHOTS, name)
        with open(path, "wb") as fp:
            fp.write(base64.b64decode(r["data"]))
        print("  截图:", path)
        return path


def wait_js(tab, expr, timeout=30, desc=""):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        last = tab.js(expr)
        if last:
            return last
        time.sleep(0.25)
    raise TimeoutError("等待条件超时: " + (desc or expr[:120]))


CONVERT_DONE = r"""
(() => {
  const c = document.querySelector('#resultContent');
  const s = document.querySelector('#execStatus');
  const out = document.querySelector('#heroOut');
  return !!(c && !c.classList.contains('hidden') && !c.classList.contains('is-loading')
    && s && s.classList.contains('is-ok') && out && out.textContent.trim().length > 0);
})()
"""


def main():
    # 关闭可能残留的检查用 Chrome
    profile = os.path.join(tempfile.gettempdir(), "wb_webcheck_chrome")
    flags = [
        CHROME, "--headless=new", "--remote-debugging-port=%d" % PORT,
        "--remote-allow-origins=*", "--user-data-dir=" + profile,
        "--window-size=1440,1000", "--no-first-run", "--no-default-browser-check",
        "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
        "--autoplay-policy=no-user-gesture-required", "about:blank",
    ]
    proc = subprocess.Popen(flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        targets = None
        for _ in range(80):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % PORT, timeout=1) as r:
                    targets = json.loads(r.read().decode("utf-8"))
                if any(t.get("type") == "page" for t in targets or []):
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not targets:
            raise RuntimeError("Chrome 调试端口未就绪")
        page = [t for t in targets if t.get("type") == "page"][0]
        tab = Tab(page["webSocketDebuggerUrl"])
        tab.call("Page.enable")
        tab.call("Runtime.enable")
        tab.call("Log.enable")
        tab.call("Network.enable")
        tab.call("Network.setCacheDisabled", {"cacheDisabled": True})
        tab.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 1000, "deviceScaleFactor": 1, "mobile": False})
        tab.call("Page.navigate", {"url": BASE + "/"})

        print("== 页面加载与首次转换 ==")
        wait_js(tab, "document.readyState === 'complete'", 20, "页面加载")
        wait_js(tab, CONVERT_DONE, 45, "首次示例转换完成")
        page_info = tab.js(r"""(() => {
          const g = (s) => document.querySelector(s);
          const rect = (s) => { const n = g(s); if (!n) return null; const r = n.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; };
          return {
            title: document.title,
            lang: document.documentElement.lang,
            pill: g('#serverStatusText') ? g('#serverStatusText').textContent.trim() : '',
            srcName: g('#sourceName') ? g('#sourceName').textContent.trim() : '',
            heroIn: g('#heroIn').textContent.trim(),
            heroOut: g('#heroOut').textContent.trim(),
            modeBadge: g('#resultModeBadge') ? g('#resultModeBadge').textContent.trim() : '',
            exec: g('#execStatusText').textContent.trim(),
            chips: document.querySelectorAll('#sampleChips .sample-chip, #sampleChips button').length,
            waveSrc: rect('#waveSrc'), specSrc: rect('#specSrc'), specOut: rect('#specOut'),
            f0Chart: rect('#f0Chart'),
            bodyW: document.body.scrollWidth, bodyH: document.body.scrollHeight,
            horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
            metric: g('.metric-grid') ? g('.metric-grid').innerText.replace(/\s+/g, ' ').slice(0, 200) : '',
            canvasBlank: (() => {
              const c = g('#specOut'); if (!c) return true;
              try {
                const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
                let nonzero = 0;
                for (let i = 3; i < d.length; i += 4 * 97) { if (d[i] > 0) nonzero++; }
                return nonzero < 3;
              } catch (e) { return 'err'; }
            })(),
            overflowEls: Array.from(document.querySelectorAll('#view-convert *')).filter(n => n.scrollWidth > n.clientWidth + 2 && getComputedStyle(n).overflowX === 'visible').slice(0, 5).map(n => n.id || n.className),
          };
        })()""")
        print("  页面状态:", json.dumps(page_info, ensure_ascii=False))
        check("标题正确", "男女声互转" in (page_info["title"] or ""))
        check("服务状态已连接", "已连接" in page_info["pill"] or "在线" in page_info["pill"], page_info["pill"])
        check("自动载入示例并转换完成", bool(page_info["heroIn"]) and bool(page_info["heroOut"]) and "转换完成" in page_info["exec"],
              (page_info["srcName"], page_info["heroIn"], page_info["heroOut"], page_info["exec"]))
        check("F0 读数从男声升高到女声", float(page_info["heroIn"]) < float(page_info["heroOut"]),
              (page_info["heroIn"], page_info["heroOut"]))
        check("示例 chips 已渲染", page_info["chips"] >= 4, page_info["chips"])
        check("波形/语谱画布有尺寸", all((page_info[k] and page_info[k][1] > 20) for k in ("waveSrc", "specSrc", "specOut")),
              {k: page_info[k] for k in ("waveSrc", "specSrc", "specOut")})
        check("语谱图已绘制（非空白）", page_info["canvasBlank"] is False, page_info["canvasBlank"])
        check("桌面宽度无横向溢出", not page_info["horizontalOverflow"], page_info["bodyW"])
        shot_path = tab.shot("01_convert_result.png")

        print("== 分析标签切换 ==")
        tab.js("document.querySelector('.tab[data-analysis-tab=\"f0\"]').click()")
        time.sleep(0.5)
        f0_state = tab.js(r"""(() => {
          const p = document.querySelector('#paneF0');
          const c = document.querySelector('#f0Chart');
          const r = c.getBoundingClientRect();
          const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
          let nz = 0; for (let i = 3; i < d.length; i += 4 * 53) if (d[i] > 0) nz++;
          return {hidden: p.hasAttribute('hidden'), w: Math.round(r.width), h: Math.round(r.height), nz, active: document.querySelector('.tab[data-analysis-tab="f0"]').classList.contains('is-active')};
        })()""")
        check("F0 面板显示且有尺寸并已绘制", f0_state["active"] and not f0_state["hidden"] and f0_state["w"] > 100 and f0_state["h"] > 100 and f0_state["nz"] > 5, f0_state)
        tab.shot("02_convert_f0_tab.png", full=True)

        print("== 切换模式 + 手动参数 + 重新转换 ==")
        tab.js("document.querySelector('#modeSeg [data-mode=\"f2m\"]').click()")
        time.sleep(0.3)
        mstate = tab.js("({k1: document.querySelector('#k1Slider').value, active: document.querySelector('#modeSeg .seg-btn.is-active').dataset.mode, hint: document.querySelector('#modeHint').textContent.trim()})")
        check("切到女转男后 k1 为 0.57", mstate["active"] == "f2m" and abs(float(mstate["k1"]) - 0.57) < 1e-6, mstate)
        tab.js("document.querySelector('#convertBtn').click()")
        time.sleep(0.3)
        wait_js(tab, CONVERT_DONE, 45, "女转男转换完成")
        f2m = tab.js("({in: document.querySelector('#heroIn').textContent.trim(), out: document.querySelector('#heroOut').textContent.trim(), badge: document.querySelector('#resultModeBadge').textContent.trim(), metric: document.querySelector('.metric-grid').innerText.replace(/\\s+/g,' ')})")
        check("女转男 F0 下降到男声区间", float(f2m["out"]) < float(f2m["in"]) and 70 <= float(f2m["out"]) <= 150, (f2m["in"], f2m["out"]))
        check("结果徽标显示女声→男声", "女声" in f2m["badge"] and "男声" in f2m["badge"], f2m["badge"])

        # 拖 k1 滑块 => 自动匹配关闭；再转换
        tab.js(r"""(() => {
          const s = document.querySelector('#k1Slider');
          s.value = '0.72';
          s.dispatchEvent(new Event('input', {bubbles: true}));
        })()""")
        time.sleep(0.2)
        auto_state = tab.js("({auto: document.querySelector('#autoToggle').checked, k1val: document.querySelector('#k1Out').textContent.trim(), k1: document.querySelector('#k1Slider').value})")
        check("拖动 k1 后自动匹配关闭", auto_state["auto"] is False and auto_state["k1"] == "0.72", auto_state)
        tab.js("document.querySelector('#convertBtn').click()")
        time.sleep(0.3)
        wait_js(tab, CONVERT_DONE, 45, "手动参数转换完成")
        manual_badge = tab.js("document.querySelector('#resultModeBadge').textContent.trim()")
        check("手动 k1=0.72 反映到结果", "0.72" in manual_badge, manual_badge)
        # 切换回自动匹配并点恢复默认
        tab.js("document.querySelector('#resetBtn').click()")
        time.sleep(0.3)
        check("恢复默认后回到模式预设", abs(float(tab.js("document.querySelector('#k1Slider').value")) - 0.57) < 1e-6,
              tab.js("document.querySelector('#k1Slider').value"))

        print("== 浏览器录音（虚拟麦克风）==")
        tab.js("document.querySelector('.nav-tab[data-view=\"convert\"]').click()")
        tab.js("document.querySelector('#recordBtn').click()")
        wait_js(tab, "document.querySelector('#recordBtnText').textContent.trim() === '停止录音'", 15, "录音开始")
        check("录音开始按钮切换为停止录音", True)
        time.sleep(2.2)
        rec_time = tab.js("document.querySelector('#recordTime').textContent.trim()")
        check("录音计时在走", rec_time not in ("00:00.0", ""), rec_time)
        tab.js("document.querySelector('#recordBtn').click()")
        wait_js(tab, CONVERT_DONE, 45, "录音文件转换完成")
        rec_done = tab.js(r"""(() => {
          const g = (s) => document.querySelector(s);
          return {btn: g('#recordBtnText').textContent.trim(), src: g('#sourceInfo').innerText.replace(/\s+/g, ' ').trim(),
                  badge: g('#resultSourceBadge') ? g('#resultSourceBadge').textContent.trim() : '',
                  exec: g('#execStatusText').textContent.trim(), out: g('#heroOut').textContent.trim()};
        })()""")
        check("录音结束后生成音频并完成转换", rec_done["btn"] == "浏览器录音" and "转换完成" in rec_done["exec"] and bool(rec_done["out"]), rec_done)
        check("来源标记为录音", "录音" in rec_done["src"] or "录音" in rec_done["badge"], (rec_done["src"], rec_done["badge"]))
        tab.shot("03_record_result.png", full=True)

        print("== 实时麦克风变声 ==")
        tab.js("document.querySelector('.nav-tab[data-view=\"live\"]').click()")
        time.sleep(0.4)
        live_view = tab.js("({active: document.querySelector('#view-live').classList.contains('is-active'), startText: document.querySelector('#liveStartText').textContent.trim(), sr: document.querySelector('#liveFactSr').textContent.trim()})")
        check("切换到实时麦克风视图", live_view["active"], live_view)
        tab.js("document.querySelector('#liveStartBtn').click()")
        wait_js(tab, "document.querySelector('#liveStartBtn').classList.contains('is-live') && document.querySelector('#liveStatusText').textContent.trim() === '实时处理中'", 25, "实时变声启动")
        check("实时变声进入处理中", True)
        time.sleep(4.0)
        live_info = tab.js(r"""(() => {
          const g = (s) => document.querySelector(s);
          const err = g('#liveError');
          const c = g('#scopeOut');
          let nz = 0;
          try { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; for (let i = 3; i < d.length; i += 4 * 67) if (d[i] > 0) nz++; } catch (e) {}
          return {
            status: g('#liveStatusText').textContent.trim(),
            note: g('#liveServerNote').innerText.trim(),
            timer: g('#liveTimer').textContent.trim(),
            processed: g('#liveStatProcessed').textContent.trim(),
            k: g('#liveStatK').textContent.trim(),
            queue: g('#liveStatQueue').textContent.trim(),
            errHidden: err.classList.contains('hidden'), err: err.textContent.trim(),
            meterIn: g('#meterIn') ? g('#meterIn').children.length : -1,
            dbIn: g('#dbIn') ? g('#dbIn').textContent.trim() : '',
            dbOut: g('#dbOut') ? g('#dbOut').textContent.trim() : '',
            scopeInMeta: g('#scopeInMeta') ? g('#scopeInMeta').textContent.trim() : '',
            scopeOutMeta: g('#scopeOutMeta') ? g('#scopeOutMeta').textContent.trim() : '',
            scopeNz: nz,
            sr: g('#liveFactSr').textContent.trim(),
            engine: g('#liveFactEngine').textContent.trim(),
            latency: g('#liveFactLatency').textContent.trim(),
            processedSec: parseFloat(g('#liveStatProcessed').textContent) || 0,
          };
        })()""")
        print("  实时状态:", json.dumps(live_info, ensure_ascii=False))
        check("无实时错误提示", live_info["errHidden"] is True, live_info["err"])
        check("后端已处理音频 > 1s", live_info["processedSec"] > 1.0, live_info["processedSec"])
        check("实时示波器有绘制", live_info["scopeNz"] > 5, live_info["scopeNz"])
        check("实时服务备注已就绪", "就绪" in live_info["note"], live_info["note"])
        check("电平读数有更新", live_info["dbIn"] != "" and live_info["dbOut"] != "", (live_info["dbIn"], live_info["dbOut"]))
        tab.shot("04_live_running.png", full=True)

        # 运行中切换模式与滑块
        tab.js("document.querySelector('#liveModeSeg [data-mode=\"f2m\"]').click()")
        time.sleep(0.25)
        tab.js(r"""(() => { const s = document.querySelector('#liveK1Slider'); s.value = '0.68'; s.dispatchEvent(new Event('input', {bubbles: true})); })()""")
        time.sleep(1.6)
        live_cfg = tab.js("({mode: document.querySelector('#liveModeSeg .seg-btn.is-active').dataset.mode, k1: document.querySelector('#liveK1Slider').value, k1out: document.querySelector('#liveK1Out').textContent.trim(), status: document.querySelector('#liveStatusText').textContent.trim(), note: document.querySelector('#liveServerNote').innerText.trim(), errHidden: document.querySelector('#liveError').classList.contains('hidden')})")
        check("运行中切换模式与 k1 不中断", live_cfg["mode"] == "f2m" and live_cfg["k1"] == "0.68" and live_cfg["status"] == "实时处理中" and live_cfg["errHidden"], live_cfg)
        live_after = tab.js("parseFloat(document.querySelector('#liveStatProcessed').textContent) || 0")
        time.sleep(1.2)
        live_after2 = tab.js("parseFloat(document.querySelector('#liveStatProcessed').textContent) || 0")
        check("配置更新后音频仍在持续处理", live_after2 > live_after + 0.3, (live_after, live_after2))
        tab.js("document.querySelector('#liveStartBtn').click()")
        wait_js(tab, "!document.querySelector('#liveStartBtn').classList.contains('is-live') && document.querySelector('#liveStatusText').textContent.trim() === '等待开始'", 12, "实时停止")
        check("停止实时变声后回到等待开始", True)
        shot_path_live = tab.shot("05_live_stopped.png", full=True)

        print("== 窄屏响应式（390px）==")
        tab.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
        tab.js("document.querySelector('.nav-tab[data-view=\"convert\"]').click()")
        time.sleep(0.6)
        narrow = tab.js(r"""(() => {
          const over = document.documentElement.scrollWidth > window.innerWidth + 2;
          const bad = Array.from(document.querySelectorAll('#view-convert *, header *')).filter(n => {
            const r = n.getBoundingClientRect();
            return r.width > 0 && (r.right > window.innerWidth + 3 || r.left < -3);
          }).slice(0, 6).map(n => (n.id || n.className || n.tagName).toString().slice(0, 60));
          return {overflow: over, innerW: window.innerWidth, scrollW: document.documentElement.scrollWidth, bad};
        })()""")
        print("  窄屏:", json.dumps(narrow, ensure_ascii=False))
        check("390px 无横向溢出", not narrow["overflow"], narrow)
        tab.shot("06_mobile_390.png", full=True)

        print("== 控制台检查 ==")
        tab.js("1")
        # 过滤掉与页面无关的 favicon/网络噪音
        errs = [e for e in ERRORS if "favicon" not in e.lower()]
        check("无控制台错误/未捕获异常", len(errs) == 0, errs[:5])
        print("\n截图目录:", SHOTS)
        print("截图文件:", ", ".join(sorted(os.listdir(SHOTS))))
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    print("\n结果：", "全部通过" if not FAILED else ("失败 %d 项: %s" % (len(FAILED), FAILED)))
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
