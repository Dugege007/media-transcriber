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
from test_speaker_groups import episode, turns
from support import core
from video_learning import speakers
from video_learning.desk import server, service


def controls(page, shots):
    page.locator("[data-op=recorder]").wait_for()
    page.evaluate("openView('queue')")
    page.locator(".meters").first.wait_for()
    # Archived timing summaries no longer carry the original recovery settings.
    assert page.evaluate("""() => {
        const job=tasks.find(t=>t.lanes?.length===1 && t.state==='failed')
        return attemptDetail(job).includes('查看恢复计划') &&
            !attemptDetail({...job,event:'task_end'}).includes('查看恢复计划')
    }""")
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
            page.screenshot(path=shots/f"timing-{size}.png",full_page=True,animations="disabled")
        rows.first.focus()
        page.keyboard.press("Enter")
        assert "56 分 56 秒" in page.locator("#modal").inner_text()
        page.keyboard.press("Escape")
        rows.nth(2).click()
        assert "第 3 路" in page.locator("#modal").inner_text()
        page.keyboard.press("Escape")
        page.locator("[data-op=recovery]").first.click()
        page.locator("#modal [data-op=resumeOrdinary]").wait_for()
        assert [e.inner_text() for e in page.locator("#modal .paper b").all()]==["117 段","1 段","4 段"]
        assert page.locator('#modal').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
        if shots:
            page.screenshot(path=shots/f"恢复计划-{size}.png",animations="disabled")
        page.locator("#modal [data-op=resumeOrdinary]").click()
        assert "预计需处理 9 段" in page.locator("#modal").inner_text()
        page.keyboard.press("Escape")


def grouping_controls(page,app,folder,shots):
    uid=folder.name
    def show():
        page.evaluate("uid=>openView('detail',{uid})",uid)
        page.locator("#participants [data-op=groups]").wait_for()

    def modal(name):
        page.locator('#modalTitle',has_text=name).wait_for()
        assert page.locator('#modal').evaluate('e=>e.scrollWidth<=e.clientWidth+1'),name
        if shots:
            page.screenshot(path=shots/f"{name}-{page.viewport_size['width']}.png",animations="disabled")

    def close():
        page.keyboard.press('Escape')
        page.locator('#modal').wait_for(state="hidden")

    show()
    assert "43 个声音分组" in page.locator('#participants').inner_text()
    assert "22 组累计不足" in page.locator('#participants').inner_text()
    page.locator('[data-op=online]').first.click()
    assert page.locator('#segmentation').input_value()==""
    assert "可能被拆得过细" in page.locator('#segmentation').inner_text()
    close()
    for width in (360,1280):
        page.set_viewport_size({"width":width,"height":820})
        page.locator("#participants [data-op=groups]").click()
        modal('声音分组与试听')
        close()
        page.locator('[data-op=local]').first.click()
        page.check('#split')
        page.select_option('#count','range')
        for low,high in [("1",""),("2","1"),("0","2"),("1.5","3"),("1","101")]:
            page.fill("#speakerMin",low)
            page.fill("#speakerMax",high)
            assert not page.locator('#dialogForm').evaluate('e=>e.checkValidity()')
        for low,high in [(1,100),(2,3),(6,10),(4,4),(3,5)]:
            page.fill("#speakerMin",str(low))
            page.fill("#speakerMax",str(high))
            assert page.locator('#dialogForm').evaluate('e=>e.checkValidity()')
            config=page.evaluate("processing()")
            if low==high:
                assert config['speakers']==low and 'speakerRange' not in config
            else:
                assert config['speakerRange']==dict(min=low,max=high)
        modal("本机处理")
        page.uncheck('#split')
        assert page.evaluate("processing().speakers===null && !processing().speakerRange")
        close()
    app.import_text(uid,"1\n00:00.000 --> 00:02.000\n如何准备这次圆桌讨论？\n\n"
                        "2\n00:22.000 --> 00:25.000\n先把每个问题写下来。\n")
    show()
    page.locator('[data-op=local]').first.click()
    assert page.locator('#mode').input_value()=="align"
    page.select_option('#count','range')
    page.fill("#speakerMin","3")
    page.fill("#speakerMax","5")
    page.click('#accept')
    page.locator('#modal').wait_for(state="hidden")
    app.tasks.queue.join()
    assert app.tasks.list()[0]["state"]=="done",app.tasks.list()[0]
    show()
    original=app.detail(uid)
    page.locator("#participants [data-op=groups]").click()
    page.locator("#modal [data-op=briefSpeech]").click()
    modal("核对短发言")
    page.locator("#shortList [data-op=correct]").first.click()
    page.locator("#correctSpeaker").select_option("S1")
    page.fill("#basis","回听后核对临时嘉宾")
    page.click("#accept")
    page.locator('#modal').wait_for(state="hidden")
    edited=app.detail(uid)
    assert edited["rows"][0]["speaker_id"]=="S1"
    assert edited["rows"][0]["text"]==original["rows"][0]["text"]
    app.catalog.switch(uid,original["track"],edited["rev"])
    show()
    for width in (1280,360):
        page.set_viewport_size({"width":width,"height":820})
        page.locator('[data-op=mergePreview]').click()
        modal('合并本期编号')
        page.locator('#modal [data-op=listen]').first.click()
        page.locator('#sample').wait_for()
        page.locator('#modal [data-op=listen]').last.click()
        page.click('#accept')
        modal('确认合并')
        assert app.detail(uid)["track"]==original["track"]
        page.click('#accept')
        page.locator('#message').wait_for()
        assert app.detail(uid)["track"]==original["track"]
        page.check("#confirmGroup")
        page.click('#accept')
        page.locator('#modal').wait_for(state="hidden")
        assert "4 个声音分组" in page.locator('#participants').inner_text()
        page.locator("#participants [data-op=switch]").click()
        page.get_by_text("5 个声音分组",exact=False).first.wait_for()
        assert app.detail(uid)["rows"]==original["rows"]
        assert page.locator("body").evaluate("e=>e.scrollWidth<=innerWidth")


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
    folder=episode(app,duration=960)
    def predict(path,count):
        v,data=speakers.store(path,turns(count or 43,1 if count else 22),"fixture",settings=dict(count=count))
        return speakers.summary(v,data)
    predict(folder,0)
    services=app.online.settings()
    services.update(default="local-small",options=[dict(provider="local",model="small",id="local-small",
                    name="本机 Whisper small",revision="small")])
    errors=[]
    with server.LocalServer(app,"test",{"os":"windows"}) as http, patch.object(
            app.components,"inspect",return_value=config),patch.object(app.components,"ensure"),patch.object(
            speakers,"diarize",side_effect=predict),patch.object(app.online,"settings",return_value=services):
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            with pw.chromium.launch(headless=True,executable_path=browser) as chrome:
                page=chrome.new_page()
                page.set_default_timeout(8000)
                page.on("pageerror",lambda err:errors.append(str(err)))
                page.goto(f"http://{http.host}/#{http.token}")
                demo=dict(kind="local",model="small",language="auto",parts=122,reusable=117,missing=4,
                          problems=[dict(part=118,begin=4639.188,end=4683.5015,overrun=1.6865)],
                          uid=folder.name,signature="c"*64,ordinary=dict(parts=9,reusable=0,signature="d"*64))
                with patch.object(app,"recovery",return_value=demo):
                    controls(page,shots)
                grouping_controls(page,app,folder,shots)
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
