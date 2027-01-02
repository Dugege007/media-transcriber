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
from support import core, tracks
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


def retry_controls(page,app,shots):
    original=app.tasks.history
    old=original[0]
    imported=dict(old,id="1"*18,title="离线样例.mp3",state="done",lanes=[],message="已导入")
    other=dict(old,id="2"*18,lanes=[dict(old["lanes"][0],model="base",name="本机 Whisper base")])
    # Older workspaces have parentTask but no attemptKind, even for separate outputs.
    draft=dict(imported,id="3"*18,title="另存待核草稿 · 离线样例",parentTask=old["id"])
    ordinary=dict(imported,id="4"*18,title="普通转写 · 离线样例",parentTask=old["id"])
    retry=dict(old,id="5"*18,title="续转 · 离线样例",parentTask=old["id"],elapsed=21,message="修复未通过",
               created="2027-01-01T07:32:00+00:00",
               lanes=[dict(old["lanes"][0],elapsed=21,message="修复未通过")])
    running=dict(retry,state="running",message="已复用 117 段，正在修复第 118 段",
                 lanes=[dict(old["lanes"][0],state="running",startTime=app.tasks.clock()-21,message="",reused=117)])
    done=dict(retry,id="6"*18,parentTask=retry["id"],attemptKind="resume",state="done",message="已保存文字",
              created="2027-01-01T07:33:00+00:00",
              lanes=[dict(old["lanes"][0],state="done",count=122,message="",elapsed=19)])

    def show(*attempts):
        with app.tasks.mutex:
            app.tasks.history=[*attempts,old,other,draft,ordinary,imported]
        page.evaluate("poll()")
        assert page.locator(".taskHead h3").all_inner_texts()==[
            old["title"],other["title"],draft["title"],ordinary["title"],imported["title"]]

    card=page.locator("article.sheet").filter(has=page.locator("[data-op=taskAttempts]"))
    with app.tasks.mutex:
        app.tasks.history=[running,old,imported]
    page.evaluate("poll()")
    assert page.locator("article.sheet").count()==2 and "续转中" in card.inner_text()
    if shots:
        page.set_viewport_size({"width":1280,"height":820})
        page.locator("#toast").wait_for(state="hidden")
        page.screenshot(path=shots/"续转中.png",animations="disabled")
    show(running)
    assert card.locator("[data-op=cancel]").get_attribute("data-id")==retry["id"]
    assert not card.locator("[data-op=recovery]").count() and "需处理" not in card.inner_text()
    show(dict(retry,state="cancelled",lanes=[]))
    assert card.locator("[data-op=recovery]").get_attribute("data-id")==old["id"]
    show(retry)
    assert card.locator("[data-op=recovery]").get_attribute("data-id")==retry["id"]
    show(done,retry)
    assert card.locator("[data-op=taskInfo]").get_attribute("data-id")==done["id"]
    assert "转写完成" in card.inner_text() and not card.locator("[data-op=recovery]").count()
    page.evaluate("uid=>handlers.historyTimes(uid)",old["episode"])
    assert page.locator("#modal [data-op=recovery]").evaluate_all("links=>links.map(l=>l.dataset.id)")==[other["id"]]
    page.keyboard.press("Escape")
    for width in (1280,360):
        page.set_viewport_size({"width":width,"height":820})
        assert page.locator("body").evaluate("e=>e.scrollWidth<=innerWidth")
        card.locator("[data-op=taskAttempts]").click()
        rows=page.locator("#modal details")
        rows.first.wait_for()
        assert rows.count()==3 and not page.locator("#modal [data-op=recovery]").count()
        rows.first.locator("summary").click()
        first=rows.filter(has_text=old["message"])
        if not first.evaluate("e=>e.open"):
            first.locator("summary").click()
        assert "56 分 56 秒" in first.inner_text() and first.inner_text().count(old["message"])==1
        assert page.locator("#modal").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        if shots:
            page.screenshot(path=shots/f"历次执行-{width}.png",animations="disabled")
        page.keyboard.press("Escape")
    # A text-only recovery does not finish an outstanding recording receipt.
    show(done,dict(retry,attemptKind="retry",recording={},stages=[dict(name="notes",state="failed")]))
    assert "转写完成" in card.inner_text() and "核对录后处理回执" in card.inner_text()
    for n in (0,1):
        show(dict(done,attemptKind="part",draftTrack="2"*16,pendingCount=n),
             dict(retry,attemptKind="retry",recording={},stages=[dict(name="notes",state="failed")]))
        assert "核对录后处理回执" in card.inner_text()
        assert card.locator(".pill").inner_text()==("转写完成，1 段待核" if n else "转写完成")
    show(dict(done,attemptKind="retry"),dict(retry,attemptKind="retry",recording={}))
    assert card.locator(".pill").inner_text()=="完成" and "核对录后处理回执" not in card.inner_text()
    with app.tasks.mutex:
        app.tasks.history=original
    page.evaluate("poll()")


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
    assert "speakerPreview" not in original
    for r in original["rows"]:
        assert r["speaker_id"] in page.locator(f"#line{r['line']} [data-op=label]").inner_text()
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


def pending_controls(page,app,shots):
    # The gap is beyond the first page, and its segment number is not its line number.
    folder=episode(app,uid="c"*24)
    uid=folder.name
    rows=[dict(start=i,end=i+1,text="已核验文字") for i in range(90)]
    rows.extend([dict(start=90.125,end=105.684,text="【第 120 段待核，请回听原音】"),
                 dict(start=106,end=119,text="后一段已保留")])
    original=tracks.register(folder,rows[:1],"fixture")["track"]
    app.catalog.attach(uid,original)
    tid=tracks.register(folder,rows,"本机待核草稿")["track"]
    assert app.catalog.attach(uid,tid)["selected"]==original
    with app.tasks.mutex:
        app.tasks.history.insert(0,dict(id="c"*18,title="圆桌讨论",episode=uid,state="done",
            created="2027-01-01T08:00:00+00:00",pendingCount=1,draftTrack=tid,message="已保存文字"))
    page.evaluate("async()=>{await reload();await openView('queue')}")
    button=page.locator("[data-op=pendingTask]")
    button.click()
    page.locator("#accept",has_text="切换并查看").wait_for()
    assert app.detail(uid)["track"]==original
    page.click("#accept")
    for width in (1280,360):
        page.set_viewport_size({"width":width,"height":820})
        page.locator('#modal [data-op=retryPart]').wait_for()
        assert "第 120 段" in page.locator("#modal").inner_text()
        assert page.locator("#modal").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        if shots:
            page.screenshot(path=shots/f"待核片段-{width}.png",animations="disabled")
        page.click('#modal [data-op=listen]')
        page.wait_for_function("()=>document.querySelector('#sample')?.currentTime>90.125")
        page.click('#modal [data-op=retryPart]')
        assert page.locator("#partModel").input_value()=="small"
        assert page.locator("#partLanguage").input_value()=="auto"
        assert "建议直接选「中文」" in page.locator("#modal").inner_text()
        assert page.locator("#message").is_hidden()
        assert page.locator("#modal").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        if width==1280:
            page.keyboard.press("Escape")
            page.click('[data-op=pendingParts]')
    page.select_option("#partModel","base")
    page.select_option("#partLanguage","zh")
    if shots:
        page.screenshot(path=shots/"单段重试-360.png",animations="disabled")
    # Run the real queue and both fallback attempts. Stub only the installed model and inference.
    attempts=[]
    def predict(path,language,model,*,window,strategy,meter):
        attempts.append((path,language,model.name,window,strategy))
        return {"rows":[]}
    with patch.object(app.components,"models",return_value={"small":"fixture-small","base":"fixture-base"}),\
            patch.object(tracks,"transcribe",side_effect=predict):
        page.click("#accept")
        button.wait_for()
    assert attempts==[(folder,"zh","fixture-base",(90.125,105.684),s) for s in ("conservative","beam")]
    assert app.detail(uid)["track"]==tid
    assert button.count()==1
    button.click()
    page.click('#modal [data-op=locatePart]')
    page.locator('#line91.current').wait_for()
    page.click('[data-op=export]')
    assert "导出时会保留待核标记" in page.locator("#modal").inner_text()
    page.keyboard.press("Escape")
    page.click('[data-op=pendingParts]')
    page.click('#modal [data-op=correct]')
    assert page.locator('#after').input_value()==""
    page.fill("#after","回听后补写的内容")
    page.fill("#basis","原音核对")
    page.click("#accept")
    page.locator("#modal").wait_for(state="hidden")
    assert not page.locator('[data-op=pendingParts]').count()
    current=app.detail(uid)
    assert current["track"]!=tid and current["rows"][90]["text"]=="回听后补写的内容"
    assert tracks.load(folder,tid)[1]["rows"]==rows
    page.evaluate("openView('queue')")
    assert not button.count()
    # The task follows the selected version, while the attempt keeps its original count.
    for version,pending in ((tid,1),(current["track"],0)):
        app.catalog.switch(uid,version,app.detail(uid)["rev"])
        page.evaluate("async()=>{await reload();await openView('queue')}")
        assert button.count()==pending
        assert ("已完成，1 段待核" in page.locator("body").inner_text())==bool(pending)


def reading_controls(page,app,shots):
    page.locator("#toast").wait_for(state="hidden")
    folder=episode(app,uid="d"*24,duration=933)
    uid=folder.name
    # A plain transcript and one independent set of turns. Only line 3 has overlapping speech.
    rows=[dict(start=i/2,end=(i+1)/2,text=("圆桌讨论" if i in (0,1804) else "合成发言")+f"第 {i+1} 句。")
          for i in range(1865)]
    rows[1804]["end"]=902.25  # Silence before line 1806.
    tid=tracks.register(folder,rows,"fixture")["track"]
    app.catalog.attach(uid,tid)
    voices=[dict(start=i,end=min(i+2,933),speaker_id="S01" if i%4==0 else "S02") for i in range(0,933,2)]
    voices.append(dict(start=1,end=1.5,speaker_id="S02"))
    speakers.store(folder,voices,"fixture")
    assert app.detail(uid)["speakerPreview"]
    player=page.locator("#player")
    entries=page.locator("#lines .entry")
    progress=page.locator("#lines progress.sentenceProgress")

    def position():
        return int(page.inner_text("#lineCount").split()[0])

    def paused_seek(seconds):
        assert player.evaluate("""(el,at)=>new Promise(resolve=>{
            el.addEventListener('seeked',()=>resolve(el.paused),{once:true})
            el.currentTime=at
        })""",seconds)

    def sentence(line,fraction):
        assert progress.count()==1
        assert progress.evaluate("""(bar,[line,fraction])=>{
            const row=bar.closest('.entry.current')
            if(row?.id!=='line'+line || bar.max!==1 || Math.abs(bar.position-fraction)>.001)return false
            const box=bar.getBoundingClientRect(),frame=row.getBoundingClientRect()
            return box.width>0 && box.height>0 && box.left>=frame.left && box.right<=frame.right &&
                Math.abs(box.bottom-frame.bottom)<=2
        }""",[line,fraction]),(line,fraction)

    def in_view(line):
        page.wait_for_function("""id=>{
            const row=document.getElementById(id)?.getBoundingClientRect()
            const list=document.querySelector('#lines').getBoundingClientRect()
            return row && row.top<list.bottom && row.bottom>list.top
        }""",arg=f"line{line}")
        assert 0<entries.count()<=120

    for width in (1280,360):
        page.set_viewport_size({"width":width,"height":820})
        # Line 1804 used to be trapped near the top of page 21.
        page.evaluate("uid=>openView('detail',{uid,at:901.75})",uid)
        page.locator("#line1804.current").wait_for()
        in_view(1804)
        assert page.is_checked("#follow") and not page.locator("#reader input[type=range], #lineProgress").count()
        assert "1804 / 1865 行 · 15:01" in page.inner_text("#lineCount")
        sentence(1804,.5)
        assert "S01" in page.inner_text("#line1804 .role") and "预览" in page.inner_text("#line1804")
        assert "S02" in page.inner_text("#line1805 .role")
        assert page.locator("body").evaluate("e=>e.scrollWidth<=innerWidth")
        assert page.locator("#reader, #lines").evaluate_all("els=>els.every(e=>e.scrollWidth<=e.clientWidth+1)")
        if shots:
            page.locator(".transcript").screenshot(path=shots/f"长逐字稿-{width}.png",animations="disabled")

        paused_seek(901.875)
        sentence(1804,.75)
        paused_seek(902)
        sentence(1805,0)
        paused_seek(902.375)
        assert not progress.count() and not page.locator("#lines .current").count()
        paused_seek(901.75)
        sentence(1804,.5)
        page.locator("#lines").hover()
        page.mouse.wheel(0,-700)
        page.wait_for_function("()=>parseInt(document.querySelector('#lineCount').textContent)<1801")
        assert not page.is_checked("#follow")
        page.mouse.wheel(0,-5600)
        page.wait_for_function("()=>parseInt(document.querySelector('#lineCount').textContent)<1740")
        earlier=position()
        in_view(earlier)
        page.click('[data-op=pane][data-id=notes]')
        page.click('[data-op=pane][data-id=text]')
        in_view(earlier)
        assert position()==earlier and not page.is_checked("#follow")
        page.click("[data-op=firstLine]")
        in_view(1)
        assert position()==1 and not progress.count()
        page.click("[data-op=lastLine]")
        in_view(1865)
        assert position()==1865 and player.evaluate("e=>e.paused && e.currentTime===901.75")

        page.fill("#find","圆桌讨论")
        assert "1 / 2 条结果" in page.inner_text("#lineCount") and entries.count()==2
        page.select_option("#by","S01")
        assert entries.count()==1 and page.inner_text("#line1 mark")=="圆桌讨论"
        page.fill("#find","没有这句话")
        assert not entries.count() and not progress.count() and page.inner_text("#lineCount")=="0 行"
        page.fill("#find","")
        page.select_option("#by","?")
        assert entries.count()==1 and "待核" in page.inner_text("#line3")
        page.click("[data-op=follow]")
        assert page.input_value("#by")=="" and page.is_checked("#follow")
        page.locator("#line1804.current").wait_for()
        in_view(1804)
        sentence(1804,.5)
        page.click("[data-op=firstLine]")
        page.locator("#line1 .word").click()
        page.wait_for_function("()=>document.querySelector('#player').currentTime<5")
        page.click("[data-op=lastLine]")
        page.wait_for_function("()=>document.querySelector('#player').currentTime>1")
        assert position()==1865 and not page.is_checked("#follow")
        page.evaluate("document.querySelector('#player').pause()")
        page.check("#follow")
        page.locator("#lines .current").wait_for()
        assert position()<20 and progress.count()==1
    assert tracks.load(folder,tid)[1]["rows"]==rows

    # Named and anonymous speakers share a text column. A wrapped sentence
    # must keep its timestamp, speaker and edit button on the first line.
    sample=[dict(start=i,end=i+1,text=text,speaker_id=sid) for i,(sid,text) in enumerate([
        ("S1","第一次录节目是什么时候？"),("S2","去年秋天，当时我们还在学校。"),
        ("S1","还记得那天聊了些什么吗？"),("S12","聊了几本喜欢的书。"*12)])]
    named=tracks.register(folder,sample,"fixture",labels={"S1":dict(name="主持人",automatic=False)})
    app.catalog.switch(uid,named["track"],app.detail(uid)["rev"])
    for width in (1280,360):
        page.set_viewport_size({"width":width,"height":820})
        page.evaluate("uid=>openView('detail',{uid,at:1.5})",uid)
        page.locator("#line2.current").wait_for()
        sentence(2,.5)
        layout=entries.evaluate_all("""rows=>rows.map(row=>{
            const text=document.createRange()
            text.selectNodeContents(row.querySelector('.word'))
            const lines=text.getClientRects(), first=lines[0]
            const center=box=>box.top+box.height/2
            const offsets=['.time','.role','.tool'].map(s=>
                Math.abs(center(row.querySelector(s).getBoundingClientRect())-center(first)))
            return {x:first.left,offset:Math.max(...offsets),lines:lines.length}
        })""")
        assert len(layout)==4 and layout[-1]["lines"]>1
        assert max(r["offset"] for r in layout)<=1,layout
        assert max(r["x"] for r in layout)-min(r["x"] for r in layout)<=1,layout
        assert page.locator("#lines").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        if shots:
            page.locator(".transcript").screenshot(path=shots/f"逐字稿对齐-{width}.png",animations="disabled")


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
    config.update(tutorial="skip",model="small",models={"small":"fixture","base":"fixture"},local=True)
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
                retry_controls(page,app,shots)
                grouping_controls(page,app,folder,shots)
                pending_controls(page,app,shots)
                reading_controls(page,app,shots)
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
