"""Local workbench end-to-end checks. Only isolated synthetic fixtures and a loopback server."""
import argparse
import json
from pathlib import Path
import sys
import threading
import wave
from unittest.mock import patch

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tests"))
from test_learning import LearningFixture, softer
from video_learning.desk import server
from support import core, tracks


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
    page.click("#modal [data-op=listen]")
    page.wait_for_function("()=>document.querySelector('#sample')?.currentTime>10.05&&!document.querySelector('#sample').paused")
    assert "对听样本" in page.inner_text("[data-op=playStudy]"),"previous playback caption did not reset"
    assert "暂停" in page.inner_text("#modal [data-op=listen]")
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


def reuse(page,case,shots):
    uid = case.second(ident="c",text=None)["uid"]
    model,exe = case.root/"model.bin",case.root/"whisper"
    core.save(model,b"weights")
    core.save(exe,b"cli")
    calls = []
    def run(cmd,*,cwd,**kwargs):
        with wave.open(str(cwd/cmd[cmd.index("-f")+1]),"rb") as clip:
            calls.append(clip.getnframes())
        core.save(cwd/(cmd[cmd.index("-of")+1]+".srt"),"1\n00:00.000 --> 00:01.000\n对白\n".encode())
    with patch.object(tracks,"tool",return_value=str(exe)),patch.object(tracks,"run",side_effect=run), \
            patch.object(case.app.components,"ensure"),patch.object(case.app.components,"models",return_value={"small":str(model)}):
        case.app.local(uid,dict(mode="local",model="small"))
        case.app.tasks.queue.join()
    task = case.rpc("tasks",{})[0]
    assert task["state"]=="done" and task["learnedCount"]==1,task
    assert calls==[160000,327056],calls
    page.evaluate("updated()")
    page.evaluate("uid=>openView('detail',{uid})",uid)
    page.click("#line2 [data-op=learnSource]")
    capture(page,shots,"核实自动填录")
    page.click("[data-op=studyFeedback][data-id$=correct]")
    page.locator("#modal").wait_for(state="hidden")
    page.wait_for_function("()=>!!document.querySelector('#line2 [data-op=learnSource]')")
    assert case.learned()["stats"]["correct"]==1
    page.click("nav [data-id=learning]")
    page.click("[data-op=studyFilter][data-id=uses]")
    page.select_option("#learnState","correct")
    page.click("[data-op=studyReview]")
    page.click("[data-op=studyFeedback][data-id$=wrong]")
    page.locator("#modal").wait_for(state="hidden")
    page.wait_for_function("()=>study.stats.wrong===1")
    assert case.learned()["stats"]["wrong"]==1
    page.click("[data-op=studyFilter][data-id=sound]")
    page.select_option("#learnState","paused")
    page.click("[data-op=studyDetail]")
    page.click("[data-op=studyChange][data-id$=active]")
    page.wait_for_function("()=>study.samples.find(s=>s.kind==='prelude').state==='active'")
    page.click("[data-op=studyDetail]")
    page.click("[data-op=studyEdit]")
    assert not page.is_checked("#studyAuto")
    page.select_option("#soundKind","interlude")
    page.fill("#studyBasis","重新确认是插曲")
    page.check("#studyAuto")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert case.app.detail(uid)["rows"][1]["sound_kind"]=="prelude"
    assert len(case.learned()["samples"])==3
    page.select_option("#learnState","active")
    page.click("[data-op=studyDetail]")
    page.click("[data-op=studyChange][data-id$=withdrawn]")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    page.select_option("#learnState","withdrawn")
    assert page.locator(".learnRow").count()==2
    page.click("[data-op=studyEnable]")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert not case.learned()["enabled"]
    page.click("[data-op=studyEnable]")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert case.learned()["enabled"]
    page.click("[data-op=studyFilter][data-id=all]")
    capture(page,shots,"学习记录管理")


def backup(page,case):
    page.click("[data-op=studyBackup]")
    with page.expect_download() as download:
        page.click("#accept")
    content = download.value.path().read_bytes()
    assert json.loads(content)["format"]=="media-transcriber-learning/1"
    with case.cat.edit() as db:
        db.pop("learning")
    page.evaluate("updated()")
    for n in range(2):
        page.click("[data-op=studyRestore]")
        page.set_input_files("#studyFile",dict(name="backup.json",mimeType="application/json",buffer=content))
        page.click("#accept")
        page.wait_for_function("()=>document.querySelector('#modalTitle')?.textContent==='导入完成'")
        assert ("跳过已有记录 6 条" if n else "补入 3 条样本") in page.inner_text("#modal")
        page.keyboard.press("Escape")
    data = case.learned()
    assert len(data["terms"])==2 and data["stats"]["wrong"]==1
    assert all(s["state"]!="active" and not s["auto"] for s in data["samples"])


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
                    reuse(page,c,args.screens)
                    backup(page,c)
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
