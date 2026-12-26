"""Teaches the model to write scripts that show bugs. The reward is whether running the script really shows one. Runs on Kaggle.

`python train.py build tasks|lessons|compare|sample|score|learn|rl ROUND OUTDIR` writes a kernel folder.
tasks   puts one small bug at a time into other people's libraries and writes the prompt for it (CPU). SymPy is never trained on.
lessons the same for real bugs, with answers cut from the test that came with each fix (CPU). Rule in results/round2_rule.md.
compare two untrained models answer the held-out and real prompts, to pick the one worth training (GPU). `score compare` marks them.
sample  the model answers every prompt a few times (GPU).
loop    the same on the real bugs, but it sees what its scripts did and tries again, three rounds (GPU).
score   runs every script against the code with and without the bug (CPU). A script that shows a steady, sensible difference wins.
learn   the student trains on the scripts that won, its own and the teacher's (GPU).
rl      GRPO on top of that: 8 answers per bug, each one run for its reward, and the ones that beat their own group get pushed up (2 GPUs).
teach   a much bigger open model answers the training prompts, here and not on Kaggle: `python train.py teach TASKS.json REPLIES.json SCORES.json`. `score teacher` marks
        its scripts exactly like the student's, and only the ones that win are ever learned from. It sees public library code and nothing else.
Three libraries are held out from training, and `real` is the 90 SymPy cases that were already used for practice.

Fixed before any training: the trained model is kept only if, with the same number of tries, it shows more of the real SymPy practice bugs than the
untrained one and wins no more refactors. If it passes, both run once on the 60 fixes nobody has used yet, and that is the number to quote.
Round `mine` does the same on the real bugs from `lessons`: sample mine0, score mine0, learn mine0, rl mine0, then sample and score mine1 (or mine2, after rl).
`python train.py verdict BEFORE.json AFTER.json` holds the two scores against the rule.
"""
import ast, copy, itertools, json, os, random, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODEL, TRIES = "Qwen/Qwen3-4B-Instruct-2507", 4; TEACHER = "opencode/deepseek-v4.1-flash-free"; RIVALS = [MODEL, "Qwen/Qwen3.5-4B"]
LIBS = json.loads((Path(__file__).resolve().parent / "results/libraries.json").read_text()) if "LIBS" not in globals() else LIBS      # repo -> commit, how many bugs, train or held
FLIP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In,
        ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Add, ast.FloorDiv: ast.Div, ast.Div: ast.FloorDiv, ast.And: ast.Or, ast.Or: ast.And}


def bugs(fn):
    """Every small bug this function could get: (kind, first line, its column, last line, its column, new text). Columns count bytes."""
    out = []
    def swap(kind, n, new): out.append((kind, n.lineno, n.col_offset, n.end_lineno, n.end_col_offset, new if isinstance(new, str) else ast.unparse(new)))
    for p in ast.walk(fn):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(p, field, None)
            if not isinstance(block, list): continue
            for i, s in enumerate(block):
                doc = isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                if doc or s is fn or not isinstance(s, (ast.If, ast.Assign, ast.AugAssign, ast.Expr, ast.Continue, ast.Break)) or isinstance(s, ast.If) and (s.orelse or field == "orelse" and len(block) == 1): continue
                if isinstance(s, ast.Assign) and not isinstance(s.targets[0], (ast.Attribute, ast.Subscript)) and sum(isinstance(x, ast.Name) and x.id == getattr(s.targets[0], "id", "") and isinstance(x.ctx, ast.Store) for x in ast.walk(fn)) < 2: continue      # or it's only a NameError
                swap("missing check" if isinstance(s, ast.If) else "missing step", s, "pass")
    for n in ast.walk(fn):
        m = copy.deepcopy(n)
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in FLIP: m.ops = [FLIP[type(n.ops[0])]()]; swap("wrong comparison", n, f"({ast.unparse(m)})" if n.lineno != n.end_lineno else m)
        elif isinstance(n, ast.BoolOp):
            m.op = FLIP[type(n.op)](); swap("and for or", n, f"({ast.unparse(m)})")
            for i in range(len(n.values)): m = copy.deepcopy(n); del m.values[i]; swap("half a condition", n, f"({ast.unparse(m if len(m.values) > 1 else m.values[0])})")
        elif isinstance(n, ast.BinOp) and type(n.op) in FLIP and not any(isinstance(x, (ast.JoinedStr, ast.List)) or isinstance(x, ast.Constant) and isinstance(x.value, str) for x in ast.walk(n)): m.op = FLIP[type(n.op)](); swap("wrong operator", n, f"({ast.unparse(m)})")
        elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not): swap("lost not", n, f"({ast.unparse(n.operand)})")
        elif isinstance(n, ast.Constant) and type(n.value) is int and n.value < 1000: swap("off by one", n, str(n.value + 1)); n.value and swap("off by one", n, str(n.value - 1))
        elif isinstance(n, ast.Call) and n.keywords and n.keywords[-1].arg: m.keywords.pop(); swap("lost argument", n, m)
        elif isinstance(n, ast.Call) and len(n.args) == 2 and not n.keywords and not any(isinstance(a, ast.Starred) for a in n.args): m.args.reverse(); swap("swapped arguments", n, m)
    return out


def put(src, bug):
    _, l1, c1, l2, c2, new = bug; lines = src.encode().splitlines(keepends=True)
    return b"".join([*lines[:l1 - 1], lines[l1 - 1][:c1], new.encode(), lines[l2 - 1][c2:], *lines[l2:]]).decode()


def fetch(work):
    for repo, l in LIBS.items():
        d = work / repo.split("/")[1]
        if d.exists(): continue
        d.mkdir(parents=True)
        for a in (["init", "-q"], ["fetch", "-q", "--depth", "1", f"https://github.com/{repo}.git", l["commit"]], ["checkout", "-q", "FETCH_HEAD"]): subprocess.run(["git", "-C", str(d), *a], check=True)


def pick(root, most, rng):
    """Up to two bugs per function, spread over the kinds so no one kind takes over."""
    import asta as b
    found = []
    for p in sorted(root.rglob("*.py")):
        f = p.relative_to(root).as_posix()
        if any(w in f.lower() for w in ("test", "doc", "example", "bench", "setup.py", "conftest", "_vendor", "script", "noxfile", "tasks", "__main__")) or not (tree := b.parse(p)): continue
        for name, fn in b.functions(tree):
            if 4 <= fn.end_lineno - fn.lineno <= 80 and isinstance(fn, ast.FunctionDef) and (all_ := bugs(fn)):
                kinds = sorted({x[0] for x in all_}); rng.shuffle(kinds); found += [(f, name, rng.choice([x for x in all_ if x[0] == k])) for k in kinds[:2]]
    rng.shuffle(found); out = []
    for f, name, bug in found:
        if len(out) == most: break
        src = (root / f).read_text()
        try: new = put(src, bug); ast.parse(new)
        except (SyntaxError, UnicodeDecodeError): continue
        out.append({"file": f, "name": name, "bug": bug[0], "new": new})
    return out


def twin(root, t, to):
    """A copy of the library with the bug in it. Hard links, so it's quick."""
    subprocess.run(["rm", "-rf", str(to)], check=True); subprocess.run(["cp", "-al", str(root), str(to)], check=True);      # an old copy would make cp nest the new one inside it
    p = to / t["file"]; p.unlink(); p.write_text(t["new"]); return to


PART = "dev"      # the SymPy commits used; the one-time exam sets it to "fresh"


def real():
    import asta as b, bench
    if PART == "wild":                                                  # the six sealed projects, laid out the way the SymPy cases are
        import wild; work = Path("/tmp/wild"); out = []
        for c in (c for r in json.loads(Path("/tmp/b/wild_sealed.json").read_text()) for c in r["cases"]):
            old, new = wild.copies(c, work); out += [({**c, "dir": str(old.parent)}, ch) for ch in b.changes(old, new, c["files"])[0]]
        return out
    bench.CANDIDATES = CANDIDATES; work = Path("/tmp/real"); work.mkdir(exist_ok=True)
    return [(c, ch) for c in bench.load(PART, work) for ch in c["todo"]]


def tasks():
    import asta as b
    work = Path("/tmp/libs"); out = []
    if PART != "dev": return Path("/kaggle/working/tasks.json").write_text(json.dumps([{"id": f"{c['sha']} {ch['name']}", "set": "exam " + c["kind"], "prompt": b.ideas_prompt(ch, Path(c["dir"], "new"))} for c, ch in real()]))
    fetch(work)
    def one(j):
        repo, l, i, t = j; root = work / repo.split("/")[1]; new = twin(root, t, Path(f"/tmp/twins/{root.name}{i}")); todo, _ = b.changes(root, new, [t["file"]])
        if len(todo) == 1:
            pair = b.Pair(root, new, sandbox=False, jobs=1); got = pair.run(todo[0], [{"setup": "", "code": "result = 1"}]); pair.close()
            if all(isinstance(g, list) for g in got): out.append({"id": f"{root.name}-{i}", "set": l["set"], "repo": repo, **t, "prompt": b.ideas_prompt(todo[0], new)})      # both versions at least import
        subprocess.run(["rm", "-rf", str(new)])
    Path("/tmp/twins").mkdir(exist_ok=True); jobs = [(r, l, i, t) for r, l in LIBS.items() for i, t in enumerate(pick(work / r.split("/")[1], l["bugs"], random.Random(r)))]
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, jobs))
    out += [{"id": f"{c['sha']} {ch['name']}", "set": "real " + c["kind"], "prompt": b.ideas_prompt(ch, Path(c["dir"], "new"))} for c, ch in real()]
    from collections import Counter
    Path("/kaggle/working/tasks.json").write_text(json.dumps(out)); print(len(jobs), "made", len(out), "kept", Counter((t["set"], t.get("repo")) for t in out), Counter(t.get("bug") for t in out))


HELD = ("hgrecco/pint", "scrapy/scrapy", "Python-Markdown/markdown", "getsentry/responses", "agronholm/anyio")      # nothing learns from these, see results/round2_rule.md


def as_script(c):
    """A case the way a model writes it: one block that ends in the value to look at."""
    t = ast.parse(c["setup"] + "\n" + c["code"]); t.body[-1] = ast.Expr(t.body[-1].value); return ast.unparse(t)


def only(text, names):
    """A test file with just these tests in it, and everything that isn't a test."""
    t = ast.parse(text); keep = lambda n: not (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")) or n.name in names
    for n in ast.walk(t):
        if isinstance(n, (ast.Module, ast.ClassDef)): n.body = [x for x in n.body if keep(x)] or [ast.Pass()]
    return ast.unparse(t)


def smaller(src):
    """The same script with one statement less, for every statement but the last."""
    t = ast.parse(src); spots = [(p, f, i) for p in ast.walk(t) for f in ("body", "orelse", "finalbody") if isinstance(b := getattr(p, f, None), list) for i in range(len(b)) if not (p is t and i == len(b) - 1)]; out = []
    for p, f, i in spots:
        b = getattr(p, f); gone = b.pop(i); empty = not b and f == "body"; empty and b.append(ast.Pass())
        if not (empty and isinstance(gone, ast.Pass)): out.append((ast.unparse(t), sum(1 for _ in ast.walk(gone))))
        if empty: b.pop()
        b.insert(i, gone)
    return [x for x, _ in sorted(out, key=lambda x: -x[1])]          # the biggest pieces first


def shrunk(pair, ch, src, seconds=25):
    """Leaves out whatever the script doesn't need to show the same difference."""
    import asta as b
    one = lambda x: b.as_case(x); same = lambda a, c: "bad" not in a and "bad" not in c and [b.outcome(a), b.outcome(c)] == want and b.differs(a, c); t0 = time.time(); x, y = pair.run(ch, [one(src)])
    if isinstance(x, dict) or isinstance(y, dict): return src
    want = [b.outcome(x[0]), b.outcome(y[0])]
    if "bad" in x[0] or "bad" in y[0] or not b.differs(x[0], y[0]): return src
    while time.time() - t0 < seconds:
        tries = smaller(src)[:60]
        if not tries: break
        x, y = pair.run(ch, [one(k) for k in tries]); good = [k for k, p, q in zip(tries, x, y) if same(p, q)]
        if not good: break
        src = good[0]
    return src


def looked_at(st):
    """What an assertion looks at, or None if this isn't one. `with raises(...)` looks at what's inside."""
    import asta as b
    if isinstance(st, ast.Assert): t = st.test; return t.left if isinstance(t, ast.Compare) else t.operand if isinstance(t, ast.UnaryOp) else t
    if isinstance(st, ast.With) and any(isinstance(i.context_expr, ast.Call) and b.called(i.context_expr) in ("raises", "assertRaises", "assertRaisesRegex", "raises_regex") for i in st.items): return st.body[-1].value if isinstance(st.body[-1], (ast.Expr, ast.Assign, ast.Return)) else None
    if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and re.match(r"assert[A-Z_]", b.called(st.value)): return next((a for a in st.value.args if not isinstance(a, ast.Constant)), None)


STAND_IN = {"tmp_path": "import pathlib, tempfile\ntmp_path = pathlib.Path(tempfile.mkdtemp())", "tmpdir": "import pathlib, tempfile\ntmpdir = pathlib.Path(tempfile.mkdtemp())", "test_client_factory": "from starlette.testclient import TestClient\ntest_client_factory = TestClient"}      # fixtures that are easy to do without


def rewritten(text, names, rows=12):
    """Whole tests as scripts, one for every assertion: the test runs as it is, but instead of checking the value, the script ends in it."""
    import asta as b
    tree = ast.parse(text)
    for k in (k for k in tree.body if isinstance(k, ast.ClassDef)):          # a test's own helper isn't a private part of the library
        mine = {n.name for n in k.body if isinstance(n, ast.FunctionDef) and re.match(r"_[a-z]", n.name)}
        for n in ast.walk(k):
            if isinstance(n, ast.FunctionDef) and n.name in mine: n.name = n.name[1:] + "_"
            elif isinstance(n, ast.Attribute) and n.attr in mine and getattr(n.value, "id", "") in ("self", "cls"): n.attr = n.attr[1:] + "_"
    bare = copy.deepcopy(tree)          # the test itself is written out below, so its class only has to bring the helpers
    for k in (k for k in bare.body if isinstance(k, ast.ClassDef)): k.body = [n for n in k.body if not getattr(n, "name", "").startswith("test")] or [ast.Pass()]
    head = b.head_of(bare); out = []; simple = {n.name for n in tree.body if b.fixture(n)}
    for own, n in [("", n) for n in tree.body] + [(k.name, n) for k in tree.body if isinstance(k, ast.ClassDef) for n in k.body]:
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) or n.name not in names: continue
        n = copy.deepcopy(n); made = []
        for a in list(n.args.args):
            if a.arg in STAND_IN and a.arg not in simple: made.append(STAND_IN[a.arg]); n.args.args.remove(a)
        count = sum(looked_at(x) is not None for x in ast.walk(n) if isinstance(x, ast.stmt))
        for lines in b.given(n, tree, own, rows):
            for want in range(min(count, 8)):
                m = copy.deepcopy(n); at = [0]
                def walk(body):
                    new = []
                    for st in body:
                        v = looked_at(st)
                        if v is not None:
                            at[0] += 1
                            if at[0] - 1 == want: new += [*(st.body[:-1] if isinstance(st, ast.With) else []), ast.Assign([ast.Name("got", ast.Store())], v)]; continue
                            continue
                        for f_ in ("body", "orelse", "finalbody"):
                            if isinstance(getattr(st, f_, None), list): setattr(st, f_, walk(getattr(st, f_)) or ([ast.Pass()] if f_ == "body" else []))
                        new.append(st)
                    return new
                body = walk(m.body); pre = ast.parse("\n".join([*made, *lines])).body
                if any(isinstance(x, (ast.Await, ast.AsyncWith, ast.AsyncFor)) for st in body for x in ast.walk(st)): main = ast.parse("import asyncio\nasync def main():\n    pass\nasyncio.run(main())"); main.body[1].body = [*body, ast.Return(ast.Name("got", ast.Load()))]; whole = [*pre, *main.body]
                else: whole = [*pre, *body, ast.Expr(ast.Name("got", ast.Load()))]
                out.append(head + "\n" + ast.unparse(ast.fix_missing_locations(ast.Module(whole, []))))
    return list(dict.fromkeys(out))


def helped(text, names):
    """sqlglot tests go through a helper class. This writes what the helper does, the way a user would."""
    tree = ast.parse(text); out = []
    for k in (k for k in tree.body if isinstance(k, ast.ClassDef)):
        me = next((ast.literal_eval(n.value) for n in k.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "dialect" and isinstance(n.value, ast.Constant)), None); go = lambda sql, read, write: out.append(f"import sqlglot\nsqlglot.parse_one({sql!r}, read={read!r}).sql(dialect={write!r})")
        for c in (c for n in k.body if getattr(n, "name", "") in names for c in ast.walk(n) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in ("validate_identity", "validate_all") and c.args and isinstance(c.args[0], ast.Constant)):
            sql = c.args[0].value; go(sql, me, me)
            for w in c.keywords:
                if w.arg not in ("read", "write") or not isinstance(w.value, ast.Dict): continue
                for d, x in zip(w.value.keys, w.value.values):
                    if isinstance(d, ast.Constant): w.arg == "write" and go(sql, me, d.value); w.arg == "read" and isinstance(x, ast.Constant) and go(x.value, d.value, me)
    return list(dict.fromkeys(out))


def taught(c, ch, old, git, pair, most=8, seconds=90):
    """Scripts that show a real bug, cut from the test the project wrote when it fixed it. They're marked exactly like a model's, so only what really shows it stays.
    The model never gets to see that test: its prompt is made from the tree before the fix."""
    import asta as b
    ids = list(dict.fromkeys(map(b.short, c["shows"]))); told = old.parent / "told"; won, t0 = {}, time.time()
    if not told.exists():
        subprocess.run(["cp", "-al", str(old), str(told)], check=True)
        for f in {i.split("::")[0] for i in ids}: p = told / f; p.unlink(missing_ok=True); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(only(b.git(git, "show", f"{c['sha']}:{f}"), {i.split("::")[-1] for i in ids}))
    names = {i.split("::")[-1] for i in ids}; texts = [(f, (told / f).read_text()) for f in dict.fromkeys(i.split("::")[0] for i in ids)]; whole = [x for f, t in texts for x in (helped(t, names) if c["repo"] == "tobymao/sqlglot" else []) + rewritten(t, names)]
    parts = [x for k in b.seeds(told, {**ch, "covered": ids}, 100, ids) if not re.search(r"\bassert|\.assert|\.validate_|\bpytest\b|\bmock", (x := as_script(k)).splitlines()[-1])]
    scripts = [x for x in dict.fromkeys(y for p in itertools.zip_longest(whole, parts) for y in p if y) if len(x) < 9000]
    for i in range(0, len(scripts), 6):
        if len(won) >= most or time.time() - t0 > seconds: break
        for k, g in enumerate(judge(pair, ch, "\n".join(f"```python\n{x}\n```" for x in scripts[i:i + 6]))[0]):
            if g == "miss" or len(won) >= most: continue          # one that only reached the bug may still show it once the rest of the test is gone
            x = shrunk(pair, ch, scripts[i + k])
            if x in won or len(x) > 900 or b.unfair(b.as_case(x)): continue
            got, shown = judge(pair, ch, f"```python\n{x}\n```")
            if got == ["win"]: won[x] = shown[0]
    return [{"script": x, "shown": v} for x, v in won.items()]


def projects(work, repos, python=sys.executable):
    """The real projects and what they need to run."""
    import wild
    for w in ("pytest hypothesis", *(wild.PRACTISE_ON[r] for r in repos)): w and subprocess.run([sys.executable, "-m", "pip", "--python", str(python), "install", "-q", *w.split()], check=False)      # one at a time, so a clash costs one project
    wild.SINCE = "2023-01-01"; work.mkdir(exist_ok=True)
    def clone(r): subprocess.run(["git", "clone", "-q", f"--shallow-since={wild.SINCE}", "--single-branch", f"https://github.com/{r}.git", str(work / r.split("/")[1])], check=True)
    with ThreadPoolExecutor(4) as ex: list(ex.map(clone, repos))


def laid_out(t, work):
    """Both versions of a task, what changed, and the folder to throw away after. A planted bug goes into a copy of the library, a real one is the commit played backwards."""
    import asta as b, hashlib
    if "case" not in t: old = work / t["repo"].split("/")[1]; new = twin(old, t, Path("/tmp/twins", t["id"])); return old, new, b.changes(old, new, [t["file"]])[0][0], new
    import wild; name = t["repo"].split("/")[1]; own = Path("/tmp/twins", hashlib.md5(t["id"].encode()).hexdigest()[:16]); subprocess.run(["rm", "-rf", str(own)], check=True); own.mkdir(parents=True); (own / name).symlink_to(work / name)      # a folder of its own, because two tasks can be from one commit
    old, new = wild.copies(t["case"], own); return old, new, next(ch for ch in b.changes(old, new, t["case"]["files"])[0] if (ch["file"], ch["name"]) == (t["file"], t["name"])), own


def lessons(hours=10.5):
    """Prompts and proven answers for the real bugs in MINED. CPU only."""
    import asta as b, wild
    work = Path("/tmp/mined"); projects(work, [r["repo"] for r in MINED if r["cases"]]); t0 = time.time(); out, bad = [], []
    def one(c):
        if time.time() - t0 > hours * 3600: return bad.append([c["sha"], "out of time"])
        pair = None; git = work / c["repo"].split("/")[1]; here = work / "cases" / f"{git.name}-{c['sha'][:8]}"
        try:
            old, new = wild.copies(c, work); pair = b.Pair(old, new, sandbox=False, jobs=1)
            for ch in b.changes(old, new, c["files"])[0]:
                try: won = taught(c, ch, old, git, pair) if c["kind"] == "fix" else []
                except b.Stuck: won = []
                out.append({"id": f"{c['sha']} {ch['name']}", "set": ("held " if c["repo"] in HELD else "train ") + c["kind"], "repo": c["repo"], "case": {k: c[k] for k in ("repo", "kind", "sha", "parent", "files")}, "file": ch["file"], "name": ch["name"], "prompt": b.ideas_prompt(ch, new), "gold": won})
        except Exception as e: bad.append([c["sha"], repr(e)[:200]]); print("skipped", c["repo"], c["sha"][:8], repr(e)[:200], flush=True)
        finally: pair and pair.close(); subprocess.run(["rm", "-rf", str(here)])
        if (len(out) + len(bad)) % 20 == 0: Path("/kaggle/working/tasks.json").write_text(json.dumps(list(out))); print(len(out), "changes,", sum(bool(t["gold"]) for t in out), "with a proven script,", len(bad), "skipped,", round(time.time() - t0), "s", flush=True)
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, sorted((c for r in MINED for c in r["cases"]), key=lambda c: c["sha"])))
    Path("/kaggle/working/tasks.json").write_text(json.dumps(out)); Path("/kaggle/working/skipped.json").write_text(json.dumps(bad))
    for s in sorted({t["set"] for t in out}): m = [t for t in out if t["set"] == s]; print(s, len({t["case"]["sha"] for t in m}), "commits,", len(m), "changes,", len({t["case"]["sha"] for t in m if t["gold"]}), "commits with a proven script,", sum(len(t["gold"]) for t in m), "scripts")


def asked(t):
    import asta as b
    return t["prompt"][:14000] + b.RULES


def given(name): return [json.loads(p.read_text()) for p in sorted(Path("/kaggle/input").rglob(name))]


def sample(g, compare=False):
    from vllm import LLM, SamplingParams
    from vllm.lora.request import LoRARequest
    lora = sorted(Path("/kaggle/input").rglob("adapter_config.json")); t0 = time.time(); model = RIVALS[1] if compare else MODEL
    mine = [t for t in given("tasks.json")[0] if PART != "dev" or ("case" in t and (not lora or t["set"].startswith("held "))) or "case" not in t and (t["set"] == "train") == (not compare and not lora)][g::2]      # untrained: answers to learn from. Trained: the tasks it never saw, to compare with the untrained one
    more = dict(limit_mm_per_prompt={"image": 0, "video": 0}, max_num_seqs=128) if "3.5" in model else {}
    llm = LLM(model, dtype="half", max_model_len=6144, gpu_memory_utilization=.94, seed=g, **(dict(enable_lora=True, max_lora_rank=16) if lora else {}), **more)
    got = llm.chat([[{"role": "user", "content": asked(t)}] for t in mine], SamplingParams(n=TRIES, temperature=.8, top_p=.95, max_tokens=700), lora_request=LoRARequest("asta", 1, str(lora[0].parent)) if lora else None, use_tqdm=False, chat_template_kwargs={"enable_thinking": False})
    Path(f"/kaggle/working/replies{g}.json").write_text(json.dumps({"model": model, "replies": {t["id"]: [o.text for o in r.outputs] for t, r in zip(mine, got)}})); print(model, len(got), "prompts", round(time.time() - t0), "s", flush=True)


def blocks(reply):
    import re
    return re.findall(r"```(?:python|py)?\n(.*?)```", reply, re.S)[:6]


def judge(pair, ch, reply, notes=None):
    """For each script in a reply: win, touched (ran the changed lines) or miss, and what it showed. `notes` gets what each one did, in words for the model."""
    import asta as b
    cases = [(i, c) for i, s in enumerate(blocks(reply)) for c in b.cases_from(f"```python\n{s}```")[-3:] if b.unfair(c) != "changes the library itself"]; out = ["miss"] * len(blocks(reply)); shown = {}
    if not cases: return out, shown
    cases = list(zip([i for i, _ in cases], b.filled([c for _, c in cases], Path(pair.trees[1]), ch)))
    x, y = pair.run(ch, [c for _, c in cases]); edited = {(0, l) for l in ch["old_lines"]} | {(1, l) for l in ch["new_lines"]}
    if isinstance(x, dict) or isinstance(y, dict): return out, shown
    for (i, c), p, q in zip(cases, x, y):
        if out[i] == "win": continue
        if edited & ({(0, l) for l in p["lines"]} | {(1, l) for l in q["lines"]}): out[i] = "touched"
        if (kind := b.differs(p, q)) and not b.minor(p, q, c) and pair.steady(ch, c, kind): out[i] = "win"; shown[i] = [(c["setup"] + "\n" + c["code"])[-400:], b.outcome(p)[:200], b.outcome(q)[:200]]
        elif notes is not None: notes.append(f"```python\n{c['setup'][-250:]}\n{c['code'][-450:]}\n```\nThis {b.happened(c, p, q, edited)}{f', and it {why}' if (why := b.unfair(c)) else ''}.")
    return out, shown


def again(t, notes):
    return asked(t) + ("\n\nThese scripts were tried already and none of them showed a difference that counts:\n\n" + "\n\n".join(notes[-8:]) + "\n\nWork out why not, then write 6 different ones." if notes else "")


def loop(g, rounds=3, hours=1.0):
    """Like sample, on the real bugs only, but each round the model sees what its scripts did and tries again where nothing is shown yet.
    Round one is the same as sample, so the gain from the later rounds is measured against it."""
    import asta as b
    from vllm import LLM, SamplingParams
    from vllm.lora.request import LoRARequest
    lora = sorted(Path("/kaggle/input").rglob("adapter_config.json")); known = {f"{c['sha']} {ch['name']}": (Path(c["dir"], "old"), Path(c["dir"], "new"), ch) for c, ch in real()}
    todo = [t for t in given("tasks.json")[0] if t["id"] in known][g::2]; told, won, t0 = {t["id"]: [] for t in todo}, {}, time.time()
    llm = LLM(MODEL, dtype="half", max_model_len=8192, gpu_memory_utilization=.94, seed=g, **(dict(enable_lora=True, max_lora_rank=16) if lora else {}))
    def mark(a):
        t, outs = a; old, new, ch = known[t["id"]]
        if time.time() - t0 > hours * 3600: return t["id"], None, []                  # out of time: left as not shown
        pair = b.Pair(old, new, sandbox=False, jobs=1); notes = []
        try:
            for o in outs:
                got, shown = judge(pair, ch, o.text, notes)
                if shown: return t["id"], shown, notes
        except Exception as e: print("skipped", t["id"], repr(e)[:200], flush=True)
        finally: pair.close()
        return t["id"], None, notes
    for k in range(rounds):
        left = [t for t in todo if t["id"] not in won]
        if time.time() - t0 > hours * 3600: break
        got = llm.chat([[{"role": "user", "content": again(t, told[t["id"]])}] for t in left], SamplingParams(n=TRIES, temperature=.8, top_p=.95, max_tokens=700), lora_request=LoRARequest("asta", 1, str(lora[0].parent)) if lora else None, use_tqdm=False, chat_template_kwargs={"enable_thinking": False})
        with ThreadPoolExecutor(2) as ex:
            for i, shown, notes in ex.map(mark, zip(left, [r.outputs for r in got])):
                told[i] += notes
                if shown: won[i] = {"round": k + 1, "shown": shown}
        print(f"round {k + 1}: {len(won)} of {len(todo)} shown, {round(time.time() - t0)} s", flush=True)
        Path(f"/kaggle/working/loop{g}.json").write_text(json.dumps({"model": MODEL, "trained": bool(lora), "tasks": [t["id"] for t in todo], "won": won}))


def carry_on(pair, ch, replies, budget=30):
    """The search, started from the model's scripts. They often get the right call with the wrong number in it."""
    import asta as b
    cases = b.filled([c for r in replies for c in b.cases_from(r) if not b.unfair(c)], Path(pair.trees[1]), ch); hit = b.hunt(pair, ch, cases, budget) if cases else None
    return hit and {"proven": not b.minor(*[{"ok": hit[k]} for k in ("old", "new")], hit["case"]) if hit["case"] and not hit["odd"] else not hit["odd"], **hit}


def score():
    import asta as b
    work = Path("/tmp/libs"); Path("/tmp/twins").mkdir(exist_ok=True); said = {}; res = []
    for r in given("replies*.json"): said.setdefault(r["model"], {}).update(r["replies"])
    todo = [t for t in given("tasks.json")[0] if any(t["id"] in r for r in said.values())]
    if any("case" in t for t in todo): projects(work, sorted({t["repo"] for t in todo})); known = {}
    else: fetch(work); known = {f"{c['sha']} {ch['name']}": (Path(c["dir"], "old"), Path(c["dir"], "new"), ch) for c, ch in real()}
    t0 = time.time()
    def one(t):
        old, new, ch, twin_ = (*known[t["id"]], None) if t["id"] in known else laid_out(t, work)
        pair = b.Pair(old, new, sandbox=False, jobs=1)
        for model, replies in said.items():
            r = []
            for reply in replies.get(t["id"], []):
                try: got, shown = judge(pair, ch, reply)
                except Exception as e: got, shown = ["problem"], {"e": repr(e)[:200]}; pair.close(); pair = b.Pair(old, new, sandbox=False, jobs=1)
                r.append({"scripts": got, "shown": shown})
            more = None
            if r and t["id"] in known:
                try: more = carry_on(pair, ch, replies[t["id"]])
                except Exception as e: more = {"proven": False, "problem": repr(e)[:200]}; pair.close(); pair = b.Pair(old, new, sandbox=False, jobs=1)
            if r: res.append({"id": t["id"], "set": t["set"], "repo": t.get("repo"), "bug": t.get("bug"), "model": model, "tries": r, "search": more})
        pair.close(); twin_ and subprocess.run(["rm", "-rf", str(twin_)])
        if len(res) % 50 < len(said): print(len(res), "of", len(todo), round(time.time() - t0), "s", flush=True); Path("/kaggle/working/scores.json").write_text(json.dumps(res))
    def safe(t):
        try: one(t)
        except Exception as e: print("skipped", t["id"], repr(e)[:300], flush=True)
    with ThreadPoolExecutor(4) as ex: list(ex.map(safe, todo))
    Path("/kaggle/working/scores.json").write_text(json.dumps(res)); summary(res)


def summary(res):
    for s, model in sorted({(r["set"], r["model"]) for r in res}):
        m = [r for r in res if (r["set"], r["model"]) == (s, model)]; won = [[("win" in t["scripts"]) for t in r["tries"]] for r in m]; n = sum(map(len, won)) or 1
        print(f"{model} {s}: {len(m)} tasks, one reply shows it {sum(map(sum, won)) / n:.1%}, any of {TRIES} {sum(map(any, won)) / len(m):.1%}, scripts that win {sum(x == 'win' for r in m for t in r['tries'] for x in t['scripts'])} of {sum(len(t['scripts']) for r in m for t in r['tries'])}" + (f", with the search on top {sum(bool(r.get('search') and r['search']['proven']) for r in m)} of {len(m)}" if s.startswith("real") else ""))


def verdict(before, after):
    """The rule in results/round2_rule.md, on the scores of the untrained and the trained model. A fix counts as shown when any answer about any of its functions shows it."""
    def shown(res, kind): m = [r for r in res if r["set"] == f"held {kind}"]; return {r["id"].split()[0] for r in m}, {r["id"].split()[0] for r in m if any("win" in x["scripts"] for x in r["tries"])}
    (f0, a), (f1, z), (r0, c), (r1, d) = shown(before, "fix"), shown(after, "fix"), shown(before, "refactor"), shown(after, "refactor")
    assert f0 == f1 and r0 == r1, "the two weren't asked about the same commits"
    good = len(z) >= 1.5 * len(a) and len(z) >= len(a) + 10 and len(d) <= len(c) + 1
    return good, f"fixes shown {len(a)} -> {len(z)} of {len(f0)}, refactors flagged {len(c)} -> {len(d)} of {len(r0)}: {'better' if good else 'not better'}"


def pairs(todo, said, scores, rng, each=2):
    """Training answers: up to 6 different scripts per bug that really showed it, topped up with ones that at least ran the changed lines."""
    text = {}; best = {}
    for r in said:
        for k, v in r["replies"].items(): text[r["model"], k] = v
    for s in scores:
        for n, x in enumerate(s["tries"]):
            for mark, script in zip(x["scripts"], blocks(text.get((s["model"], s["id"]), [""] * (n + 1))[n])):
                if mark in ("win", "touched"): best.setdefault(s["id"], {"win": {}, "touched": {}})[mark][script.strip()] = 1
    out = []
    for t in todo:
        b = best.get(t["id"], {"win": {}, "touched": {}}); win = list(dict.fromkeys([*(g["script"].strip() for g in t.get("gold", [])), *b["win"]]))
        if t["set"] not in ("train", "train fix") or not win: continue
        rng.shuffle(win); rest = list(b["touched"]); rng.shuffle(rest)
        for k in range(min(each, -(-len(win) // 6))):
            mine = win[k * 6:k * 6 + 6]; mine += rest[:6 - len(mine)]
            if "case" in t: mine = [x for i, x in enumerate(mine) if not i or sum(map(len, mine[:i + 1])) < 2200]      # an answer gets 700 tokens, so what doesn't fit would teach it to be cut off
            rng.shuffle(mine)
            out.append({"prompt": [{"role": "user", "content": asked(t)}], "completion": [{"role": "assistant", "content": "\n\n".join(f"```python\n{s}\n```" for s in mine)}]})
    return out


def learn():
    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import SFTConfig, SFTTrainer
    rows = pairs(given("tasks.json")[0], given("replies*.json"), [s for r in given("scores.json") for s in r], random.Random(0)); print(len(rows), "training answers", flush=True)
    tok = AutoTokenizer.from_pretrained(MODEL); fits = [r for r in rows if len(tok.apply_chat_template(r["prompt"] + r["completion"], return_dict=False)) <= 4096]; print(len(rows) - len(fits), "too long", flush=True); rows = fits      # a longer one would lose its end, and that's the answer
    m = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float16, device_map={"": 0})
    args = SFTConfig(output_dir="/tmp/out", num_train_epochs=2, learning_rate=1e-4, per_device_train_batch_size=1, gradient_accumulation_steps=8, gradient_checkpointing=True, fp16=True, bf16=False, max_length=4096, warmup_steps=.05, logging_steps=5, save_strategy="no", report_to="none", seed=0)
    tr = SFTTrainer(model=m, args=args, train_dataset=Dataset.from_list(rows), peft_config=LoraConfig(r=16, lora_alpha=32, task_type="CAUSAL_LM", target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])); tr.train()
    tr.model.save_pretrained("/kaggle/working/adapter"); print([round(h["loss"], 3) for h in tr.state.log_history if "loss" in h], flush=True)


def worth(scripts):
    """The reward for one answer. Showing the bug at all matters most, then how many of 6 scripts show it. Reaching the changed lines is worth a little."""
    return ("win" in scripts) + sum({"win": 1, "touched": .2}.get(s, 0) for s in scripts[:6]) / 6


def edge(rewards):
    """How much better each answer is than its own group. Nothing to learn when they're all the same."""
    mean = sum(rewards) / len(rewards); sd = (sum((r - mean) ** 2 for r in rewards) / len(rewards)) ** .5
    return [(r - mean) / sd if sd > 1e-6 else 0.0 for r in rewards]


def writer():
    """The second GPU: reads a line with an adapter and prompts, answers with the token ids."""
    from vllm import LLM, SamplingParams
    from vllm.inputs import TokensPrompt
    from vllm.lora.request import LoRARequest
    real_out = os.fdopen(os.dup(1), "w"); os.dup2(2, 1); llm = LLM(MODEL, dtype="half", max_model_len=6144, gpu_memory_utilization=.9, enable_lora=True, max_lora_rank=16, max_loras=1)
    for n, line in enumerate(sys.stdin, 1):
        job = json.loads(line); got = llm.generate([TokensPrompt(prompt_token_ids=p) for p in job["prompts"]], SamplingParams(n=job["n"], temperature=.9, top_p=1, max_tokens=700, seed=n), lora_request=LoRARequest(f"v{n}", n, job["adapter"]), use_tqdm=False)
        real_out.write(json.dumps([[list(o.token_ids) for o in r.outputs] for r in got]) + "\n"); real_out.flush()


def answer_logprob(m, x, n, chunk=128):
    """Mean log-probability of the last n tokens of x. The vocabulary scores are made a chunk at a time and remade during backward, so they never all sit in memory: kept whole they ran a T4 out of memory."""
    import torch
    from torch.utils.checkpoint import checkpoint
    h = m.get_base_model().model(x).last_hidden_state[0, -n - 1:-1]; head = m.get_output_embeddings(); want = x[0, -n:]
    part = lambda hh, ww: torch.log_softmax(head(hh).float(), -1).gather(1, ww[:, None]).sum()
    return sum(checkpoint(part, h[i:i + chunk], want[i:i + chunk], use_reentrant=False) for i in range(0, n, chunk)) / n


def rl(hours=3.2, group=8, batch=6):
    import torch, asta as b
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer
    t0 = time.time(); work = Path("/tmp/libs"); Path("/tmp/twins").mkdir(exist_ok=True); rng = random.Random(0); start = str(next(Path("/kaggle/input").rglob("adapter_config.json")).parent)
    won = {}
    for s in (s for r in given("scores.json") for s in r if s["model"] == MODEL): won[s["id"]] = sum("win" in x["scripts"] for x in s["tries"]) / len(s["tries"])
    todo = [t for t in given("tasks.json")[0] if t["set"] in ("train", "train fix") and 0 < won.get(t["id"], 0) < .9]; print(len(todo), "bugs it sometimes gets", flush=True)      # no signal in ones it always or never gets
    python, ready = sys.executable, {}
    if any("case" in t for t in todo): python = "/tmp/judge/bin/python"; subprocess.run([sys.executable, "-m", "venv", "--without-pip", "/tmp/judge"], check=True); projects(work, sorted({t["repo"] for t in todo}), python)      # what the projects need could break the model's own packages
    else: fetch(work)
    tok = AutoTokenizer.from_pretrained(MODEL); m = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float16, device_map={"": 0}), start, is_trainable=True); m.gradient_checkpointing_enable(); m.enable_input_require_grads(); m.config.use_cache = False; m.train()      # a loaded model sits in eval mode, and checkpointing only works while training
    ids_of = lambda t: list(tok.apply_chat_template([{"role": "user", "content": asked(t)}], add_generation_prompt=True, return_dict=False)); todo = [t for t in todo if "case" not in t or len(ids_of(t)) <= 3200]; print(len(todo), "of them short enough", flush=True)      # a longer one with its answer doesn't fit in a T4 while training
    mine = [p for p in m.parameters() if p.requires_grad]; opt = torch.optim.AdamW(mine, lr=2e-5, weight_decay=0); scale = torch.amp.GradScaler("cuda"); log = []
    other = subprocess.Popen([sys.executable, __file__, "writer"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, "CUDA_VISIBLE_DEVICES": "1"})
    def mark(j):
        t, answers = j; old, new, ch, spare = ready.get(t["id"]) or laid_out(t, work); pair = b.Pair(old, new, python, sandbox=False, jobs=1); out = []
        if "case" in t: ready[t["id"]] = old, new, ch, spare                              # a real one takes longer to lay out, so it stays
        for a in answers:
            try: out.append(worth(judge(pair, ch, a)[0]))
            except Exception: out.append(0.0); pair.close(); pair = b.Pair(old, new, python, sandbox=False, jobs=1)
        pair.close(); t["id"] in ready or subprocess.run(["rm", "-rf", str(spare)]); return out
    for step in range(1, 10000):
        if time.time() - t0 > hours * 3600: break
        picked = rng.sample(todo, batch); here = f"/tmp/adapter{step}"; m.save_pretrained(here); prompts = [ids_of(t) for t in picked]
        other.stdin.write(json.dumps({"adapter": here, "prompts": prompts, "n": group}) + "\n"); other.stdin.flush(); ids = json.loads(other.stdout.readline()); t1 = time.time(); subprocess.run(["rm", "-rf", f"/tmp/adapter{step - 2}"])
        with ThreadPoolExecutor(4) as ex: rewards = list(ex.map(mark, [(t, [tok.decode(a, skip_special_tokens=True) for a in g]) for t, g in zip(picked, ids)]))
        t2 = time.time(); seqs = [(p, a, e) for p, g, r in zip(prompts, ids, rewards) for a, e in zip(g, edge(r)) if abs(e) > 1e-6 and a]
        for p, a, e in seqs:
            x = torch.tensor([p + a], device="cuda")
            with torch.autocast("cuda", dtype=torch.float16): said = answer_logprob(m, x, len(a))
            scale.scale(-e * said / len(seqs)).backward()
        if seqs: scale.unscale_(opt); torch.nn.utils.clip_grad_norm_(mine, 1.0); scale.step(opt); scale.update(); opt.zero_grad()
        flat = [r for g in rewards for r in g]; log.append({"step": step, "reward": sum(flat) / len(flat), "shows": sum(r >= 1 for r in flat) / len(flat), "used": len(seqs), "seconds": [round(t2 - t1), round(time.time() - t2)], "at": round(time.time() - t0)}); print(json.dumps(log[-1]), flush=True)
        if step % 10 == 0: m.save_pretrained("/kaggle/working/adapter"); Path("/kaggle/working/rl.json").write_text(json.dumps(log))
    m.save_pretrained("/kaggle/working/adapter"); Path("/kaggle/working/rl.json").write_text(json.dumps(log)); other.kill()


def patient(model, prompt):
    """Asks, and when the free limit is reached waits as long as it's told to."""
    import asta as b
    while True:
        try: return b.ask(model, prompt)
        except b.Limited as e: print(e, flush=True); time.sleep(e.seconds + 30)


def teach(tasks, out, scores=None):
    """One answer per training prompt, only where the student shows the bug in at most one try of its SCORES. Saved as it goes, so it can be stopped and started again."""
    import threading
    out = Path(out); done = json.loads(out.read_text())["replies"] if out.exists() else {}; lock, bad = threading.Lock(), [0]
    todo = [t for t in json.loads(Path(tasks).read_text()) if not t["set"].startswith("real") and t["id"] not in done]; random.Random(0).shuffle(todo); t0 = time.time()
    if scores: won = {r["id"]: sum("win" in x["scripts"] for x in r["tries"]) for r in json.loads(Path(scores).read_text())}; todo = [t for t in todo if won.get(t["id"], 0) < 2]
    def one(t):
        for wait in (0, 20, 90):
            if bad[0] >= 12: return                                                     # it has stopped answering, so stop asking
            time.sleep(wait); said = patient(TEACHER, asked(t))
            with lock:
                bad[0] = 0 if blocks(said) else bad[0] + 1
                if not blocks(said): continue
                done[t["id"]] = [said]; tmp = out.with_suffix(".tmp"); tmp.write_text(json.dumps({"model": TEACHER, "replies": done})); tmp.replace(out)
                if len(done) % 50 == 0: print(len(done), "answered", round(time.time() - t0), "s", flush=True)
            return
    with ThreadPoolExecutor(8) as ex: list(ex.map(one, todo))                         # almost all of it is waiting
    print(len(done), "answered,", len(todo) - sum(t["id"] in done for t in todo), "not"); return bad[0] < 12


NEEDS = "mpmath more-itertools typeguard attrs referencing rpds-py jsonschema-specifications webencodings six wcwidth text-unidecode setuptools numpy"


def build(mode, rnd, out, taught=""):
    """`learn` uses only the student's own winning scripts, unless a fourth argument says the teacher's are there too."""
    taught = bool(taught)
    here, out = Path(__file__).resolve().parent, Path(out); out.mkdir(parents=True, exist_ok=True); slug = f"srioocode/asta-{mode}-{rnd}"
    files = {f: (here / f).read_text() for f in ("asta.py", "runner.py", "bench.py", "wild.py")} | {"wild_sealed.json": (here / "results/wild_sealed.json").read_text()}; both = rnd.startswith("wexam34"); cand = json.loads((here / "results/candidates.json").read_text())
    mined = json.loads((Path.home() / ".cache/bugproof/minetrain.json").read_text()) if rnd.startswith("mine") else []
    if both: files["wild_sealed.json"] = json.dumps(sum((json.loads((here / f"results/wild_exam{n}.json").read_text()) for n in (3, 4)), []))      # what round2_rule.md promises after a pass: wexam34m0 untrained, wexam34m2 trained
    exam = rnd.startswith(("exam", "wexam")); part = "wild" if rnd.startswith("wexam") else "fresh"; base = f"asta-tasks-{'wexam' if part == 'wild' else 'exam'}" if exam else "asta-tasks-0"
    code = f"import pathlib, sys\nFILES = {files!r}\npathlib.Path('/tmp/b').mkdir(exist_ok=True); sys.path.insert(0, '/tmp/b')\nfor n, t in FILES.items(): (pathlib.Path('/tmp/b') / n).write_text(t)\nCANDIDATES = {cand!r}\nLIBS = {LIBS!r}\nMINED = {mined!r}\n" + Path(__file__).read_text().split("\ndef build(")[0] + (f"\nPART = {part!r}\n" if exam else "")
    if both: base = 'asta-tasks-wexam34'
    pip = lambda what: f"    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', *{what.split()!r}], check=True)\n" + ("    subprocess.run([sys.executable, '-m', 'pip', 'uninstall', '-y', '-q', 'torchao'])      # Kaggle's old torchao stops peft from loading, and nothing here needs it\n" if "peft" in what else "")
    if mode == "loop": code += "\n\nif __name__ != '__main__': pass\nelif len(sys.argv) > 1 and sys.argv[1] in '01': loop(int(sys.argv[1]))\nelse:\n" + pip("vllm " + NEEDS) + '    real()                                           # cloned once here, so the two halves never clone into one folder together\n    ps = [subprocess.Popen([sys.executable, __file__, str(g)], env={**os.environ, "CUDA_VISIBLE_DEVICES": str(g)}) for g in (0, 1)]\n    sys.exit(any([p.wait() for p in ps]))\n'
    elif mode in ("sample", "compare"): code += "\n\nif __name__ != '__main__': pass                      # the engine's helper processes load this file again\nelif len(sys.argv) > 1 and sys.argv[1] in '01': sample(int(sys.argv[1]), " + str(mode == "compare") + ")\nelse:\n" + pip("vllm") + '    ps = [subprocess.Popen([sys.executable, __file__, str(g)], env={**os.environ, "CUDA_VISIBLE_DEVICES": str(g)}) for g in (0, 1)]\n    sys.exit(any([p.wait() for p in ps]))\n'
    elif mode == "rl": code += "\n\nif __name__ != '__main__': pass\nelif len(sys.argv) > 1: dict(rl=rl, writer=writer)[sys.argv[1]]()\nelse:\n" + pip("vllm peft " + NEEDS) + '    sys.exit(subprocess.run([sys.executable, __file__, "rl"], env={**os.environ, "CUDA_VISIBLE_DEVICES": "0", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"}).returncode)\n'
    elif mode == "learn": code += "\n\nif __name__ != '__main__': pass\nelif len(sys.argv) > 1: learn()\nelse:\n" + pip("trl peft") + '    sys.exit(subprocess.run([sys.executable, __file__, "go"], env={**os.environ, "CUDA_VISIBLE_DEVICES": "0"}).returncode)\n'
    elif both: import wild as w_; code += "\n\nif True:\n" + f"    for w in {(NEEDS.split() + w_.needs({**w_.EXAM3, **w_.EXAM4}))!r}: subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', w], check=False)\n    {mode}()\n"
    else: code += "\n\nif True:\n" + pip(NEEDS + (" " + " ".join(__import__("wild").needs()) if exam and part == "wild" else "")) + f"    {mode}()\n"
    own = f"asta-{'rl' if rnd != 'mine1' else 'learn'}-mine0"      # mine0 is the untrained model, mine1 the one that learned from the fixes, mine2 the same after practice
    if rnd.startswith("mine"): base = "asta-lessons-mine"
    src = {"tasks": [], "lessons": [], "compare": ["asta-tasks-0"], "rl": [base, f"asta-score-{rnd}", f"asta-learn-{rnd}"], "learn": [base, f"asta-sample-{rnd}", f"asta-score-{rnd}"] + ["asta-score-teacher"] * taught, "sample": [base] + (["asta-rl-mine0"] * rnd.endswith("m2") if both else [own] * (rnd != "mine0") if rnd.startswith("mine") else [f"asta-rl-{int(rnd[-1]) - 1}"] if rnd[-1:].isdigit() and int(rnd[-1]) else []), "loop": [base] + ([f"asta-rl-{int(rnd[-1]) - 1}"] if rnd[-1:].isdigit() and int(rnd[-1]) else []), "score": [base] + ([] if rnd in ("teacher", "first") or rnd.endswith("luna") else ["asta-compare-1" if rnd == "compare" else f"asta-sample-{rnd}"])}[mode]
    compile(code, "run.py", "exec"); (out / "run.py").write_text(code)
    (out / "kernel-metadata.json").write_text(json.dumps({"id": slug, "title": slug.split("/")[1], "code_file": "run.py", "language": "python", "kernel_type": "script", "is_private": "true", "enable_gpu": str(mode in ("sample", "compare", "learn", "rl", "loop")).lower(), "enable_internet": "true", "dataset_sources": ["srioocode/asta-luna-exam"] if rnd.endswith("luna") else ["srioocode/asta-teacher"] if rnd == "teacher" or mode == "learn" and taught else ["srioocode/asta-first-replies"] if rnd == "first" else [], "competition_sources": [], "kernel_sources": ["srioocode/" + s for s in src]}))


if __name__ == "__main__" and "CANDIDATES" not in globals(): sys.exit(not teach(*sys.argv[2:5]) if sys.argv[1] == "teach" else print(verdict(*[json.loads(Path(p).read_text()) for p in sys.argv[2:4]])[1]) if sys.argv[1] == "verdict" else build(*sys.argv[2:6]))
