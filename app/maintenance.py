"""Private line protocol for the interactive Windows setup and maintenance wizard."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
from video_learning.core import Problem, digest, encoded, fingerprint, read, require, save  # noqa: E402
from video_learning.desk import maintenance as m  # noqa: E402


def register(root, row, folders):
    import shortcut
    messages = []
    # Never expose a shortcut pointing at a failed install. Stage it on its
    # destination volume and publish by non-overwriting rename after registration.
    with ExitStack() as stack:
        staged = {}
        for folder in folders:
            dest = folder / "音视频转写助手.lnk"
            if dest.exists():
                messages.append("已保留同名快捷方式 " + str(dest))
                continue
            try:
                temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=folder, ignore_cleanup_errors=True)))
                shortcut.create(root, temp)
                link = temp / dest.name
                row["links"][str(dest)] = fingerprint(link)
                staged[dest] = link
            except (ValueError, OSError):
                messages.append("未能创建快捷方式，可从程序目录启动。" + str(folder))
        save(root / m.RECEIPT, row)
        register_values(root)
        for dest, link in staged.items():
            try:
                if dest.exists():
                    raise FileExistsError()
                link.rename(dest)
            except OSError:
                messages.append("未能发布快捷方式，已保留原位置内容。" + str(dest))
    return messages


def register_values(root):
    import winreg
    reg = m.REGISTRY
    record = root / m.RECEIPT
    props = dict(DisplayName="音视频转写助手", DisplayVersion=m.VERSION,
                 DisplayIcon=str(root / "media-transcriber.ico"), InstallLocation=str(root),
                 UninstallString='"' + str(root / m.MANAGER) + '"', ReceiptDigest=fingerprint(record))
    old = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg):
            fresh = False
    except FileNotFoundError:
        fresh = True
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg) as k:
            for name, value in props.items():
                try:
                    previous = winreg.QueryValueEx(k, name)
                except FileNotFoundError:
                    previous = None
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
                old[name] = previous
    except OSError:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
                for name, former in reversed(old.items()):
                    try:
                        if winreg.QueryValueEx(k, name) != (props[name], winreg.REG_SZ):
                            continue
                        if former:
                            winreg.SetValueEx(k, name, 0, former[1], former[0])
                        else:
                            winreg.DeleteValue(k, name)
                    except FileNotFoundError:
                        pass
                empty = winreg.QueryInfoKey(k)[:2] == (0, 0)
            if fresh and empty:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, reg)
        except FileNotFoundError:
            pass
        raise


def recycle(action):
    """Only the visible WinForms process can carry out an approved shell operation."""
    print(json.dumps({"recycle": action}), flush=True)
    return sys.stdin.buffer.readline().strip() == b"OK"


def remove(root, request):
    import winreg
    plan = m.preview(root)
    require(digest(encoded(plan)) == request["key"], "资料或组件发生变化，请重新打开维护器确认")
    selected = [a for a in plan["actions"] if a["key"] in request["selected"]]
    require(selected, "未选择任何可处理的内容")
    if any(a["path"] == str(root) for a in selected):
        require(all(path in {a["path"] for a in selected} for path in plan["activeGrants"]),
                "仍有生效的 MCP 授权。请勾选移除 AI 连接，或在工作台先撤销授权后再卸载程序。")
    if any(a["group"] == "library" for a in selected):
        require(request.get("confirmation") == Path(plan["home"]).name, "资料库名称确认不匹配")
    removed = []
    home, state = Path(plan["home"]), Path(plan["state"])
    with m.idle(home, state) as library_lock:
        again = m.preview(root)
        require(again == plan, "资源状态已变更，请重新打开维护器")
        for action in sorted(selected, key=lambda a: (a["path"] == str(root), a["group"] == "app")):
            path = m.actual(action["path"])
            if path == root:
                m.verify_app(root, m.receipt(root))
            if path == home:
                _, members = m.library_details(home)
                require(m.signature(home, members) == action["key"], "资料库已变化，请重新确认")
                # Windows cannot move a tree containing our open .lock file.
                # Keep the session/registration locks until the shell returns.
                library_lock.close()
            if not recycle(action) or path.exists():
                return {"message": "未能确认安全回收，已停止，请关闭占用后重试。\n保留 " + str(path) +
                        "\n已处理\n" + "\n".join(removed)}
            removed.append(str(path))
            if path == root and plan["installed"]:
                if m.registry().get("InstallLocation") == str(root):
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, m.REGISTRY)
    return {"message": "已移至回收站\n" + "\n".join(removed)}


def run(request):
    op = request["op"]
    if op == "defaults":
        return m.defaults()
    root = Path(request["root"])
    if op == "install":
        messages = []
        folders = [Path(x) for x in request["folders"]]
        def commit(target, row):
            messages.extend(register(target, row, folders))
        result = m.install(APP.parent, root, Path(request["state"]), Path(request["home"]), commit)
        if result["backup"]:
            messages.append("原版本保留在 " + result["backup"])
        return {"message": "安装完成 · " + result["version"] + "\n" + str(root) + "\n" + "\n".join(messages)}
    if op == "preview":
        plan = m.preview(root)
        return dict(**plan, key=digest(encoded(plan)))
    if op == "remove":
        return remove(root, request)
    raise Problem("不支持该维护操作")


if __name__ == "__main__":
    try:
        result = run(json.loads(sys.stdin.buffer.readline(100_000)))
    except Problem as exc:
        result = {"error": str(exc)}
    except OSError as exc:
        result = {"error": "操作系统拒绝访问，请检查文件占用、目录权限和空间。错误号 " + str(exc.errno)}
    except (ValueError, KeyError, TypeError, AttributeError):
        result = {"error": "文件内容无效，请核对完整运行包、安装位置和版本。"}
    print(json.dumps(result), flush=True)
