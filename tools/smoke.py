"""Run the source bundle without external packages, stored media, or a network connection."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

APP = Path(__file__).resolve().parents[1] / "app"


def smoke():
    with tempfile.TemporaryDirectory() as root:
        common=[sys.executable,"-B","-X","utf8",str(APP/"studio.py"),"--isolated",
                "--home",str(Path(root)/"测试资料"),"--state",str(Path(root)/"settings")]
        def request(*args, data=None):
            utf=json.dumps(data,ensure_ascii=False).encode() if data is not None else b""
            return json.loads(subprocess.check_output([*common,*args],input=utf,timeout=30))
        result=request("doctor")
        assert not result["api"] and not result["local"]
        assert not result["cloud"]["profiles"] and not result["cloud"]["default"]
        assert {"doubao","bailian","openai","compatible","review"} <= result["cloud"]["services"].keys()
        assert not request("list")["items"]
        series=request("call","newSeries",data={"title":"示例节目"})["series"]
        assert request("list")["series"][series]["title"]=="示例节目"
        config=request("config")["mcpServers"]["media-transcriber"]
        assert config["args"][-1]=="mcp"
        spec={"jsonrpc":"2.0","id":1,"method":"tools/list"}
        answer=request("mcp",data=spec)
        assert {t["name"] for t in answer["result"]["tools"]} == {
            "media_transcriber_find", "media_transcriber_lines", "media_transcriber_notes"
        }
        print("OK: isolated CLI, Unicode series and read-only MCP")


if __name__=="__main__":
    smoke()
