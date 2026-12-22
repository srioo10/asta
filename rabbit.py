"""CodeRabbit on the first 20 bugs and 10 refactors of a list. `python rabbit.py prepare|run WORKDIR dev|final`, run can be restarted.
For a list made by wild.py: `python rabbit.py wild WORKDIR results/wild_exam2_here.json`, then run as above.

Each case is its own small repo with two commits named "before" and "after", so nothing in it says whether the change is a fix or a bug.
"""
import json, re, subprocess, sys, tempfile, time
from pathlib import Path

import bench

TAKE = {"fix": 20, "refactor": 10}


def git(d, *a): subprocess.run(["git", "-C", str(d), "-c", "user.name=bench", "-c", "user.email=bench@example.com", "-c", "commit.gpgsign=false", *a], check=True, capture_output=True)


def counts(repo, old, new, files):
    """How many functions a change touches, from the changed files alone."""
    import asta as b
    with tempfile.TemporaryDirectory() as t:
        for side, ref in (("old", old), ("new", new)):
            for f in files:
                r = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{f}"], capture_output=True)
                if not r.returncode: p = Path(t, side, f); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(r.stdout)
        return len(b.changes(Path(t, "old"), Path(t, "new"), files)[0])


def prepare(work, part):
    import asta as b
    out = []; repo = work / "sympy"
    for kind, want in TAKE.items():
        n = 0; skip = bench.SIZE[part][kind != "fix"][1]
        for sha, parent, title, _, files in bench.CANDIDATES[kind]:
            if n == want: break
            old, new = (sha, parent) if kind == "fix" else (parent, sha)
            if skip: skip -= 0 < counts(repo, old, new, files) <= bench.MOST; continue
            d = work / "rabbit" / sha[:10]; t = work / "rabbit-tmp"
            if not (d / ".git/case.json").exists():
                subprocess.run(["rm", "-rf", str(d), str(t)], check=True); b.export(repo, old, d); b.export(repo, new, t)
            else: t = None
            todo = b.changes(d, t, files)[0] if t else json.loads((d / ".git/case.json").read_text())
            if t and 0 < len(todo) <= bench.MOST:
                # only the source files change; the fix's own tests would give the answer away
                git(d, "init", "-q", "-b", "main")
                for f in subprocess.run(["git", "-C", str(repo), "diff", "--name-only", old, new], check=True, capture_output=True, text=True).stdout.split():
                    if f not in files: (d / f).unlink(missing_ok=True); (t / f).exists() and (d / f).write_bytes((t / f).read_bytes())
                git(d, "add", "-A", "-f"); git(d, "commit", "-qm", "before")
                for f in files: (d / f).write_bytes((t / f).read_bytes())
                git(d, "commit", "-qam", "after"); (d / ".git/case.json").write_text(json.dumps(todo))
            if not 0 < len(todo) <= bench.MOST: subprocess.run(["rm", "-rf", str(d)], check=True); continue
            n += 1; out.append({"kind": kind, "sha": sha, "title": title, "dir": str(d)})
    mixed = [c for i in range(10) for c in (out[2 * i], out[2 * i + 1], out[20 + i])]      # 2 bugs, 1 refactor, so a partial run is still balanced
    (work / "rabbit.json").write_text(json.dumps(mixed, indent=1)); print(len(mixed), "cases ready")


def wild(work, cases):
    """Every case of a wild.py list. All files are as they were before the fix, tests too; only the changed source files differ between the two commits."""
    import wild as w
    out = []; cache = Path.home() / ".cache/bugproof/wild"
    for c in (c for r in json.loads(Path(cases).read_text()) for c in r["cases"]):
        d = work / "rabbit" / c["sha"][:10]; old, new = w.copies(c, cache)
        if not (d / ".git").exists():
            subprocess.run(["rm", "-rf", str(d)], check=True); d.parent.mkdir(parents=True, exist_ok=True); subprocess.run(["cp", "-r", str(new), str(d)], check=True); git(d, "init", "-q", "-b", "main")
            for f in c["files"]: (d / f).write_bytes((old / f).read_bytes())
            git(d, "add", "-A", "-f"); git(d, "commit", "-qm", "before")
            for f in c["files"]: (d / f).write_bytes((new / f).read_bytes())
            git(d, "commit", "-qam", "after")
        out.append({"kind": c["kind"], "sha": c["sha"], "title": c["title"], "dir": str(d)})
    fixes, rest = ([c for c in out if (c["kind"] == "fix") == k] for k in (True, False)); every = max(1, len(fixes) // max(1, len(rest)))
    mixed = [x for i in range(len(rest)) for x in (*fixes[i * every:(i + 1) * every], rest[i])] + fixes[len(rest) * every:]      # so a partial run is still balanced
    (work / "rabbit.json").write_text(json.dumps(mixed, indent=1)); print(len(mixed), "cases ready")


def run(work, part):
    (work / "rabbit-out").mkdir(exist_ok=True)
    for i, c in enumerate(json.loads((work / "rabbit.json").read_text())):
        f = work / "rabbit-out" / f"{c['sha'][:10]}.jsonl"
        while not f.exists():
            r = subprocess.run(["coderabbit", "review", "--agent", "--committed", "--fresh", "--base-commit", "HEAD~1"], cwd=c["dir"], capture_output=True, text=True, timeout=1800); said = r.stdout + r.stderr
            if re.search(r"rate.?limit|too many", said, re.I) and '"finding"' not in r.stdout: print(time.strftime("%H:%M"), "hourly limit reached, waiting 10 minutes", flush=True); time.sleep(600); continue
            if r.returncode or "review_completed" not in r.stdout: print(c["sha"][:8], "failed:", said[-400:], flush=True); sys.exit(1)
            f.write_text(r.stdout); print(time.strftime("%H:%M"), i + 1, c["kind"], c["sha"][:8], r.stdout.count('"finding"'), "findings", flush=True)


if __name__ == "__main__":
    bench.CANDIDATES = json.loads((Path(__file__).parent / "results/candidates.json").read_text()); {"prepare": prepare, "wild": wild, "run": run}[sys.argv[1]](Path(sys.argv[2]), sys.argv[3])
