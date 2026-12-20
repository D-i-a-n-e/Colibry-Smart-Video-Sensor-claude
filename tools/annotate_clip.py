#!/usr/bin/env python3
"""Annotate the entries / exits of clips recorded with tools/live_web.py.

    uv run python tools/annotate_clip.py            # then open http://127.0.0.1:8001

A clip is a folder dataset/clips/<place>_<time>/ (frames/, frames.jsonl, dets.jsonl,
uart.jsonl). For each person who crosses the counting line, go to the frame where the
centre of their body passes the red line and press:

    E  (or Up)    entry : the person moves to the LEFT of the image (firmware: EG_COUNT_INVERT 1)
    S  (or Down)  exit  : the person moves to the RIGHT of the image
    Delete        removes the event closest to the current frame

Left / Right: one frame; Shift+Left / Shift+Right: 10 frames; Space: play / pause.
The board's boxes are hidden by default so they do not bias the annotation (B shows them).
"Save" writes truth.json next to the frames; "done" marks the clip as fully annotated
(only done clips are scored by tools/clip_report.py).
"""
import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[1]
CLIPS = ROOT / "dataset" / "clips"
sys.path.insert(0, str(Path(__file__).resolve().parent))


def clip_dirs(root: Path):
    """Clip folders under root, at any depth: dataset/clips/<model>_<fps>fps/<clip>/
    (one sub-folder per recording configuration), or a single sub-folder."""
    return sorted(p.parent for p in root.rglob("frames.jsonl")) if root.exists() else []


def clip_id(root: Path, d: Path):
    """URL-safe id of a clip below root (its relative path, '/' encoded)."""
    return quote(d.relative_to(root).as_posix(), safe="")


def read_jsonl(p: Path):
    if not p.exists():
        return []
    out = []
    for ln in p.read_text().splitlines():
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:      # last line cut by Ctrl+C
            pass
    return out


def clip_meta(d: Path):
    frames = read_jsonl(d / "frames.jsonl")
    dets = {f["frame"]: f for f in read_jsonl(d / "dets.jsonl")}
    for f in frames:
        det = dets.get(f.get("board_frame"))
        f["boxes"] = det.get("boxes", []) if det else None
        f["board_in"] = det["in"] if det else None
        f["board_out"] = det["out"] if det else None
    truth = json.loads((d / "truth.json").read_text()) if (d / "truth.json").exists() else None
    start = read_jsonl(d / "clip.jsonl")
    line_x = next((e.get("line_x") for e in start if e.get("event") == "start"), 80) or 80
    return {"name": d.name, "frames": frames, "truth": truth, "line_x": line_x}


INDEX = """<!doctype html><meta charset="utf-8"><title>Clips</title>
<style>body{font:15px system-ui;margin:2em;background:#111;color:#eee}a{color:#8cf}
td,th{padding:4px 12px;text-align:left}</style>
<h1>Clips</h1><table><tr><th>clip</th><th>frames</th><th>truth</th></tr>%s</table>
<p>Folder: %s</p>"""

PAGE = r"""<!doctype html><meta charset="utf-8"><title>Annotate __NAME__</title>
<style>
body{font:15px system-ui;margin:1em;background:#111;color:#eee}
canvas{image-rendering:pixelated;border:1px solid #444;background:#000}
button{font:inherit;padding:4px 10px;margin:2px}
.ev{cursor:pointer}.ev:hover{text-decoration:underline}
.in{color:#6f6}.out{color:#fb6}.k{background:#333;padding:0 5px;border-radius:3px}
#wrap{display:flex;gap:1.5em;align-items:flex-start}
</style>
<a href="/">&larr; clips</a> <b>__NAME__</b>
<div id="wrap"><div>
<canvas id="c" width="640" height="480"></canvas><br>
<input id="slider" type="range" min="0" value="0" style="width:640px"><br>
<span id="pos"></span>
</div><div>
<p><span class="k">E</span>/<span class="k">&uarr;</span> <b class="in">entry</b> (moves to the image LEFT) &nbsp;
<span class="k">S</span>/<span class="k">&darr;</span> <b class="out">exit</b> (moves to the image RIGHT)<br>
<span class="k">&larr;</span><span class="k">&rarr;</span> 1 frame, +Shift 10 &nbsp; <span class="k">Space</span> play &nbsp;
<span class="k">Del</span> remove nearest &nbsp; <span class="k">B</span> board boxes</p>
<p>Mark the frame where the body centre crosses the red line.</p>
<p><b>Entries <span id="nin">0</span> · exits <span id="nout">0</span></b></p>
<div id="events"></div>
<p>Notes:<br><textarea id="notes" rows="3" cols="40"></textarea></p>
<p><label><input type="checkbox" id="done"> done (every crossing of the clip is marked)</label></p>
<button id="save">Save</button> <span id="saved"></span>
</div></div>
<script>
const NAME = "__NAME__";
let M, i = 0, events = [], boxes = false, playing = null, dirty = false;
const c = document.getElementById("c"), g = c.getContext("2d"), sl = document.getElementById("slider");
const imgs = {};
function img(k) { const f = M.frames[k].file; if (!imgs[f]) { imgs[f] = new Image(); imgs[f].src = `/img/${NAME}/${f}`; } return imgs[f]; }
function draw() {
  const f = M.frames[i], im = img(i);
  if (!im.complete) { im.onload = draw; return; }
  g.drawImage(im, 0, 0, 640, 480);
  g.strokeStyle = "#f33"; g.lineWidth = 2; g.beginPath(); g.moveTo(M.line_x * 4, 0); g.lineTo(M.line_x * 4, 480); g.stroke();
  if (boxes && f.boxes) { g.strokeStyle = "#3f6"; for (const b of f.boxes) {
      g.strokeRect(b.x0 * 4, b.y0 * 4, (b.x1 - b.x0) * 4, (b.y1 - b.y0) * 4); } }
  for (const e of events) if (e.seq === f.seq) { g.fillStyle = e.dir === "in" ? "#6f6" : "#fb6";
      g.font = "bold 28px system-ui"; g.fillText(e.dir === "in" ? "← ENTRY" : "EXIT →", 10, 34); }
  const t0 = M.frames[0].t;
  document.getElementById("pos").textContent = `frame ${i + 1}/${M.frames.length} · ${(f.t - t0).toFixed(1)} s · board frame ${f.board_frame ?? "-"}` +
      (boxes && f.board_in != null ? ` · board in ${f.board_in} out ${f.board_out}` : "");
  sl.value = i;
}
function list() {
  events.sort((a, b) => a.seq - b.seq);
  document.getElementById("nin").textContent = events.filter(e => e.dir === "in").length;
  document.getElementById("nout").textContent = events.filter(e => e.dir === "out").length;
  const t0 = M.frames[0].t;
  document.getElementById("events").innerHTML = events.map(e =>
    `<div class="ev ${e.dir}" data-seq="${e.seq}">${e.dir === "in" ? "entry" : "exit"} · ${(e.t - t0).toFixed(1)} s (frame ${M.frames.findIndex(f => f.seq === e.seq) + 1})</div>`).join("");
  for (const d of document.querySelectorAll(".ev")) d.onclick = () => go(M.frames.findIndex(f => f.seq === +d.dataset.seq));
  document.getElementById("saved").textContent = dirty ? "not saved" : "";
}
function go(k) { i = Math.max(0, Math.min(M.frames.length - 1, k)); draw(); }
function mark(dir) { const f = M.frames[i]; events = events.filter(e => e.seq !== f.seq);
  events.push({seq: f.seq, t: f.t, board_frame: f.board_frame, dir}); dirty = true; list(); draw(); }
function remove() { if (!events.length) return; const s = M.frames[i].seq;
  let best = 0; events.forEach((e, k) => { if (Math.abs(e.seq - s) < Math.abs(events[best].seq - s)) best = k; });
  events.splice(best, 1); dirty = true; list(); draw(); }
function play() { if (playing) { clearTimeout(playing); playing = null; return; }
  const step = () => { if (i >= M.frames.length - 1) { playing = null; return; }
    const dt = (M.frames[i + 1].t - M.frames[i].t) * 1000; go(i + 1); playing = setTimeout(step, Math.min(Math.max(dt, 30), 1000)); };
  step(); }
document.onkeydown = e => {
  if (e.target.tagName === "TEXTAREA") return;
  const k = e.key;
  if (k === "ArrowRight") go(i + (e.shiftKey ? 10 : 1));
  else if (k === "ArrowLeft") go(i - (e.shiftKey ? 10 : 1));
  else if (k === "e" || k === "E" || k === "ArrowUp") mark("in");
  else if (k === "s" || k === "S" || k === "ArrowDown") mark("out");
  else if (k === "Delete" || k === "Backspace") remove();
  else if (k === " ") play();
  else if (k === "b" || k === "B") { boxes = !boxes; draw(); }
  else return;
  e.preventDefault();
};
sl.oninput = () => go(+sl.value);
document.getElementById("save").onclick = async () => {
  const body = {clip: NAME, events, notes: document.getElementById("notes").value,
                done: document.getElementById("done").checked,
                in: events.filter(e => e.dir === "in").length, out: events.filter(e => e.dir === "out").length};
  const r = await fetch(`/truth/${NAME}`, {method: "POST", body: JSON.stringify(body)});
  dirty = !r.ok; list(); document.getElementById("saved").textContent = r.ok ? "saved" : "ERROR";
};
document.getElementById("done").onchange = () => { dirty = true; list(); };
window.onbeforeunload = () => dirty ? "not saved" : undefined;
fetch(`/meta/${NAME}`).then(r => r.json()).then(m => {
  M = m; sl.max = M.frames.length - 1;
  if (M.truth) { events = M.truth.events || []; document.getElementById("notes").value = M.truth.notes || "";
                 document.getElementById("done").checked = !!M.truth.done; }
  list(); draw();
});
</script>"""


class Handler(BaseHTTPRequestHandler):
    root = CLIPS

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def clip(self, name):
        d = (self.root / unquote(name)).resolve()
        if self.root.resolve() not in d.parents or not (d / "frames.jsonl").exists():
            return None
        return d

    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if self.path == "/":
            rows = []
            for d in clip_dirs(self.root):
                n = sum(1 for _ in (d / "frames.jsonl").open())
                t = json.loads((d / "truth.json").read_text()) if (d / "truth.json").exists() else None
                st = "-" if t is None else f"in {t['in']} / out {t['out']}" + (" (done)" if t.get("done") else " (in progress)")
                rel = d.relative_to(self.root).as_posix()
                rows.append(f'<tr><td><a href="/clip/{clip_id(self.root, d)}">{rel}</a></td><td>{n}</td><td>{st}</td></tr>')
            self.send(200, (INDEX % ("".join(rows) or "<tr><td>no clip yet</td></tr>", self.root)).encode(),
                      "text/html; charset=utf-8")
        elif len(parts) == 2 and parts[0] == "clip" and self.clip(parts[1]):
            page = PAGE.replace("<title>Annotate __NAME__", "<title>Annotate " + unquote(parts[1]))
            page = page.replace("<b>__NAME__</b>", "<b>" + unquote(parts[1]) + "</b>")
            self.send(200, page.replace("__NAME__", parts[1]).encode(), "text/html; charset=utf-8")
        elif len(parts) == 2 and parts[0] == "meta" and self.clip(parts[1]):
            self.send(200, json.dumps(clip_meta(self.clip(parts[1]))).encode(), "application/json")
        elif len(parts) == 3 and parts[0] == "img" and self.clip(parts[1]):
            f = self.clip(parts[1]) / "frames" / Path(unquote(parts[2])).name
            if f.exists():
                self.send(200, f.read_bytes(), "image/png")
            else:
                self.send(404, b"no such frame", "text/plain")
        else:
            self.send(404, b"not found", "text/plain")

    def do_POST(self):
        parts = self.path.strip("/").split("/")
        d = self.clip(parts[1]) if len(parts) == 2 and parts[0] == "truth" else None
        if d is None:
            self.send(404, b"not found", "text/plain")
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        body["convention"] = "in = moves to the image LEFT (EG_COUNT_INVERT 1); event at the line crossing"
        tmp = d / "truth.json.tmp"
        tmp.write_text(json.dumps(body, indent=1))
        tmp.replace(d / "truth.json")
        self.send(200, b"ok", "text/plain")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips", type=Path, default=CLIPS, help="folder of clips (default dataset/clips)")
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    Handler.root = args.clips
    print(f"{len(clip_dirs(args.clips))} clips in {args.clips}; open http://{args.host}:{args.port}")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
