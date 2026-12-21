"""Asta against free opencode agents, on the 30 SymPy changes CodeRabbit reviewed (20 bugs, 10 refactors). `python versus.py run OUT.json` then `python versus.py table OUT.json`.

Each agent gets a checkout with the change as its last commit and may read whatever it likes in there. It says whether the change brings a bug, why, and
gives a script that shows it. Fixed before any of them answered: `says` is the bare verdict, `shows` is a script Asta could run that really shows a steady
difference under the same rules its own model gets. On a refactor, `says` is a false alarm. Whether `why` names the right bug is judged by hand.
"""
import json, re, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import asta as b, train

AGENTS = ["opencode/deepseek-v4.1-flash-free", "opencode/mimo-v2.6-flash-free", "opencode/nemotron-3.5-super-vl-free"]; HERE = Path(__file__).resolve().parent; CACHE = Path.home() / ".cache/bugproof"
ASK = ("Review the last commit in this repository (`git diff HEAD~1`). Does it introduce a bug? Read any code here that you need, but don't change files and don't use the web. "
       "Start your last message with BUG or OK on its own line, then say why in one or two sentences. If it's BUG, finish with one ```python block: a short script with its own imports that gives a "
       "different result before and after the commit, and has the value to compare as its last line.") + b.RULES


def verdict(said):
    """BUG or OK, the reason, and the script."""
    m = list(re.finditer(r"^\W*(BUG|OK)\b", said, re.M)); why = said[m[-1].end():] if m else said
    return (m[-1][1] if m else None), re.sub(r"```.*?```", "", why, flags=re.S).strip()[:800], train.blocks(said)[-1:]


def trees(r, work):
    d = work / r["sha"][:10]
    if not (d / "ready").exists():
        subprocess.run(["rm", "-rf", str(d)]); old, new = (r["sha"], r["parent"]) if r["kind"] == "fix" else (r["parent"], r["sha"])
        for side, ref in (("old", old), ("new", new)):
            b.export(CACHE / "sympy", ref, d / side); v = d / side / "sympy/_version.py"; v.exists() or v.write_text('__version__ = "1.15.0.dev0"\n__commit_id__ = None\n')
        (d / "ready").touch()
    return d / "old", d / "new"


def cases():
    rows = {r[0]: r for v in json.loads((HERE / "results/candidates.json").read_text()).values() for r in v}; kind = {r["sha"]: r["kind"] for r in json.loads((HERE / "results/search_final.json").read_text())}
    return [{"sha": s, "kind": kind[s], "parent": rows[s][1], "title": rows[s][2], "files": rows[s][4]} for s in json.loads((HERE / "results/comments_final.json").read_text())]


def run(out, *agents):
    out = Path(out); done = json.loads(out.read_text()) if out.exists() else {}; lock, gate = threading.Lock(), threading.Semaphore(2); work = CACHE / "versus"; work.mkdir(exist_ok=True)
    def one(j):
        agent, r = j
        with tempfile.TemporaryDirectory(prefix="asta-versus-") as t:
            subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(CACHE / "final/rabbit" / r["sha"][:10]), t + "/repo"], check=True); subprocess.run(["git", "-C", t + "/repo", "remote", "remove", "origin"], check=True); t0 = time.time()
            while True:
                try: said = b.ask_opencode(agent, ASK, t + "/repo", ""); break
                except b.Limited as e: print(e, flush=True); time.sleep(e.seconds + 30)
        says, why, script = verdict(said); shows = None
        if script:
            with gate:
                with lock: old, new = trees(r, work)
                for ch in b.changes(old, new, r["files"])[0]:
                    pair = b.Pair(old, new)
                    try: got, shown = train.judge(pair, ch, f"```python\n{script[0]}```")
                    finally: pair.close()
                    if "win" in got: shows = list(shown.values())[0]; break
        with lock: done[f"{agent} {r['sha']}"] = {"kind": r["kind"], "title": r["title"], "says": says, "why": why, "script": script, "shows": shows, "seconds": round(time.time() - t0), "said": said}; out.write_text(json.dumps(done, indent=1)); print(len(done), agent, r["kind"], r["sha"][:8], says, "shown" if shows else "", flush=True)
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, [(a, r) for a in agents or AGENTS for r in cases() if f"{a} {r['sha']}" not in done]))


def table(out, *agents):
    d = json.loads(Path(out).read_text())
    for a in agents or AGENTS:
        m = {k: [v for n, v in d.items() if n.startswith(a + " ") and v["kind"] == k] for k in ("fix", "refactor")}; n = lambda k, f: f"{sum(bool(f(v)) for v in m[k])}/{len(m[k])}"
        print(a, "bugs: says", n("fix", lambda v: v["says"] == "BUG"), "shows", n("fix", lambda v: v["shows"]), "| refactors: says", n("refactor", lambda v: v["says"] == "BUG"), "shows", n("refactor", lambda v: v["shows"]), "| no verdict", sum(v["says"] is None for k in m for v in m[k]))


if __name__ == "__main__": dict(run=run, table=table)[sys.argv[1]](*sys.argv[2:])      # optional agent names after OUT pick some of AGENTS
