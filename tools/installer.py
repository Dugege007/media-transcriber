"""Build the per-user Windows wizard and embed the *finished* portable ZIP."""
import hashlib
from io import BytesIO
from pathlib import Path
import os
import subprocess
import tempfile
from zipfile import ZipFile


def compiler_path():
    # Prefer Roslyn so rebuilding the manager inside the ZIP is deterministic.
    compiler = os.environ.get("MEDIA_TRANSCRIBER_CSC")
    if not compiler:
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            folder = Path(os.environ.get(var, "")) / "Microsoft Visual Studio"
            found = sorted(folder.glob("*/*/MSBuild/Current/Bin/Roslyn/csc.exe"))
            if found:
                compiler = str(found[-1].resolve())
                break
    if not compiler:
        raise RuntimeError("需要 Visual Studio Build Tools 的 Roslyn csc.exe，可通过 MEDIA_TRANSCRIBER_CSC 指定")
    return compiler


def _compile(icon, payload=None):
    compiler = compiler_path()
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp)
        (out / "icon.ico").write_bytes(icon)
        source = Path(__file__).with_suffix(".cs").read_text(encoding="utf-8")
        args = [compiler, "/nologo", "/optimize+", "/target:winexe", "/platform:x64", "/deterministic+",
                "/win32icon:icon.ico", "/out:wizard.exe", "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll", "/r:System.IO.Compression.dll",
                "/r:System.IO.Compression.FileSystem.dll", "/r:Microsoft.CSharp.dll"]
        if payload is not None:
            (out / "payload.zip").write_bytes(payload)
            args += ["/resource:payload.zip,payload"]
        (out / "wizard.cs").write_text(source.replace("@@PAYLOAD@@",
            hashlib.sha256(payload).hexdigest() if payload is not None else ""), encoding="utf-8-sig")
        subprocess.run([*args, "wizard.cs"], cwd=out, timeout=90, check=True)
        return (out / "wizard.exe").read_bytes()


def build_manager(icon_bytes):
    return _compile(icon_bytes)


def build_installer(portable_zip):
    path = Path(portable_zip)
    payload = path.read_bytes()
    with ZipFile(BytesIO(payload)) as package:
        icon = package.read(path.stem + "/media-transcriber.ico")
        count = len(package.infolist())
        if package.testzip() or path.stem + "/维护音视频转写助手.exe" not in package.namelist():
            raise ValueError("运行包校验不通过或缺少维护工具")
    data = _compile(icon, payload)
    dest = path.with_name(path.stem + "-Setup.exe")
    if dest.exists():
        if dest.read_bytes() != data:
            raise FileExistsError("请更换输出目录，已有其他安装包")
    else:
        with dest.open("xb") as f:
            f.write(data)
    return dict(file=str(dest), sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), files=count)
