"""Local workbench end-to-end checks. Only isolated synthetic fixtures and a loopback server."""
import argparse
from pathlib import Path
import sys
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tests"))
from test_learning import LearningFixture, softer
from video_learning.desk import server
from support import tracks


def capture(page, shots, name):
    for width in (360,1280):
        page.set_viewport_size(dict(width=width,height=840))
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),name
        if page.locator("dialog[open]").count():
            assert page.locator(".dialogbody").evaluate("e=>e.scrollWidth<=e.clientWidth+1"),name
        if shots:
            page.screenshot(path=shots/f"{name}-{width}.png",animations="disabled")


def collect(page, case, shots, original):
    page.locator("[data-op=recorder]").wait_for()
    page.evaluate("uid=>openView('detail',{uid})",case.uid)
    page.click("[data-op=pendingParts]")
    page.click("[data-op=markSound]")
    page.select_option("#soundKind","prelude")
    assert not page.is_visible("#after") and not page.is_checked("#learnSample")
    page.check("#learnSample")
    assert not page.is_checked("#learnAuto")
    page.check("#learnAuto")
    capture(page,shots,"前奏核实")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert "【歌曲前奏】" in page.inner_text("#line2")
    assert not page.locator("[data-op=pendingParts]").count()
    assert "待核" in tracks.load(case.dir,original)[1]["rows"][1]["text"]
    assert case.learned()["samples"][0]["auto"]
    page.click("#line1 [data-op=correct]")
    page.select_option("#soundKind","mixed")
    page.fill("#after","演播室里也有背景音乐。")
    page.fill("#basis","核实了背景声中的对白")
    page.check("#learnSample")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    page.click("nav [data-id=learning]")
    page.locator(".learnRow").first.wait_for()
    assert page.locator(".learnRow").count()==2
    page.fill("#learnFind","前奏")
    assert page.locator(".learnRow").count()==1
    page.click("[data-op=studyListen]")
    page.wait_for_function("()=>document.querySelector('#sample')?.currentTime>10.05")
    assert "【歌曲前奏】" in page.inner_text("#modal")
    page.keyboard.press("Escape")
    page.fill("#learnFind","")
    capture(page,shots,"校对学习库")
    page.click("[data-op=studyFilter][data-id=voice]")
    assert page.locator(".learnRow").count()==1
    page.click("[data-op=studyDetail]")
    page.click("[data-op=studyOpen]")
    page.locator("#line1").wait_for()
    assert "演播室" in page.inner_text("#line1")
    # An old modal cannot overwrite edits made by another window.
    page.click("#line3 [data-op=correct]")
    page.fill("#after","不应保存")
    page.fill("#basis","测试修订保护")
    case.cat.make_series("隔离样例")
    page.click("#accept")
    page.locator("#message").wait_for()
    assert "更新" in page.inner_text("#message")
    page.keyboard.press("Escape")
    assert case.app.detail(case.uid)["rows"][2]["text"]=="下文已核实"
    page.evaluate("updated()")


def compare(page,case,shots):
    args = case.second(softer(case.raw[320000:817888]))
    page.evaluate("updated()")
    page.evaluate("uid=>openView('detail',{uid})",args["uid"])
    page.click("#line1 [data-op=correct]")
    page.click("[data-op=findSounds]")
    page.locator("[data-op=tryStudy]").wait_for()
    assert page.input_value("#soundKind")=="speech"
    page.click("[data-op=playStudy]")
    page.wait_for_function("()=>document.querySelector('#sample')?.currentTime>10.05")
    capture(page,shots,"原音对听")
    page.click("[data-op=tryStudy]")
    assert page.input_value("#soundKind")=="prelude" and not page.is_checked("#learnSample")
    page.keyboard.press("Escape")
    assert case.app.detail(args["uid"])["rows"][0]["text"]=="仍需回听"
    assert len(case.learned()["samples"])==2


def vocabulary(page,case,shots):
    page.click("#line1 [data-op=correct]")
    page.fill("#after","仍需校对")
    page.fill("#basis","逐字核实")
    page.check("#saveTerm")
    page.fill("#termBefore","回听")
    page.fill("#termAfter","校对")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert len(case.learned()["terms"])==1
    page.click("nav [data-id=learning]")
    page.click("[data-op=studyFilter][data-id=terms]")
    page.click(".learnTools [data-op=editTerm]")
    page.fill("#termBefore","下文")
    page.fill("#termAfter","下午")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert page.locator(".learnRow").count()==2
    capture(page,shots,"人物与词汇")
    page.fill("#learnFind","下文")
    page.click(".learnRow [data-op=editTerm]")
    page.fill("#termAfter","第二段")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    page.evaluate("uid=>openView('detail',{uid})",case.uid)
    page.click("#line3 .textbtn[data-op=correct]")
    page.click("[data-op=tryTerm]")
    assert page.input_value("#after")=="第二段已核实"
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert "第二段已核实" in page.inner_text("#line3")
    assert len(case.learned()["samples"])==2


def verify(pw, args):
    c = LearningFixture()
    try:
        c.setUp()
        original = c.original()
        config = c.app.components.inspect()
        config.update(tutorial="skip",model="small",models={"small":"fixture"},local=True)
        errors = []
        with server.LocalServer(c.app,"test",{"os":"windows"}) as http, \
                patch.object(c.app.components,"inspect",return_value=config):
            threading.Thread(target=http.serve_forever,daemon=True).start()
            try:
                with pw.chromium.launch(headless=True,executable_path=args.browser) as browser:
                    page = browser.new_page(viewport={"width":1280,"height":840})
                    page.set_default_timeout(10000)
                    page.on("pageerror",lambda e:errors.append(str(e)))
                    page.goto(f"http://{http.host}/#{http.token}")
                    collect(page,c,args.screens,original)
                    compare(page,c,args.screens)
                    vocabulary(page,c,args.screens)
                    assert not errors, errors
            finally:
                http.shutdown()
    finally:
        c.doCleanups()
    print("PASS learning library, 360 and 1280 px")


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--browser",type=Path)
    p.add_argument("--screens",type=Path)
    args = p.parse_args()
    if args.screens:
        args.screens.mkdir(exist_ok=True,parents=True)
    with sync_playwright() as pw:
        verify(pw,args)
