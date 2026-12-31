"""Offline Chrome checks for podcast naming. No account, website or downloader required."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from browser_checks import action, clips, isolated, AUDIO, EXTRA, PAGE

EP = "1234567890abcdef01234567"
SHOW = "9876543210abcdefabcdef00"
OTHER = "b"*24
LIGHT = "https://xyz.sorosliu.xyz"
PUBLIC = "https://www.xiaoyuzhoufm.com"
DETAIL = PUBLIC+"/episode/"+EP
TRACK = "https://media.xyzcdn.net/"+SHOW+"/recording12345.m4a"
TITLE = "Vol.38 夏日凉风"
PODCAST = "海边散步"


def light(eid=EP, episode=TITLE, title=TITLE, playing=True):
    # The player has a marquee (including a visual duplicate), no show name,
    # and the global H1 is the brand. Details belong to a different DOM tree.
    return f"""<title>播放器</title><h1 class="sidebar__brand">站点</h1>
    <div class="article__head"><h2 class="page-title">{title}</h2>
    <p class="muted article__meta"><a class="podcast-link" href="/podcast/{SHOW}">{PODCAST}</a></p></div>
    <div class="player"><div class="player__info"><a class="player__title-link"
    href="/episode/{eid}?omit=test"><span class="marquee player__title"><span class="marquee__track">
    <span class="marquee__text">{episode}</span><span aria-hidden="true">{episode}</span>
    </span></span></a></div><button class="player__play" aria-label="{'暂停' if playing else '播放'}"></button></div>"""


def public(url=TRACK, detail="1分钟", show=PODCAST, title=TITLE, canonical=DETAIL):
    return f"""<title>{title}</title><link rel="canonical" href="{canonical}">
    <meta property="og:audio" content="{url}">
    <main><h1 class="title">{title}</h1><div class="podcast-title">
    <a class="name" href="/podcast/{SHOW}">{show}</a></div>
    <div class="info">{detail}</div></main>"""


def fixture(ctx, fixtures):
    # Let Chrome choose the real relative filename, not a Playwright download GUID.
    cdp = ctx.browser.new_browser_cdp_session()
    cdp.send("Browser.setDownloadBehavior", {"behavior": "default"})
    cdp.detach()
    pages = {"light":light(), "public":public(), "calls":[], "headers":[]}

    def dispatch(route):
        r = route.request
        if r.url.startswith(LIGHT+"/episode/"):
            return route.fulfill(content_type="text/html; charset=utf-8", body=pages["light"])
        if r.url in (TRACK, DETAIL):
            pages["calls"].append(r.url)
            pages["headers"].append(r.all_headers())
            if r.url == TRACK:
                return route.fulfill(content_type="audio/mp4", body=fixtures[AUDIO][1])
            return route.fulfill(content_type="text/html; charset=utf-8", body=pages["public"])
        return route.abort()

    for host in [LIGHT, PUBLIC, "https://media.xyzcdn.net"]:
        ctx.route(host+"/**", dispatch)
    return pages


def opened(ctx, worker, url):
    page = ctx.new_page()
    page.goto(url)
    panel = action(ctx, worker, page)
    panel.set_default_timeout(6000)
    panel.locator("#podcast").wait_for()
    assert not panel.evaluate("document.body.innerText.includes('omit=test')")
    return page, panel


def saved(panel, target, expected):
    panel.locator("#reveal").wait_for()
    assert "已保存至" in panel.locator("#podcastStatus").inner_text(), panel.locator("#podcastStatus").inner_text()
    assert target.is_file() and target.read_bytes() == expected, target.name
    assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")


def wait_until(page, condition):
    deadline = time.monotonic()+6
    while time.monotonic() < deadline:
        if condition():
            return
        page.wait_for_timeout(60)
    raise AssertionError("Timeout waiting for browser result")


def folder_recovery(panel, original, expected, screens):
    # No real user picker or directory. Exercise Chrome's actual directory and
    # writable handles in origin-private storage, with the chooser substituted.
    panel.evaluate("""async () => {
        const fs = await navigator.storage.getDirectory()
        window.library = await fs.getDirectoryHandle('小宇宙',{create:true})
        window.choices = ['cancel','wrong','copy','copy']
        window.showDirectoryPicker = async options => {
          if (!navigator.userActivation.isActive || options.mode!=='readwrite' ||
              options.startIn!=='downloads') throw Error('unexpected picker')
          const choice = choices.shift()
          if (choice==='cancel') throw new DOMException('cancel','AbortError')
          return choice==='wrong' ? fs : library
        }
    }""")
    button = panel.locator("#folderCopy:enabled")
    for message in ("已取消选择","请选择「小宇宙」","已写入 小宇宙/午后故事/听风.m4a",
                    "已写入 小宇宙/午后故事/听风 (1).m4a"):
        button.click()
        panel.locator("#folderStatus").filter(has_text=message).wait_for()
    assert panel.evaluate("""async () => {
        const dir = await library.getDirectoryHandle('午后故事')
        const source = new Uint8Array(await document.getElementById('podcastFile').files[0].arrayBuffer())
        for (const name of ['听风.m4a','听风 (1).m4a']) {
          const file = await (await dir.getFileHandle(name)).getFile()
          const copy = new Uint8Array(await file.arrayBuffer())
          if (copy.length!==source.length || copy.some((b,i)=>b!==source[i])) return false
        }
        const fs = await navigator.storage.getDirectory()
        for await (const key of fs.keys()) if (key!=='小宇宙') return false
        return !choices.length
    }""")
    assert original.read_bytes() == expected
    assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
    if screens:
        panel.locator("#folderStatus").scroll_into_view_if_needed()
        panel.screenshot(path=screens/"folder-copy.png")
    print("PASS mock picker: cancel, wrong folder, two byte-exact numbered copies in private storage")


def exercise(ctx, worker, folder, fixtures, pages, screens):
    out = folder/"downloads"
    target = out/"小宇宙"/PODCAST
    match = LIGHT+"/episode/"+EP
    page, panel = opened(ctx, worker, match)
    try:
        panel.locator("#cancelReceive").wait_for()
        assert panel.locator("#showName").input_value() == PODCAST
        assert panel.locator("#fromPage").is_disabled() and panel.locator("#fromPlayer").is_disabled()
        assert panel.locator("#episodeName").input_value() == TITLE
        assert panel.locator("#official").get_attribute("href") == DETAIL
        assert not pages["calls"]
        # No rewrite of an ordinary browser download while a helper is armed.
        page.evaluate("""() => {const a=document.createElement('a'); a.download='unrelated.txt';
            a.href=URL.createObjectURL(new Blob(['ok'],{type:'text/plain'})); a.click()}""")
        wait_until(panel, lambda:(out/"unrelated.txt").exists())
        assert (out/"unrelated.txt").read_bytes() == b"ok"
        assert panel.locator("#cancelReceive").is_visible()
        assert panel.locator("#publicConsent").is_hidden()
        assert panel.locator("#published").is_enabled()
        # Interleave an unnamed Blob of the same type from this extension.
        # Chrome generates its own name. Only the exact target may be routed.
        panel.evaluate("""() => {
          const api = chrome.downloads
          const original = api.download.bind(api)
          api.download = async options => {
            api.download = original
            if (!api.onDeterminingFilename.hasListeners()) throw Error('no listener')
            const url = URL.createObjectURL(new Blob(['separate'],{type:'audio/mp4'}))
            await original({url,saveAs:false})
            return original({...options,filename:'generic.m4a'})
          }
        }""")
        panel.locator("#published").click()
        saved(panel, target/(TITLE+".m4a"), fixtures[AUDIO][1])
        wait_until(panel, lambda:any(out.glob("*.m4a")))
        secondary, = out.glob("*.m4a")
        assert secondary.read_bytes()==b"separate" and TITLE not in secondary.name
        assert not (out/"generic.m4a").exists()
        assert pages["calls"] == [DETAIL, TRACK], pages["calls"]
        assert all(not (set(h)&{"cookie","authorization","referer"}) for h in pages["headers"])
        if screens:
            panel.screenshot(path=screens/"public-result.png")
        print("PASS automatic arm, unrelated download, one-click public listing and byte-exact M4A")
        panel.locator("#receive").click()
        panel.locator("#cancelReceive").wait_for()
        page.locator(".player__title-link").evaluate(f"a=>a.href='/episode/{OTHER}'")
        panel.locator("#cancelReceive").wait_for(state="hidden")
        assert "已变" in panel.locator("#podcastStatus").inner_text()
        assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
        panel.locator("#scan").click()
        panel.locator("#sourceChoice").wait_for()
        assert panel.locator("#receive").is_disabled()
        page.locator(".player__title-link").evaluate("""a=>{
          a.querySelector('.marquee__text').textContent='第12期 另一个播客 - 雨后'}""")
        panel.locator("#scan").click()
        panel.locator("#playerTitle:has-text('雨后')").wait_for()
        if screens:
            panel.screenshot(path=screens/"mismatch.png")
        panel.locator("#fromPlayer").check()
        assert panel.locator("#showName").input_value() == "另一个播客"
        assert panel.locator("#official").get_attribute("href") == PUBLIC+"/episode/"+OTHER
        panel.locator("#fromPage").check()
        assert panel.locator("#showName").input_value() == PODCAST
        assert panel.locator("#official").get_attribute("href") == DETAIL
        assert panel.locator("#episodeName").input_value() == TITLE
        panel.locator("#receive").click()
        panel.locator("#cancelReceive").click()
        panel.locator("#receive:enabled").wait_for()
        assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
        print("PASS switched episode, equal titles with different IDs, source choice and cancellation")
        panel.locator("#copyOption summary").click()
        fake = folder/"Vol.42 午后故事 - 听风.mp3"
        fake.write_bytes(fixtures[AUDIO][1])
        picker = panel.locator("#podcastFile")
        picker.set_input_files(fake)
        panel.locator("#fileName").click()
        path = out/"小宇宙"/"午后故事"
        assert ".m4a" in panel.locator("#fileHint").inner_text()
        for suffix in (""," (1)"):
            panel.locator("#saveCopy:enabled").click()
            saved(panel, path/(fake.stem+suffix+".m4a"), fixtures[AUDIO][1])
        assert fake.read_bytes() == fixtures[AUDIO][1]
        if screens:
            panel.locator("#copyOption").scroll_into_view_if_needed()
            panel.screenshot(path=screens/"local-copy.png")
        panel.locator("#episodeName").fill("听风")
        # Feed just this operation a mismatching receipt. No absolute path
        # from download history should appear in the panel.
        panel.evaluate("""() => {
            const api = chrome.downloads, original = api.search.bind(api)
            api.search = async query => {
              const [item] = await original(query)
              if (item.state!=='complete') return [item]
              api.search = original
              document.getElementById('copyOption').open = false
              return [{...item,filename:'/sensitive/folder/generic.m4a'}]
            }
        }""")
        panel.locator("#saveCopy:enabled").click()
        panel.locator("#podcastStatus").filter(has_text="名称或目录与预览不同").wait_for()
        assert panel.locator("#copyOption").evaluate("e=>e.open")
        assert panel.locator("#reveal").is_visible()
        assert "sensitive" not in panel.locator("body").inner_text()
        assert (path/"听风.m4a").read_bytes()==fixtures[AUDIO][1]
        folder_recovery(panel,fake,fixtures[AUDIO][1],screens)
        assert not (path/"听风 (1).m4a").exists()
        picker.set_input_files(folder/"talk.mp3")
        panel.locator("#episodeName").fill('夏天: 一/二')
        panel.locator("#saveCopy:enabled").click()
        saved(panel, path/"夏天： 一 - 二.mp3", fixtures[EXTRA][1])
        fake.write_bytes(fixtures[PAGE+"/video"][1])
        picker.set_input_files(fake)
        panel.locator("#fileHint:has-text('无法识别')").wait_for()
        assert panel.locator("#saveCopy").is_disabled()
        assert pages["calls"] == [DETAIL, TRACK]
        print("PASS mislabeled local AAC copy, original unchanged, conflict suffix, MP3 and video rejection")
    finally:
        panel.close()
        page.close()

    for doc, reason in [(light(playing=False),"paused"),(light(title="另一集"),"conflicting title")]:
        pages["light"] = doc
        page, panel = opened(ctx, worker, match)
        assert panel.locator("#cancelReceive").is_hidden(), reason
        assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
        assert panel.locator("#publicOption").is_hidden()
        panel.close()
        page.close()

    paid_title = "第52期 付费专享"
    pages["light"] = light(title=paid_title, episode=paid_title)
    pages["calls"].clear()
    page, panel = opened(ctx, worker, match)
    panel.locator("#cancelReceive").wait_for()
    assert panel.locator("#publicOption").is_hidden()
    assert paid_title in panel.locator("#route").inner_text()
    panel.locator("#copyOption summary").click()
    panel.locator("#receive:enabled").wait_for()
    assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
    assert not pages["calls"]
    panel.close()
    page.close()
    print("PASS matched restricted title enables naming only, opening local copy detaches receiver")

    pages["light"] = light()
    page, panel = opened(ctx, worker, match)
    panel.locator("#cancelReceive").wait_for()
    other = ctx.new_page()
    other.bring_to_front()
    panel.locator("#receive:enabled").wait_for()
    assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
    other.close()
    page.bring_to_front()
    panel.locator("#receive").click()
    panel.locator("#cancelReceive").wait_for()
    panel.evaluate("()=>{const now=Date.now(); Date.now=()=>now+181000}")
    panel.locator("#receive:enabled").wait_for()
    assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
    panel.locator("#receive").click()
    panel.locator("#cancelReceive").wait_for()
    page.goto(match+"?different")
    panel.locator("#podcast").wait_for(state="hidden")
    assert not panel.evaluate("chrome.downloads.onDeterminingFilename.hasListeners()")
    panel.close()
    page.close()
    print("PASS paused and same-ID title mismatch do not arm, tab switch, simulated timeout and navigation detach")

    pages["calls"].clear()
    page, panel = opened(ctx, worker, match)
    panel.locator("#cancelReceive").wait_for()
    for doc in [public(detail="试听 10分钟"),public(title="不同标题"),public(show="不同栏目"),
                public(canonical=DETAIL+'?other'),public(url=TRACK+'?ticket=test'),
                public(url=TRACK.replace(SHOW,OTHER)),public(url="https://example.invalid/a.mp3")]:
        pages["public"] = doc
        panel.locator("#published:enabled").click()
        panel.locator("#podcastStatus:has-text('未提供匹配')").wait_for()
        assert pages["calls"] == [DETAIL]
        pages["calls"].clear()
    pages["public"] = public(detail="100分钟")
    panel.locator("#published:enabled").click()
    panel.locator("#podcastStatus:has-text('时长与官网')").wait_for()
    assert pages["calls"] == [DETAIL, TRACK]
    assert len(list(target.iterdir())) == 1
    panel.close()
    page.close()
    print("PASS no audio for preview, different show, title, canonical ID, host or token; reject short body")

    pages["public"] = public(detail="<span>试听</span> 10分钟")
    page, panel = opened(ctx, worker, DETAIL)
    assert panel.locator("#publicOption").is_hidden()
    panel.close()
    page.close()
    pages["public"] = public()
    page, panel = opened(ctx, worker, DETAIL)
    assert panel.locator("#published").is_disabled()
    pages["calls"].clear()
    panel.locator("#openRights").check()
    page.locator(".info").evaluate("node=>node.textContent='试听 1分钟'")
    panel.locator("#published").click()
    panel.locator("#podcastStatus:has-text('已变化')").wait_for()
    assert not pages["calls"] and panel.locator("#published").is_disabled()
    page.locator(".info").evaluate("node=>node.textContent='1分钟'")
    panel.locator("#scan").click()
    panel.locator("#publicOption").wait_for()
    panel.locator("#openRights").check()
    panel.locator("#published").click()
    saved(panel, target/(TITLE+" (1).m4a"), fixtures[AUDIO][1])
    assert len(list(out.rglob("*.crdownload"))) == 0
    panel.close()
    page.close()
    print("PASS official episode fallback, initial and late preview refused, duplicate retained")


def main():
    args = ArgumentParser()
    args.add_argument("--browser",type=Path)
    args.add_argument("--screens",type=Path,help="optional screenshots of synthetic fixtures only")
    options = args.parse_args()
    if options.screens:
        options.screens.mkdir(exist_ok=True,parents=True)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw, TemporaryDirectory() as temp:
        root = Path(temp)
        fixtures = clips(root)
        for direct in (False,True):
            folder = root/("allowed" if direct else "denied")
            prefs = folder/"profile"/"Default"
            prefs.mkdir(parents=True)
            out = folder/"downloads"
            out.mkdir()
            (prefs/"Preferences").write_text(json.dumps({"download":{"default_directory":str(out),
                "prompt_for_download":False}}),encoding="utf8")
            with isolated(pw,folder,options.browser,fixtures,direct=direct) as (ctx,worker,_):
                pages = fixture(ctx,fixtures)
                if not direct:
                    page, panel = opened(ctx, worker, LIGHT+"/episode/"+EP)
                    assert panel.locator("#cancelReceive").is_hidden()
                    panel.evaluate("()=>{chrome.permissions.request=async()=>false}")
                    panel.locator("#receive").click()
                    panel.locator("#podcastStatus:has-text('未获授权')").wait_for()
                    assert not pages["calls"] and not list(out.iterdir())
                    panel.close()
                    page.close()
                    print("PASS stock permissions and simulated permission denial")
                else:
                    (folder/"talk.mp3").write_bytes(fixtures[EXTRA][1])
                    exercise(ctx, worker, folder, fixtures, pages, options.screens)
    print("PASS podcast browser checks")


if __name__ == "__main__":
    main()
