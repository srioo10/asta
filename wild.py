"""Real bugs from big projects Asta has never been near, so a good score can't come from knowing SymPy. `python wild.py build OUTDIR` writes the Kaggle job.

Takes recent fixes, newest first. One counts only if a test the fix added or changed fails on the code before it and passes after, so each bug is real
and can be shown. The case then goes backwards, the way bench.py does it: old is the fixed code, new brings the bug back. Refactors go forwards,
and all the tests that came with them have to pass on both sides. Picked without ever running Asta on them.
"""
import ast, json, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPOS = {"sqlalchemy/sqlalchemy": "greenlet typing_extensions", "pydata/xarray": "numpy pandas packaging scipy dask netCDF4", "dask/dask": "numpy pandas pyarrow cloudpickle partd toolz pyyaml click fsspec distributed", "pygments/pygments": "wcag-contrast-ratio",
         "sphinx-doc/sphinx": "sphinx defusedxml html5lib cython setuptools", "pylint-dev/astroid": "typing-extensions numpy attrs", "pylint-dev/pylint": "astroid isort mccabe tomlkit platformdirs dill requests GitPython", "pallets/werkzeug": "markupsafe ephemeral-port-reserve cryptography watchdog pytest-timeout", "Textualize/rich": "pygments markdown-it-py attrs"}
BUGS, SAFE, TRIES = 8, 4, 90                            # wanted per project, and how many commits to try for them
FIX = re.compile(r"\b(fix|fixes|fixed|bug|regression|crash|incorrect|wrong)\b", re.I); CALM = re.compile(r"\b(refactor|simplif|clean ?up|rename|reorgani|type hints?|annotat|typing|modernize)", re.I); NOT = re.compile(r"\b(typos?|docs?|docstring|ci|changelog|lint|mypy|pyright|tests?|flaky|release|bump|workflow|revert)\b", re.I)


def is_test(f): return bool(re.search(r"(^|/)(tests?|testing)/|(^|/)test_|_test\.py$|conftest", f))


def passes(tree, names):
    """Which of these tests pass on this copy."""
    src = os.pathsep.join(str(p) for p in (tree / "src", tree / "lib", tree) if p.is_dir())
    try: r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", "-o", "addopts=", "-W", "ignore", *names], cwd=tree, env={**os.environ, "PYTHONPATH": src, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired: return set()
    return {l.split(" ", 1)[1].split(" - ")[0].strip() for l in r.stdout.splitlines() if l.startswith("PASSED ")}


def touched(before, after):
    """Tests whose own code is new or changed."""
    import asta as b
    had = {n: ast.dump(x) for n, x in b.functions(b.parse(before) or ast.parse(""))}
    return ["::".join(n.split(".")) for n, x in b.functions(b.parse(after) or ast.parse("")) if n.split(".")[-1].startswith("test") and had.get(n) != ast.dump(x)]


def dig_up(repo, work):
    import asta as b
    name = repo.split("/")[1]; git = work / name; subprocess.run(["git", "clone", "-q", "--shallow-since=2025-06-01", "--single-branch", f"https://github.com/{repo}.git", str(git)], check=True)
    out, tried, t0 = {"fix": [], "refactor": []}, {"fix": 0, "refactor": 0}, time.time()
    for row in b.git(git, "log", "--no-merges", "--format=%H%x09%P%x09%cs%x09%s").splitlines():
        sha, parent, date, title = row.split("\t", 3); kind = "fix" if FIX.search(title) and not NOT.search(title) else "refactor" if CALM.search(title) and not FIX.search(title) else None
        if not kind or not parent or len(out[kind]) >= (BUGS if kind == "fix" else SAFE) or tried[kind] >= TRIES or time.time() - t0 > 5400: continue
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


def mine():
    need = sorted({w for v in REPOS.values() for w in v.split()} | {"pytest", "pytest-xdist", "hypothesis"}); subprocess.run([sys.executable, "-m", "pip", "install", "-q", *need], check=False)
    work = Path("/tmp/wild"); work.mkdir(); done = []
    def one(r):
        try: done.append(dig_up(r, work))
        except Exception as e: print("==", r, "failed", repr(e)[:300], flush=True)
        Path("/kaggle/working/wild.json").write_text(json.dumps(done, indent=1))
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, REPOS))


def build(out):
    here, out = Path(__file__).resolve().parent, Path(out); out.mkdir(parents=True, exist_ok=True); files = {f: (here / f).read_text() for f in ("asta.py", "runner.py")}
    (out / "run.py").write_text(f"import pathlib, sys\nFILES = {files!r}\npathlib.Path('/tmp/b').mkdir(exist_ok=True); sys.path.insert(0, '/tmp/b')\nfor n, t in FILES.items(): (pathlib.Path('/tmp/b') / n).write_text(t)\n" + Path(__file__).read_text().split("\ndef build(")[0] + "\n\nmine()\n")
    (out / "kernel-metadata.json").write_text(json.dumps({"id": "srioocode/asta-wild", "title": "asta-wild", "code_file": "run.py", "language": "python", "kernel_type": "script", "is_private": "true", "enable_gpu": "false", "enable_internet": "true", "dataset_sources": [], "competition_sources": [], "kernel_sources": []}))


if __name__ == "__main__" and "FILES" not in globals(): build(sys.argv[2])
