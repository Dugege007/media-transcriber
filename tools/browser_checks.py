"""Offline, opt-in extension checks. Uses disposable Chrome for Testing profiles only."""
from argparse import ArgumentParser
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"app"))
from video_learning import core, media  # noqa: E402

PAGE = "https://course.invalid"
SAME = "https://www.nasa.gov"
CROSS = "https://commons.wikimedia.org"
CDN = "https://upload.wikimedia.org"
AUDIO = SAME+"/wp-content/uploads/lecture.m4a"
EXTRA = CDN+"/wikipedia/commons/talk.mp3"


def clips(folder):
    def tone(name, hz, *args):
        path = folder / name
        subprocess.run([core.tool("ffmpeg"),"-nostdin","-v","error","-f","lavfi","-i",
                        f"sine=f={hz}:r=48000:d=32",*args,"-n",path],check=True,timeout=45)
        return path.read_bytes()

    return {
        PAGE+"/video":("video/webm",tone("video.webm",437,"-f","lavfi","-i",
            "color=s=128x72:r=1:d=32","-c:v","libvpx","-c:a","libopus")),
        AUDIO:("audio/mp4",tone("lecture.m4a",539,"-c:a","aac","-t","6")),
        EXTRA:("audio/mpeg",tone("talk.mp3",743,"-c:a","libmp3lame","-t","8"))
    }


@contextmanager
def isolated(pw, folder, browser, fixtures, *, direct=False, simulate_gap=False):
    root = folder/"extension"
    if not root.exists():
        shutil.copytree(ROOT/"chrome",root)
        if direct:
            # In this copy only, emulate prior approval of the exact declared
            # optional permissions. Permission denial is checked separately.
            path = root/"manifest.json"
            manifest = json.loads(path.read_text(encoding="utf8"))
            manifest["host_permissions"] = manifest.pop("optional_host_permissions")
            manifest["permissions"] += manifest.pop("optional_permissions")
            path.write_text(json.dumps(manifest),encoding="utf8")
        if simulate_gap:
            path = root/"capture.mjs"
            fake = ("const clock = Date.now; let delta = 0; Date.now = () => clock()+delta\n"
                    "const channel = new BroadcastChannel('test-gap')\n"
                    "channel.onmessage = () => {delta = 12000}\n")
            path.write_text(fake+path.read_text(encoding="utf8"),encoding="utf8")

    ctx = pw.chromium.launch_persistent_context(
        folder/"profile",headless=True,executable_path=browser,channel=None if browser else "chromium",
        ignore_default_args=["--mute-audio"],args=["--disable-audio-output",
        "--disable-extensions-except="+str(root),"--load-extension="+str(root),
        "--no-first-run","--disable-background-networking","--no-default-browser-check"])
    try:
        ctx.set_default_timeout(20000)
        worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker")
        assert worker.url.startswith("chrome-extension://")
        calls = []
        errors = []
        doc = ('<title>Lecture</title><video controls src="/video"></video>'
               '<button onclick="document.querySelector(\'video\').play()">Play</button>')
        pages = {
            PAGE+"/watch":doc, PAGE+"/next":doc, PAGE+"/other":doc,
            PAGE+"/blocked":doc.replace("Lecture","试听"),
            SAME+"/lecture":f'<video preload="none" src="/lecture.mp4"></video>'
                f'<audio preload="none" lang="zh" src="{AUDIO}"></audio>'
                f'<a href="{AUDIO}">same</a><a href="{AUDIO}?token=private">hidden</a>',
            SAME+"/other":"<title>other</title>",
            CROSS+"/talk":f'<audio preload="none"><source lang="en" src="{EXTRA}"></audio>'
        }

        def dispatch(route):
            request = route.request
            url = request.url
            if url in pages:
                return route.fulfill(content_type="text/html; charset=utf-8",body=pages[url])
            calls.append((url,request.resource_type,request.headers))
            if url in fixtures:
                mime,content = fixtures[url]
                return route.fulfill(content_type=mime,body=content)
            if url.endswith(".m4a") and url.startswith(SAME+"/wp-content/uploads/"):
                return route.fulfill(content_type="audio/mp4",status=206,
                                     headers={"Content-Range":"bytes 0-3/100"},body=b"abcd")
            return route.abort()

        ctx.route("https://**/*",dispatch)
        ctx.route("http://**/*",lambda route:route.abort())
        ctx.on("page",lambda page:page.on("pageerror",lambda error:errors.append(str(error))))
        print("Chrome",ctx.browser.version,
              "fixture permissions" if direct else "simulated clock" if simulate_gap else "stock",
              flush=True)
        yield ctx,worker,calls
        assert not errors,errors
    finally:
        ctx.close()


def action(ctx, worker, player):
    player.bring_to_front()
    cdp = ctx.browser.new_browser_cdp_session()
    try:
        targets = cdp.send("Target.getTargets",{"filter":[{"type":"tab"}]})["targetInfos"]
        target, = [r["targetId"] for r in targets if r["url"] == player.url]
        with ctx.expect_page() as opened:
            cdp.send("Extensions.triggerAction",{"id":worker.url.split("/")[2],"targetId":target})
        panel = opened.value
        panel.set_viewport_size({"width":375,"height":760})
        panel.locator('#page:not(:has-text("正在检查"))').wait_for()
        assert panel.locator("body").evaluate("p=>p.scrollWidth<=p.clientWidth")
        return panel
    finally:
        cdp.detach()


def player(ctx, path="/watch"):
    page = ctx.new_page()
    page.goto(PAGE+path)
    page.locator("button").click()
    page.wait_for_function('!document.querySelector("video").paused')
    return page


def state(panel, predicate):
    until = time.monotonic()+15
    while time.monotonic()<until:
        result = panel.evaluate("chrome.runtime.sendMessage({to:'worker',op:'state'})")
        if predicate(result):
            return result
        panel.wait_for_timeout(120)
    raise AssertionError(result)


def record(panel):
    assert panel.locator("#record").is_disabled()
    panel.locator("#rights").check()
    panel.locator("#record").click()
    panel.locator("#stop").wait_for()
    return state(panel,lambda row:row.get("live") and row.get("bytes",0)>0)


def discard(panel):
    panel.once("dialog",lambda dialog:dialog.accept())
    panel.locator("#discard").click()
    state(panel,lambda row:not row.get("id") and not row.get("busy"))


def capture(pw, folder, browser, fixtures):
    settings = pw,folder/"stock",browser,fixtures
    with isolated(*settings) as (ctx,worker,calls):
        page = player(ctx,"/blocked")
        panel = action(ctx,worker,page)
        assert page.title() == "试听"
        assert panel.locator("#record").is_hidden(),panel.locator("#take-note").inner_text()
        assert "受限" in panel.locator("#take-note").inner_text()
        panel.close()
        page.close()
        # Denied optional domain: do not transfer, switch to another host or
        # enter request observation. This test does not accept an OS prompt.
        page = ctx.new_page()
        page.goto(CROSS+"/talk")
        panel = action(ctx,worker,page)
        calls.clear()
        panel.evaluate("() => {chrome.permissions.request=async()=>false}")
        panel.locator("input[type=radio]:enabled").check()
        panel.locator("#consent").check()
        panel.locator("#get").click()
        panel.get_by_text("未获资源域授权",exact=False).wait_for()
        panel.locator("#watch").click()
        panel.get_by_text("未获观察权限",exact=False).wait_for()
        assert not calls and panel.locator("#result").is_hidden()
        panel.close()
        page.close()
        page = player(ctx)
        panel = action(ctx,worker,page)
        panel.locator("#rights").check()
        page.evaluate("document.title='Next lesson'")
        panel.locator("#record").click()
        panel.get_by_text("页面已变化",exact=False).wait_for()
        assert not state(panel,lambda r:not r.get("busy")).get("id")
        print("simulated permission denial and stale player refused",flush=True)
        panel.close()
        page.close()
        for case in ("manual","episode","navigate","metadata","seek","revoke","close","disconnect"):
            page = player(ctx)
            panel = action(ctx,worker,page)
            before = record(panel)
            if case == "manual":
                panel.close()
                other = player(ctx,"/other")
                panel = action(ctx,worker,other)
                panel.locator("#stop").wait_for()
                assert panel.locator("#record").is_hidden()
                assert state(panel,lambda r:r.get("live"))["id"] == before["id"]
                other.close()
                panel.locator("#stop").click()
            elif case == "episode":
                page.locator("video").evaluate("v=>{v.src='/other-video';v.load()}")
            elif case == "navigate":
                page.goto(PAGE+"/next")
            elif case == "metadata":
                page.evaluate("document.title='Episode 2'")
            elif case == "seek":
                page.locator("video").evaluate("v=>v.currentTime=6")
            elif case == "revoke":
                panel.locator("#revoke").click()
            elif case == "close":
                page.close()
            else:
                worker.evaluate("chrome.offscreen.closeDocument()")
            row = state(panel,lambda r:r.get("reason"))
            assert row["id"] == before["id"] and row["count"] >= before["count"]
            assert (row["reason"] == "manual") == (case == "manual")
            panel.locator("#export:enabled").wait_for()
            assert worker.evaluate("chrome.action.getBadgeText({})") == ""
            if case == "manual":
                with panel.expect_download() as saving:
                    panel.locator("#export").click()
                saved = folder/"saved.webm"
                saving.value.save_as(saved)
                assert row["bytes"] == saved.stat().st_size
                media.remux_tab(saved,folder/"saved.ogg")
                panel.locator("#replay").evaluate("p=>p.play()")
                panel.wait_for_timeout(300)
                assert panel.locator("#replay").evaluate("p=>p.currentTime") > 0
            print(case,row["reason"],row["count"],row["bytes"],flush=True)
            discard(panel)
            panel.close()
            if not page.is_closed():
                page.close()
        assert all(url.startswith(PAGE+"/") for url,_,_ in calls)
        page = player(ctx)
        panel = action(ctx,worker,page)
        before = record(panel)
    with isolated(*settings) as (ctx,worker,_):
        page = player(ctx)
        panel = action(ctx,worker,page)
        row = state(panel,lambda r:r.get("reason"))
        assert row["id"] == before["id"] and row["reason"] != "manual" and not row.get("live")
        panel.locator("#export:enabled").wait_for()
        print("restart",row["reason"],row["count"],flush=True)
        discard(panel)
    with isolated(pw,folder/"sleep",browser,fixtures,simulate_gap=True) as (ctx,worker,_):
        page = player(ctx)
        panel = action(ctx,worker,page)
        record(panel)
        panel.evaluate("new BroadcastChannel('test-gap').postMessage(true)")
        row = state(panel,lambda r:r.get("reason"))
        assert row["reason"] == "gap",row
        print("simulated 12s clock gap",row["reason"],flush=True)


def downloads(pw, folder, browser, fixtures):
    with isolated(pw,folder/"links",browser,fixtures,direct=True) as (ctx,worker,calls):
        for url,media_url,duration in ((SAME+"/lecture",AUDIO,6),(CROSS+"/talk",EXTRA,8)):
            page = ctx.new_page()
            page.goto(url)
            calls.clear()
            panel = action(ctx,worker,page)
            assert not calls and "private" not in panel.content()
            assert not panel.locator("input:checked").count()
            panel.locator("input[type=radio]:enabled").check()
            assert not calls and panel.locator("#get").is_disabled()
            panel.locator("#consent").check()
            panel.locator("#get").click()
            panel.locator("#result").wait_for()
            assert len(calls) == 1 and calls[0][0] == media_url
            assert not {"referer","cookie","authorization"}.intersection(calls[0][2])
            assert panel.locator("#complete").is_disabled()
            panel.locator("#length").fill("75")
            assert panel.locator("#complete").is_disabled()
            panel.locator("#length").fill(str(duration))
            panel.locator("#complete").check()
            with panel.expect_download() as saving:
                panel.locator("#save").click()
            out = folder/Path(media_url).name.replace("lecture.","export.").replace("talk.","export.")
            saving.value.save_as(out)
            assert out.read_bytes() == fixtures[media_url][1]
            print("direct",out.suffix,out.stat().st_size,hashlib.sha256(out.read_bytes()).hexdigest(),flush=True)
            page.locator("audio").evaluate("v=>v.title='replaced'")
            panel.locator("#save").click()
            panel.get_by_text("来源或权限变化",exact=False).wait_for()
            assert panel.locator("#result").is_hidden() and len(calls)==1
            panel.close()
            page.close()

        other = ctx.new_page()
        other.goto(SAME+"/other")
        page = ctx.new_page()
        page.goto(SAME+"/lecture")
        panel = action(ctx,worker,page)
        panel.locator("#watch").click()
        panel.get_by_text("结束观察",exact=True).wait_for()
        for src,name in ((page,"first"),(other,"foreign"),(page,"first"),(page,"first")):
            src.evaluate('url=>fetch(url,{headers:{Range:"bytes=0-3"}}).then(x=>x.text())',
                         SAME+"/wp-content/uploads/"+name+".m4a")
        panel.locator("#watch").click()
        text = panel.locator("#list").inner_text()
        assert "3 次" in text and "first.m4a" in text and "foreign" not in text
        page.goto(SAME+"/other")
        panel.locator("#list:empty").wait_for(state="attached")
        assert panel.locator("#scan").is_disabled()
        print("range and navigation passed",flush=True)


def check_import_form(pw, folder, browser):
    """Use the saved take in a new local workbench. Validation must not enqueue it."""
    from video_learning.desk import server, service

    saved = folder/"saved.webm"
    with patch.dict(os.environ):
        app = service.Workspace(folder/"library",folder/"state",inherit=False)
        # Only the readiness flag is needed to open the form in an empty profile.
        config = app.components.inspect()
        config["ready"]["ffmpeg"] = True
        http = server.LocalServer(app,"test",{"os":"windows"})
        with http, patch.object(app.components,"inspect",return_value=config):
            threading.Thread(target=http.serve_forever,daemon=True).start()
            try:
                with pw.chromium.launch(headless=True,executable_path=browser) as chrome:
                    page = chrome.new_page(viewport={"width":375,"height":810})
                    page.goto(f"http://{http.host}/#{http.token}")
                    page.locator("[data-op=recorder]").wait_for()
                    page.locator("[data-op=import]").first.click()
                    page.locator("[data-op=import][data-id=tab]").click()
                    assert page.locator("#mode").input_value()=="only"
                    picker = page.locator("#tabFile")
                    review = page.locator("#tabChecked")
                    alert = page.locator("#message")
                    submit = page.locator("#accept")
                    submit.click()
                    assert alert.is_visible() and "请先选择音视频文件" in alert.inner_text()
                    picker.set_input_files(saved)
                    assert alert.is_hidden()
                    submit.click()
                    assert alert.is_visible() and "请先核对录音" in alert.inner_text()
                    review.check()
                    assert alert.is_hidden(), "confirmation left a stale review warning"
                    picker.set_input_files(folder/"saved.ogg")
                    assert not review.is_checked()
                    submit.click()
                    assert alert.is_visible() and "WebM" in alert.inner_text()
                    review.check()
                    assert alert.is_visible(), "confirmation hid a file error"
                    picker.set_input_files(saved)
                    assert not review.is_checked() and alert.is_hidden()
                    page.route(f"http://{http.host}/upload",lambda r:r.fulfill(
                        status=400,content_type="application/json",body='{"error":"upload refused"}'))
                    review.check()
                    submit.click()
                    page.get_by_text("upload refused",exact=False).wait_for()
                    review.uncheck()
                    review.check()
                    assert alert.is_visible() and "upload refused" in alert.inner_text()
                    assert not app.tasks.list()
                    print("tab import: review required, stale hints cleared, file and upload errors retained",flush=True)
            finally:
                http.shutdown()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--browser",type=Path,help="Chrome for Testing executable")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        folder = Path(temp)
        fixtures = clips(folder)
        downloads(pw,folder,args.browser,fixtures)
        capture(pw,folder,args.browser,fixtures)
        check_import_form(pw,folder,args.browser)
    print("PASS isolated Chrome checks")


if __name__=="__main__":
    main()
