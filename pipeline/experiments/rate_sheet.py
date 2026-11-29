"""A blind scoring page from an ai_stages.py run: each question with the answers of designs A, B, E and F in a
shuffled order, unnamed, to be scored 1 to 5 by a person. The page keeps scores in the browser and shows the
totals per design at the end ("Show results"), which is also when the names are revealed.

  python3 pipeline/experiments/rate_sheet.py runs/2026-11-28/log.jsonl rate.html [how many questions]
"""
import html
import json
import random
import sys

# Arguments after the output file: how many questions, then any number of  "Name|log.jsonl|VARIANT"  entries.
# With no entries: designs A, B, E and F from the first argument's log.
NAMES = {"A": "today's box: search, then AI steps", "B": "AI only, no library", "E": "search, then AI talks naturally", "F": "AI decides when to search"}
entries = [e.split("|") for e in sys.argv[4:]] or [[NAMES[v], sys.argv[1], v] for v in "ABEF"]
by_q: dict = {}
for name, path, variant in entries:
    for line in open(path):
        r = json.loads(line)
        if r.get("kind") == "result" and r.get("variant") == variant and r.get("set") != "must refuse":
            a = r.get("answer") or "(no answer written)"
            by_q.setdefault(r["qid"], {"q": r["q"], "answers": {}})["answers"][name] = "The library does not cover that." if a.upper().startswith("SEARCH:") else a
by_q = {k: v for k, v in by_q.items() if len(v["answers"]) == len(entries)}
random.seed(7)
if len(sys.argv) > 3:                      # a shorter sheet: every n-th question, so all topics stay in
    keep = list(by_q)[:: max(1, len(by_q) // int(sys.argv[3]))][: int(sys.argv[3])]
    by_q = {k: by_q[k] for k in keep}
cards, key = [], {}
for qid, item in by_q.items():
    order = list(item["answers"])
    random.shuffle(order)
    key[qid] = order
    blocks = "".join(
        f'<div class="a"><pre>{html.escape(item["answers"][v])}</pre><div class="s" data-q="{qid}" data-i="{i}">'
        + "".join(f"<button>{n}</button>" for n in range(1, 6)) + "</div></div>" for i, v in enumerate(order))
    cards.append(f'<section><h2>{html.escape(item["q"])}</h2>{blocks}</section>')
page = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Score the answers</title><style>
body{font-family:-apple-system,Helvetica,Arial,sans-serif;max-width:720px;margin:0 auto;padding:14px;background:#faf9f5;color:#1e1d19;line-height:1.45}
h2{font-size:1.05rem;margin:26px 0 8px}.a{background:#fff;border:1px solid #d9d4c6;border-radius:8px;padding:10px;margin:8px 0}
pre{white-space:pre-wrap;font:inherit;margin:0 0 8px}button{font-size:1rem;width:44px;height:40px;margin-right:6px;border:1px solid #b9b3a2;border-radius:6px;background:#f7f5ef}
button.on{background:#2f6b44;color:#fff}#out{white-space:pre-wrap;background:#fff;border:1px solid #d9d4c6;border-radius:8px;padding:10px;margin:14px 0}
</style><h1>Score the answers</h1><p>For each answer tap 1 (useless or wrong) to 5 (what you would want in an emergency). You are not told which design wrote which.</p>
CARDS<p><button id="show" style="width:auto;padding:0 14px">Show results</button></p><div id="out"></div><script>
const KEY=KEYJSON;let S={};try{S=JSON.parse(localStorage.getItem("scores")||"{}")}catch(e){}
document.querySelectorAll(".s").forEach(d=>{const id=d.dataset.q+"|"+d.dataset.i;[...d.children].forEach((b,n)=>{if(S[id]===n+1)b.classList.add("on");
 b.onclick=()=>{S[id]=n+1;try{localStorage.setItem("scores",JSON.stringify(S))}catch(e){};[...d.children].forEach(x=>x.classList.remove("on"));b.classList.add("on")}})});
document.getElementById("show").onclick=()=>{const t={};for(const id in S){const[q,i]=id.split("|"),v=KEY[q][+i];(t[v]=t[v]||[]).push(S[id])}
  document.getElementById("out").textContent=Object.keys(t).sort().map(v=>v+": average "+(t[v].reduce((a,b)=>a+b,0)/t[v].length).toFixed(2)+" over "+t[v].length+" scores").join("\\n")+"\\n\\n"+JSON.stringify(S)};
</script></html>"""
open(sys.argv[2], "w").write(page.replace("CARDS", "\n".join(cards)).replace("KEYJSON", json.dumps(key)))
print(f"{len(by_q)} questions → {sys.argv[2]}")
