"""Local-only timing and transcript controls on a synthetic library. Requires Playwright."""
import argparse
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tests"))
from test_transcription_recovery import failed_job
from support import core
from video_learning.desk import server, service


def controls(page, shots):
    page.locator("[data-op=recorder]").wait_for()
    page.evaluate("openView('queue')")
    page.locator(".meters").first.wait_for()
    for size in (1280,360):
        page.set_viewport_size({"width":size,"height":820})
        page.mouse.move(0,0)
        page.locator("[data-op=taskInfo]").first.focus()
        assert page.locator("body").evaluate("e=>e.scrollWidth<=innerWidth")
        assert page.locator(".taskHead h3").last.evaluate("e=>e.clientWidth>=165 && e.clientHeight<60")
        rows=page.locator(".meter")
        assert rows.count()==5
        for i in range(rows.count()):
            row=rows.nth(i)
            assert row.evaluate("e=>e.scrollWidth<=e.clientWidth+1"), row.inner_text()
        assert "失败 · 56 分 56 秒" in rows.first.inner_text()
        assert "超时 · 38 秒" in rows.nth(2).inner_text()
        assert "未记录" in page.locator("[data-op=taskInfo]").first.inner_text()
        if shots:
            page.screenshot(path=shots/f"timing-{size}.png",full_page=True)
        rows.first.focus()
        page.keyboard.press("Enter")
        assert "56 分 56 秒" in page.locator("#modal").inner_text()
        page.keyboard.press("Escape")
        rows.nth(2).click()
        assert "第 3 路" in page.locator("#modal").inner_text()
        page.keyboard.press("Escape")


def verify(pw, home, shots, browser=None):
    app = service.Workspace(home/"library",home/"settings",inherit=False)
    old=failed_job()
    sample=failed_job()
    sample.update(id="d"*18,title="并行服务 · 处理示例",elapsed=252,wait=18,message="两路结果已保留，另有一路超时、一路已停止。")
    sample["lanes"]=[dict(sample["lanes"][0],provider="compatible",name="语音识别",model="model-a",
                          lane=i+1,elapsed=secs,state=status,count=count,code=code,
                          covered=count*5044.6/122,message="",verified=count)
                     for i,(secs,status,count,code) in enumerate([
                         (240,"done",122,""),(102,"done",122,""),(38,"failed",22,"timeout"),
                         (60,"cancelled",10,"cancelled")])]
    app.tasks.history=[old,sample]
    config=app.components.inspect()
    config.update(tutorial="skip",model="small",local=True)
    config["ready"].update(speakers=True,ffmpeg=True)
    errors=[]
    with server.LocalServer(app,"test",{"os":"windows"}) as http, patch.object(
            app.components,"inspect",return_value=config):
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            with pw.chromium.launch(headless=True,executable_path=browser) as chrome:
                page=chrome.new_page()
                page.set_default_timeout(8000)
                page.on("pageerror",lambda err:errors.append(str(err)))
                page.goto(f"http://{http.host}/#{http.token}")
                controls(page,shots)
                assert not errors,errors
        finally:
            http.shutdown()
    print("PASS synthetic workbench, 1280 and 360 px")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--screens",type=Path)
    parser.add_argument("--browser",type=Path)
    args=parser.parse_args()
    if args.screens:
        args.screens.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as browser:
        verify(browser,Path(temp),args.screens,args.browser)
