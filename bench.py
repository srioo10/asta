"""Benchmark on real SymPy history, run on Kaggle. `python bench.py build gen|claims|search|ideas|prove|faster dev|final|fresh OUTDIR` writes a kernel folder.

A bug case takes a real fix and goes backwards: old is the fixed code, new is the code before it, so the change brings a real bug back.
A refactor case goes forwards. `dev` is the first 60 fixes and 30 refactors of the shuffled list: they were the real test for the first version and are
practice for this one. `final` is the 60 and 30 after those, used up by the test at b48cf43. `fresh` is the next 60 and the last 14 refactors.
Fixed before any list was run: a bug is caught if any changed function shows a proven difference, and a refactor with one is looked at by
hand as a possible false alarm. Differences marked odd (rounding noise, type names, crashes on senseless input) are counted separately.
gen asks the models (GPU), claims asks them only for scripts that show a reviewer's comment. search runs the input search and Ruff, ideas runs what the models came up with (both CPU).
prove takes CodeRabbit's comments on the same cases and tries to show each one. faster asks a model for rewrites (GPU) and checks them.
"""
import json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SIZE = {"dev": ((60, 0), (30, 0)), "final": ((60, 60), (30, 30)), "fresh": ((60, 120), (14, 60)), "exam2": ((60, 180), (14, 74))}; MODELS = ["Qwen/Qwen3-4B-Instruct-2507", "Qwen/Qwen2.5-Coder-3B-Instruct"]; MOST = 6; BUDGET = (60, 40)


def load(part, work):
    import asta as b
    repo = work / "sympy"
    if not repo.exists(): subprocess.run(["git", "clone", "-q", "https://github.com/sympy/sympy.git", str(repo)], check=True)
    out = []
    for kind, (want, skip) in zip(("fix", "refactor"), SIZE[part]):
        rows, n = CANDIDATES[kind], 0
        for sha, parent, title, date, files in rows:
            if n == want: break
            old, new = (sha, parent) if kind == "fix" else (parent, sha); d = work / "trees" / sha[:10]
            if not d.exists(): b.export(repo, old, d / "old"); b.export(repo, new, d / "new")
            for s in ("old", "new"):                                        # newer SymPy needs the version file its build makes
                if not (v := d / s / "sympy/_version.py").exists(): v.write_text('__version__ = "1.15.0.dev0"\n__commit_id__ = None\n')
            todo, _ = b.changes(d / "old", d / "new", files)
            if not todo or len(todo) > MOST: continue
            if skip: skip -= 1; subprocess.run(["rm", "-rf", str(d)]); continue
            n += 1; out.append({"kind": kind, "sha": sha, "title": title, "date": date, "files": files, "dir": str(d), "todo": todo, "diff": b.git(repo, "diff", old, new, "--", *files)})
    return out


def review_prompt(c): return f"You are reviewing a change to SymPy.\n\n```diff\n{c['diff'][:9000]}\n```\n\nDoes this change introduce a bug? Start your reply with BUG or OK, then say why in one or two sentences."


def gen(part, g, only_claims=False):
    import torch, asta as b
    from transformers import AutoModelForCausalLM, AutoTokenizer
    work = Path(f"/tmp/w{g}"); work.mkdir(); cases = load(part, work); name = MODELS[g]; jobs = []
    for i, c in enumerate(cases):
        for n, raw in enumerate(COMMENTS.get(c["sha"], [])):
            cl = b.read_claims(json.dumps(raw))[0]; here = b.meant(c["todo"], cl)[0]
            if here: jobs += [(i, f"claim{n}_{k}", b.claim_prompt(here[0], cl["text"], Path(c["dir"], "new"))) for k in range(2)]
        if only_claims: continue
        jobs.append((i, "review", review_prompt(c))); jobs += [(i, f"idea{j}_{k}", b.ideas_prompt(ch, Path(c["dir"], "new"))) for j, ch in enumerate(c["todo"]) for k in range(3)]
    tok = AutoTokenizer.from_pretrained(name, padding_side="left"); m = AutoModelForCausalLM.from_pretrained(name, dtype=torch.float16).to("cuda").eval(); torch.manual_seed(0); out, t0 = {}, time.time()
    for sure in (True, False):
        mine = sorted((j for j in jobs if (j[1] == "review" or j[1].endswith("_0")) == sure), key=lambda j: len(j[2]))
        for s in range(0, len(mine), 8):
            x = tok([tok.apply_chat_template([{"role": "user", "content": j[2]}], tokenize=False, add_generation_prompt=True) for j in mine[s:s + 8]], return_tensors="pt", padding=True, add_special_tokens=False).to("cuda")
            how = dict(do_sample=False, temperature=None, top_p=None, top_k=None) if sure else dict(do_sample=True, temperature=.8, top_p=.95)
            with torch.no_grad(): r = m.generate(**x, max_new_tokens=900, pad_token_id=tok.pad_token_id, **how)[:, x.input_ids.shape[1]:]
            for j, t in zip(mine[s:s + 8], tok.batch_decode(r, skip_special_tokens=True)): out[f"{cases[j[0]]['sha']} {j[1]}"] = t
            Path(f"/kaggle/working/replies{g}.json").write_text(json.dumps({"model": name, "replies": out}))
        print(name, "sure" if sure else "sampled", len(out), round(time.time() - t0), flush=True)


def search(part):
    import asta as b
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "ruff", "mpmath"], check=True); work = Path("/tmp/w"); work.mkdir(); cases = load(part, work); print(len(cases), "cases", flush=True)
    said = [json.loads(p.read_text()) for p in sorted(Path("/kaggle/input").rglob("replies*.json"))]; res = []; print([s["model"] for s in said], flush=True)
    def one(c):
        t0 = time.time(); new = Path(c["dir"], "new"); r = {k: c[k] for k in ("kind", "sha", "title", "date")} | {"ruff": b.lint(Path(c["dir"], "old"), new, c["files"]), "review": {s["model"]: s["replies"].get(c["sha"] + " review") for s in said}, "functions": []}
        pair = b.Pair(Path(c["dir"], "old"), new, sandbox=False, jobs=1)        # a throwaway Kaggle machine, there's nothing to protect
        try:
            for j, ch in enumerate(c["todo"]):
                f = {"name": ch["name"], "file": ch["file"], "ways": {}}; r["functions"].append(f)
                ways = {"search": ([], BUDGET[0])} if not said else {s["model"]: ([x for k in range(3) for x in b.cases_from(s["replies"].get(f"{c['sha']} idea{j}_{k}", ""))], BUDGET[1]) for s in said}
                for way, (first, budget) in ways.items():
                    st, t = {}, time.time()
                    try: hit = b.check(pair, ch, new, budget, stats=st) if way == "search" else b.hunt(pair, ch, first, budget, stats=st)
                    except Exception as e: hit = None; st["problem"] = repr(e)[:200]; pair.close(); pair = b.Pair(Path(c["dir"], "old"), new, sandbox=False, jobs=1)
                    if hit and hit["case"]: hit["case"] = b.short_setup(hit["case"])
                    f["ways"][way] = {"hit": hit, "stats": {k: v for k, v in st.items() if k != "good"}, "first": len(first), "seconds": round(time.time() - t, 1)}
        finally: pair.close()
        res.append(r); Path(f"/kaggle/working/result_{part}.json").write_text(json.dumps(res, indent=1)); print(len(res), c["kind"], c["sha"][:8], [{w[:12]: bool(x["hit"]) for w, x in f["ways"].items()} for f in r["functions"]], round(time.time() - t0), flush=True)
    with ThreadPoolExecutor(2) as ex: list(ex.map(one, cases))


def prove(part):
    import asta as b
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "mpmath"], check=True); work = Path("/tmp/w"); work.mkdir(); cases = [c for c in load(part, work) if COMMENTS.get(c["sha"])]; res = []; said = [json.loads(p.read_text()) for p in sorted(Path("/kaggle/input").rglob("replies*.json"))]; print([s["model"] for s in said], flush=True)
    def one(c):
        pair = b.Pair(Path(c["dir"], "old"), Path(c["dir"], "new"), sandbox=False, jobs=1)
        try:
            for n, raw in enumerate(COMMENTS[c["sha"]]):
                t = time.time(); claim = b.read_claims(json.dumps(raw))[0]
                try: r = b.prove(pair, Path(c["dir"], "new"), c["todo"], claim, BUDGET[0], [s["replies"][key] for s in said for k in range(2) if (key := f"{c['sha']} claim{n}_{k}") in s["replies"]])
                except Exception as e: r = {"verdict": "problem", "why": repr(e)[:300]}; pair.close(); pair = b.Pair(Path(c["dir"], "old"), Path(c["dir"], "new"), sandbox=False, jobs=1)
                res.append({"sha": c["sha"], "kind": c["kind"], "title": c["title"], "severity": raw.get("severity"), "claim": raw["comment"], "function": r.pop("ch", {}).get("name"), **r, "seconds": round(time.time() - t, 1)})
                Path(f"/kaggle/working/proofs_{part}.json").write_text(json.dumps(res, indent=1)); print(len(res), c["kind"], c["sha"][:8], r["verdict"], round(time.time() - t), flush=True)
        finally: pair.close()
    with ThreadPoolExecutor(2) as ex: list(ex.map(one, cases))


def rewritable(c, ch): return bool(ch["new"]) and 4 <= len(ch["new"].splitlines()) <= 60


def slow(part):
    """Times each function the speed test uses, on inputs the search ran cleanly, and writes its rewrite prompt. No model here."""
    import asta as b
    work = Path("/tmp/w"); work.mkdir(); out = []
    for c, ch in [(c, ch) for c in load(part, work) for ch in c["todo"] if rewritable(c, ch)][:40]:
        new = Path(c["dir"], "new"); pair, st = b.Pair(Path(c["dir"], "old"), new, sandbox=False, jobs=1), {}
        try: b.check(pair, ch, new, BUDGET[1], stats=st); took = b.hot(pair, ch, st)
        except Exception as e: took = None; st["problem"] = repr(e)[:200]
        finally: pair.close()
        out.append({"id": f"{c['sha']} {ch['name']}", "took": took, "inputs": len(st.get("good", [])), "prompt": b.rewrite_prompt(ch, new, took)}); print(len(out), ch["name"], took, flush=True)
        Path(f"/kaggle/working/slow_{part}.json").write_text(json.dumps(out, indent=1))


def faster(part):
    import asta as b
    work = Path("/tmp/w"); work.mkdir(); name = "Qwen/Qwen2.5-Coder-7B-Instruct"; jobs = [(c, ch) for c in load(part, work) for ch in c["todo"] if rewritable(c, ch)][:40]
    given = sorted(Path("/kaggle/input").rglob("rewrites.json"))
    if given:                                                           # rewrites someone else wrote, keyed "sha name", so no GPU needed
        got = json.loads(given[0].read_text()); jobs = [j for j in jobs if f"{j[0]['sha']} {j[1]['name']}" in got]; said = [got[f"{c['sha']} {ch['name']}"] for c, ch in jobs]
    else: said = gen_rewrites(jobs, name)
    res = []
    def one(j):
        (c, ch), t = j, said[jobs.index(j)]; src = b.rewritten(ch, t); r = {"verdict": "no rewrite"}
        if src:
            try: r = b.improve(Path(c["dir"], "new"), ch, src, "/tmp", sandbox=False, budget=BUDGET[1])
            except Exception as e: r = {"verdict": "problem", "why": repr(e)[:300]}
        res.append({"sha": c["sha"], "function": ch["name"], "before": ch["new"], "after": src, **r}); Path(f"/kaggle/working/faster_{part}.json").write_text(json.dumps(res, indent=1)); print(len(res), ch["name"], r["verdict"], flush=True)
    for j in jobs: one(j)                                                   # one at a time, or the timings mean little


def gen_rewrites(jobs, name):
    import torch, asta as b
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(name, padding_side="left"); m = AutoModelForCausalLM.from_pretrained(name, dtype=torch.float16, device_map="auto").eval(); said = []
    for s in range(0, len(jobs), 4):
        x = tok([tok.apply_chat_template([{"role": "user", "content": b.rewrite_prompt(ch, Path(c["dir"], "new"))}], tokenize=False, add_generation_prompt=True) for c, ch in jobs[s:s + 4]], return_tensors="pt", padding=True, add_special_tokens=False).to("cuda")
        with torch.no_grad(): said += tok.batch_decode(m.generate(**x, max_new_tokens=1100, do_sample=False, temperature=None, top_p=None, top_k=None, pad_token_id=tok.pad_token_id)[:, x.input_ids.shape[1]:], skip_special_tokens=True)
    del m; torch.cuda.empty_cache(); print(len(said), "replies", flush=True); return said



def build(mode, part, out):
    here, out = Path(__file__).resolve().parent, Path(out); out.mkdir(parents=True, exist_ok=True); slug = f"srioocode/asta-{mode}-{part}"
    files = {f: (here / f).read_text() for f in ("asta.py", "runner.py")}; cand = json.loads((here / "results/candidates.json").read_text()); said = json.loads((here / f"results/comments_{part}.json").read_text()) if mode in ("prove", "claims") or mode == "gen" and part == "final" else {}
    code = f"import pathlib, sys\nFILES = {files!r}\npathlib.Path('/tmp/b').mkdir(exist_ok=True); sys.path.insert(0, '/tmp/b')\nfor n, t in FILES.items(): (pathlib.Path('/tmp/b') / n).write_text(t)\nCANDIDATES = {cand!r}\nCOMMENTS = {said!r}\n" + Path(__file__).read_text().split("\ndef build(")[0].replace('"""Bench', 'r"""Bench', 1)
    code += f'\n\nif len(sys.argv) > 1: gen({part!r}, int(sys.argv[1]), {mode == "claims"})\n' + (f'else: {dict(prove="prove", faster="faster", slow="slow", lunafaster="faster").get(mode, "search")}({part!r})\n' if mode not in ("gen", "claims") else 'else:\n    ps = [subprocess.Popen([sys.executable, __file__, str(g)], env={**os.environ, "CUDA_VISIBLE_DEVICES": str(g)}) for g in (0, 1)]\n    sys.exit(any([p.wait() for p in ps]))\n')
    compile(code, "run.py", "exec"); (out / "run.py").write_text(code)
    (out / "kernel-metadata.json").write_text(json.dumps({"id": slug, "title": slug.split("/")[1], "code_file": "run.py", "language": "python", "kernel_type": "script", "is_private": "true", "enable_gpu": str(mode in ("gen", "claims", "faster")).lower(), "enable_internet": "true", "dataset_sources": ["srioocode/asta-luna-faster"] if mode == "lunafaster" else [], "competition_sources": [], "kernel_sources": [f"srioocode/asta-gen-{part}"] if mode == "ideas" or mode == "prove" and part == "final" else [f"srioocode/asta-claims-{part}"] if mode == "prove" else []}))


if __name__ == "__main__" and "CANDIDATES" not in globals(): build(*sys.argv[2:5])
