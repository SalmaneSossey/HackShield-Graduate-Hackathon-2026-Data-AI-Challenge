"""Export the demo as static files: every scenario is run once through the real pipeline and its
response and media are saved, so the page can replay them without a server.

    python app/export_static.py OUT_DIR
"""
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402

MEDIA = re.compile(r"^/media/([0-9a-f]+)/(.+)$")


def main(out):
    out = Path(out)
    shutil.rmtree(out, ignore_errors=True)
    (out / "api" / "run").mkdir(parents=True)
    html = (server.WEB / "index.html").read_text(encoding="utf-8")
    (out / "index.html").write_text(html.replace("<head>", "<head>\n<script>window.VC_STATIC=true</script>", 1), encoding="utf-8")
    scenarios = server.available_scenarios()   # includes the VehiDE photo scenarios when photos are present (Apache 2.0)
    (out / "api" / "scenarios.json").write_text(json.dumps([{k: v for k, v in s.items() if k not in ("mutate", "source")}
                                                            for s in scenarios], ensure_ascii=False))
    (out / "api" / "metrics.json").write_text(json.dumps(server.metrics(), ensure_ascii=False))

    def localise(url, scenario):
        match = MEDIA.match(url or "")
        if not match:
            return url
        source = server.WORKSPACES[match[1]] / match[2]
        target = out / "media" / scenario / match[2]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, target)
        return f"media/{scenario}/{match[2]}"

    for scenario in scenarios:
        print("running", scenario["id"], flush=True)
        data = server.run_scenario(scenario["id"])
        data["media"] = {k: localise(v, scenario["id"]) for k, v in data["media"].items()}
        for doc in data["documents"]:
            doc["image"] = localise(doc["image"], scenario["id"])
        (out / "api" / "run" / f"{scenario['id']}.json").write_text(json.dumps(data, ensure_ascii=False))
    print("exported", len(scenarios), "scenarios to", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "site")
