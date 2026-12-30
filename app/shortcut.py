"""Create one shortcut to the unpacked application with no service or startup registration."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys

# Use the current user's actual Desktop known folder (may be redirected) and a literal path.
# Use an environment variable for each path. Neither is PowerShell source.
COMMAND = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$root = $env:MEDIA_TRANSCRIBER_PORTABLE_ROOT
$dest = $env:MEDIA_TRANSCRIBER_SHORTCUT_DIRECTORY
if (-not $dest) { $dest = [Environment]::GetFolderPath('DesktopDirectory') }
if (-not $dest -or -not (Test-Path -LiteralPath $dest -PathType Container)) { exit 4 }
$file = Join-Path $dest '音视频转写助手.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($file)
$target = Join-Path $root 'runtime\pythonw.exe'
$argsForStudio = '-B -X utf8 "' + (Join-Path $root 'app\studio.py') + '" --isolated open'
$icon = (Join-Path $root 'media-transcriber.ico') + ',0'
if (Test-Path -LiteralPath $file) {
    if ($shortcut.TargetPath -ne $target -or $shortcut.Arguments -ne $argsForStudio) { exit 3 }
} else {
    $shortcut.TargetPath = $target
    $shortcut.Arguments = $argsForStudio
    $shortcut.WorkingDirectory = $root
    $shortcut.IconLocation = $icon
    $shortcut.Description = '音视频转写助手 · Media Transcriber'
    $shortcut.Save()
}
$check = $shell.CreateShortcut($file)
if ($check.TargetPath -ne $target -or $check.Arguments -ne $argsForStudio) { exit 5 }
[Console]::WriteLine($file)
"""


def create(root, directory=None):
    if os.name != "nt":
        raise ValueError("创建桌面快捷方式需要 Windows")
    root = root.resolve(strict=True)
    for rel in ("runtime/pythonw.exe", "app/studio.py", "media-transcriber.ico"):
        f = root / rel
        if f.is_symlink() or not f.is_file() or not f.resolve().is_relative_to(root):
            raise ValueError("请先把压缩包完整解压到固定文件夹")
    runner = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, MEDIA_TRANSCRIBER_PORTABLE_ROOT=str(root),
               MEDIA_TRANSCRIBER_SHORTCUT_DIRECTORY=str(directory.resolve(strict=True)) if directory else "")
    res = subprocess.run([str(runner), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                          "-Command", COMMAND], capture_output=True, env=env, timeout=30,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    if res.returncode == 3:
        raise ValueError("已保留桌面上同名的其他快捷方式。可以先给旧快捷方式改名，再重试。")
    if res.returncode or not res.stdout.strip():
        raise ValueError("无法创建快捷方式。请核对桌面写入权限，也可以直接运行「打开音视频转写助手.cmd」。")
    dest = Path(res.stdout.decode("utf-8-sig").strip())
    if not dest.is_file() or dest.name != "音视频转写助手.lnk":
        raise ValueError("未能核实桌面快捷方式")
    return str(dest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, help="指定一个已存在的测试目录")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        output = {"shortcut":create(Path(__file__).resolve().parents[1], args.directory)}
        message = "已核对音视频转写助手快捷方式。\n" + output["shortcut"] + "\n\n请保留解压后的程序目录。"
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "请确认已完整解压，且允许创建桌面快捷方式。"
        output = {"error":message}
    if args.json or os.name != "nt":
        print(json.dumps(output,ensure_ascii=False))
    else:
        ctypes.windll.user32.MessageBoxW(None, message, "音视频转写助手", 16 if "error" in output else 64)
    return int("error" in output)


if __name__ == "__main__":
    sys.exit(main())
