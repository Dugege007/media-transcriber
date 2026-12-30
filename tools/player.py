"""Optional local WinRT bridge. Source users may build into the ignored build directory."""
import os
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from .installer import compiler_path
else:
    from installer import compiler_path


def build_player():
    x86 = Path(os.environ["ProgramFiles(x86)"])
    sdk = x86 / "Windows Kits/10/UnionMetadata"
    versions = sorted(sdk.glob("10.*/Windows.winmd"), key=lambda p: tuple(map(int, p.parent.name.split("."))))
    if not versions:
        raise RuntimeError("需要 Windows 10/11 SDK 的 Windows.winmd")
    fx = x86 / "Reference Assemblies/Microsoft/Framework/.NETFramework/v4.8/Facades"
    runtime = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    refs = [versions[-1], runtime / "System.Runtime.WindowsRuntime.dll", fx / "System.Runtime.dll",
            fx / "System.Runtime.InteropServices.WindowsRuntime.dll", "System.Web.Extensions.dll",
            "System.Drawing.dll"]
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = Path(__file__).with_suffix(".cs").read_text(encoding="utf-8")
        (root / "player.cs").write_text(source, encoding="utf-8-sig")
        subprocess.run([compiler_path(), "/nologo", "/optimize+", "/deterministic+", "/platform:x64",
                        "/target:exe", "/out:player.exe", *(f"/r:{r}" for r in refs), "player.cs"],
                       cwd=root, timeout=60, check=True)
        return (root / "player.exe").read_bytes()


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "build/player.exe"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(build_player())
    print(out)
