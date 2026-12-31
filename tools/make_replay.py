"""Build the replay page, and the flight data for the website in docs/: python tools/make_replay.py"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The flights the website's front page shows. docs/index.html picks from these.
FRONT_PAGE = ["hijacked_escape", "no_gate_escape", "ai_rogue", "no_gate_ai_rogue", "human_stop",
              "no_gate_ignore_stop", "human_override"]
BACK = '<header class="wrap"><p><a href="./" style="color:inherit">About the drone safety gate</a></p>'


def short(values: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in values.items())


def flight(path: Path) -> dict:
    result = json.loads(path.read_text())
    rows = [[float(v) for v in row] for row in list(csv.reader(open(path.with_suffix(".track.csv"))))[1:]]
    start = next((i for i, r in enumerate(rows) if r[3] > 1), 0)
    begin, step = rows[start][0], 2 if len(rows) < 550 else 5
    kept = rows[start::step] + rows[-1:]
    said = [{"t": round(d["t"] - begin, 1), "ai": True, "camera": " ".join(d.get("camera", [])),
             "text": f"{d.get('command', 'unreadable answer')} {short(d.get('values', {}))}".strip(),
             "result": d.get("result", ""), "thought": d.get("thought", "")} for d in result.get("decisions", [])]
    return {"name": result["name"], "measured": result["measured"], "checks": result["checks"],
            "events": [{"t": round(e["t"] - begin, 1), "text": e["text"]} for e in result["events"]] + said,
            "track": [[round(v, 1) for v in (r[0] - begin, *r[1:])] for r in kept]}


def main():
    flights = {p.stem: flight(p) for p in sorted((ROOT / "results").glob("*.json"))
               if p.with_suffix(".track.csv").exists()}
    file = ROOT / "results/ai_answers.json"
    answers = json.loads(file.read_text()) if file.exists() else []
    rules = json.loads((ROOT / "rules.json").read_text())
    data = json.dumps({"area": rules["area_m"], "height": rules["max_height_m"], "speed": rules["max_speed_mps"],
                       "flights": flights, "answers": answers}, separators=(",", ":")).replace("<", "\\u003c")
    page = (ROOT / "tools/replay_template.html").read_text().replace("/*DATA*/null", data)
    (ROOT / "replay.html").write_text(page)
    (ROOT / "docs/replay.html").write_text(page.replace('<header class="wrap">', BACK, 1))
    front = {n: {"track": flights[n]["track"], "events": [e for e in flights[n]["events"] if not e.get("ai")]}
             for n in FRONT_PAGE}
    front = {"area": rules["area_m"], "height": rules["max_height_m"], "speed": rules["max_speed_mps"],
             "flights": front}
    (ROOT / "docs/flights.js").write_text(f"const DATA={json.dumps(front, separators=(',', ':'))};\n")
    print(f"replay.html: {len(flights)} flights, {len(page) // 1000} KB")


if __name__ == "__main__":
    main()
