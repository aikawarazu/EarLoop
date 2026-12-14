#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端回归：学习网站直接使用资源站现有课程包与接口

验证链路：
  /web/ → /api/courses → /api/course?path=<courses[].path>
        → /api/course-file?p=&f=（字幕 / 音频 Range）
        → 学习页逐句播放

用法（默认真实入口）：
  python tools/e2e_check.py
先启动唯一的资源中心：
  python ../backend/run.py --port 31366 --mdns-name langsync
"""
import argparse
import json
import os
import sys
import urllib.request

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from playwright.sync_api import sync_playwright


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pwa", default="http://langsync.local:31366/web/")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--chrome", default=os.environ.get("LINGUA_CHROME", ""))
    args = ap.parse_args()

    exe = args.chrome
    if not exe:
        for c in (
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            "/usr/bin/chromium", "/usr/bin/google-chrome",
        ):
            if os.path.isfile(c):
                exe = c
                break

    errors, failures = [], []

    def check(cond, label, detail=""):
        print("[%s] %s%s" % ("PASS" if cond else "FAIL", label, (" · " + detail) if detail else ""))
        if not cond:
            failures.append(label)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=not args.headed,
            **({"executable_path": exe} if exe and os.path.isfile(exe) else {})
        )
        page = browser.new_page(viewport={"width": 1400, "height": 960})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(args.pwa, wait_until="domcontentloaded")
        page.wait_for_function("!!window.LApp && !!window.LSync")
        check(True, "PWA 启动")

        page.wait_for_selector("#backend-courses .course-card", timeout=12000)
        titles = page.locator("#backend-courses .cc-title").all_inner_texts()
        check(len(titles) >= 1, "首页直接列出后端真实课程", str(len(titles)) + " 门")

        # 课程目录可能随时增减，按接口返回的真实包选一门有课+有字幕的来测
        courses = []
        try:
            courses = json.load(urllib.request.urlopen(
                "http://langsync.local:31366/api/courses", timeout=8))["courses"]
        except Exception:
            pass
        usable = [c for c in courses
                  if (c.get("units") or 0) > 0 and (c.get("subtitleUnits") or 0) > 0]
        check(len(usable) >= 1, "资源站存在可学的课程包", str(len(usable)) + " 门")
        target = usable[0]
        card = page.locator('#backend-courses .course-card[data-path="%s"]' % target["path"])
        check(card.count() > 0, "课程卡片可定位", target["title"])
        card.locator('button[data-act="study"]').click()
        page.wait_for_selector("#view-units.on .unit-row", timeout=15000)
        check(page.locator("#unit-list .unit-row").count() == target["units"],
              "后端课程包 → 课列表", str(target["units"]) + " 课")

        page.locator("#unit-list .unit-row").first.click()
        page.wait_for_selector("#seg-list .seg", timeout=20000)
        n = page.locator("#seg-list .seg").count()
        check(n > 5, "真实 LRC 字幕逐句载入", str(n) + " 句")

        src = page.locator("#audio").get_attribute("src") or ""
        check("/api/course-file?p=" in src, "音频来自后端现有接口", src[:110])
        check(page.locator("#audio-visual").is_visible(), "音频学习页正常")

        cue = page.locator("#cue").inner_text()
        check(len(cue) > 5, "画面字幕已渲染", cue[:60])

        # 模式与句停仍可用
        for mid in ("en", "zh", "cloze", "blind", "shadow", "both"):
            page.click('.mode-btn[data-mode="%s"]' % mid)
            check(("m-" + mid) in (page.locator("#seg-list").get_attribute("class") or ""),
                  "模式 " + mid)
        page.click("#btn-pause-each")
        check("开" in (page.locator("#btn-pause-each").inner_text() or ""), "句停生效")
        page.click("#btn-pause-each")

        # 逐词高亮：默认关闭，播放中不逐词跳，切句不留残影
        check(page.evaluate("LCore.state().settings.wordHighlight") is False,
              "逐词高亮已关闭")
        page.evaluate("LApp.ctx().player.play()")
        page.wait_for_timeout(2200)
        check(page.locator("#seg-list .w.cur").count() == 0, "播放中无逐词跳动")
        page.evaluate("LApp.ctx().player.pause()")

        # 暂停态点句子应立即开读，不必再点播放
        page.evaluate("LApp.ctx().player.pause()")
        page.locator("#seg-list .seg").nth(2).locator(".seg-t").click()
        page.wait_for_timeout(600)
        check(page.evaluate("LApp.ctx().player.media.paused") is False,
              "暂停态点句子自动播放")

        browser.close()

    check(not errors, "控制台错误 0", ("; ".join(errors[:3]) if errors else ""))
    print("\n结果：%d 项失败，%d 条控制台错误" % (len(failures), len(errors)))
    return 1 if failures or errors else 0


if __name__ == "__main__":
    sys.exit(main())
