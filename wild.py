"""Real bugs from big projects Asta has never been near, so a good score can't come from knowing SymPy. `python wild.py build mine|practice|sealed OUTDIR` writes the Kaggle job.
`python wild.py hunt WILD.json SEARCH.json OUT.json PYTHON` lets the model try what the search left over, here, and `table` adds it all up per project.

Takes recent fixes, newest first. One counts only if a test the fix added or changed fails on the code before it and passes after, so each bug is real
and can be shown. The case then goes backwards, the way bench.py does it: old is the fixed code, new brings the bug back. Refactors go forwards,
and all the tests that came with them have to pass on both sides. Picked without ever running Asta on them.
A refactor that Asta flags is read by hand, since a commit called one can still change behaviour on purpose.
"""
import ast, json, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPOS = {"sqlalchemy/sqlalchemy": "greenlet typing_extensions", "pydata/xarray": "numpy pandas packaging scipy dask netCDF4", "dask/dask": "numpy pandas pyarrow cloudpickle partd toolz pyyaml click fsspec distributed", "pygments/pygments": "wcag-contrast-ratio",
         "sphinx-doc/sphinx": "sphinx defusedxml html5lib cython setuptools", "pylint-dev/astroid": "typing-extensions numpy attrs", "pylint-dev/pylint": "astroid isort mccabe tomlkit platformdirs dill requests GitPython", "pallets/werkzeug": "markupsafe ephemeral-port-reserve cryptography watchdog pytest-timeout", "Textualize/rich": "pygments markdown-it-py attrs"}
EXAM2 = {"pallets/click": "", "pallets/jinja": "markupsafe", "networkx/networkx": "numpy scipy", "python-attrs/attrs": "", "marshmallow-code/marshmallow": "", "pypa/packaging": ""}      # picked 2026-12-21 for the second exam, after the first was spent
PRACTISE_ON = {"tobymao/sqlglot": "sqlglot duckdb pandas", "py-pdf/pypdf": "pypdf pillow cryptography", "fonttools/fonttools": "fonttools brotli zopfli unicodedata2 lxml", "hgrecco/pint": "pint numpy babel uncertainties", "psf/black": "black aiohttp",
               "scrapy/scrapy": "scrapy testfixtures pytest-twisted", "pytest-dev/pytest": "pytest attrs xmlschema", "PyCQA/isort": "isort natsort", "lark-parser/lark": "lark regex interegular", "encode/httpx": "httpx trio trustme uvicorn chardet zstandard brotli",
               "Kludex/starlette": "starlette httpx itsdangerous jinja2 python-multipart anyio trio", "python-jsonschema/jsonschema": "jsonschema", "Python-Markdown/markdown": "markdown", "arrow-py/arrow": "arrow pytz simplejson dateparser pytest-mock", "agronholm/anyio": "anyio trio trustme psutil",
               "hynek/structlog": "structlog freezegun pretend pytest-asyncio", "getsentry/responses": "responses tomli-w pytest-httpserver", "rthalley/dnspython": "dnspython trio httpx", "Textualize/textual": "textual pytest-asyncio textual-dev", "sqlfluff/sqlfluff": "sqlfluff",
               "fastapi/fastapi": "fastapi httpx dirty-equals inline-snapshot python-multipart orjson sqlmodel", "pallets/flask": "flask asgiref", "psf/requests": "requests pytest-httpbin pytest-mock trustme PySocks", "beetbox/beets": "beets responses pillow"}      # real bugs to train on. None of them is in a test set
assert not PRACTISE_ON.keys() & (REPOS.keys() | EXAM2.keys())
REPOS |= EXAM2
PRACTICE = {"dask/dask", "Textualize/rich", "pygments/pygments"}                  # split before Asta ran on any of them: these three are for fixing what breaks, the other six are the test
SINCE, SECONDS = "2025-06-01", 5400
BUGS, SAFE, TRIES = 8, 4, 90                            # wanted per project, and how many commits to try for them
FIX = re.compile(r"\b(fix|fixes|fixed|bug|regression|crash|incorrect|wrong)\b", re.I); CALM = re.compile(r"\b(refactor|simplif|clean ?up|rename|reorgani|type hints?|annotat|typing|modernize)", re.I); NOT = re.compile(r"\b(typos?|docs?|docstring|ci|changelog|lint|mypy|pyright|tests?|flaky|release|bump|workflow|revert)\b", re.I)


def is_test(f): return bool(re.search(r"(^|/)(tests?|testing)/|(^|/)test_|_test\.py$|conftest", f))


def passes(tree, names, python=sys.executable):
    """Which of these tests pass on this copy."""
    src = os.pathsep.join(str(p) for p in (tree / "src", tree / "lib", tree) if p.is_dir())
    try: r = subprocess.run([python, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", "-o", "addopts=", "-W", "ignore", *names], cwd=tree, env={**os.environ, "PYTHONPATH": src, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired: return set()
    return {l.split(" ", 1)[1].split(" - ")[0].strip() for l in r.stdout.splitlines() if l.startswith("PASSED ")}


def touched(before, after):
    """Tests whose own code is new or changed."""
    import asta as b
    had = {n: ast.dump(x) for n, x in b.functions(b.parse(before) or ast.parse(""))}
    return ["::".join(n.split(".")) for n, x in b.functions(b.parse(after) or ast.parse("")) if n.split(".")[-1].startswith("test") and had.get(n) != ast.dump(x)]


def dig_up(repo, work):
    import asta as b
    name = repo.split("/")[1]; git = work / name; subprocess.run(["git", "clone", "-q", f"--shallow-since={SINCE}", "--single-branch", f"https://github.com/{repo}.git", str(git)], check=True)
    out, tried, t0 = {"fix": [], "refactor": []}, {"fix": 0, "refactor": 0}, time.time()
    for row in b.git(git, "log", "--no-merges", "--format=%H%x09%P%x09%cs%x09%s").splitlines():
        sha, parent, date, title = row.split("\t", 3); kind = "fix" if FIX.search(title) and not NOT.search(title) else "refactor" if CALM.search(title) and not FIX.search(title) else None
        if not kind or not parent or len(out[kind]) >= (BUGS if kind == "fix" else SAFE) or tried[kind] >= TRIES or time.time() - t0 > SECONDS: continue
        try: files = b.git(git, "diff", "--name-only", "--diff-filter=AM", parent, sha).split()
        except subprocess.CalledProcessError: continue                                                # the edge of the shallow clone
        code = [f for f in files if f.endswith(".py") and not is_test(f) and not re.search(r"(^|/)(docs?|examples?|benchmarks?|asv_bench|tools|scripts)/|setup\.py", f)]; tests = [f for f in files if f.endswith(".py") and is_test(f)]
        if not 1 <= len(code) <= 3 or kind == "fix" and not tests: continue
        d = work / "try" / f"{name}-{sha[:8]}"
        try:
            b.export(git, parent, d / "was"); b.export(git, sha, d / "now"); todo, _ = b.changes(d / "was", d / "now", code)
            if not 1 <= len(todo) <= 6: continue
            tried[kind] += 1
            if kind == "fix":
                ask = [f"{f}::{n}" for f in tests for n in touched(d / "was" / f, d / "now" / f)][:30]; good = passes(d / "now", ask) if ask else set()
                for f in tests: (d / "was" / f).parent.mkdir(parents=True, exist_ok=True); (d / "was" / f).write_bytes((d / "now" / f).read_bytes())
                shows = sorted(good - passes(d / "was", ask)) if good else []
                if not shows: continue
            else:
                near = [t for t, _ in b.test_files(d / "now", todo[0]["file"], todo[0]["name"])[:2]]; good = passes(d / "now", near) if near else set(); shows = []
                if not good or good - passes(d / "was", near): continue
            out[kind].append({"repo": repo, "kind": kind, "sha": sha, "parent": parent, "title": title, "date": date, "files": code, "functions": [c["name"] for c in todo], "shows": shows[:5]}); print(name, kind, len(out[kind]), "of", tried[kind], sha[:8], title[:70], flush=True)
        except (subprocess.CalledProcessError, OSError, SystemExit): continue
        finally: subprocess.run(["rm", "-rf", str(d)])
    size = sum(len(p.read_bytes().splitlines()) for p in git.rglob("*.py")); print("==", name, size, "lines of Python, kept", {k: len(v) for k, v in out.items()}, "tried", tried, round(time.time() - t0), "s", flush=True)
    return {"repo": repo, "lines": size, "tried": tried, "cases": out["fix"] + out["refactor"]}


def mine(only=None):
    for w in ["pytest pytest-xdist hypothesis", *REPOS.values()]: w and subprocess.run([sys.executable, "-m", "pip", "install", "-q", *w.split()], check=False)      # one at a time, so a clash costs one project and not all of them
    work = Path("/tmp/wild"); work.mkdir(); done = []
    def one(r):
        try: done.append(dig_up(r, work))
        except Exception as e: print("==", r, "failed", repr(e)[:300], flush=True)
        Path("/kaggle/working/wild.json").write_text(json.dumps(done, indent=1))
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, only or [r for r in REPOS if r not in EXAM2]))


def mine_training():
    """Many real bugs instead of a few: the planted ones taught the model a skill that didn't carry over to libraries it hadn't seen."""
    global REPOS, SINCE, SECONDS, BUGS, SAFE, TRIES
    REPOS, SINCE, SECONDS, BUGS, SAFE, TRIES = PRACTISE_ON, "2023-01-01", 5400, 60, 6, 400; mine(list(PRACTISE_ON))


def copies(c, work):
    import asta as b
    git = work / c["repo"].split("/")[1]; d = work / "cases" / f"{git.name}-{c['sha'][:8]}"
    if not git.exists(): subprocess.run(["git", "clone", "-q", f"--shallow-since={SINCE}", "--single-branch", f"https://github.com/{c['repo']}.git", str(git)], check=True)
    if not d.exists():
        for side, ref in (("old", c["sha"]), ("new", c["parent"])) if c["kind"] == "fix" else (("old", c["parent"]), ("new", c["sha"])): b.export(git, ref, d / side)
    return d / "old", d / "new"


def proven(r): return any(f["hit"] and not f["hit"]["odd"] for f in r["functions"])


def attempt(c, work, python, how, sandbox):
    """Runs `how` on each changed function until one difference is proven."""
    import asta as b
    old, new = copies(c, work); out = []; t0 = time.time()
    for ch in b.changes(old, new, c["files"])[0]:
        pair = b.Pair(old, new, python, sandbox=sandbox, jobs=1); st = {}
        try: hit = how(pair, ch, new, st)
        except b.Limited: raise
        except Exception as e: hit = None; st["problem"] = repr(e)[:300]
        finally: pair.close()
        out.append({"name": ch["name"], "hit": hit and {**hit, "odd": bool(hit.get("odd"))}, "stats": {k: v for k, v in st.items() if k != "good"}})
        if hit and not hit.get("odd"): break
    return {k: c[k] for k in ("repo", "kind", "sha", "title", "date")} | {"functions": out, "seconds": round(time.time() - t0)}


def each(cases, work, out, python, how, sandbox=True, many=2):
    """Clones are made one at a time, then the cases run side by side. Saved as it goes."""
    work.mkdir(parents=True, exist_ok=True); done = json.loads(out.read_text()) if out.exists() else []; had = {r["sha"] for r in done}
    for c in cases: copies(c, work)
    def one(c):
        r = attempt(c, work, python, how, sandbox); done.append(r); out.write_text(json.dumps(done, indent=1)); print(len(done), r["repo"], r["kind"], r["sha"][:8], "PROVEN" if proven(r) else "minor" if any(f["hit"] for f in r["functions"]) else "none", r["seconds"], "s", [f["stats"].get("broken") or f["stats"].get("problem") for f in r["functions"] if "broken" in f["stats"] or "problem" in f["stats"]], flush=True)
    with ThreadPoolExecutor(many) as ex: list(ex.map(one, [c for c in cases if c["sha"] not in had]))


def needs(): return sorted({w for v in REPOS.values() for w in v.split()} | {"pytest", "pytest-xdist", "hypothesis"})


def search():
    import asta as b
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *needs()], check=False); cases = [c for r in CASES for c in r["cases"]]
    each(cases, Path("/tmp/wild"), Path("/kaggle/working/wild_search.json"), sys.executable, lambda pair, ch, new, st: b.check(pair, ch, new, 60, stats=st, cover=True), sandbox=False)


def hunt(wild, searched, out, python):
    import asta as b, train
    won = {r["sha"] for r in json.loads(Path(searched).read_text()) if proven(r)}; cases = [c for r in json.loads(Path(wild).read_text()) for c in r["cases"] if c["sha"] not in won]
    each(cases, Path.home() / ".cache/bugproof/wild", Path(out), python, lambda pair, ch, new, st: b.dig(pair, ch, new, lambda p: train.patient(train.TEACHER, p), stats=st), many=4)


def reviewed(c, work, python, model, searched, seconds):
    """What a user gets with --model: the search first, then the reviewer with what the search found."""
    import asta as b
    old, new = copies(c, work); t0 = time.time(); todo = b.changes(old, new, c["files"])[0]; pair = b.Pair(old, new, python, jobs=1); row = {k: c[k] for k in ("repo", "kind", "sha", "title")}; found, problems = [], []
    if searched is None:
        for ch in todo:
            try: hit = b.check(pair, ch, new, seconds, cover=True)
            except Exception as e: hit = None; problems.append(repr(e)[:200])
            if hit: found.append((ch, hit))
            if hit and not hit.get("odd"): break
    else: found = [(ch, f["hit"]) for f in searched["functions"] if f["hit"] for ch in todo if ch["name"] == f["name"]]
    try:
        for wait in range(12):
            try: r = b.review(pair, todo, new, lambda p: b.ask(model, p), found=found); break
            except b.Limited as e: print(e, flush=True); time.sleep(e.seconds)
        else: r = None; problems.append("model limit")
    finally: pair.close()
    proof = r and r["proof"]
    return row | {"search": [{"name": ch["name"], "hit": h} for ch, h in found], "bug": r and r["bug"], "why": r and r["why"], "rounds": r and r["rounds"], "proof": proof and {"name": proof[0]["name"], **proof[1]}, "problems": problems, "seconds": round(time.time() - t0)}


def review(wild, out, python, model, searched="", seconds="30"):
    """`python wild.py review WILD.json OUT.json PYTHON MODEL [SEARCH.json]`. Can be stopped and started again."""
    from threading import Lock
    out = Path(out); done = json.loads(out.read_text()) if out.exists() else []; had = {r["sha"] for r in done}; work = Path.home() / ".cache/bugproof/wild"; work.mkdir(parents=True, exist_ok=True); lock = Lock()
    s = {r["sha"]: r for r in json.loads(Path(searched).read_text())} if searched else {}; cases = [c for r in json.loads(Path(wild).read_text()) for c in r["cases"] if c["sha"] not in had]
    for c in cases: copies(c, work)
    def one(c):
        try: r = reviewed(c, work, python, model, s.get(c["sha"]) if searched else None, int(seconds))
        except Exception as e: print("failed", c["sha"][:8], repr(e)[:300], flush=True); return
        with lock: done.append(r); out.write_text(json.dumps(done, indent=1)); print(len(done), r["repo"], r["kind"], r["sha"][:8], "BUG" if r["bug"] else "OK" if r["bug"] is False else "?", "proven" if r["proof"] or any(not h["hit"].get("odd") for h in r["search"]) else "", r["seconds"], "s |", r["title"][:60], "|", (r["why"] or "")[:160].replace("\n", " "), r["problems"] or "", flush=True)
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, cases))


def here(wild, out, python):
    """Keeps the bugs that can be seen on this machine: with the fix's own tests, at least one that shows the bug fails on the code before the fix and passes after. Asta isn't involved."""
    import shutil, tempfile
    work = Path.home() / ".cache/bugproof/wild"; work.mkdir(parents=True, exist_ok=True); sets = json.loads(Path(wild).read_text()); cases = [c for r in sets for c in r["cases"] if c["kind"] == "fix"]
    for c in cases: copies(c, work)
    def shows(c):
        old, new = copies(c, work)
        with tempfile.TemporaryDirectory(prefix="asta-here-") as t:
            shutil.copytree(new, t + "/new", symlinks=True)
            for f in {s.split("::")[0] for s in c["shows"]}: Path(t, "new", f).parent.mkdir(parents=True, exist_ok=True); shutil.copy(old / f, Path(t, "new", f))
            good, bad = (passes(d, c["shows"], python) for d in (old, Path(t, "new")))
        print(c["repo"], c["sha"][:8], "shows here" if good - bad else f"doesn't show here ({len(good)} pass after the fix, {len(bad)} before)", c["title"][:70], flush=True); return bool(good - bad)
    with ThreadPoolExecutor(6) as ex: keep = {c["sha"] for c, ok in zip(cases, ex.map(shows, cases)) if ok}
    for r in sets: r["cases"] = [c for c in r["cases"] if c["kind"] != "fix" or c["sha"] in keep]
    Path(out).write_text(json.dumps(sets, indent=1)); print(len(keep), "of", len(cases), "bugs kept")


def table(wild, searched, out=None):
    s = {r["sha"]: proven(r) for r in json.loads(Path(searched).read_text())}; m = {r["sha"]: proven(r) for r in json.loads(Path(out).read_text())} if out else {}; total = {}
    for r in json.loads(Path(wild).read_text()) + [None]:
        for kind in ("fix", "refactor"):
            got = [(s.get(c["sha"], False), s.get(c["sha"], False) or m.get(c["sha"], False)) for c in r["cases"] if c["kind"] == kind] if r else total[kind]; total.setdefault(kind, []).extend(got if r else [])
            print(f"{r['repo'] if r else 'all'} {kind}: search {sum(a for a, _ in got)}, with the model {sum(b for _, b in got)}, of {len(got)}")


def build(mode, out):
    here, out = Path(__file__).resolve().parent, Path(out); out.mkdir(parents=True, exist_ok=True); files = {f: (here / f).read_text() for f in ("asta.py", "runner.py")}
    cases = [] if mode.startswith("mine") else json.loads((here / f"results/wild_{mode}.json").read_text())
    (out / "run.py").write_text(f"import pathlib, sys\nFILES = {files!r}\nCASES = {cases!r}\npathlib.Path('/tmp/b').mkdir(exist_ok=True); sys.path.insert(0, '/tmp/b')\nfor n, t in FILES.items(): (pathlib.Path('/tmp/b') / n).write_text(t)\n" + Path(__file__).read_text().split("\ndef build(")[0] + f"\n\n{dict(mine='mine()', mine2='mine(list(EXAM2))', minetrain='mine_training()').get(mode, 'search()')}\n")
    (out / "kernel-metadata.json").write_text(json.dumps({"id": "srioocode/" + (slug := "asta-wild" + f"-{mode}" * (mode != "mine")), "title": slug, "code_file": "run.py", "language": "python", "kernel_type": "script", "is_private": "true", "enable_gpu": "false", "enable_internet": "true", "dataset_sources": [], "competition_sources": [], "kernel_sources": []}))


if __name__ == "__main__" and "FILES" not in globals(): dict(build=build, hunt=hunt, table=table, review=review, here=here)[sys.argv[1]](*sys.argv[2:])
