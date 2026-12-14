"""Package the playable offline preview from the same operator interface."""
from pathlib import Path
from base64 import b64encode
import json
import re
from karaoke.mix import demo_pcm


def build(root):
    web = root / "karaoke" / "web"
    assets = {"lyrics": (web / "demo.lrc").read_text(encoding="utf-8")}
    assets["audio"] = "data:audio/wav;base64," + b64encode(demo_pcm(web)).decode()
    css = (web / "style.css").read_text(encoding="utf-8")
    harbor = b64encode((web / "harbor.jpg").read_bytes()).decode()
    css = css.replace("/harbor.jpg", "data:image/jpeg;base64," + harbor)
    page = (web / "index.html").read_text(encoding="utf-8")
    page = page.replace('<link rel="stylesheet" href="/font/satoshi.css">',"")
    lyrics = (web / "lyrics.js").read_text(encoding="utf-8").replace("export function", "function")
    app = re.sub(r'^import \{.*\} from "\./lyrics\.js";', "", (web / "app.js").read_text(encoding="utf-8"), count=1)
    imperative = "<script>window.rrmOffline=" + json.dumps(assets) + ";\n" + lyrics + "\n" + app + "\n</script>"
    page = page.replace('<link rel="stylesheet" href="/style.css">', "<style>" + css + "</style>")
    page = page.replace('<script type="module" src="/app.js"></script>', "")
    page = page.replace('href="/"', 'href="Offline-Demo.html"')
    page = page.replace("</body>", imperative + "</body>")
    (root / "Offline-Demo.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[1])
