#!/usr/bin/env python3
"""Find what a Python change broke, and prove it. Runs the old and new code on the same inputs and reports only real differences."""
import argparse, ast, copy, difflib, doctest, json, os, random, re, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIMIT, QUICK, BATCH = 10, 2, 24            # seconds per case when confirming and when searching, cases per round


# ---------- the two copies ----------

def git(repo, *a, text=True): return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=text).stdout


def export(repo, ref, to):
    """A copy of the code at a commit, or the working tree when ref is None. The repo itself is never touched."""
    to.mkdir(parents=True)
    if ref:
        tar = subprocess.Popen(["git", "-C", str(repo), "archive", ref], stdout=subprocess.PIPE); subprocess.run(["tar", "-x", "-C", str(to)], stdin=tar.stdout, check=True)
        if tar.wait(): raise SystemExit(f"can't read {ref}")
        return
    for f in filter(None, git(repo, "ls-files", "-co", "--exclude-standard", "-z").split("\0")):
        src = Path(repo, f)
        if src.is_file() and not src.is_symlink(): (to / f).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(src, to / f)


def built(repo, *trees):
    """Git skips version files and compiled modules made by a build, but the code may not import without them."""
    for f in filter(None, git(repo, "ls-files", "-oi", "--exclude-standard", "-z").split("\0")):
        if not re.search(r"(^|/)_?version\.py$|\.so$", f) or re.search(r"(^|/)(\.?venv|node_modules|\.tox|build)/", f) or Path(repo, f).is_symlink(): continue
        for t in trees:
            if not (t / f).exists() and (t / f).parent.is_dir(): shutil.copyfile(Path(repo, f), t / f)


# ---------- what changed ----------

def functions(tree, prefix=""):
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)): yield prefix + n.name, n
        elif isinstance(n, ast.ClassDef): yield from functions(n, prefix + n.name + ".")


def shape(n):
    """The function without docstrings and type hints, so only changes that can matter count."""
    n = copy.deepcopy(n)
    for x in ast.walk(n):
        if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and ast.get_docstring(x, False) is not None: x.body = x.body[1:] or [ast.Pass()]
        if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)): x.returns = None
        if isinstance(x, ast.arg): x.annotation = None
    return ast.dump(n)


def parse(path):
    try: return ast.parse(path.read_text())
    except (OSError, UnicodeDecodeError): return None


def changes(old, new, files):
    """One entry per changed function: its source and changed lines in both versions."""
    out, rest = [], []
    for f in files:
        sides = []
        for d in (old, new):
            t = parse(d / f); src = (d / f).read_text().splitlines() if t else []
            sides.append((dict(functions(t)) if t else {}, src))
        (a, sa), (b, sb) = sides
        if not a or not b: rest.append(f); continue
        names = [n for n in {**b, **a} if n not in a or n not in b or shape(a[n]) != shape(b[n])]
        if not names: rest.append(f); continue
        diff = {0: set(), 1: set()}
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, sa, sb, False).get_opcodes():
            if tag != "equal": diff[0].update(range(i1 + 1, i2 + 1)); diff[1].update(range(j1 + 1, j2 + 1))
        for n in names:
            one = {"file": f, "name": n}
            for k, (d, s, side) in enumerate(((a, sa, "old"), (b, sb, "new"))):
                x = d.get(n); lo = min([x.lineno, *(y.lineno for y in x.decorator_list)]) if x else 0
                one[side] = "\n".join(s[lo - 1:x.end_lineno]) if x else ""; one[side + "_lines"] = sorted(l for l in diff[k] if x and lo <= l <= x.end_lineno)
            out.append(one)
    return out, rest


# ---------- starting inputs, taken from the project's own tests and docs ----------

def called(n): return n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else ""


def about(n, name):
    """Does this expression use a name that the function's own name is built from? is_finite leads to _eval_is_finite."""
    words = {x.attr for x in ast.walk(n) if isinstance(x, ast.Attribute)} | {x.id for x in ast.walk(n) if isinstance(x, ast.Name)}; last = name.split(".")[-1]
    return any(len(w) > 4 and w in last for w in words)


def looks(name):
    """Ways a method might be reached from an object. Wrong guesses fail the same in both versions, so they cost little."""
    last = name.split(".")[-1]; plain = last.lstrip("_").removeprefix("eval_")
    return [] if last.startswith("__") else [f".{n}{end}" for n in dict.fromkeys((last, plain)) for end in ("", "()")]


def wanted(name):
    """Names a test would use to get to this function. Private and special methods are reached through their class."""
    parts = name.split("."); return {parts[-1]}, set(parts[:-1])


def test_files(root, file, name):
    stem, (direct, owner) = Path(file).stem, wanted(name); found = []
    names = re.compile(r"\b(" + "|".join(map(re.escape, direct | owner)) + r")\b")
    for p in root.rglob("*.py"):
        if not (p.name.startswith("test") or p.name.endswith("_test.py")) or any(x.startswith(".") for x in p.relative_to(root).parts): continue
        try: text = p.read_text()
        except (OSError, UnicodeDecodeError): continue
        hits = len(names.findall(text)); own = p.name in (f"test_{stem}.py", f"{stem}_test.py")
        if hits or own: found.append((-(own * 1000 + min(hits, 500)), str(p.relative_to(root)), text))
    return [(f, t) for _, f, t in sorted(found)[:5]]


class Inline(ast.NodeTransformer):
    """Puts a test's own values into the call, so mean(a) becomes mean([1, 2, 3]) and the list can be changed too."""
    def __init__(self, values): self.values = values
    def visit_Name(self, n): return copy.deepcopy(self.values[n.id]) if isinstance(n.ctx, ast.Load) and n.id in self.values else n


def seeds(root, ch, most=300):
    direct, owner = wanted(ch["name"]); out = []
    for f, text in test_files(root, ch["file"], ch["name"]):
        try: tree = ast.parse(text)
        except SyntaxError: continue
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom, ast.Assign, ast.ClassDef)) or isinstance(n, ast.FunctionDef) and not n.name.startswith("test")]
        head = "\n".join(map(ast.unparse, top)); pkg = ".".join(Path(f).parent.parts)
        for _, fn in functions(tree):
            if not fn.name.startswith("test"): continue
            before, values = [], {}
            for st in fn.body:
                methods = {id(n.func) for n in ast.walk(st) if isinstance(n, ast.Call)}
                calls = [n for n in ast.walk(st) if isinstance(n, ast.Call) and called(n) not in ("raises", "print", "len", "isinstance")
                         or isinstance(n, ast.Attribute) and id(n) not in methods and isinstance(n.ctx, ast.Load) or isinstance(n, (ast.BinOp, ast.Subscript)) and isinstance(st, ast.Assert) and isinstance(getattr(n, "ctx", ast.Load()), ast.Load)]
                for n in calls:
                    name = called(n) if isinstance(n, ast.Call) else ""; rank = 0 if name in direct or about(n, ch["name"]) else 1 if name in owner else 2
                    out.append((rank, len(out), {"setup": [head, before[:]], "code": "result = " + ast.unparse(n), "pkg": pkg}))
                    if isinstance(n, ast.Call) and name in owner:            # an object of the changed class: look straight at what changed
                        for look in looks(ch["name"]): out.append((0, len(out), {**out[-1][2], "code": f"result = ({ast.unparse(n)}){look}"}))
                    full = ast.unparse(Inline(values).visit(copy.deepcopy(n)))
                    if full != ast.unparse(n) and len(full) < 1500: out.append((rank, len(out), {**out[-1][2], "code": "result = " + full}))
                if isinstance(st, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Import, ast.ImportFrom, ast.FunctionDef)): before.append(ast.unparse(st))
                if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
                    v = Inline(values).visit(copy.deepcopy(st.value)); values.pop(st.targets[0].id, None)
                    if any(isinstance(x, (ast.List, ast.Dict)) or isinstance(x, ast.Constant) and not isinstance(x.value, str) for x in ast.walk(v)): values[st.targets[0].id] = v
    tree = parse(root / ch["file"])
    for n in ast.walk(tree) if tree else []:
        if not isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Module)): continue
        try: ex = [e.source for e in doctest.DocTestParser().get_examples(ast.get_docstring(n) or "")]
        except ValueError: continue
        rank = 0 if getattr(n, "name", "") in direct else 1 if getattr(n, "name", "") in owner else 2
        for i, s in enumerate(ex):
            c = as_case(s, "".join(ex[:i]))
            if c: out.append((rank, len(out), c))
    best, seen = [], set()
    for _, _, c in sorted(out, key=lambda x: x[:2]):
        if len(best) == most: break
        if isinstance(c["setup"], list): c = short_setup({**c, "setup": "\n".join([c["setup"][0], *c["setup"][1]])})
        if (k := (c["code"], c["setup"])) not in seen: seen.add(k); best.append(c)
    return best


def as_case(source, setup=""):
    """Turns a script into a case. The last line has to be a value, which becomes the result."""
    try: t = ast.parse(source)
    except (SyntaxError, ValueError): return None
    if not t.body: return None
    last = t.body[-1]
    if isinstance(last, ast.Expr): t.body[-1] = ast.Assign([ast.Name("result", ast.Store())], last.value)
    elif not (isinstance(last, ast.Assign) and any(isinstance(x, ast.Name) and x.id == "result" for x in last.targets)): return None
    ast.fix_missing_locations(t); return {"setup": setup, "code": ast.unparse(t), "pkg": ""}


# ---------- changing inputs ----------

OPS = [ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv]


def spots(tree):
    """Every expression in the case that could be swapped, as (parent, field, index, node)."""
    for p in ast.walk(tree):
        for field, v in ast.iter_fields(p):
            for i, x in enumerate(v) if isinstance(v, list) else [(None, v)]:
                if isinstance(x, ast.expr) and not (isinstance(p, ast.Call) and field == "func") and not isinstance(getattr(x, "ctx", None), ast.Store): yield p, field, i, x


def put(p, field, i, x): setattr(p, field, x) if i is None else getattr(p, field).__setitem__(i, x)


def other(v, rng):
    if isinstance(v, bool): return not v
    if isinstance(v, int): return rng.choice([0, 1, -1, 2, 3, v + 1, v - 1, -v, v * 2, 10])
    if isinstance(v, float): return rng.choice([0.0, 1.0, -v, v / 2, v * 10, 1e-9])
    if isinstance(v, str): return rng.choice(["", v[:-1], v[1:], v + v[-1:], v[::-1], v.upper(), " " + v, v + "\n"])
    if isinstance(v, bytes): return rng.choice([b"", v[:-1], v[::-1], v + b"\0"])
    return rng.choice([None, 0, "", False])


def mutate(c, pool, rng):
    t = ast.parse(c["code"])
    for _ in range(rng.choice([1, 1, 2, 3])):
        at = list(spots(t))
        if not at: break
        consts = [s for s in at if isinstance(s[3], ast.Constant)]; p, f, i, x = rng.choice(consts if consts and rng.random() < .5 else at); roll = rng.random()
        if isinstance(x, ast.Constant) and roll < .7: x.value = other(x.value, rng)
        elif isinstance(x, ast.BinOp) and roll < .4: x.op = rng.choice(OPS)()
        elif isinstance(x, ast.BinOp) and roll < .6: x.left, x.right = x.right, x.left
        elif isinstance(x, (ast.List, ast.Tuple)) and x.elts and roll < .6: rng.choice([lambda: x.elts.pop(rng.randrange(len(x.elts))), lambda: x.elts.append(copy.deepcopy(x.elts[-1])), x.elts.reverse, x.elts.clear])()
        elif isinstance(x, ast.Call) and roll < .3 and (x.args or x.keywords): (x.keywords or x.args).pop()
        elif isinstance(x, ast.Call) and len(x.args) > 1 and roll < .5: rng.shuffle(x.args)
        elif roll < .6: put(p, f, i, ast.UnaryOp(ast.USub(), copy.deepcopy(x)))
        else:                                                   # borrow a piece from another input that uses the same setup
            parts = [s[3] for s in spots(ast.parse(rng.choice(pool)["code"]))]
            if parts: put(p, f, i, copy.deepcopy(rng.choice(parts)))
    try: code = ast.unparse(ast.fix_missing_locations(t)); ast.parse(code)
    except Exception: return None
    return {**c, "code": code} if len(code) < 3000 else None


# ---------- running ----------

def box(python, tree):
    """No network, no home folder, nothing writable. Only the interpreter and the copied code are visible."""
    info = json.loads(subprocess.run([python, "-c", "import sys,json;print(json.dumps([sys.prefix,sys.base_prefix,sys.executable]))"], check=True, capture_output=True, text=True).stdout)
    see = {"/usr", str(tree), str(HERE / "runner.py"), *info[:2], str(Path(os.path.realpath(info[2])).parents[1])}; link = Path(info[2])
    while link.is_symlink(): link = Path(os.path.normpath(link.parent / os.readlink(link))); see.add(str(link.parents[1]))      # every step of the way to the interpreter
    a = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--tmpfs", "/tmp", "--proc", "/proc", "--dev", "/dev", "--setenv", "PATH", "/usr/bin", "--setenv", "HOME", "/tmp"]
    for p in ("/lib", "/lib64", "/bin"): a += ["--symlink", "usr" + p, p] if os.path.islink(p) else ["--ro-bind", p, p] if os.path.isdir(p) else []
    for p in sorted(see): a += ["--ro-bind", p, p]
    return a + ["--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache"]


class Side:
    def __init__(self, tree, python, sandbox, seed=0, jobs=2):
        pre = box(python, tree) + ["--setenv", "PYTHONHASHSEED", str(seed)] if sandbox else []; env = None if sandbox else {**os.environ, "PYTHONHASHSEED": str(seed)}
        self.p = subprocess.Popen([*pre, python, str(HERE / "runner.py"), str(tree), str(LIMIT), str(jobs)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    def send(self, ch, cases, limit=QUICK): self.p.stdin.write(json.dumps({"file": ch["file"], "names": [ch["name"]], "cases": cases, "limit": limit}) + "\n"); self.p.stdin.flush()
    def get(self):
        line = self.p.stdout.readline()
        if not line: raise RuntimeError("the runner stopped")
        return json.loads(line)
    def close(self): self.p.kill(); self.p.wait()


class Pair:
    """Both versions, kept running so each batch is cheap."""
    def __init__(self, old, new, python=sys.executable, sandbox=True, jobs=2): self.how = (python, sandbox); self.trees = (old, new); self.sides = [Side(t, *self.how, jobs=jobs) for t in self.trees]
    def run(self, ch, cases):
        for s in self.sides: s.send(ch, cases)
        return [s.get() for s in self.sides]
    def steady(self, ch, c, kind):
        """The same difference has to show up again in fresh processes with another hash seed."""
        sides = [Side(t, *self.how, seed=7) for t in self.trees]
        try:
            for s in sides: s.send(ch, [c, c], LIMIT)
            a, b = [s.get() for s in sides]
            return plain(a[0]) == plain(a[1]) and plain(b[0]) == plain(b[1]) and all(differs(x, y) == kind for x, y in zip(a, b))
        finally: [s.close() for s in sides]
    def close(self): [s.close() for s in self.sides]


def plain(r): return {k: v for k, v in r.items() if k != "lines"}


def differs(a, b):
    """What kind of difference this is, or None."""
    if "bad" in a or "bad" in b or not (a["lines"] or b["lines"]) and "timeout" not in b: return None
    if "ok" in a: return None if a.get("ok") == b.get("ok") else "now gives a different result" if "ok" in b else "now crashes" if "error" in b else "now hangs"
    if "error" in a and "ok" in b: return "used to raise an error, now returns"
    if "error" in a and "error" in b and a["error"] != b["error"]: return "now raises a different error"


def hunt(pair, ch, first, budget=60, seed=0, stats=None):
    """Run the starting inputs, then keep changing the ones that get furthest into the changed lines. Stops at the first proven difference."""
    rng, t0, corpus, seen, tried = random.Random(seed), time.time(), [], set(), set(); stats = stats if stats is not None else {}; stats.update(runs=0, reached=False, touched=False)
    edited = {(0, l) for l in ch["old_lines"]} | {(1, l) for l in ch["new_lines"]}; todo, unsteady, weak, extra = list(first), 0, None, 0
    while time.time() - t0 < budget and extra < 15:
        extra += weak is not None
        if not todo and not corpus: break
        now, todo = todo[:BATCH * 2 // 3 if corpus else BATCH], todo[BATCH * 2 // 3 if corpus else BATCH:]      # a third of each round is changed inputs, all of it once the first ones run out
        if corpus:
            picks = rng.choices(corpus, [w for _, w in corpus], k=(BATCH - len(now)) * 2); now += [m for c, _ in picks if (m := mutate(c, [x for x, _ in corpus if x["setup"] == c["setup"]], rng))]
        batch = []
        while now and len(batch) < BATCH:
            c = now.pop(0); k = (c["setup"], c["code"])
            if k not in tried: tried.add(k); batch.append(c)
        if not batch:
            if len(tried) > 20000 or stats.get("dry", 0) > 20: break
            stats["dry"] = stats.get("dry", 0) + 1; continue
        a, b = pair.run(ch, batch); stats["runs"] += len(batch)
        if isinstance(a, dict) or isinstance(b, dict):
            if isinstance(b, dict) and not isinstance(a, dict): return {"kind": "can't be imported any more", "case": None, "old": "ok", "new": b["broken"]}
            stats["broken"] = a["broken"] if isinstance(a, dict) else b["broken"]; return None
        found = []
        for c, x, y in zip(batch, a, b):
            at = {(0, l) for l in x["lines"]} | {(1, l) for l in y["lines"]}
            if at: stats["reached"] = True
            if at & edited: stats["touched"] = True
            if kind := differs(x, y): found.append((odd(x, y), kind != "now crashes", len(c["code"]), c, x, y, kind))
            if at - seen or at & edited and len(corpus) < 40: corpus.append((c, (8 if at & edited else 1) * (3 if at - seen else 1) / (1 + len(c["code"]) / 200)))
            seen |= at
        for strange, _, _, c, x, y, kind in sorted(found, key=lambda f: f[:3])[:3]:
            if strange and weak: break
            if pair.steady(ch, c, kind):
                hit = {"kind": kind, "case": c, "old": outcome(x), "new": outcome(y), "odd": strange}
                if not strange: return hit
                weak = hit; break                               # real, but look a little longer for a more sensible input
            unsteady += 1
        if unsteady > 12: break
    return weak


NUMBER = re.compile(r"-?\d+\.\d*(?:e[+-]?\d+)?|-?\d+e[+-]?\d+")


def tiny(a, b):
    """Only rounding noise, or only the type's name."""
    if a.split(": ", 1)[-1] == b.split(": ", 1)[-1]: return True
    p, q = NUMBER.findall(a), NUMBER.findall(b)
    return len(p) == len(q) and NUMBER.sub("#", a) == NUMBER.sub("#", b) and all(abs(float(i) - float(j)) <= 1e-9 * max(1, abs(float(i))) for i, j in zip(p, q))


def odd(x, y): return "ok" in x and "ok" in y and tiny(x["ok"], y["ok"]) or any(r.get("error") in ("TypeError", "AttributeError", "RecursionError") for r in (x, y)) or "timeout" in y


def outcome(r): return r["ok"] if "ok" in r else f"{r['error']}: {r['message']}" if "error" in r else f"no answer in {LIMIT} seconds"


# ---------- the model ----------

def ideas_prompt(ch, root):
    uses = [s["code"][9:] for s in seeds(root, ch, 8)]; mod = ch["file"].removeprefix("src/")[:-3].replace("/", "."); d = "\n".join(difflib.unified_diff(ch["old"].splitlines(), ch["new"].splitlines(), "before", "after", lineterm="", n=12))[:7000]
    return (f"`{ch['name']}` in the Python module `{mod}` was changed:\n\n```diff\n{d}\n```\n\n" + ("It is used like this in the tests:\n" + "\n".join(u[:200] for u in uses) + "\n\n" if uses else "")
            + "I run the same script against both versions and compare the results. Work out which inputs go through the changed lines and could behave differently, including edge cases. "
              "Write 6 short scripts, each in its own ```python block. Each one has all its imports, builds its input, and has the value to compare as its last line. No asserts, no prints, no comments.")


def cases_from(reply):
    """One case for every value a script looks at, so a crash in one doesn't hide the others."""
    out = []
    for block in re.findall(r"```(?:python|py)?\n(.*?)```", reply, re.S):
        try: body = ast.parse(block).body
        except (SyntaxError, ValueError): continue
        before = []
        for st in body:
            v = st.value if isinstance(st, ast.Expr) else None
            if isinstance(v, ast.Call) and called(v) == "print" and v.args: v = v.args[0] if len(v.args) == 1 else ast.Tuple(v.args, ast.Load())
            if v is not None: out.append(as_case("\n".join([*before, ast.unparse(v)])))
            before.append(ast.unparse(st))
        if body and isinstance(body[-1], ast.Assign): out.append(as_case(block))
    return [c for c in out if c]


def ask_server(url, prompt, n=3):
    out = []
    for i in range(n):
        req = urllib.request.Request(url + "/v1/chat/completions", json.dumps({"messages": [{"role": "user", "content": prompt}], "max_tokens": 900, "temperature": .8 if i else 0, "seed": i}).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r: out.append(json.load(r)["choices"][0]["message"]["content"])
    return out


# ---------- cleanups: measured, not opinions ----------

BRANCH = (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.IfExp, ast.comprehension, ast.BoolOp)


def measure(src):
    try: f = ast.parse(re.sub(r"^" + re.match(r"\s*", src)[0], "", src, flags=re.M)).body[0]
    except (SyntaxError, IndexError): return None
    def depth(n): return max([depth(c) for c in ast.iter_child_nodes(n)], default=0) + isinstance(n, (ast.If, ast.For, ast.While, ast.With, ast.Try))
    used = {n.id for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}; keep = {x for n in ast.walk(f) if isinstance(n, (ast.Global, ast.Nonlocal)) for x in n.names}
    unused = {t.id for n in ast.walk(f) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)} - used - keep
    return {"lines": len(src.splitlines()), "paths": 1 + sum(isinstance(n, BRANCH) for n in ast.walk(f)), "depth": depth(f), "unused": unused}


def cleanups(ch, root):
    """Only what this change made worse."""
    new = measure(ch["new"]); old = measure(ch["old"]) or {"lines": 0, "paths": 0, "depth": 0, "unused": set()}; out = []
    if not new: return out
    for key, top, text in (("lines", 60, "is {} lines long (was {})"), ("paths", 12, "has {} paths through it (was {}), hard to test fully"), ("depth", 4, "is nested {} levels deep (was {})")):
        if new[key] > top and new[key] > old[key]: out.append(text.format(new[key], old[key]))
    if gone := new["unused"] - old["unused"] - {"_"}: out.append("sets but never uses: " + ", ".join(sorted(gone)))
    me = ast.parse(re.sub(r"^" + re.match(r"\s*", ch["new"])[0], "", ch["new"], flags=re.M)).body[0]; body = [ast.dump(x) for x in me.body]
    if len(ch["new"].splitlines()) >= 6 and ch["new"] != ch["old"]:
        for n, f in functions(parse(root / ch["file"])):
            if n != ch["name"] and [ast.dump(x) for x in f.body] == body: out.append(f"has the same body as {n}"); break
    return out


# ---------- the command ----------

def as_test(hit, ch, i):
    c = hit["case"]; body = [*c["setup"].splitlines(), *c["code"].splitlines()]; want = hit["old"]
    return f"def test_{re.sub(r'\W', '_', ch['name'])}_{i}():\n" + "\n".join("    " + l for l in body) + f"\n    # before this change: {want[:300]}\n    # now: {hit['new'][:300]}"


def short_setup(c):
    """Drop setup lines the case doesn't need, so the proof is easy to read."""
    need = {n.id for n in ast.walk(ast.parse(c["code"])) if isinstance(n, ast.Name)}; keep = []
    for st in reversed(ast.parse(c["setup"]).body):
        if isinstance(st, (ast.Import, ast.ImportFrom)):
            names = [a for a in st.names if a.name == "*" or (a.asname or a.name).split(".")[0] in need]
            if not names: continue
            st.names = names
        else:
            sets = {n.id for n in ast.walk(st) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | {getattr(st, "name", "")}
            if not sets & need: continue
            need |= {n.id for n in ast.walk(st) if isinstance(n, ast.Name)}
        keep.append(ast.unparse(st))
    return {**c, "setup": "\n".join(reversed(keep))}


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument("repo", nargs="?", default="."); p.add_argument("--old", default="HEAD", help="commit to compare with"); p.add_argument("--new", help="commit to check, or your uncommitted work if left out")
    p.add_argument("--seconds", type=int, default=60, help="time per changed function"); p.add_argument("--model", metavar="URL", help="a local llama-server, asked only when the search finds nothing"); p.add_argument("--python", help="interpreter with the project's dependencies"); a = p.parse_args()
    if not shutil.which("bwrap"): sys.exit("needs bwrap (bubblewrap), so the code it runs can't touch your files")
    repo = Path(git(a.repo, "rev-parse", "--show-toplevel").strip()); venv = repo / ".venv/bin/python"; python = a.python or (str(venv) if venv.exists() else sys.executable)
    files = [f for f in git(repo, "diff", "--name-only", "--diff-filter=M", a.old, *([a.new] if a.new else []), "--", "*.py").splitlines() if not re.search(r"(^|/)(tests?/|test_|conftest)|_test\.py$", f)]
    with tempfile.TemporaryDirectory(prefix="bugproof-") as tmp:
        old, new = Path(tmp, "old"), Path(tmp, "new"); export(repo, a.old, old); export(repo, a.new, new); built(repo, old, new)
        for f in files:
            try: parse(new / f)
            except SyntaxError as e: sys.exit(f"{f}:{e.lineno} doesn't parse: {e.msg}")
        todo, rest = changes(old, new, files); pair = Pair(old, new, python); bugs, quiet, tidy = 0, [], []
        print(f"{len(todo)} changed functions in {len(files)} files\n")
        for i, ch in enumerate(todo):
            stats = {}; hit = hunt(pair, ch, seeds(new, ch), a.seconds, stats=stats)
            if not hit and a.model and "broken" not in stats: hit = hunt(pair, ch, [c for r in ask_server(a.model, ideas_prompt(ch, new)) for c in cases_from(r)], a.seconds, stats=stats)
            where = f"{ch['file']}  {ch['name']}"; tidy += [f"{where} {t}" for t in cleanups(ch, new)]
            if hit:
                bugs += 1; print(f"CHANGED  {where} {hit['kind']}" + (" (minor, or only with an unusual input)" if hit.get("odd") else ""))
                if hit["case"]:
                    small = short_setup(hit["case"]); hit["case"] = small if pair.steady(ch, small, hit["kind"]) else hit["case"]; print(as_test(hit, ch, i))
                else: print("  " + hit["new"])
                print()
            else: quiet.append(f"{where}: " + (f"couldn't run it ({stats['broken']})" if "broken" in stats else f"no difference in {stats['runs']} runs" if stats["touched"] else "the changed lines were never reached, so it wasn't really checked"))
        pair.close()
    for title, lines in (("Nothing found", quiet), ("Cleanups", tidy), ("Changed outside functions, not checked", rest)):
        if lines: print(title); print("\n".join("  " + l for l in lines) + "\n")
    print(f"{bugs} proven behaviour changes. Each one is real, but only you know if it was intended."); sys.exit(bool(bugs))


if __name__ == "__main__": main()
