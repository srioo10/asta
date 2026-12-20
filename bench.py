"""Benchmark on real SymPy history, run on Kaggle. `python bench.py build gen|search|ideas dev|test OUTDIR` writes a kernel folder.

A bug case takes a real fix and goes backwards: old is the fixed code, new is the code before it, so the change brings a real bug back.
A refactor case goes forwards. `dev` comes from the end of the shuffled list and is for debugging, `test` from the start.
Fixed before the test list was run: a bug is caught if any changed function shows a proven difference, and a refactor with one is looked at by
hand as a possible false alarm. Differences marked odd (rounding noise, type names, crashes on senseless input) are counted separately.
gen asks the models (GPU). search runs the input search and Ruff, ideas runs what the models came up with (both CPU).
"""
import json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SIZE = {"dev": (8, 4), "test": (60, 30)}; MODELS = ["Qwen/Qwen3-4B-Instruct-2507", "Qwen/Qwen2.5-Coder-3B-Instruct"]; MOST = 6; BUDGET = (60, 40)


def load(part, work):
    import bugproof as b
    repo = work / "sympy"
    if not repo.exists(): subprocess.run(["git", "clone", "-q", "https://github.com/sympy/sympy.git", str(repo)], check=True)
    out = []
    for kind, want in zip(("fix", "refactor"), SIZE[part]):
        rows, n = CANDIDATES[kind][::-1] if part == "dev" else CANDIDATES[kind], 0
        for sha, parent, title, date, files in rows:
            if n == want: break
            old, new = (sha, parent) if kind == "fix" else (parent, sha); d = work / "trees" / sha[:10]
            if not d.exists(): b.export(repo, old, d / "old"); b.export(repo, new, d / "new")
            for s in ("old", "new"):                                        # newer SymPy needs the version file its build makes
                if not (v := d / s / "sympy/_version.py").exists(): v.write_text('__version__ = "1.15.0.dev0"\n__commit_id__ = None\n')
            todo, _ = b.changes(d / "old", d / "new", files)
            if not todo or len(todo) > MOST: continue
            n += 1; out.append({"kind": kind, "sha": sha, "title": title, "date": date, "files": files, "dir": str(d), "todo": todo, "diff": b.git(repo, "diff", old, new, "--", *files)})
    return out


def review_prompt(c): return f"You are reviewing a change to SymPy.\n\n```diff\n{c['diff'][:9000]}\n```\n\nDoes this change introduce a bug? Start your reply with BUG or OK, then say why in one or two sentences."


def gen(part, g):
    import torch, bugproof as b
    from transformers import AutoModelForCausalLM, AutoTokenizer
    work = Path(f"/tmp/w{g}"); work.mkdir(); cases = load(part, work); name = MODELS[g]; jobs = []
    for i, c in enumerate(cases):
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


def ruff(c):
    """Warnings the change adds."""
    from collections import Counter
    def look(side):
        r = subprocess.run([sys.executable, "-m", "ruff", "check", "--isolated", "--select", "F,E9,B,PLE", "--output-format", "json", *c["files"]], cwd=Path(c["dir"], side), capture_output=True, text=True)
        return Counter((x["code"], x["message"]) for x in json.loads(r.stdout or "[]"))
    return [f"{k[0]} {k[1]}" for k in look("new") - look("old")]


def search(part):
    import bugproof as b
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "ruff", "mpmath"], check=True); work = Path("/tmp/w"); work.mkdir(); cases = load(part, work); print(len(cases), "cases", flush=True)
    said = [json.loads(p.read_text()) for p in sorted(Path("/kaggle/input").rglob("replies*.json"))]; res = []; print([s["model"] for s in said], flush=True)
    def one(c):
        t0 = time.time(); new = Path(c["dir"], "new"); r = {k: c[k] for k in ("kind", "sha", "title", "date")} | {"ruff": ruff(c), "review": {s["model"]: s["replies"].get(c["sha"] + " review") for s in said}, "functions": []}
        pair = b.Pair(Path(c["dir"], "old"), new, sandbox=False, jobs=1)        # a throwaway Kaggle machine, there's nothing to protect
        try:
            for j, ch in enumerate(c["todo"]):
                f = {"name": ch["name"], "file": ch["file"], "ways": {}}; r["functions"].append(f)
                ways = {"search": (b.seeds(new, ch), BUDGET[0])} if not said else {s["model"]: ([x for k in range(3) for x in b.cases_from(s["replies"].get(f"{c['sha']} idea{j}_{k}", ""))], BUDGET[1]) for s in said}
                for way, (first, budget) in ways.items():
                    st, t = {}, time.time()
                    try: hit = b.hunt(pair, ch, first, budget, stats=st)
                    except Exception as e: hit = None; st["problem"] = repr(e)[:200]; pair.close(); pair = b.Pair(Path(c["dir"], "old"), new, sandbox=False, jobs=1)
                    if hit and hit["case"]: hit["case"] = b.short_setup(hit["case"])
                    f["ways"][way] = {"hit": hit, "stats": st, "first": len(first), "seconds": round(time.time() - t, 1)}
        finally: pair.close()
        res.append(r); Path(f"/kaggle/working/result_{part}.json").write_text(json.dumps(res, indent=1)); print(len(res), c["kind"], c["sha"][:8], [{w[:12]: bool(x["hit"]) for w, x in f["ways"].items()} for f in r["functions"]], round(time.time() - t0), flush=True)
    with ThreadPoolExecutor(2) as ex: list(ex.map(one, cases))


def build(mode, part, out):
    here, out = Path(__file__).resolve().parent, Path(out); out.mkdir(parents=True, exist_ok=True); slug = f"srioocode/bugproof-{mode}-{part}"
    files = {f: (here / f).read_text() for f in ("bugproof.py", "runner.py")}; cand = json.loads((here / "results/candidates.json").read_text())
    code = f"import pathlib, sys\nFILES = {files!r}\npathlib.Path('/tmp/b').mkdir(exist_ok=True); sys.path.insert(0, '/tmp/b')\nfor n, t in FILES.items(): (pathlib.Path('/tmp/b') / n).write_text(t)\nCANDIDATES = {cand!r}\n" + Path(__file__).read_text().split("\ndef build(")[0].replace('"""Bench', 'r"""Bench', 1)
    code += f'\n\nif len(sys.argv) > 1: gen({part!r}, int(sys.argv[1]))\n' + (f'else: search({part!r})\n' if mode != "gen" else 'else:\n    ps = [subprocess.Popen([sys.executable, __file__, str(g)], env={**os.environ, "CUDA_VISIBLE_DEVICES": str(g)}) for g in (0, 1)]\n    sys.exit(any([p.wait() for p in ps]))\n')
    compile(code, "run.py", "exec"); (out / "run.py").write_text(code)
    (out / "kernel-metadata.json").write_text(json.dumps({"id": slug, "title": slug.split("/")[1], "code_file": "run.py", "language": "python", "kernel_type": "script", "is_private": "true", "enable_gpu": str(mode == "gen").lower(), "enable_internet": "true", "dataset_sources": [], "competition_sources": [], "kernel_sources": [f"srioocode/bugproof-gen-{part}"] if mode == "ideas" else []}))


if __name__ == "__main__" and "CANDIDATES" not in globals(): build(*sys.argv[2:5])
