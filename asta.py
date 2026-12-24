#!/usr/bin/env python3
"""Proves bugs in Python changes. Give it a reviewer's comments, or let it search: it runs the old and new code on the same inputs and shows one that differs."""
import argparse, ast, atexit, textwrap, builtins, copy, difflib, doctest, functools, json, os, queue, random, re, shutil, select, subprocess, sys, tempfile, threading, time, tomllib, urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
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


def said_by_author(repo, old, new):
    """The messages of the commits being checked, without the lines tools add."""
    try: t = git(repo, "log", "--no-merges", "--reverse", "--format=%B%x00", f"{old}..{new}") if new else ""
    except subprocess.CalledProcessError: return ""
    return "\n---\n".join(m for x in t.split("\0") if (m := "\n".join(l for l in x.strip().splitlines() if not re.match(r"[A-Z][\w-]+(-by|-Id): ", l)).strip()))[:4000]


def last_release(repo, ref):
    """The newest version tag that is no younger than this commit. People run releases, so what no release ever did can't be missed by anyone."""
    try: when = int(git(repo, "log", "-1", "--format=%ct", ref)); rows = [l.split() for l in git(repo, "for-each-ref", "refs/tags", "--format=%(refname:short) %(committerdate:unix) %(*committerdate:unix)").splitlines()]
    except (subprocess.CalledProcessError, ValueError): return None
    tags = [(int(r[-1]), r[0]) for r in rows if len(r) > 1 and r[-1].isdigit() and re.search(r"(^|[^\d.])\d+(\.\d+)+(\.?post\d+)?$", r[0])]
    return max((t for t in tags if t[0] <= when), default=(0, None))[1]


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
    except (OSError, ValueError, SyntaxError, RecursionError): return None         # a project can carry templates, Python 2 or broken files on purpose


def home(root, file):
    """The folder a file's package is imported from, and its module name. Projects keep code at the top, in src/ or lib/, or several packages deep."""
    up = list(Path(file).parents)[:-1][::-1]; base = next((d.parent for d in up if (Path(root) / d / "__init__.py").exists()), Path("."))      # the outermost package decides
    if Path(file).parts[0] in ("src", "lib") and not (Path(root) / Path(file).parts[0] / "__init__.py").exists(): base = Path(Path(file).parts[0])
    return base.as_posix(), ".".join(Path(file).relative_to(base).with_suffix("").parts).removesuffix(".__init__")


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
            one = {"file": f, "name": n, "span": (b[n].lineno, b[n].end_lineno) if n in b else (0, 0)}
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


def test_files(root, file, name, covered=()):
    """Test files likely to reach the function: ones seen running its changed lines first, then by name."""
    stem, (direct, owner) = Path(file).stem, wanted(name); found = []; covered = {t.split("::")[0] for t in covered}
    names = re.compile(r"\b(" + "|".join(map(re.escape, sorted(direct | owner))) + r")\b")
    for p in root.rglob("*.py"):
        if not (p.name.startswith("test") or p.name.endswith("_test.py")) or any(x.startswith(".") for x in p.relative_to(root).parts): continue
        try: text = p.read_text()
        except (OSError, UnicodeDecodeError): continue
        hits = len(names.findall(text)); own = p.name in (f"test_{stem}.py", f"{stem}_test.py")
        f = p.relative_to(root).as_posix()
        if hits or own or f in covered: found.append((-((f in covered) * 10**6 + own * 1000 + min(hits, 500)), f, text))
    return [(f, t) for _, f, t in sorted(found)[:6]]


def fixture(n):
    """A pytest fixture simple enough to call directly."""
    return isinstance(n, ast.FunctionDef) and any(re.search(r"\bfixture\b", ast.unparse(d)) and "params" not in ast.unparse(d) for d in n.decorator_list) and not n.args.args and not any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in ast.walk(n))


def given(fn, tree, owner="", most=3):
    """What pytest would hand a test: its object, its parametrize rows and simple fixtures, as lines to put in front. One list per row, none if something is missing."""
    need = [a.arg for a in fn.args.args]; rows, start = [{}], []
    if owner and need: start = [f"{need.pop(0)} = {owner}()"]; cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), None); start += [f"{fn.args.args[0].arg}.{m.name}()" for m in cls.body if isinstance(m, ast.FunctionDef) and m.name in ("setup_method", "setUp") and len(m.args.args) == 1] if cls else []
    for d in fn.decorator_list:
        if not (isinstance(d, ast.Call) and called(d) == "parametrize" and len(d.args) > 1): continue
        names = [x.strip() for x in d.args[0].value.split(",") if x.strip()] if isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str) else [x.value for x in getattr(d.args[0], "elts", []) if isinstance(x, ast.Constant)]; got = []
        for e in getattr(d.args[1], "elts", [])[:most]:
            if isinstance(e, ast.Call) and called(e) == "param": e = ast.Tuple(e.args, ast.Load()) if len(names) > 1 else e.args[0] if e.args else e
            vals = [e] if len(names) == 1 else getattr(e, "elts", [])
            if len(vals) == len(names): got.append(dict(zip(names, map(ast.unparse, vals))))
        if not got: return []
        rows = [{**rows[i % len(rows)], **got[i % len(got)]} for i in range(max(len(rows), len(got)))]
    simple = {n.name for n in tree.body if fixture(n)}
    return [start + [f"{a} = {r[a] if a in r else f'_make_{a}()'}" for a in need] for r in rows] if all(a in r or a in simple for r in rows for a in need) else []


def head_of(tree):
    tree = ast.Module([ast.FunctionDef(f"_make_{n.name}", n.args, n.body, [], lineno=1, col_offset=0, type_params=[]) if fixture(n) else n for n in tree.body], [])
    return "\n".join(ast.unparse(ast.fix_missing_locations(n)) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom, ast.Assign, ast.ClassDef)) or isinstance(n, ast.FunctionDef) and not n.name.startswith("test"))


def whole_tests(root, ch):
    """The project's own tests as cases, likeliest first. Running them shows which ones really get to the changed code."""
    out = []; last = ch["name"].split(".")[-1]; direct, owner = wanted(ch["name"]);
    for f, text in test_files(root, ch["file"], ch["name"], ch.get("covered", ())):
        try: tree = ast.parse(text)
        except SyntaxError: continue
        head = head_of(tree); pkg = ".".join(Path(f).parent.parts)
        for own, n in [("", n) for n in tree.body] + [(c.name, n) for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body]:
            if not isinstance(n, ast.FunctionDef) or not n.name.startswith("test") or re.search(r"skip|xfail|fixture|patch|\bgiven|staticmethod|classmethod", " ".join(map(ast.unparse, n.decorator_list)), re.I): continue
            ready = given(n, tree, own); n = copy.deepcopy(n); n.decorator_list = []; n.args = ast.arguments([], [], None, [], [], None, []); body = n.body
            words = Counter(re.findall(r"[A-Za-z_]\w{3,}", ast.unparse(n))); near = sum(min(k, 5) * (4 if w in direct else 2 if w in owner else len(w) > 4 and w in last) for w, k in words.items())
            for lines in ready: n.body = ast.parse("\n".join(lines)).body + body; out.append((-near, len(out), {"setup": head, "code": f"{ast.unparse(n)}\n{n.name}()\nresult = None", "pkg": pkg, "test": f"{f}::{n.name}"}))
    return [c for _, _, c in sorted(out, key=lambda x: x[:2])]


class Inline(ast.NodeTransformer):
    """Puts a test's own values into the call, so mean(a) becomes mean([1, 2, 3]) and the list can be changed too."""
    def __init__(self, values): self.values = values
    def visit_Name(self, n): return copy.deepcopy(self.values[n.id]) if isinstance(n.ctx, ast.Load) and n.id in self.values else n


def seeds(root, ch, most=300, reached=()):
    """Pieces of the project's tests and docs to start from. Tests that were seen reaching the changed code come first."""
    direct, owner = wanted(ch["name"]); out = []
    for f, text in test_files(root, ch["file"], ch["name"], ch.get("covered", ())):
        try: tree = ast.parse(text)
        except SyntaxError: continue
        head = head_of(tree); pkg = ".".join(Path(f).parent.parts)
        for where, fn in functions(tree):
            if not fn.name.startswith("test"): continue
            before, values, acts = [*(given(fn, tree, where.split(".")[0] if "." in where else "", 1) or [[]])[0]], {}, {}; far = 0 if not reached or f"{f}::{fn.name}" in reached else 3
            for st in fn.body:
                methods = {id(n.func) for n in ast.walk(st) if isinstance(n, ast.Call)}
                calls = [n for n in ast.walk(st) if isinstance(n, ast.Call) and called(n) not in ("raises", "print", "len", "isinstance")
                         or isinstance(n, ast.Attribute) and id(n) not in methods and isinstance(n.ctx, ast.Load) or isinstance(n, (ast.BinOp, ast.Subscript)) and isinstance(st, ast.Assert) and isinstance(getattr(n, "ctx", ast.Load()), ast.Load)]
                for n in calls:
                    name = called(n) if isinstance(n, ast.Call) else ""; rank = far + (0 if name in direct or about(n, ch["name"]) else 1 if name in owner else 2)
                    out.append((rank, len(out), {"setup": [head, before[:]], "code": "result = " + ast.unparse(n), "pkg": pkg}))
                    if isinstance(n, ast.Call) and name in owner:            # an object of the changed class: look straight at what changed
                        for look in looks(ch["name"]): out.append((far, len(out), {**out[-1][2], "code": f"result = ({ast.unparse(n)}){look}"}))
                    did = [a for v in dict.fromkeys(x.id for x in ast.walk(n) if isinstance(x, ast.Name)) for a in acts.get(v, [])]
                    if did and len(did) < 12:                                # b.add(3) returns nothing, so the thing to compare is what b.total says afterwards
                        hot = any(called(x) in direct | {w.lstrip("_") for w in direct} for a in did for x in ast.walk(ast.parse(a)) if isinstance(x, ast.Call))
                        out.append((far if hot else rank, len(out), {**out[-1][2], "code": "\n".join([*did, "result = " + ast.unparse(n)])})); continue
                    full = ast.unparse(Inline(values).visit(copy.deepcopy(n)))
                    if full != ast.unparse(n) and len(full) < 1500: out.append((rank, len(out), {**out[-1][2], "code": "result = " + full}))
                if isinstance(st, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Import, ast.ImportFrom, ast.FunctionDef)): before.append(ast.unparse(st))
                if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and isinstance(st.value.func, ast.Attribute) and isinstance(st.value.func.value, ast.Name): acts.setdefault(st.value.func.value.id, []).append(ast.unparse(st))
                for x in st.targets if isinstance(st, ast.Assign) else []: acts.pop(getattr(x, "id", ""), None)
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
        if isinstance(c["setup"], list): c = short_setup(c, [c["setup"][0], *c["setup"][1]])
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


# ---------- reaching a method from any object of its class ----------

def signature(ch):
    """(names of the required arguments, is it a property)"""
    f = function_of(ch["new"] or ch["old"])
    if not f: return [], False
    marks = {x.id if isinstance(x, ast.Name) else getattr(x, "attr", "") for x in f.decorator_list}; a = [x.arg for x in f.args.posonlyargs + f.args.args]; need = a[:len(a) - len(f.args.defaults)]
    return need[1:] if "." in ch["name"] and "staticmethod" not in marks else need, any("property" in m for m in marks)


def function_of(src):
    try: return ast.parse(re.sub(r"^" + re.match(r"\s*", src)[0], "", src, flags=re.M)).body[0]
    except (SyntaxError, IndexError): return None


def probes(ch, c, kinds, others, rng):
    """If a case made an object of the changed class, call the changed method on it."""
    parts = ch["name"].split("."); body = ast.parse(c["code"]).body; last = body[-1]
    if len(parts) < 2 or parts[-2] not in kinds or parts[-1] in ("__new__", "__init__", "__hash__", "__del__", "__init_subclass__") or not isinstance(last, ast.Assign): return []
    it = ast.unparse(last.value); pre = "".join(ast.unparse(x) + "\n" for x in body[:-1]); need, prop = signature(ch); names = [parts[-1]] if parts[-1].startswith("__") else [parts[-1], parts[-1].lstrip("_").removeprefix("eval_")]; out = []
    if not parts[-1].startswith("__"): out += [f"({it}){l}" for l in looks(ch["name"])]
    if need and not prop:
        plain = [ast.unparse(v) for o in others if len(o["code"]) < 120 and isinstance(b := ast.parse(o["code"]).body[-1], ast.Assign) and len(ast.parse(o["code"]).body) == 1 for v in [b.value]]
        for _ in range(6): args = ", ".join(rng.choice([it, f"-({it})", "0", "1", "2", "-1", *rng.sample(plain, min(len(plain), 6))]) for _ in need); out += [f"({it}).{n}({args})" for n in dict.fromkeys(names)]
    return [{**c, "code": pre + "result = " + x} for x in dict.fromkeys(out)]


def after(ch, c, x, y):
    """A method that returns nothing is judged by what it leaves in its object. Not when the change adds or renames fields, since those differ anyway."""
    if x.get("ok") != "NoneType: None" or y.get("ok") != x["ok"]: return None
    body = ast.parse(c["code"]).body; v = body[-1].value if isinstance(body[-1], ast.Assign) else None; own = ch["name"].split(".")[-1]
    if not isinstance(v, ast.Call) or not isinstance(v.func, ast.Attribute) or v.func.attr not in (own, own.lstrip("_")): return None
    fields = [{n.attr for n in ast.walk(f) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)} if (f := function_of(ch[side])) else None for side in ("old", "new")]
    if fields[0] != fields[1]: return None
    call = ast.unparse(ast.Call(ast.Attribute(ast.Name("it", ast.Load()), v.func.attr, ast.Load()), v.args, v.keywords))
    return {**c, "code": "".join(ast.unparse(b) + "\n" for b in body[:-1]) + f"it = {ast.unparse(v.func.value)}\n{call}\nresult = vars(it)"}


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


def literals(ch):
    """Plain values written in the function. The ones it compares with are often where behaviour changes."""
    return [v for side in ("old", "new") if (f := function_of(ch[side])) for v in dict.fromkeys(n.value for n in ast.walk(f) if isinstance(n, ast.Constant) and isinstance(n.value, (int, float, str)) and len(str(n.value)) < 30)]


def mutate(c, pool, rng, known=()):
    t = ast.parse(c["code"])
    for _ in range(rng.choice([1, 1, 2, 3])):
        at = list(spots(t))
        if not at: break
        consts = [s for s in at if isinstance(s[3], ast.Constant)]; p, f, i, x = rng.choice(consts if consts and rng.random() < .5 else at); roll = rng.random()
        if isinstance(x, ast.Constant) and roll < .7: same = [v for v in known if type(v) is type(x.value)]; x.value = rng.choice(same) if same and rng.random() < .25 else other(x.value, rng)
        elif isinstance(x, ast.BinOp) and roll < .4: x.op = rng.choice(OPS)()
        elif isinstance(x, ast.BinOp) and roll < .6: x.left, x.right = x.right, x.left
        elif isinstance(x, (ast.List, ast.Tuple)) and x.elts and roll < .6: rng.choice([lambda: x.elts.pop(rng.randrange(len(x.elts))), lambda: x.elts.append(copy.deepcopy(x.elts[-1])), x.elts.reverse, x.elts.clear])()
        elif isinstance(x, ast.Call) and roll < .3 and (x.args or x.keywords): (x.keywords or x.args).pop()
        elif isinstance(x, ast.Call) and len(x.args) > 1 and roll < .4: rng.shuffle(x.args)
        elif isinstance(x, ast.Call) and roll < .5: x.args.append(copy.deepcopy(rng.choice([a for a in x.args if not isinstance(a, ast.Starred)] + [ast.Constant(1)])))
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
        self.tree = tree
        pre = box(python, tree) + ["--setenv", "PYTHONHASHSEED", str(seed)] if sandbox else []; env = None if sandbox else {**os.environ, "PYTHONHASHSEED": str(seed)}
        self.p = subprocess.Popen([*pre, python, str(HERE / "runner.py"), str(tree), str(LIMIT), str(jobs)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    def send(self, ch, cases, limit=QUICK, trace=True): self.p.stdin.write(json.dumps({"file": ch["file"], "home": home(self.tree, ch["file"]), "names": ch.get("names", [ch["name"]]) if trace else [], "cases": cases, "limit": limit}) + "\n"); self.p.stdin.flush(); self.wait = 120 + len(cases) * (limit + 2)
    def get(self):
        if not select.select([self.p.stdout], [], [], self.wait)[0]: raise RuntimeError("the runner got stuck")
        line = self.p.stdout.readline()
        if not line: raise RuntimeError("the runner stopped")
        return json.loads(line)
    def close(self): self.p.kill(); self.p.wait()


class Stuck(Exception): """A batch that took the runner down with it, on either side."""


class Pair:
    """Both versions, kept running so each batch is cheap."""
    @property
    def kit(self): return PythonKit()
    def __init__(self, old, new, python=sys.executable, sandbox=True, jobs=2): self.how, self.jobs = (python, sandbox), jobs; self.trees = (old, new); self.fresh = []; self.sides = [Side(t, *self.how, jobs=jobs) for t in self.trees]
    def run(self, ch, cases, limit=QUICK, trace=True):
        try:
            for s in self.sides: s.send(ch, cases, limit, trace)
            return [s.get() for s in self.sides]
        except (RuntimeError, OSError, ValueError) as e:                  # one of the two died or hangs: start both again, so only this batch is lost
            self.close(); self.fresh = []; self.sides = [Side(t, *self.how, jobs=self.jobs) for t in self.trees]; raise Stuck(f"the code under test stopped the runner ({e})") from None
    def steady(self, ch, c, kind):
        """The same difference has to show up again in other processes with another hash seed, twice, so random inputs don't count."""
        self.fresh = self.fresh or [Side(t, *self.how, seed=7) for t in self.trees * 2]
        try:
            for s in self.fresh: s.send(ch, [c, c], LIMIT)
            got = [s.get() for s in self.fresh]
        except (RuntimeError, OSError, ValueError): [s.close() for s in self.fresh]; self.fresh = []; return False
        if any(isinstance(g, dict) for g in got): return False
        return all(plain(g[0]) == plain(g[1]) for g in got) and all(plain(got[k][0]) == plain(got[k + 2][0]) for k in (0, 1)) and differs(got[0][0], got[1][0]) == kind
    def speed(self, ch, cases):
        """Seconds each version needs, the best of five tries per case."""
        got = [self.run(ch, cases, LIMIT, False) for _ in range(5)]
        return [sum(min(g[k][i].get("t", LIMIT) for g in got) for i in range(len(cases))) for k in (0, 1)]
    def close(self): [s.close() for s in self.sides + self.fresh]


def plain(r): return {k: v for k, v in r.items() if k not in ("lines", "kinds", "t")}


def differs(a, b):
    """What kind of difference this is, or None."""
    if "bad" in a or "bad" in b or any(r.get("ok", "").startswith(("method: ", "function: ", "builtin_function_or_method: ")) for r in (a, b)): return None
    if a.get("fields") and b.get("fields") and a["fields"].keys() != b["fields"].keys() and all(a["fields"][k] == b["fields"][k] for k in a["fields"].keys() & b["fields"].keys()): return None      # a renamed field isn't a bug
    if "ok" in a: return None if a.get("ok") == b.get("ok") else "now gives a different result" if "ok" in b else "now crashes" if "error" in b else "now hangs"
    if "error" in a and "ok" in b: return "used to raise an error, now returns"
    if "error" in a and "error" in b and a["error"] != b["error"]: return "now raises a different error"


def elsewhere(broken, root):
    """Is it only missing a package that isn't installed here? Then this machine is the problem, or the change forgot to declare it. Either way it's not proof."""
    m = re.match(r"ModuleNotFoundError: No module named '(\w+)", broken); return bool(m) and not any((Path(root) / d / (m[1] + end)).exists() for d in ("", "src", "lib") for end in ("", ".py"))


def hunt(pair, ch, first, budget=60, seed=0, stats=None):
    """Run the starting inputs, then keep changing the ones that get furthest into the changed lines. Stops at the first proven difference."""
    rng, t0, corpus, seen, tried = random.Random(seed), time.time(), [], set(), set(); stats = stats if stats is not None else {}; stats.update(runs=0, reached=False, touched=False)
    edited = {(0, l) for l in ch["old_lines"]} | {(1, l) for l in ch["new_lines"]}; todo, unsteady, weak, extra = list(first), 0, None, 0; known, probed = literals(ch), 0
    while time.time() - t0 < budget and extra < 15:
        extra += weak is not None
        if not todo and not corpus:
            if not first: break
            corpus = [(c, 1) for c in first[:30]]
        now, todo = todo[:BATCH * 2 // 3 if corpus else BATCH], todo[BATCH * 2 // 3 if corpus else BATCH:]      # a third of each round is changed inputs, all of it once the first ones run out
        if corpus:
            picks = rng.choices(corpus, [w for _, w in corpus], k=(BATCH - len(now)) * 2); now += [m for c, _ in picks if (m := mutate(c, [x for x, _ in corpus if x["setup"] == c["setup"]], rng, known))]
        batch = []
        while now and len(batch) < BATCH:
            c = now.pop(0); k = (c["setup"], c["code"])
            if k not in tried: tried.add(k); batch.append(c)
        if not batch:
            if len(tried) > 20000 or stats.get("dry", 0) > 20: break
            stats["dry"] = stats.get("dry", 0) + 1; continue
        a, b = pair.run(ch, batch); stats["runs"] += len(batch)
        if isinstance(a, dict) or isinstance(b, dict):
            if isinstance(b, dict) and not isinstance(a, dict): return {"kind": "can't be imported any more", "case": None, "old": "it could be imported", "new": b["broken"], "odd": elsewhere(b["broken"], pair.trees[1])}
            stats["broken"] = a["broken"] if isinstance(a, dict) else b["broken"]; return None
        found = []
        for c, x, y in zip(batch, a, b):
            at = {(0, l) for l in x["lines"]} | {(1, l) for l in y["lines"]}
            if at: stats["reached"] = True
            if at & edited: stats["touched"] = True
            if kind := differs(x, y): found.append((odd(x, y, c), kind != "now crashes", len(c["code"]), c, x, y, kind))
            if at - seen or at & edited and len(corpus) < 40: corpus.append((c, (8 if at & edited else 1) * (3 if at - seen else 1) / (1 + len(c["code"]) / 200) / (.05 + y.get("t", QUICK))))      # short, quick inputs get more turns
            seen |= at
            if probed < 120 and (more := [m for m in probes(ch, c, y.get("kinds", ()), [o for o in batch if o["setup"] == c["setup"]], rng) if (m["setup"], m["code"]) not in tried]): probed += len(more); todo = more + todo
            if probed < 120 and at and (m := after(ch, c, x, y)) and (m["setup"], m["code"]) not in tried: probed += 1; todo.insert(0, m)
            if at and "ok" in y and x.get("ok") == y["ok"]:
                if len(stats.setdefault("good", [])) < 12 and at & edited: stats["good"].append(c)
                if y["t"] > .05 and y["t"] > 4 * x["t"] and "slower" not in stats and stats.get("timed", 0) < 3:
                    stats["timed"] = stats.get("timed", 0) + 1; was, now_ = pair.speed(ch, [c])
                    if now_ > .05 and now_ > 3 * was: stats["slower"] = {"case": c, "old": was, "new": now_}
        for strange, _, _, c, x, y, kind in sorted(found, key=lambda f: f[:3])[:3]:
            if strange and weak: break
            if pair.steady(ch, c, kind):
                hit = {"kind": kind, "case": c, "old": outcome(x), "new": outcome(y), "odd": strange}
                if not strange: return hit
                weak = hit; break                               # real, but look a little longer for a more sensible input
            unsteady += 1
        if unsteady > 12: break
    return weak


COVER = r"""
import json, os, re, sys, pytest
E = os.environ; TARGET, OUT, NAME = os.path.realpath(E["ASTA_FILE"]), E["ASTA_OUT"], E.get("ASTA_NAME"); WANT = set(map(int, E.get("ASTA_LINES", "").split()))
mon, tool, now, seen, log, open_ = sys.monitoring, 5, [None], set(), {}, []
def start(code, _):
    if os.path.realpath(code.co_filename) != TARGET or NAME and code.co_qualname != NAME: return mon.DISABLE
    if not NAME: mon.set_local_events(tool, code, mon.events.LINE); return mon.DISABLE
    mon.set_local_events(tool, code, mon.events.PY_RETURN); open_.append(said("raised", None))     # stays "raised" unless it returns
def back(code, _, x):
    if open_ and (i := open_.pop()) is not None: log[now[0].nodeid]["calls"][i] = shown(x)
def line(code, n):
    if n in WANT and now[0] and now[0].nodeid not in seen:
        seen.add(now[0].nodeid); open(OUT, "a").write(now[0].nodeid + "\n")
        if len(seen) >= 8: now[0].session.shouldstop = "enough"
def shown(x):
    try: x = repr(x)[:300]
    except Exception as e: x = "unprintable " + type(e).__name__
    return re.sub(r"0x[0-9a-f]+", "0x", x.replace(E["ASTA_ROOT"], "ROOT"))
def said(kind, x):
    if now[0] and len(got := log.setdefault(now[0].nodeid, {"calls": []})["calls"]) < 30: got.append(kind); return len(got) - 1
mon.use_tool_id(tool, "asta-cover"); mon.register_callback(tool, mon.events.PY_START, start); mon.register_callback(tool, mon.events.LINE, line)
mon.register_callback(tool, mon.events.PY_RETURN, back); mon.set_events(tool, mon.events.PY_START)
@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    now[0] = item; open_.clear()                                                         # a call that raised never popped its place
    try: return (yield)
    finally: now[0] = None
def pytest_runtest_logreport(report):
    if report.when == "call" or report.failed: log.setdefault(report.nodeid, {"calls": []})["outcome"] = report.outcome
def pytest_sessionfinish(session):
    if NAME: open(OUT, "w").write(json.dumps(log))
"""


def under_pytest(root, ch, env, args, python=sys.executable, sandbox=True, budget=240):
    """Runs pytest in the project with COVER loaded, and gives back what it wrote."""
    with tempfile.TemporaryDirectory(prefix="asta-cover-") as d:
        Path(d, "asta_cover.py").write_text(COVER); out = Path(d, "out"); out.touch(); base = Path(root) / home(root, ch["file"])[0]
        env = {"ASTA_FILE": str(Path(root) / ch["file"]), "ASTA_ROOT": str(root), "ASTA_OUT": str(out), "PYTHONPATH": f"{d}:{base}:{root}", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", **env}
        pre = box(python, root) + ["--bind", d, d, "--chdir", str(root)] + [x for k, v in env.items() for x in ("--setenv", k, v)] if sandbox else []
        try: subprocess.run([*pre, python, "-m", "pytest", "-q", "-p", "asta_cover", "-p", "no:cacheprovider", "-o", "addopts=", "--continue-on-collection-errors", "--no-header", "-rN", *args],
                            cwd=root, env=None if sandbox else {**os.environ, **env}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=budget)
        except subprocess.TimeoutExpired: pass
        return out.read_text()


def short(n): return f"{n.split('::')[0]}::{n.split('::')[-1].split('[')[0]}"


def covering(ch, root, python=sys.executable, sandbox=True, budget=240):
    """Runs the project's whole test suite once, watching the changed lines, and names the tests that get there.
    Picking tests by name misses private helpers, which no test mentions."""
    lines = ch["new_lines"] or list(range(*ch["span"]))[:1]
    return list(dict.fromkeys(under_pytest(root, ch, {"ASTA_LINES": " ".join(map(str, lines))}, [], python, sandbox, budget).split())) if lines else []


def replayed(pair, ch, ids, budget=120):
    """Runs the tests that reach the function under pytest itself, so their fixtures work, on both versions and twice each with another hash seed.
    A test in which the function steadily returns or raises something else, or that now fails, shows the change.
    Being called more or less often, or handing back other helper functions, is only how the code works inside, so that is minor."""
    if not ch["old"] or not ch["new"]: return None
    got, small = [], None; bare = lambda t: re.sub(r"(<function \S+ at 0x>(, )?)+", "<functions>", t)
    for tree in pair.trees:
        for seed in ("0", "7"):
            try: got.append(json.loads(under_pytest(tree, ch, {"ASTA_NAME": ch["name"], "PYTHONHASHSEED": seed}, list(ids), *pair.how, budget) or "{}"))
            except ValueError: got.append({})
    a, a2, b, b2 = got
    for t in ids:
        x, y = a.get(t), b.get(t)
        if not x or not y or x != a2.get(t) or y != b2.get(t) or x == y: continue
        inside = False
        if x.get("outcome") != y.get("outcome"): kind, old, new = f"the test now {'fails' if y.get('outcome') == 'failed' else 'passes'}", x.get("outcome"), y.get("outcome")
        else:
            i = next((i for i, (p, q) in enumerate(zip(x["calls"], y["calls"])) if p != q), min(len(x["calls"]), len(y["calls"]))); old, new = (x["calls"][i:i + 1] or ["no call"])[0], (y["calls"][i:i + 1] or ["no call"])[0]
            kind = "now crashes" if new == "raised" and old != "raised" else "now gives a different result"; inside = "no call" in (old, new) or bare(old) == bare(new)
        hit = {"kind": kind, "case": {"setup": "", "code": "result = None", "pkg": "", "test": t}, "old": f"{ch['name']} gave {old}", "new": f"{ch['name']} gave {new}", "odd": inside}
        if not inside: return hit
        small = small or hit
    return small


def scout(pair, ch, root, budget):
    """Runs the project's own tests to see which ones get to the changed code, and whether one of them already notices. Done once per function."""
    if "scouted" in ch: return ch["scouted"]
    t0, reached, broke, strange, tried = time.time(), set(), None, 0, set(); tests = whole_tests(root, ch)
    for k in range(0, len(tests), 12):
        if time.time() - t0 > budget or len(reached) >= 10: break
        tried |= {c["test"] for c in tests[k:k + 12]}; a, b = pair.run(ch, tests[k:k + 12], 4)
        if isinstance(a, dict) or isinstance(b, dict): break
        for c, x, y in zip(tests[k:k + 12], a, b):
            if x["lines"] or y["lines"]: reached.add(c["test"])
            if (kind := differs(x, y)) and not broke and strange < 3:
                if pair.steady(ch, c, kind): broke = {"kind": kind, "case": c, "old": "the test passes" if "ok" in x else outcome(x), "new": "the test passes" if "ok" in y else outcome(y), "odd": False}; reached = {c["test"]}
                else: strange += 1
        if broke: break
    ch["scouted"] = reached, broke; return ch["scouted"]


BY_TYPE = {"int": ["0", "1", "-1", "7"], "float": ["0.5", "-2.0", "0.0"], "str": ["''", "'a'", "'ab cd'"], "bytes": ["b''", "b'ab'"], "bool": ["True", "False"], "list": ["[]", "[1, 2]"],
           "tuple": ["()", "(1, 2)"], "dict": ["{}", "{'a': 1}"], "set": ["set()", "{1, 2}"], "None": ["None"], "Sequence": ["[]", "[1, 2]"], "Iterable": ["[]", "[1, 2]"], "Mapping": ["{}", "{'a': 1}"]}
BY_NAME = [(r"^(n|i|j|k|count|size|width|height|index|depth|level|num|limit|start|stop|step|offset|length|pos)$|_(count|size|index|len)$", "int"), (r"^(is_|use_|has_|allow|strict|verbose|force)", "bool"),
           (r"name|text|string|^s$|path|prefix|suffix|key|sep|label|title|message|msg|fmt|format|pattern|word|line|char|encoding", "str"), (r"s$|^(data|seq|args|values|items|lst)$", "list")]


def guesses(arg, default):
    """A few values to try for one parameter: its default, what its type hint allows, or what its name suggests."""
    out = [ast.unparse(default)] if default is not None and all(isinstance(x, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.UnaryOp, ast.Set, ast.Load, ast.USub)) for x in ast.walk(default)) else []
    hint = ast.unparse(arg.annotation) if arg.annotation else ""
    for kind in re.findall(r"[A-Za-z]+", hint) if hint else []:
        out += BY_TYPE.get(kind, [])
    if not hint and not out or not out: out += BY_TYPE[next((kind for pat, kind in BY_NAME if re.search(pat, arg.arg)), "int")] + ["None"]
    return list(dict.fromkeys(out))[:4]


def made(root, ch, most=24):
    """Calls to the changed function built from its signature, for when no test gets there. The search then varies them like any other case."""
    try: fn = ast.parse(textwrap.dedent(ch["new"])).body[0]
    except (SyntaxError, IndexError): return []
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or isinstance(fn, ast.AsyncFunctionDef): return []
    base, mod = home(root, ch["file"]); parts = ch["name"].split("."); deco = {ast.unparse(d) for d in fn.decorator_list}
    def rows(a):
        args = a.posonlyargs + a.args; pad = [None] * (len(args) - len(a.defaults)) + list(a.defaults); kw = [(x, d) for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is None]
        opts = [(x.arg, guesses(x, d), d is not None) for x, d in zip(args, pad) if x.arg not in ("self", "cls")] + [(x.arg, guesses(x, d), False) for x, d in kw]
        out = []
        for i in range(4):                                               # row i takes the i-th guess where there is one, so rows differ without blowing up
            call = [f"{n}={g[min(i, len(g) - 1)]}" if kwd or i == 3 else g[min(i, len(g) - 1)] for n, g, kwd in opts if not (kwd and i == 0)]
            out.append(", ".join(call))
        return list(dict.fromkeys(out))
    if len(parts) == 1: calls = [f"{parts[0]}({r})" for r in rows(fn.args)]; name = parts[0]
    elif len(parts) == 2:
        tree = parse(root / ch["file"]); cls = next((n for n in (tree.body if tree else []) if isinstance(n, ast.ClassDef) and n.name == parts[0]), None)
        init = next((n for n in (cls.body if cls else []) if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None); name = parts[0]
        made_ = [f"{parts[0]}({r})" for r in (rows(init.args) if init else [""])]
        if "staticmethod" in deco or "classmethod" in deco: calls = [f"{parts[0]}.{parts[1]}({r})" for r in rows(fn.args)]
        elif "property" in deco or parts[1].startswith("__") and parts[1] != "__init__": calls = [f"{o}.{parts[1]}" if "property" in deco else f"{o}" for o in made_] + [f"repr({o})" for o in made_[:1]]
        elif parts[1] == "__init__": calls = [f"vars({o})" for o in made_]
        else: calls = [f"{o}.{parts[1]}({r})" for o in made_[:2] for r in rows(fn.args)]
    else: return []
    return [{"setup": f"from {mod} import {name}", "code": f"result = {c}", "pkg": ""} for c in dict.fromkeys(calls)][:most]


def check(pair, ch, root, budget=60, first=(), stats=None, cover=False):
    """The whole search for one function: the project's own tests, then pieces of the ones that reached it, then changed versions of those.
    When no test reached the function, calls built from its signature go first. On practice data they added one proof in 40 and cost time when tests did reach it."""
    stats = stats if stats is not None else {}; t0 = time.time(); small = None; reached, broke = scout(pair, ch, root, budget * .3)
    if not reached and not broke and cover and (found := covering(ch, root, *pair.how)):
        ch["covered"] = found; ch.pop("scouted")
        small = replayed(pair, ch, found)
        if small and not small["odd"]: stats["covered"] = len(found); return small
        t0 = time.time(); reached, broke = scout(pair, ch, root, budget * .3); reached = reached or {short(n) for n in found}
    stats["covered"] = len(ch.get("covered", ())); guessed = [] if reached else made(root, ch); stats["made"] = len(guessed)
    stats["tests"] = len(reached); hit = hunt(pair, ch, [*first, *(guessed if not reached else []), *seeds(root, ch, reached=reached)], max(budget * .3, budget - (time.time() - t0)), stats=stats)
    return hit if hit and not hit.get("odd") else broke or hit or small


NUMBER = re.compile(r"-?\d+\.\d*(?:e[+-]?\d+)?|-?\d+e[+-]?\d+")


def stamps(a, b):
    """Do they differ only in fingerprints like 3f2a91c? Some libraries hash their own code into names, so any edit changes those."""
    p, q = (re.split(r"([^0-9A-Za-z]+)", s) for s in (a, b)); off = [(i, j) for i, j in zip(p, q) if i != j]
    return len(p) == len(q) and all(len(i) == len(j) >= 7 and re.fullmatch("[0-9a-f]+", i + j) and re.search("[a-f]", i + j) and re.search("[0-9]", i + j) for i, j in off)


def tiny(a, b):
    """Only rounding noise, only the type's name, or only fingerprints."""
    if stamps(a, b): return True
    if a.split(": ", 1)[-1] == b.split(": ", 1)[-1]: return True
    p, q = NUMBER.findall(a), NUMBER.findall(b)
    return len(p) == len(q) and NUMBER.sub("#", a) == NUMBER.sub("#", b) and all(abs(float(i) - float(j)) <= 1e-9 * max(1, abs(float(i))) for i, j in zip(p, q))


def private(c):
    """Does the last line call something private itself? Users don't, so a public way to show it is worth looking for."""
    v = ast.parse(c["code"]).body[-1]; return any(isinstance(n, ast.Attribute) and n.attr.startswith("_") and not n.attr.endswith("__") for n in ast.walk(v))


def odd(x, y, c=None):
    """Real, but minor: rounding, type names, crashes on senseless input, an object's insides, or only seen through a private name."""
    return c is not None and (private(c) or "fields" in x and "fields" in y) or "ok" in x and "ok" in y and tiny(x["ok"], y["ok"]) or any(r.get("error") in ("TypeError", "AttributeError", "RecursionError", "UnboundLocalError", "NameError") for r in (x, y)) or "timeout" in y and x.get("t", LIMIT) > .5      # quick before and no answer now is a real hang


def outcome(r): return r["ok"] if "ok" in r else f"{r['error']}: {r['message']}" if "error" in r else f"no answer in {LIMIT} seconds"


# ---------- the model ----------

def ideas_prompt(ch, root):
    uses = [s["code"][9:] for s in seeds(root, ch, 8)]; mod = home(root, ch["file"])[1]; d = "\n".join(difflib.unified_diff(ch["old"].splitlines(), ch["new"].splitlines(), "before", "after", lineterm="", n=12))[:7000]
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


class Unreachable(Exception): """No model to ask: not installed, not running, or out of quota."""


class Limited(Unreachable):
    """The provider wants a break. Not the same as a model with nothing to say."""
    def __init__(self, seconds): super().__init__(f"the model's usage limit is reached, try again in {seconds // 60 + 1:.0f} minutes"); self.seconds = seconds


def ask(model, prompt):
    """A URL is a server on this machine. Anything else is a model in opencode, which may run on someone else's. An answer that makes no sense comes back empty."""
    try: return (ask_server(model, prompt, 1)[0] if re.match(r"https?://", model) else ask_agy(model[4:], prompt) if model.startswith("agy/") else ask_opencode(model, prompt, end="\n\nAnswer from this text alone. Don't use any tools." if "Start with one line" in prompt else CODE_ONLY)) or ""
    except OSError as e: raise Unreachable(f"{model} can't be reached ({e})") from None
    except (ValueError, KeyError, IndexError, TypeError): return ""


CODE_ONLY = "\n\nReply with the code blocks only. Don't use any tools."


def ask_opencode(model, prompt, folder=None, end=CODE_ONLY, again=True):
    """One answer from a model in opencode. Started in an empty folder unless it's given one, so the prompt is all it sees."""
    with tempfile.TemporaryDirectory(prefix="asta-ask-") as empty:
        try: r = subprocess.run(["opencode", "run", "--archived", "-m", model, "--agent", "plan", "--format", "json", prompt + end], cwd=folder or empty, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600, env={**os.environ, "OPENCODE_DISABLE_CLAUDE_CODE": "1"})
        except subprocess.TimeoutExpired: return ""
    parts = []
    for l in r.stdout.splitlines():
        try: parts.append(json.loads(l))
        except ValueError: pass
    for p in parts:
        e = p.get("error") if isinstance(p, dict) and p.get("type") == "error" else None
        if e and (e.get("status") == 429 or "limit" in str(e.get("type"))): raise Limited((e.get("retryAfterMs") or 600000) / 1000)
    said = "".join(p["part"]["text"] for p in parts if isinstance(p, dict) and p.get("type") == "text")
    if not said and (bad := next((p["error"] for p in parts if isinstance(p, dict) and p.get("type") == "error" and p.get("error")), None)):
        if again: return ask_opencode(model, prompt, folder, end, False)
        raise Unreachable(f"{model} didn't answer: {str(bad.get('message') or bad)[:200]}")          # silence would count as a verdict
    return said


LIVE, SPARE, LOCK = set(), {}, threading.Lock()
atexit.register(lambda: [(p.kill(), shutil.rmtree(p.folder, True)) for p in list(LIVE)])


def agy(model):
    """Gemini's command line, waiting for its question in an empty folder."""
    d = tempfile.mkdtemp(prefix="asta-ask-"); p = subprocess.Popen(["agy", "--model", model, "--mode", "plan", "--input-format", "stream-json", "--output-format", "stream-json", "-p="], cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    p.folder = d; LIVE.add(p); return p


def ask_agy(model, prompt):
    """One answer from Gemini. It takes 6 seconds to start, so the next one is started while this one thinks. An answer that used a tool is thrown away: it could have looked up the real fix."""
    for _ in range(3):
        with LOCK: p = SPARE.pop(model, None); p = p if p and p.poll() is None else agy(model); SPARE[model] = agy(model)
        rows, other, late = [], [], threading.Timer(240, p.kill); late.start()
        try:
            p.stdin.write(json.dumps({"event": "user", "message": {"role": "user", "content": prompt + "\n\nAnswer from this text alone. Don't use any tools, files or the web."}}) + "\n"); p.stdin.close()
        except OSError: pass                                                 # it's gone already, and says why in what it printed
        for l in p.stdout:
            try: x = json.loads(l)
            except ValueError: x = None
            (rows if isinstance(x, dict) else other).append(x if isinstance(x, dict) else l)
            if isinstance(x, dict) and x.get("event") == "result": break
        late.cancel(); p.kill(); p.wait(); LIVE.discard(p); shutil.rmtree(p.folder, True)
        end = next((x["result"] for x in rows if x.get("event") == "result"), {}); steps = {x["step_update"].get("step_type") for x in rows if "step_update" in x}
        if end.get("status") == "SUCCESS" and end.get("response") and steps <= {"user_input", "agent_response"}: return end["response"]
        if end.get("status") != "SUCCESS" and re.search(r"(?i)quota|rate.?limit|exhausted|429", out := "".join(other) + str(end.get("error", ""))): m = re.search(r"Resets in (?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", out); raise Limited(sum(int(n or 0) * k for n, k in zip(m.groups(), (3600, 60, 1))) + 30 if m else 600)
    return ""


def callers(ch, root, most=4):
    """Where the changed function gets called from, so a script can get to it through something public."""
    name = ch["name"].split(".")[-1]; name = ch["name"].split(".")[-2] if name.startswith("__") and "." in ch["name"] else name; word = re.compile(rf"\b{re.escape(name)}\b"); found = []
    for p in sorted(root.rglob("*.py"), key=lambda p: (p.relative_to(root).as_posix() != ch["file"], p)):
        f = p.relative_to(root).as_posix()
        if re.search(r"(^|/)(tests?/|test_|\.)", f) or len(found) == most: continue
        try: src = p.read_text()
        except (OSError, UnicodeDecodeError): continue
        if not word.search(src) or not (tree := parse(p)): continue
        lines = src.splitlines()
        for n, fn in functions(tree):
            if n != ch["name"] and fn.name != name and len(found) < most and (at := next((i for i in range(fn.lineno - 1, fn.end_lineno) if word.search(lines[i])), None)): found.append(f"{f}, in {n}:\n" + "\n".join(lines[max(fn.lineno - 1, at - 6):at + 5]))
    return found


def happened(c, x, y, edited):
    """What one script did, in words the model can use to write a better one."""
    if "bad" in x or "bad" in y: return f"didn't run, {x.get('bad') or y.get('bad')}" + (f": {said}" if (said := x.get("said") or y.get("said")) else "")
    near = "" if edited & ({(0, l) for l in x["lines"]} | {(1, l) for l in y["lines"]}) else ", and never ran the changed lines"
    if "error" in x and x["error"] == y.get("error") and x["message"] != y["message"]: return f"raised {x['error']} both times, with the message {x['message'][:160]!r} before and {y['message'][:160]!r} after{near}"
    return f"both gave {outcome(x)[:160]}{near}" if not differs(x, y) else f"differed only in a way that doesn't count, {outcome(x)[:120]} and {outcome(y)[:120]}{near}"


RULES = "\n\nUse the library the way its users do. A script doesn't count if it replaces or patches anything in the library, catches exceptions, uses names that start with an underscore, reads type hints, docstrings or signatures, or defines a class that changes how attributes are looked up."


def unfair(c):
    """Ways a model can force a difference without showing a bug. Patching the library proves nothing at all, the others make it minor."""
    tree = ast.parse(c["setup"] + "\n" + c["code"]); nodes = list(ast.walk(tree)); brought = {(a.asname or a.name).split(".")[0] for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    def base(n):
        while isinstance(n, (ast.Attribute, ast.Subscript, ast.Call)): n = n.func if isinstance(n, ast.Call) else n.value
        return getattr(n, "id", "")
    if any(isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.ctx, (ast.Store, ast.Del)) and base(n) in brought or isinstance(n, ast.Call) and called(n) in ("setattr", "delattr") and n.args and base(n.args[0]) in brought for n in nodes) or re.search(r"\bmock\b|monkeypatch|sys\.modules", c["setup"] + c["code"]): return "changes the library itself"
    if any(isinstance(n, ast.Try) for n in nodes): return "catches exceptions"
    if re.search(r"__annotations__|__doc__|__signature__|__code__|get_type_hints|getfullargspec|\bsignature\(|return_annotation|getsource", c["setup"] + c["code"]): return "reads type hints or docs, which aren't behaviour"
    if any(isinstance(n, ast.FunctionDef) and n.name in ("__getattribute__", "__getattr__") for n in nodes): return "fakes how attributes are found"
    own = {n.name for n in nodes if isinstance(n, (ast.FunctionDef, ast.ClassDef))} | {n.attr for n in nodes if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)} | {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | {a.arg for a in nodes if isinstance(a, ast.arg)}
    used = {n.attr if isinstance(n, ast.Attribute) else n.id for n in nodes if isinstance(n, (ast.Attribute, ast.Name))} - own
    if any(u.startswith("_") and u.strip("_") and not u.endswith("__") for u in used): return "uses a private name"


def minor(x, y, c):
    """For a script a model wrote: if it's fair and worked before, a crash now counts, whatever its type."""
    return bool(unfair(c)) or odd(x, y, c) and not ("ok" in x and "error" in y)


def dig(pair, ch, root, ask, rounds=3, stats=None):
    """The model writes scripts, sees what each one did, and tries again. Only a steady, sensible difference counts, the same as for the search."""
    stats = stats if stats is not None else {}; stats.update(rounds=0, runs=0); edited = {(0, l) for l in ch["old_lines"]} | {(1, l) for l in ch["new_lines"]}; told, weak = [], None
    base = ideas_prompt(ch, root) + f"\n\nThe whole function after the change:\n```python\n{(ch['new'] or ch['old'])[:9000]}\n```" + ("\n\nIt is used here:\n" + "\n\n".join(f"```python\n# {c[:1200]}\n```" for c in use) if (use := callers(ch, root)) else "") + RULES
    for _ in range(rounds):
        cases = cases_from(ask(base + ("\n\nThese scripts were tried already and none of them showed a difference that counts:\n\n" + "\n\n".join(told[-14:]) + "\n\nWork out why not, then write 6 different ones." if told else "")))[:30]; cases = filled(cases, root, ch); stats["rounds"] += 1; told += [f"```python\n{c['code'][-700:]}\n```\nThis changes the library itself, so it doesn't count." for c in cases if unfair(c) == "changes the library itself"]; cases = [c for c in cases if unfair(c) != "changes the library itself"]
        if not cases: continue
        a, b = pair.run(ch, cases, 6); stats["runs"] += len(cases)
        if isinstance(a, dict) or isinstance(b, dict): stats["broken"] = (a if isinstance(a, dict) else b)["broken"]; return None
        for c, x, y in sorted(zip(cases, a, b), key=lambda r: (minor(r[1], r[2], r[0]), len(r[0]["code"]))):
            if (kind := differs(x, y)) and not (weak and minor(x, y, c)) and pair.steady(ch, c, kind):
                hit = {"kind": kind, "case": c, "old": outcome(x), "new": outcome(y), "odd": minor(x, y, c)}
                if not hit["odd"]: return hit
                weak = hit
            told.append(f"```python\n{c['setup'][-500:]}\n{c['code'][-700:]}\n```\nThis {happened(c, x, y, edited)}{f', and it {why}' if (why := unfair(c)) else ''}.")
    return weak


# ---------- the reviewer: says what is wrong, and has to back it up ----------

def outline(path):
    """A file without its function bodies: imports, constants, class attributes and signatures."""
    t = parse(path); src = path.read_text().splitlines() if t else []; hide = set()
    for n in ast.walk(t) if t else ():
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)): hide |= set(range(n.body[0].lineno, n.end_lineno + 1)) - {n.lineno}
    return [l for i, l in enumerate(src, 1) if i not in hide and l.strip()]


def change_text(todo, root, old, also=(), room=60000):
    """The whole change in one piece: what each file does outside its functions, then each function's diff, how it looks now, and who calls it."""
    out = []
    for f in dict.fromkeys([ch["file"] for ch in todo] + list(also)):
        a, b = outline(old / f), outline(root / f); d = "\n".join(difflib.unified_diff(a, b, "before", "after", lineterm="", n=3)); top = "\n".join(l for l in b if re.match(r"(from|import|try|except|if|else|[A-Za-z_]\w* ?[=:]|    \S)", l))
        out.append(f"Outside its functions, `{f}` " + (f"changed like this:\n```diff\n{d[:6000]}\n```" if d else "didn't change.") + f"\nThe top of the file now:\n```python\n{top[:2500]}\n```")
    for ch in todo:
        d = "\n".join(difflib.unified_diff(ch["old"].splitlines(), ch["new"].splitlines(), "before", "after", lineterm="", n=30)); uses = [s["code"][9:209] for s in seeds(root, ch, 6)]; use = callers(ch, root, 3)
        out.append(f"`{ch['name']}` in `{home(root, ch['file'])[1]}`:\n```diff\n{d[:9000]}\n```" + (f"\nAll of it, after the change:\n```python\n{ch['new'][:7000]}\n```" if ch["new"] and len(ch["new"]) > len(d) else "")
                   + ("\nCalled in the tests like this:\n" + "\n".join(uses) if uses else "") + ("\nCalled from:\n" + "\n".join(f"```python\n# {c[:1200]}\n```" for c in use) if use else ""))
    return "\n\n".join(out)[:room]


ASK_REVIEW = ("Review this change to a {word} project. It may be a harmless refactor or it may break something, and both are common. Work through what each changed line did before and does now, for normal inputs and edge cases: "
              "empty and None values, types, ordering, state that is shared or kept, errors, encodings, and what the callers expect.\n\n{change}\n\n{seen}"
              "Start with one line that is only BUG or OK. BUG means a user of the project would get a wrong result, a crash or a hang that they didn't get before. A change nobody could be hurt by is OK. Users run every version of {word} and of the libraries the project supports, on every platform, so code that handles one of those and is now gone counts too. "
              "Then one line that starts with WHY: and says which input goes wrong and what happens, and if it needs another version or platform than this one, which. "
              "Then up to 5 short scripts, each in its own ```{fence} block, that show it (or, for OK, that would show it if you were wrong). I run each one before and after the change and compare. "
              "Each has all its imports, builds its own input, and {how}")
ASK_SHOW = ("A reviewer says that this change to a {word} project breaks something, and nobody has shown it yet.\n\n{change}\n\nThe reviewer: {why}\n\n{seen}"
            "Write up to 6 short scripts that would show exactly this, each in its own ```{fence} block. Don't judge if it's right, only try to make it happen. Take the shortest way to the changed lines, and let each script use a different input: "
            "the exact input the reviewer names, then the same idea alone, nested, repeated, next to ordinary values, and through another public function. I run each one before and after the change and compare. "
            "Each has all its imports, builds its own input, and {how}")
HOW = "has the value to compare as its last line. No asserts, prints or comments." + RULES


def top_names(path):
    """What a file offers: its functions, classes and constants, and the methods of its classes."""
    t = parse(path); out = {n for n, _ in functions(t)} if t else set()
    for n in t.body if t else (): out |= {n.name} if isinstance(n, ast.ClassDef) else {x.id for a in getattr(n, "targets", [getattr(n, "target", None)]) for x in ast.walk(a or ast.Pass()) if isinstance(x, ast.Name)}
    return out


def written(old, new, most=2500):
    """The lines a change adds to the changelog, the docs and the tests. Only added ones: a line that's gone says nothing about what somebody wanted."""
    out = []
    for kind, fits in (("changelog", r"(?i)(change|news|history|release|whats?.?new)[^/]*(/.*)?\.(rst|md|txt)$|(?i:news|changes?|changelog)(\.d|fragments?)?/"), ("docs", r"\.(rst|md)$"), ("tests", r"(^|/)(tests?/.*|test_[^/]*|[^/]*_test)\.py$|(^|/)(tests?|specs?|__tests__)/.*\.(\w?[jt]sx?|go|rs|java|c|cc|cpp|rb|php|cs)$|[._](test|spec)\.\w+$|Tests?\.(java|php|cs)$")):
        lines = []
        for p in sorted(new.rglob("*")):
            f = p.relative_to(new).as_posix()
            if not re.search(fits, f) or kind == "docs" and any(f in o for o in out) or not p.is_file() or p.is_symlink(): continue
            try: a, b = ((d / f).read_text() if (d / f).exists() else "" for d in (old, new))
            except (OSError, ValueError): continue
            if a != b and (add := [l[1:] for l in list(difflib.unified_diff(a.splitlines(), b.splitlines(), n=0, lineterm=""))[2:] if l.startswith("+") and l[1:].strip()]): lines += [f"# {f}", *add]
        if lines: out.append(f"Added to the {kind}:\n" + "\n".join(lines)[:most])
    return out


def gone(old, new, files):
    """Names the change takes away, and who still uses them. A rename that moved every caller looks different from one that forgot some."""
    out = []; lost = [(f, n) for f in files for n in sorted(top_names(old / f) - top_names(new / f)) if not n.split(".")[-1].startswith("__")][:12]
    if not lost: return out
    texts = {p.relative_to(new).as_posix(): p.read_text(errors="replace") for p in new.rglob("*") if p.suffix in (".py", ".rst", ".md", ".pyi") and p.is_file() and not p.is_symlink()}
    for f, n in lost:
        last = n.split(".")[-1]; word = re.compile(rf"(?<!\w){re.escape(last)}(?!\w)"); use = [f"{g}:{i}: {l.strip()[:120]}" for g, t in texts.items() if last in t for i, l in enumerate(t.splitlines(), 1) if word.search(l)]
        now = next((m for m in top_names(new / f) if m.split(".")[-1].strip("_") == last.strip("_")), None)
        out.append(f"`{n}` is gone from {f}" + (f", it's called `{now}` now" if now else "") + (f". Still named in {len(use)} places: " + " | ".join(use[:4]) if use else ". Nothing in the project, its tests or its docs names it any more") + ("" if last.startswith("_") else f". It was{'' if re.search(rf'__all__[^\]]*[\"\\\']{re.escape(last)}[\"\\\']', (old / f).read_text(errors='replace')) else ' not'} listed in __all__"))
    return out


def swapped(todo):
    """Parameters that were replaced by others. One that's only gone could be a mistake, one with a successor is a rename."""
    out = []
    for ch in todo:
        a, b = ([x.arg for x in ast.walk(f.args) if isinstance(x, ast.arg)] if (f := function_of(ch[side])) and hasattr(f, "args") else [] for side in ("old", "new"))
        if (lost := [x for x in a if x not in b]) and (came := [x for x in b if x not in a]) and b: out.append(f"The parameters {', '.join(f'`{x}`' for x in lost)} of `{ch['name']}` were replaced by {', '.join(f'`{x}`' for x in came)}")
    return out


def supports(root):
    """The Python and library versions the project says it works with, so nobody worries about ones it doesn't."""
    try: t = tomllib.loads((root / "pyproject.toml").read_text())
    except (OSError, ValueError): t = {}
    p = t.get("project") or t.get("tool", {}).get("poetry", {}); need = p.get("dependencies"); py = p.get("requires-python") or isinstance(need, dict) and need.get("python")
    if not py:
        for f in ("setup.cfg", "setup.py"):
            try: py = py or (m := re.search(r"python_requires\s*=\s*(.+)", (root / f).read_text())) and m[1].strip(" ,")
            except (OSError, ValueError): pass
    return ([f"The project needs Python {py}."] if py else []) + ([f"It declares these dependencies: {', '.join(map(str, need)) or 'none'}."] if need is not None else [])


ASK_SECOND = ("A reviewer says that this change to a {word} project breaks something. Decide if the author should hear about it as a bug.\n\n{change}\n\n{facts}The reviewer says:\n{why}\n\n{shown}\n\n"
              "Start with one line that is only HURTS, DELIBERATE or SENSELESS.\n"
              "HURTS: somebody who uses the project the way it's meant to be used now gets a wrong result, a crash, a hang or lost data, and nothing shows that the author wanted that. Rare input counts, so do empty values, unusual platforms and other supported versions. If you aren't sure, it's HURTS.\n"
              "DELIBERATE: what the reviewer complains about is the very thing the change set out to do, and the change says so itself: a changelog or docs line, a deprecation, a new comment, docstring or error message, an updated test, or a name or parameter that was taken away, renamed or made private with no use of it left (nobody deletes a definition by accident, what gets forgotten is a use). "
              "Other code that is simply gone or different is no evidence, because that's also what a mistake looks like.\n"
              "SENSELESS: it only shows with input the function was never meant to take and gave no meaningful answer for before either, or with values nobody has (weights or sizes that are nan, infinite or next to the smallest float), or it's about something nobody relies on, like an internal attribute, a type hint or a very unusual way to subclass.\n"
              "The author's message, if there is one, is a claim and not a fact, so check it against what the script shows. If it announces this very difference, or a rule that this difference follows from, it's DELIBERATE. "
              "If it says that nothing changes (a refactor, a cleanup, code that's dead, always true or never used) and the script shows that something does, the author is wrong and it's HURTS. If it's about something else, it says nothing about this.\n"
              "{judge} "
              "Then one line that starts with WHY: and says why in one or two sentences. For DELIBERATE add one line that starts with QUOTE: and has the line that says so, copied exactly from {source}.")
SHOWN = "What the script shows is certain, and it's the only thing to judge. Other things the reviewer says don't count until a script shows them, so they can't make it HURTS."
ASK_FIX = ("A change to a {word} project makes something behave differently. Somebody reports it to the project's maintainers as a regression.\n\n{change}\n\nWhat's different:\n{why}\n\n{shown}\n\n"
           "Maintainers get many reports. They fix what an ordinary user can run into. They close a report when the input is contrived (an object made only to show the difference, values nobody passes, a use the docs or type hints rule out), when it needs several unusual things at once, when the new behaviour is what the author was after, or when nothing really gets worse.\n"
           "First write one short paragraph: the strongest reason to fix it, and the strongest reason to close it. Then end with one line: FIX: and a number from 0 to 100, the chance that the maintainers change the code because of this report. Use the whole range.")
RATERS, RARE = 5, 40                                                       # one rating is a guess, the average of a few isn't. Below 40 it's still shown, but not called a bug
UNSHOWN = "What the reviewer says is an opinion, so check it against the code; if one part really hurts, it's HURTS. That no script shows it isn't a reason against it: judge what the code does with that input."


class PythonKit:
    """What the review needs to know about a language. langs.py has the same for the others."""
    word, fence, how = "Python", "python", HOW
    def change(self, todo, root, old, also): return "\n\n".join([*supports(root), change_text(todo, root, old, also)])
    def facts(self, todo, root, old, also): return [*swapped(todo), *gone(old, root, dict.fromkeys([ch["file"] for ch in todo] + list(also))), *written(old, root)]
    def tried(self, *a): return tried(*a)
    def outcome(self, r): return outcome(r)
    def differs(self, x, y): return differs(x, y)


@functools.lru_cache(8)
def guide(root):
    """Everything the project tells its users, in one text: readme, docs, changelog, examples."""
    out, size = [], 0
    for f in sorted(Path(root).rglob("*")):
        rel = f.relative_to(root); parts = [x.lower() for x in rel.parts]
        if {"node_modules", "vendor", ".git", "target", "build"} & set(parts) or not (f.suffix.lower() in (".md", ".mdx", ".rst", ".adoc") or {"docs", "doc", "examples", "example"} & set(parts[:-1]) and f.suffix.lower() in (".txt", ".html", ".py", ".js", ".ts", ".tsx", ".rb", ".go", ".rs", ".java", ".php", ".c", ".cpp", ".cs")): continue
        try: out.append(f.read_text(errors="ignore")[:400_000]); size += len(out[-1])
        except OSError: continue
        if size > 20_000_000: break
    return "\n".join(out)


def unsaid(root, proof, change):
    """Names from the changed code that the script uses directly, not as text it passes in, and the project's docs never mention. Nothing if the docs are too thin to tell."""
    text = guide(str(root)); names = dict.fromkeys(re.findall(r"[A-Za-z_]\w{3,}", re.sub(r"\"\"\".*?\"\"\"|`[^`]*`|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", " ", proof["case"]["code"], flags=re.S))); known = set(re.findall(r"\w+", text))
    return [n for n in names if len(text) > 20_000 and n not in known and re.search(rf"\b{re.escape(n)}\b", change)][:8]


def in_words(line):
    """Whether a line of code says something to people: a comment, a docstring or a message. Bare code shows what a change does, not that anybody wanted it."""
    if re.search(r"(^|\s)(#|//|/\*|\*|--|<!--)\s*\w", line) or any(len(t.split()) >= 3 for m in re.findall(r"""\"([^"]*)"|'([^']*)'|`([^`]*)`""", line) for t in m): return True
    return len(re.findall(r"[A-Za-z']+", line)) >= 5 and not re.search(r"[=(){};\[\]]|->", line)


def second_look(change, facts, why, proof, told, ask, before=(), kit=PythonKit(), root=None, again=None):
    """Whether a claimed bug is one: (verdict, why, quote). Anything unclear stays a bug, and so does a DELIBERATE whose quote isn't something the change adds."""
    shown = f"This script gave {proof['old'][:400]} before the change and {proof['new'][:400]} after it:\n```{kit.fence}\n{proof['case']['setup'][-900:]}\n{proof['case']['code'][-1800:]}\n```" if proof else "No script has shown it so far. " + ("These were tried:\n\n" + "\n\n".join(told[-6:]) if told else "")
    if not proof and (old := [e for e in dict.fromkeys(re.findall(r"\b\w+(?:Error|Exception)\b", why)) if any(re.search(rf"\nThis (raised {e} both times|gave {e}: .* both times|both gave {e}\b)", t) for t in told)]): shown += f"\n\nIn these scripts {' and '.join(old)} came up before the change as well as after it. If that's the same input the reviewer means, the change didn't cause it."
    if before: shown += "\n\nThese were looked at before and aren't bugs. The same thing in other words, or with a similar input, isn't one either:\n" + "\n".join(f"- {m['claim'][:500]} ({m['verdict']}: {m['why'][:300]})" for m in before)
    crash = proof and proof["kind"] == "now crashes"; source = "the facts above (the author's message, changelog, docs or tests). This is a crash, so a comment, docstring or error message in the code isn't enough" if crash else "the facts above or from the lines the change adds"
    asked = ASK_SECOND.format(word=kit.word, change=change, facts=facts and facts + "\n\n", why=why, shown=shown, judge=SHOWN if proof else UNSHOWN, source=source); got = ask(asked) if again is None else ask(asked + f"\n\nSomebody answered DELIBERATE with this as the quote, but that line doesn't count or isn't there: {again}\nIf another line says so, copy that one exactly. If none does, it isn't DELIBERATE."); v = re.search(r"^\W*(HURTS|DELIBERATE|SENSELESS)\b", got, re.M); w = re.search(r"WHY:[\s*]*(.+?)(?=\n\s*\W*QUOTE:|\Z)", got, re.S); q = re.search(r"QUOTE:[\s*]*(.+)", got)
    if not v or v[1] == "HURTS":                                                                          # it's real, but would anybody ever run into it?
        hidden = unsaid(root, proof, change) if root and proof else []
        if hidden: shown += f"\n\nThe project's docs, changelog and examples never mention {', '.join(f'`{n}`' for n in hidden)}, which the script uses. That fits a name the project keeps for itself, unless users get there without knowing the name."
        said = [(int(n[-1]), re.sub(r"[\s*_#]*FIX:.*", "", got, flags=re.S).strip()) for got in several(ask, ASK_FIX.format(word=kit.word, change=change, why=why, shown=shown), RATERS) if (n := re.findall(r"FIX:\W*(\d+)", got))]
        chance = sum(n for n, _ in said) / len(said) if said else 100
        return ("RARE" if chance < RARE else "HURTS"), min(said, key=lambda x: abs(x[0] - chance))[1][:600] if said else "", ""
    says = facts if crash else facts + "\n".join(l for l in change.splitlines() if l.startswith("+") and in_words(l[1:]))      # a new comment or docstring isn't enough to excuse a crash
    flat = lambda t: re.sub(r"[\W_]+", " ", t).strip(); quote = q[1].strip() if q else ""; m = re.search(r"`([^`]+)` is gone from", quote)
    if m and m[1].split(".")[-1] not in (proof["case"]["setup"] + proof["case"]["code"] if proof else why): quote = ""         # a helper that went away is no excuse for a wrong result
    if v[1] == "DELIBERATE" and not (len(flat(quote)) > 5 and flat(quote) in flat(says)): return second_look(change, facts, why, proof, told, ask, before, kit, root, q[1].strip()[:300] if q else "no quote at all") if again is None else ("HURTS", w[1].strip()[:600] if w else "", quote[:300])
    return v[1], w[1].strip()[:600] if w else "", quote[:300]


def at_release(release, new, ch, hit, of):
    """What a proof does on the last release: "same" if the change only goes back to that, "absent" if it uses something no release has, else None."""
    pair = None
    try: pair = type(of)(release, new, *of.how); x, y = (r[0] for r in pair.run(ch, [hit["case"]], LIMIT))
    except (Stuck, KeyError, TypeError, OSError): return None
    finally: pair and pair.close()
    if "bad" in y: return None
    if (x.get("bad") or x.get("error")) in ("AttributeError", "ImportError", "ModuleNotFoundError", "NameError") or x.get("error") == "TypeError" and "unexpected keyword" in x.get("message", "") or x.get("compile"): return "absent"
    return None if "bad" in x or of.kit.differs(x, y) or of.kit.outcome(x) != of.kit.outcome(y) else "same"


def unreleased(why, old, release, todo):
    """Whether a claim is about a name that the old code has and the last release doesn't."""
    text = lambda d: "\n".join(p.read_text(errors="replace") for f in {ch["file"] for ch in todo} for p in [Path(d) / f] if p.is_file())
    a, b = text(old), text(release); return bool(b) and any(re.search(rf"\b{n}\b", a) and not re.search(rf"\b{n}\b", b) for q in re.findall(r"`([^`]+)`", why) for n in re.findall(r"[A-Za-z_]\w{4,}", q))


def several(ask, prompt, n):
    """The same question n times at once, answers as they come. Whoever stops listening doesn't have to wait for the rest."""
    got = queue.SimpleQueue()
    def one():
        try: got.put(ask(prompt))
        except BaseException as e: got.put(e)
    for _ in range(n): threading.Thread(target=one, daemon=True).start()
    for _ in range(n):
        if isinstance(r := got.get(), BaseException): raise r
        yield r


def tried(pair, todo, root, reply, told):
    """Runs a reply's scripts on both versions and writes down what each one did. Gives back the first steady difference that counts, as (function, hit)."""
    for f in dict.fromkeys(ch["file"] for ch in todo):
        mine = [ch for ch in todo if ch["file"] == f]; ch = {**mine[0], "names": [c["name"] for c in mine]}
        cases = [c for c in filled(cases_from(reply)[:20], root, ch) if unfair(c) != "changes the library itself"]; mine[0]["known"] = ch["known"]
        if not cases: return
        try: a, b = pair.run(ch, cases, 6)
        except Stuck as e: told.append(f"The scripts couldn't be run: {e}."); continue
        if isinstance(a, dict) or isinstance(b, dict): continue
        edited = {(k, l) for c in mine for k, side in enumerate(("old_lines", "new_lines")) for l in c[side]}
        for c, x, y in sorted(zip(cases, a, b), key=lambda r: (minor(r[1], r[2], r[0]), len(r[0]["code"]))):
            if (kind := differs(x, y)) and not minor(x, y, c) and pair.steady(ch, c, kind):
                told.append(f"```python\n{c['setup'][-900:]}\n{c['code'][-900:]}\n```\nThis gave {outcome(x)[:300]} before and {outcome(y)[:300]} after.")
                return next((m for m in mine if set(range(m["span"][0], m["span"][1] + 1)) & set(y["lines"])), mine[0]), {"kind": kind, "case": c, "old": outcome(x), "new": outcome(y), "odd": False}
            if f == todo[0]["file"]: told.append(f"```python\n{c['setup'][-500:]}\n{c['code'][-700:]}\n```\nThis {happened(c, x, y, edited)}.")


def review(pair, todo, root, ask, rounds=3, found=lambda: (), also=(), first=2, message="", release=None, past=()):
    """BUG or OK for a whole change, why, and a script that shows it if there is one. Two reviewers read it at the same time without the search's findings, which `found()` waits for and gives as (function, hit).
    A bug has to pass a second look. What doesn't pass is kept in `meant`, and the next round is asked for something else."""
    old, kit = Path(pair.trees[0]), pair.kit; change = kit.change(todo, root, old, also); facts = "\n\n".join([*([f"The author's message:\n{message}"] if message else []), *kit.facts(todo, root, old, also), *past])
    how = re.sub(r"\./(src|lib)/index\.\w+", "./" + todo[0]["file"], kit.how) if todo else kit.how      # an example that exists
    told, meant, best, said, seen, doubts, agreed, calm = [], [], None, None, [], [], [], False
    def stands(why, proof):
        hit = proof and proof[1]
        if hit and any(m["proof"] and (m["proof"][1]["old"], m["proof"][1]["new"]) == (hit["old"], hit["new"]) for m in meant): return False
        was = (at_release(release[1], root, proof[0], hit, pair) if hit else "absent" if unreleased(why, old, release[1], todo) else None) if release else None
        if was == "same": meant.append({"claim": why, "verdict": "RELEASED", "why": f"{release[0]}, the last release, already gives {hit['new'][:200]} here. Only the unreleased code before this change did something else.", "quote": "", "proof": proof}); told.append(f"Somebody said: {why}\nThe last release behaves like that too, so no user would notice. Don't bring it up again. Does anything else break?"); return False
        verdict, reason, quote = second_look(change, facts + (f"\n\nThe last release, {release[0]}, doesn't have {'what this script uses' if hit else 'this code'}, so nobody depends on it yet. That alone doesn't excuse a mistake." if was else ""), why, hit, told, ask, meant, kit, root)
        if verdict == "HURTS": return True
        meant.append({"claim": why, "verdict": verdict, "why": reason, "quote": quote, "proof": proof}); told.append(f"Somebody said: {why}\nThat was looked at and it's {'meant that way' if verdict == 'DELIBERATE' else 'something hardly anybody would run into' if verdict == 'RARE' else 'nothing a user would run into'}: {reason}\nDon't bring it up again. Does anything else break?"); return False
    for n in range(rounds):
        claims, loose, fine = [], False, False
        for got in several(ask, ASK_REVIEW.format(word=kit.word, fence=kit.fence, how=how, change=change, seen=("I ran some scripts on both versions already:\n\n" + "\n\n".join(told[-16:]) + "\n\n" if told else "") + ("Take these results as facts. If one of them shows real harm, say BUG. If your idea didn't show up, either the script was wrong, so write a better one, or it needs a version or platform that isn't installed here (say which, it's still BUG), or there is no bug.\n\n" if told else "")), 1 if n else first):
            v = re.search(r"^\W*(BUG|OK)\b", got, re.M)
            if not v: continue
            w = re.search(r"WHY:[\s*]*(.+?)(?=\n\s*```|\Z)", got, re.S); why = w[1].strip()[:900] if w else ""; proof = kit.tried(pair, todo, root, got, told)
            if v[1] == "OK": said, fine, loose, best = {"bug": False, "why": why, "rounds": n + 1}, True, loose or bool(proof), best or proof; continue
            if proof and stands(why, proof): return {"bug": True, "why": why, "rounds": n + 1, "proof": proof, "meant": meant}
            if not proof: claims.append(why)
        if not n:                                                            # now the search has to be done too
            seen = [(ch, h) for ch, h in found()]
            told += [f"In `{ch['name']}`, this gives {h['old'][:300]} before and {h['new'][:300]} after" + (f":\n```python\n{h['case']['setup'][-900:]}\n{h['case']['code'][-900:]}\n```" if h["case"] else ". That may only be this machine: check if the project already needs the package.") for ch, h in seen]
            agreed = claims[:2] if len(claims) > 1 else []                   # when two found something on their own, one OK later doesn't drop it, but then a script has to show it
            if fine and not (claims or seen or loose): break
        doubts, calm = (list(dict.fromkeys([*claims[:1], *agreed])), bool(n and fine)) if claims or fine else (doubts, calm)
        if n and (fine or claims): break
    for doubt in doubts:
        for _ in range(2):                                                   # a claim shouldn't fall because of a badly aimed script, or one that never started
            had = len(told); proof = kit.tried(pair, todo, root, ask(ASK_SHOW.format(word=kit.word, fence=kit.fence, how=how, change=change, why=doubt, seen="These scripts didn't show it:\n\n" + "\n\n".join(told[-8:]) + "\n\n" if told else "")), told)
            if proof or any(not re.search(r"\nThis (didn't run|couldn't start)", t) for t in told[had:]) or len(told) == had: break
        if (proof or not calm) and stands(doubt, proof): return {"bug": True, "why": doubt, "rounds": n + 1, "proof": proof or next(((ch, h) for ch, h in seen if not h.get("odd")), None), "meant": meant}      # when nothing could show it, it comes down to the second look
        best = best or proof
    said = said or meant and {"bug": False, "why": meant[-1]["why"], "rounds": n + 1} or None
    return said and {**said, "proof": best, "meant": meant}


# ---------- a slowdown, measured on inputs the model picks ----------

ASK_SLOW = ("This change to a Python project may make something slower. Look for work that grows with the input and is now done more often or in a worse way: a lookup that became a scan, a cache or an early exit that's gone, a loop inside a loop, copies, repeated parsing.\n\n{change}\n\n{seen}"
            "Start with one line that is only SLOWER or SAME, then one line that starts with WHY:. Then up to 4 scripts, each in its own ```python block, that would show the biggest difference. "
            "Everything before a script's last line prepares the input and isn't timed. The last line is one expression, it's what gets timed before and after the change, so it has to do all the work (use up any generator, and don't rely on something an earlier line already cached). "
            "Pick the input's size and shape so the last line takes between 0.05 and 2 seconds; repeat a short call in a loop, like `[f(x) for _ in range(20000)][-1]`. Its value has to be small and the same in both versions. No prints or asserts.") + RULES


def timed(reply):
    """The scripts of a reply, with everything but the last line moved to the part that isn't timed."""
    out = []
    for block in re.findall(r"```(?:python|py)?\n(.*?)```", reply, re.S):
        t = _tree(block)
        if t and len(t.body) > 1 and isinstance(t.body[-1], ast.Expr): out.append({"setup": ast.unparse(ast.Module(t.body[:-1], [])), "code": "result = " + ast.unparse(t.body[-1].value), "pkg": ""})
    return out


def slower(pair, todo, root, ask, rounds=3, also=(), least=1.5):
    """A script on which the new version takes at least `least` times as long, with the same answer, or None. The model only picks the input; the clock decides."""
    change = change_text(todo, root, Path(pair.trees[0]), also); told = []; ch = todo[0]; why = ""
    for _ in range(rounds):
        got = ask(ASK_SLOW.format(change=change, seen="".join(["These were timed already:\n\n", "\n\n".join(told[-10:]), "\n\nTry an input that shows it better, or say SAME.\n\n"]) if told else "")); w = re.search(r"WHY:[\s*]*(.+?)(?=\n\s*```|\Z)", got, re.S); why = w[1].strip()[:600] if w else why
        cases = [c for c in filled(timed(got)[:6], root, ch) if unfair(c) not in ("changes the library itself", "fakes how attributes are found")]
        if not cases:
            if re.search(r"^\W*SAME\b", got, re.M): return
            continue
        a, b = pair.run(ch, cases, LIMIT, False)
        if isinstance(a, dict) or isinstance(b, dict): return
        for c, x, y in sorted(zip(cases, a, b), key=lambda r: -r[2].get("t", LIMIT) / max(r[1].get("t", LIMIT), 1e-4)):
            if "ok" in x and ("timeout" in y or y.get("ok") == x["ok"] and y["t"] > .02 and y["t"] > least * x["t"]):
                was, now_ = pair.speed(ch, [c])
                if now_ > .02 and now_ > least * was: return {"case": c, "old": was, "new": now_, "why": why}
            told.append(f"```python\n{c['setup'][-600:]}\n{c['code'][9:500]}\n```\n" + (f"This took {x['t'] * 1000:.0f} ms before and {y['t'] * 1000:.0f} ms after." if "ok" in x and "ok" in y and x["ok"] == y["ok"] else f"This didn't count: before {x.get('bad') or outcome(x)[:120]}, after {y.get('bad') or outcome(y)[:120]}."))
        if re.search(r"^\W*SAME\b", got, re.M): return


# ---------- proving what a reviewer said ----------

def read_claims(text):
    """CodeRabbit's --agent output, a JSON list, or plain lines like `pkg/calc.py:12 mean([]) now crashes`."""
    try: rows = json.loads(text); rows = rows if isinstance(rows, list) else [rows]
    except ValueError:
        rows = []
        for l in text.splitlines():
            if l.startswith("{"):
                try: rows.append(json.loads(l))
                except ValueError: pass
            elif m := re.match(r"(\S+\.py):(\d+):?\s+(.+)", l): rows.append({"file": m[1], "line": int(m[2]), "comment": m[3]})
    pick = lambda r, *ks: next((r[k] for k in ks if r.get(k)), None)
    return [{"file": f, "line": int(pick(r, "line", "startLine") or 0), "end": int(pick(r, "endLine", "line", "startLine") or 0), "text": t} for r in rows if isinstance(r, dict) and (f := pick(r, "file", "fileName", "path")) and (t := pick(r, "comment", "body", "text"))]


def snippets(text):
    """The code a comment quotes, or the whole comment's calls when it quotes nothing."""
    out = []
    for m in re.finditer(r"```[a-z]*\n(.*?)```|(?<!`)`([^`\n]+)`(?!`)", text, re.S):
        src = m[1] or m[2]
        if ">>>" in src: src = "".join(e.source for e in doctest.DocTestParser().get_examples(src))
        try: out += ast.parse(src.strip()).body
        except (SyntaxError, ValueError): pass
    if not out:
        for m in re.finditer(r"[A-Za-z_][\w.]*\(", text):
            for end in range(len(text), m.end(), -1):
                if text[end - 1] != ")": continue
                try: out += ast.parse(text[m.start():end]).body; break
                except (SyntaxError, ValueError): pass
    return out


def lookup(root, ch):
    """Where each name comes from: the changed module, what the tests import or set, or the package itself."""
    where, sets = {}, {}; trees = [t for _, x in test_files(root, ch["file"], ch["name"], ch.get("covered", ())) if (t := _tree(x))]; mod = home(root, ch["file"])[1]; pkg = mod.split(".")[0]
    for n in ast.walk(parse(root / home(root, ch["file"])[0] / f"{pkg}/__init__.py") or ast.Module([], [])):
        if isinstance(n, ast.ImportFrom):
            for a in n.names: where[a.asname or a.name] = f"from {pkg} import {a.asname or a.name}"
    for t in trees:
        for n in ast.walk(t):
            if isinstance(n, (ast.Import, ast.ImportFrom)) and not getattr(n, "level", 0):
                for a in n.names: where[a.asname or a.name] = ast.unparse(ast.ImportFrom(n.module, [a], 0) if isinstance(n, ast.ImportFrom) else ast.Import([a]))
            elif isinstance(n, ast.Assign):
                for x in ast.walk(n.targets[0]):
                    if isinstance(x, ast.Name): sets.setdefault(x.id, Counter())[ast.unparse(n)] += 1
    for n in (parse(root / ch["file"]) or ast.Module([], [])).body:
        for x in [a.asname or a.name for a in n.names] if isinstance(n, (ast.Import, ast.ImportFrom)) else [n.name] if hasattr(n, "name") else [t.id for t in getattr(n, "targets", []) if isinstance(t, ast.Name)]: where[x] = f"from {mod} import {x}"
    return where, {k: v.most_common(1)[0][0] for k, v in sets.items()}


def _tree(text):
    try: return ast.parse(text)
    except SyntaxError: return None


def needs(code, known, depth=0):
    """Imports and values for every name the code uses but never sets."""
    where, sets = known; t = ast.parse(code); made = {n.id for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | {n.arg for n in ast.walk(t) if isinstance(n, ast.arg)} | {n.name for n in ast.walk(t) if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.ExceptHandler)) and n.name}; out = []
    made |= {(a.asname or a.name).split(".")[0] for n in ast.walk(t) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    for x in dict.fromkeys(n.id for n in ast.walk(t) if isinstance(n, ast.Name) and n.id not in made and not hasattr(builtins, n.id)):
        if x in where: out.append(where[x])
        elif x in sets and depth < 4: out += [*filter(None, needs(sets[x], known, depth + 1).splitlines()), sets[x]]
    return "\n".join(dict.fromkeys(out))


def filled(cases, root, ch):
    """Models often forget an import, or never say what x is. The project's own tests do, so those names are filled in."""
    ch["known"] = ch.get("known") or lookup(root, ch); return [{**c, "setup": "\n".join(filter(None, [c["setup"], needs(c["code"], ch["known"])]))} for c in cases]


def claim_cases(root, ch, text):
    """The reviewer's own examples, ready to run, and the changed function called with the values they give."""
    known = lookup(root, ch); values, codes = {}, []; need, prop = signature(ch); parts = ch["name"].split(".")
    def add(expr): use = {n.id for n in ast.walk(ast.parse(expr)) if isinstance(n, ast.Name)}; codes.append("\n".join([*(f"{k} = {v}" for k, v in values.items() if k in use or any(k in re.findall(r"\w+", w) for u, w in values.items() if u in use)), f"result = {expr}"]))
    for n in snippets(text):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and isinstance(n.value, (ast.Call, ast.BinOp, ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.UnaryOp)): values[n.targets[0].id] = ast.unparse(n.value); add(n.targets[0].id)
        elif isinstance(n, ast.Expr) and any(isinstance(x, (ast.Call, ast.BinOp, ast.Compare, ast.Subscript)) for x in ast.walk(n.value)):
            add(ast.unparse(n.value))
            if isinstance(n.value, ast.Compare): add(ast.unparse(n.value.left))
    if values and not prop:
        pick = [k if k in values else None for k in need]; spare = [k for k in values if k not in need]
        if len(parts) == 1 and need:
            args = [p or (spare.pop(0) if spare else None) for p in pick]
            if all(args): add(f"{parts[0]}({', '.join(args)})")
        elif (f := function_of(ch["new"] or ch["old"])) and any(getattr(x, "id", "") in ("classmethod", "staticmethod") for x in f.decorator_list):
            args = [p or (spare.pop(0) if spare else None) for p in pick]
            if args and all(args): add(f"{parts[-2]}.{parts[-1]}({', '.join(args)})")
        elif len(parts) > 1:
            for me in list(spare):
                rest = [k for k in spare if k != me]; args = [p or (rest.pop(0) if rest else None) for p in pick]
                if all(args): add(f"{me}.{parts[-1]}({', '.join(args)})")
    return [{"setup": needs(c, known), "code": c, "pkg": "", "said": True} for c in dict.fromkeys(codes)]


def woven(root, ch, text, reached, most=160):
    """Comments often give a value but not the whole call. This puts their values into calls the project's tests already make."""
    known = lookup(root, ch); last = ch["name"].split(".")[-1]; names = {last, last.lstrip("_").removeprefix("eval_")}; values, calls, parts = {}, [], []
    for n in snippets(text):
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name): values[n.targets[0].id] = ast.unparse(n.value); parts.append(n.value)
        elif isinstance(n, ast.Expr):
            (calls if isinstance(n.value, ast.Call) and called(n.value) in names else parts).append(n.value)
            parts += [n.value.left] if isinstance(n.value, ast.Compare) else []
    parts = list({ast.unparse(v): v for v in parts if isinstance(v, (ast.Call, ast.BinOp, ast.UnaryOp, ast.List, ast.Tuple))}.values())[:5]; out = []
    for c in seeds(root, ch, 60, reached):
        t = ast.parse(c["code"])
        if len(c["code"]) > 600: continue
        new, v = [], t.body[-1].value
        for n in ast.walk(t):                                               # the same call with the comment's arguments
            if isinstance(n, ast.Call) and called(n) in names:
                for w in calls: was = n.args, n.keywords; n.args, n.keywords = w.args, w.keywords; new.append(ast.unparse(t)); n.args, n.keywords = was
        for i, was in enumerate(v.args[:2] if isinstance(v, ast.Call) else []):                                # or the comment's value in place of one of the test's
            for w in parts: v.args[i] = w; new.append(ast.unparse(t)); v.args[i] = was
        have = {a.asname or a.name for n in ast.walk(ast.parse(c["setup"])) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names} | {n.id for n in ast.walk(ast.parse(c["setup"])) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        for code in new:
            use = {n.id for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Name)}; code = "".join(f"{k} = {x}\n" for k, x in values.items() if k in use) + code
            more = [l for l in needs(code, known).splitlines() if not any(isinstance(n, ast.Name) and n.id in have and isinstance(n.ctx, ast.Store) for n in ast.walk(ast.parse(l)))]
            out.append({"setup": "\n".join([*more, c["setup"]]), "code": code, "pkg": c["pkg"], "woven": True})
    return list({c["code"]: c for c in out}.values())[:most]


def claim_prompt(ch, text, root):
    mod = home(root, ch["file"])[1]; d = "\n".join(difflib.unified_diff(ch["old"].splitlines(), ch["new"].splitlines(), "before", "after", lineterm="", n=12))[:6000]
    return (f"`{ch['name']}` in the Python module `{mod}` was changed:\n\n```diff\n{d}\n```\n\nA reviewer says:\n\n{text[:2500]}\n\nWrite 3 short scripts that would show this problem, each in its own ```python block. Each one has all its imports, "
            "builds its input, and has the value to compare as its last line. I run them against both versions. No asserts, no prints, no comments.")


def both(pair, ch, cases, limit=QUICK):
    """Runs the cases, then looks inside the objects of those that returned nothing."""
    a, b = pair.run(ch, cases, limit)
    if isinstance(a, dict) or isinstance(b, dict): return cases, None, None
    if more := [m for c, x, y in zip(cases, a, b) if (m := after(ch, c, x, y))]: p, q = pair.run(ch, more, limit); cases, a, b = cases + more, a + p, b + q
    return cases, a, b


def meant(todo, claim):
    """The changed functions a comment is about: the one at its line, or else the ones it names, or else any in that file. Says whether it's more than a guess."""
    here = [c for c in todo if c["file"] == claim["file"]]; words = set(re.findall(r"\w+", claim["text"]))
    inside = [c for c in here if c["span"][0] <= claim["end"] and claim["line"] <= c["span"][1]]
    if inside: return inside[:4], True
    last = lambda c: c["name"].split(".")[-1]; named = [c for c in here if {last(c), last(c).lstrip("_")} & words] or [c for c in here if "." in c["name"] and c["name"].split(".")[-2] in words]
    return (named or here)[:4], bool(named)


def prove(pair, root, todo, claim, budget=60, replies=()):
    """Tries the reviewer's own example, then its values inside calls from the tests, then a plain search. Says which one worked, since they don't mean the same."""
    here, sure = meant(todo, claim); same, near, t0 = [], None, time.time()
    if not here: return {"verdict": "outside", "same": []}
    for ch in here:
        mine = claim_cases(root, ch, claim["text"]); theirs = [c for r in replies for c in cases_from(r)]; cases = mine + theirs
        for m in mine: theirs += probes(ch, m, [ch["name"].split(".")[-2]] if "." in ch["name"] else [], [], random.Random(0))[:4]      # also ask the method directly
        cases = list({(c["setup"], c["code"]): c for c in mine + theirs}.values())
        if not cases: continue
        cases, a, b = both(pair, ch, cases, 5)
        if a is None: continue
        hits = sorted(((odd(x, y), not c.get("said"), len(c["code"]), i) for i, (c, x, y) in enumerate(zip(cases, a, b)) if differs(x, y)))
        for strange, _, _, i in hits[:4]:
            if pair.steady(ch, cases[i], kind := differs(a[i], b[i])): return {"verdict": "proven" if cases[i].get("said") else "likely", "hit": {"kind": kind, "case": cases[i], "old": outcome(a[i]), "new": outcome(b[i]), "odd": strange}, "ch": ch, "same": same}
        same += [(c["code"], outcome(y)) for c, x, y in zip(cases, a, b) if c.get("said") and "bad" not in x and "bad" not in y and not differs(x, y)]
    for ch in here:
        cases = woven(root, ch, claim["text"], scout(pair, ch, root, budget * .25)[0])
        for k in range(0, len(cases), 12):
            if time.time() - t0 > budget * .6: break
            now, a, b = both(pair, ch, cases[k:k + 12])
            if a is None: break
            for c, x, y in sorted(zip(now, a, b), key=lambda r: len(r[0]["code"])):
                if (kind := differs(x, y)) and not odd(x, y) and pair.steady(ch, c, kind): return {"verdict": "likely", "hit": {"kind": kind, "case": c, "old": outcome(x), "new": outcome(y), "odd": False}, "ch": ch, "same": same}
    for ch in here:
        if sure and budget - (time.time() - t0) > 2:
            hit = check(pair, ch, root, max(5, (budget - (time.time() - t0)) / len(here)), claim_cases(root, ch, claim["text"]))
            if hit and not hit.get("odd"): near = {"verdict": "near", "hit": hit, "ch": ch, "same": same}; break          # a difference that needs a senseless input says nothing about the comment
    return near or {"verdict": "none", "same": same}


# ---------- slower on big inputs: tests use tiny ones, where a slow algorithm looks fine ----------

def grown(c, k, distinct):
    """The same call with its lists and texts k times longer, either repeated or with every item different."""
    class Grow(ast.NodeTransformer):
        did = False
        def visit_JoinedStr(self, n): return n
        def visit_Subscript(self, n): return n                          # a longer key would only miss
        def visit_Constant(self, n):
            if not isinstance(n.value, (str, bytes)) or not n.value.strip(): return n
            self.did = True
            return ast.parse(f"''.join({n.value!r} + str(i) for i in range({k}))" if distinct and isinstance(n.value, str) else f"{n.value!r} * {k}", mode="eval").body
        def visit_List(self, n):
            if not n.elts or any(isinstance(x, ast.Starred) for x in n.elts): return n
            kinds = {type(x.value) if isinstance(x, ast.Constant) else None for x in n.elts}; self.did = True
            if distinct and kinds <= {int, float}: return ast.parse(f"list(range({k * len(n.elts)}))", mode="eval").body
            if distinct and kinds == {str}: return ast.parse(f"[x + str(i) for i in range({k}) for x in {ast.unparse(n)}]", mode="eval").body
            return ast.BinOp(n, ast.Mult(), ast.Constant(k))
    out = {}
    for part in ("setup", "code"):
        g = Grow(); t = ast.parse(c[part]); t.body = [st if isinstance(st, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef)) else g.visit(st) for st in t.body]; out[part] = ast.unparse(ast.fix_missing_locations(t)); out["did"] = out.get("did") or g.did
    return {**c, "setup": out["setup"], "code": out["code"]} if out["did"] else None


def slows(pair, ch, good):
    """A bigger input that both versions answer the same way, but the new one takes over 3 times as long for."""
    for k in (100, 1500, 20000):
        cases = [g for c in good[:8] for d in (True, False) if not c.get("test") and (g := grown(c, k, d))]
        if not cases: return
        a, b = pair.run(ch, cases, LIMIT, False)
        if isinstance(a, dict) or isinstance(b, dict): return
        far = [(y.get("t", LIMIT) / max(x["t"], 1e-4), c) for c, x, y in zip(cases, a, b) if "ok" in x and ("timeout" in y or y.get("ok") == x["ok"]) and y.get("t", LIMIT) > .05]
        for ratio, c in sorted(far, key=lambda r: -r[0])[:2]:
            if ratio > 4 and (t := pair.speed(ch, [c]))[1] > .05 and t[1] > 3 * t[0]: return {"case": c, "old": t[0], "new": t[1]}


# ---------- faster rewrites, kept only if they survive the same search ----------

def hot(pair, ch, stats, least=.002):
    """Seconds per call of the changed function on inputs the search ran cleanly, or None when it's too quick for a rewrite to be worth asking for."""
    cases = stats.get("good", [])[:12]
    if len(cases) < 5: return None
    took = pair.speed(ch, cases)[1] / len(cases); return took if took >= least else None


def rewrite_prompt(ch, root, took=None):
    mod = home(root, ch["file"])[1]; has = sorted(k for k, v in lookup(root, ch)[0].items() if v.startswith(f"from {mod} import "))
    return f"Here is a Python function from the module `{mod}`:\n\n```python\n{ch['new']}\n```\n\nThe only names it can use besides builtins are: {', '.join(has)[:2500]}\n\n" + (f"It takes about {took * 1000:.1f} ms per call on typical inputs, which is what to cut. " if took else "") + "Rewrite it so it does less work or is clearly simpler. It must behave exactly the same for every input, including errors, with the same name and arguments. Reply with one ```python block that has only the function."


def rewritten(ch, reply):
    """The model's version, indented to fit, or None if it isn't a real change to this function."""
    for block in re.findall(r"```(?:python|py)?\n(.*?)```", reply, re.S):
        block = re.sub(r"^" + re.match(r"\s*", block)[0], "", block, flags=re.M) if block.strip() else ""; t = _tree(block); name = ch["name"].split(".")[-1]
        f = next((n for n in ast.walk(t) if isinstance(n, ast.FunctionDef) and n.name == name), None) if t else None; was = function_of(ch["new"])
        if not f or not was or shape(f) == shape(was) or ast.dump(f.args) != ast.dump(was.args): continue
        f.decorator_list = was.decorator_list; pad = re.match(r"[ \t]*", ch["new"])[0]
        return "\n".join(pad + l if l else l for l in ast.unparse(f).splitlines())


def improve(new, ch, src, tmp, python=sys.executable, sandbox=True, budget=60):
    """Swaps the rewrite in and searches for any difference. Only one that was really exercised and is measurably faster is worth showing."""
    alt = Path(tempfile.mkdtemp(dir=tmp), "alt"); shutil.copytree(new, alt, copy_function=os.link, symlinks=True); f = alt / ch["file"]; text = f.read_text(); f.unlink()
    if text.count(ch["new"]) != 1: return {"verdict": "unclear"}
    f.write_text(text.replace(ch["new"], src)); todo = [c for c in changes(new, alt, [ch["file"]])[0] if c["name"] == ch["name"]]
    if not todo: return {"verdict": "unclear"}
    pair, stats = Pair(new, alt, python, sandbox), {}
    try:
        if hit := check(pair, todo[0], new, budget, stats=stats): return {"verdict": "breaks", "hit": hit, "runs": stats["runs"]}
        if "broken" in stats or not stats["touched"] or len(stats.get("good", [])) < 5: return {"verdict": "unchecked", "runs": stats["runs"]}
        a, b = pair.speed(todo[0], stats["good"]); return {"verdict": "faster" if b * 1.2 < a and a - b > .0005 else "same speed", "old": a, "new": b, "runs": stats["runs"], "inputs": len(stats["good"])}
    finally: pair.close(); shutil.rmtree(alt, ignore_errors=True)


# ---------- cleanups: measured, not opinions ----------

BRANCH = (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.IfExp, ast.comprehension, ast.BoolOp)


def measure(src):
    if not (f := function_of(src)): return None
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


RULES_LINT = "F,E9,B,PLE,PLW,PERF,SIM,C4,RUF"
KIND_LINT = (("F401", "unused"), ("F841", "unused"), ("PERF", "slow"), ("SIM", "simpler"), ("C4", "simpler"), ("RUF", "simpler"))     # the rest are likely bugs


def lint_kind(code): return next((k for p, k in KIND_LINT if code.startswith(p)), "bug")


def lint(old, new, files, python=sys.executable):
    """Ruff warnings this change adds, or None without Ruff. Old ones aren't this change's business."""
    ruff = [shutil.which("ruff")] if shutil.which("ruff") else [python, "-m", "ruff"]; seen = []
    for side in (old, new):
        r = subprocess.run([*ruff, "check", "--isolated", "--no-cache", "--select", RULES_LINT, "--output-format", "json", *files], cwd=side, capture_output=True, text=True)
        if r.returncode > 1 or not r.stdout: return None
        seen.append([(Path(x["filename"]).relative_to(Path(side).resolve()).as_posix(), x["code"] or "", x["message"], x["location"]["row"]) for x in json.loads(r.stdout)])
    had, out = Counter(x[:3] for x in seen[0]), []
    for f, code, text, row in seen[1]:
        if had[f, code, text] > 0: had[f, code, text] -= 1
        else: out.append(f"{f}:{row} {code} ({lint_kind(code)}) {text}")
    return out


# ---------- everything at once ----------

def examine(old, new, todo, rest, say, python=sys.executable, seconds=30, sandbox=True, many=3, clock=True, message="", release=None, memory=None):
    """The search keeps the processor busy and the reviewer only waits for the network, so they run side by side. Gives ([hit or None, stats] per function, a dict per handful of functions).
    Whatever breaks in one part ends up in its `problem`, and the other parts go on."""
    def search(ch):
        stats, pair = {"runs": 0, "touched": False}, None
        try: pair = Pair(old, new, python, sandbox, jobs=1); return [memory and memory.again(pair, ch) or check(pair, ch, new, seconds, stats=stats), stats]
        except Exception as e: stats["broken"] = str(e)[:300] or type(e).__name__; return [None, stats]
        finally: pair and pair.close()
    def read(part, also):
        row, pair = {"part": part, "also": also, "review": None, "slower": None, "problem": ""}, None
        try: pair = Pair(old, new, python, sandbox); row["review"] = review(pair, part, new, say, found=lambda: [(ch, hit) for ch, f in zip(todo, looks) if any(ch is c for c in part) and (hit := f.result()[0])], also=also, message=message, release=release, past=memory.said(part) if memory else ()); row["problem"] = "" if row["review"] else "the model gave no answer that could be used"
        except Exception as e: row["problem"] = str(e)[:300] or type(e).__name__
        finally: pair and pair.close()
        return row
    def timed_later(part, also):
        def quiet(p): r = say(p); wait(looks + reads); return r                    # the clock needs the machine to itself
        pair = None
        try: pair = Pair(old, new, python, sandbox); return slower(pair, part, new, quiet, also=also)
        except Exception: return None
        finally: pair and pair.close()
    parts = [(todo[i:i + 6], () if i else rest) for i in range(0, max(len(todo), bool(rest)), 6)] if say else []      # a few functions at a time, so the model can keep them all in mind
    with ThreadPoolExecutor(many) as cpu, ThreadPoolExecutor(3) as net, ThreadPoolExecutor(1) as last:
        looks = [cpu.submit(search, ch) for ch in todo]; reads = [net.submit(read, *p) for p in parts]; clocks = [last.submit(timed_later, *p) if clock and p[0] else None for p in parts]; rows = [f.result() for f in reads]
        for row, c in zip(rows, clocks): row["slower"] = c and c.result()
        return [f.result() for f in looks], rows


# ---------- the command ----------

def as_test(hit, ch, i):
    c = hit["case"]; body = [*c["setup"].splitlines(), *c["code"].splitlines()]; want = hit["old"]
    return f"def test_{re.sub(r'\W', '_', ch['name'])}_{i}():\n" + "\n".join("    " + l for l in body) + f"\n    # before this change: {want[:300]}\n    # now: {hit['new'][:300]}"


@functools.lru_cache(4096)
def lines_of(source):
    """Each statement as (the names it needs, the names it sets, its text), or (None, the import, its names). Cached: a big test file is the setup of hundreds of cases."""
    out = []
    for st in ast.parse(source).body:
        if isinstance(st, (ast.Import, ast.ImportFrom)): out.append((None, st, [((a.asname or a.name).split(".")[0], a) for a in st.names])); continue
        names = [n for n in ast.walk(st) if isinstance(n, ast.Name)]; out.append(({n.id for n in names}, {n.id for n in names if isinstance(n.ctx, ast.Store)} | {getattr(st, "name", "")}, ast.unparse(st)))
    return out


def short_setup(c, parts=None):
    """Drop setup lines the case doesn't need, so the proof is easy to read. `parts`: the setup in pieces that parse by themselves."""
    need = {n.id for n in ast.walk(ast.parse(c["code"])) if isinstance(n, ast.Name)}; keep = []
    for part in reversed(parts or [c["setup"]]):
        for uses, sets, text in reversed(lines_of(part)):
            if uses is None:
                names = [a for name, a in text if a.name == "*" or name in need]
                if not names: continue
                text = ast.unparse(ast.Import(names) if isinstance(sets, ast.Import) else ast.ImportFrom(sets.module, names, sets.level))
            elif not sets & need: continue
            else: need |= uses
            keep.append(text)
    return {**c, "setup": "\n".join(reversed(keep))}


def show(hit, ch, pair, i):
    if not isinstance(pair, Pair): import langs; langs.show(hit); return
    if not hit["case"]: print("  " + hit["new"]); return
    if t := hit["case"].get("test"): print(f"  {t}\n  before: {hit['old'][:300]}\n  now: {hit['new'][:300]}"); return
    small = short_setup(hit["case"]); hit["case"] = small if pair.steady(ch, small, hit["kind"]) else hit["case"]; print(as_test(hit, ch, i))


def report(claim, r, pair, done, i):
    """One reviewer comment and what running the code says about it."""
    line = re.sub(r"[*`]", "", next((l for l in claim["text"].splitlines() if l.strip()), ""))[:160]; at = f"{claim['file']}:{claim['line']}  {line}"
    if r["verdict"] == "proven": print(f"PROVEN  {at}\n  {r['ch']['name']} {r['hit']['kind']}" ); show(r["hit"], r["ch"], pair, f"claim{i}"); done.add(r["ch"]["name"])
    elif r["verdict"] == "likely": print(f"LIKELY  {at}\n  with {'its values in a call from the tests' if r['hit']['case'].get('woven') else 'a script the model wrote from it'}, {r['ch']['name']} {r['hit']['kind']}. Check that it's the same problem"); show(r["hit"], r["ch"], pair, f"claim{i}"); done.add(r["ch"]["name"])
    elif r["verdict"] == "near": print(f"NOT SHOWN, but the same code did change  {at}\n  {r['ch']['name']} {r['hit']['kind']}, which may be a different problem"); show(r["hit"], r["ch"], pair, f"claim{i}"); done.add(r["ch"]["name"])
    elif r["verdict"] == "outside": print(f"NOT CHECKED  {at}\n  it isn't about a changed function")
    else: print(f"NO PROOF  {at}\n  " + ("its example does the same before and after: " + "; ".join(f"{c.splitlines()[-1][9:]} gives {o[:80]}" for c, o in r["same"][:2]) if r["same"] else "nothing it says could be shown by running the code"))
    print()


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument("repo", nargs="?", default="."); p.add_argument("--old", default="HEAD", help="commit to compare with"); p.add_argument("--new", help="commit to check, or your uncommitted work if left out")
    p.add_argument("--seconds", type=int, help="how long to search per changed function: 30 with a model, 60 without"); p.add_argument("--model", metavar="URL|NAME", help="reviews the change and writes scripts that Asta runs to back it up: the URL of a local llama-server, agy/gemini-4-hydrogen-high, or an opencode model like opencode/deepseek-v4.1-flash-free. The last two send the changed code to that provider"); p.add_argument("--claims", metavar="FILE", help="a reviewer's comments to prove, - for stdin: CodeRabbit's --agent output, JSON, or lines like `file.py:12 what is wrong`"); p.add_argument("--faster", action="store_true", help="also ask the model for faster versions and keep only those that hold up"); p.add_argument("--python", help="interpreter with the project's dependencies"); p.add_argument("--why", metavar="TEXT", help="what the change is meant to do, like a pull request's description. Commit messages are read anyway"); p.add_argument("--meant", nargs=2, metavar=("N", "WHY"), help="finding N was on purpose, and why. Asta takes that into account from now on"); p.add_argument("--bug", type=int, metavar="N", help="finding N was a real bug"); a = p.parse_args(); claims = read_claims(sys.stdin.read() if a.claims == "-" else Path(a.claims).read_text()) if a.claims else []; a.seconds = a.seconds or (30 if a.model else 60)
    if a.faster and not a.model: sys.exit("--faster needs --model")
    import langs; from memory import Memory
    if a.meant or a.bug is not None:
        if a.meant and not a.meant[0].isdigit(): sys.exit("--meant takes the number of a finding and a reason")
        r = Memory(git(a.repo, "rev-parse", "--show-toplevel").strip(), git).settle(*(int(a.meant[0]), "meant", a.meant[1]) if a.meant else (a.bug, "bug", "the author said so"))
        sys.exit(0 if r and not print(f"Noted: {r['name']} {r['kind']}, " + ("that was meant." if a.meant else "that was a bug.")) else "there's no finding with that number")
    if not shutil.which("bwrap"): sys.exit("needs bwrap (bubblewrap), so the code it runs can't touch your files")
    repo = Path(git(a.repo, "rev-parse", "--show-toplevel").strip()); venv = repo / ".venv/bin/python"; python = a.python or (str(venv) if venv.exists() else sys.executable)
    files = [f for f in git(repo, "diff", "--name-only", "--diff-filter=M", a.old, *([a.new] if a.new else []), "--", "*.py").splitlines() if not re.search(r"(^|/)(tests?/|test_|conftest)|_test\.py$", f)]
    memory = Memory(repo, git)
    others = [f for f in git(repo, "diff", "--name-only", "--diff-filter=M", a.old, *([a.new] if a.new else [])).splitlines() if langs.worth(f)]
    with tempfile.TemporaryDirectory(prefix="asta-") as tmp:
        old, new = Path(tmp, "old"), Path(tmp, "new"); export(repo, a.old, old); export(repo, a.new, new); built(repo, old, new)
        for f in files:
            try: ast.parse((new / f).read_bytes())
            except (SyntaxError, ValueError) as e: sys.exit(f"{f}:{getattr(e, 'lineno', 1)} doesn't parse: {getattr(e, 'msg', e)}")
        release = (tag := last_release(repo, a.old)) and (tag, Path(tmp, "release")); message = "\n---\n".join(filter(None, [a.why, said_by_author(repo, a.old, a.new)]))
        if release: export(repo, tag, release[1]); built(repo, release[1])
        todo, rest = changes(old, new, files); pair = Pair(old, new, python); quiet, tidy, quick, bad, unread, done, fine = [], [], [], [], [], set(), set(); lost = threading.Event()
        def say(prompt):
            if lost.is_set() or not a.model: return ""
            try: return ask(a.model, prompt)
            except Unreachable as e:
                if not lost.is_set(): lost.set(); print(f"Going on without the model: {e}\n")
                return ""
        print(" and ".join([f"{len(todo)} changed functions in {len(files)} Python files"] * bool(files or not others) + [f"{len(others)} changed files in {', '.join(dict.fromkeys(langs.lang_of(f).name for f in others))}"] * bool(others)) + "\n", flush=True)
        ahead = ThreadPoolExecutor(1); foreign = ahead.submit(langs.examine, old, new, others, say, repo, message, release, memory) if others and a.model else None
        for i, c in enumerate(claims): report(c, prove(pair, new, todo, c, a.seconds, [say(claim_prompt(ch, c["text"], new)) for ch in meant(todo, c)[0][:1]] if a.model else ()), pair, done, i)
        todo = [ch for ch in todo if ch["name"] not in done]; looks, rows = examine(old, new, todo, rest, a.model and say, python, a.seconds, message=message, release=release, memory=memory)
        def note(ch, hit, claim=""):
            n = hit.get("seen") or memory.keep(ch, hit, claim); print(f"  (#{n}" + (", the same script showed something here before)" if hit.get("seen") else f'. If that was meant: --meant {n} "why")'))
        for r in memory.put_back(pair, lambda r: r["file"].endswith(".py") and (new / r["file"]).exists()): print(f"Learned: #{r['id']}, {r['name']} {r['kind']}, was put back, so it was a real bug\n")
        verdict = {id(ch): row["review"] for row in rows for ch in row["part"]}
        for i, (ch, (hit, stats)) in enumerate(zip(todo, looks)):
            if x := stats.get("slower") or slows(pair, ch, stats.get("good", [])): quick.append(f"{ch['file']}  {ch['name']} takes {x['new'] / max(x['old'], 1e-6):.0f} times longer ({x['old'] * 1000:.0f} ms before, {x['new'] * 1000:.0f} ms now) for {x['case']['code'][9:200]}")
            if a.faster and not hit and (took := hot(pair, ch, stats)) and (src := next((r for t in [say(rewrite_prompt(ch, new, took))] if (r := rewritten(ch, t))), None)):
                x = improve(new, ch, src, tmp, python, budget=a.seconds)
                if x["verdict"] == "faster": quick.append(f"{ch['file']}  {ch['name']} can be {x['old'] / max(x['new'], 1e-6):.1f} times faster like this, with no difference in {x['runs']} runs:\n{src}")
            where = f"{ch['file']}  {ch['name']}"; tidy += [f"{where} {t}" for t in cleanups(ch, new)]; r = verdict.get(id(ch))
            if hit:
                calm = r and not r["bug"]; (fine if calm else done).add(ch["name"]); print(f"CHANGED  {where} {hit['kind']}" + (" (minor, or only with an unusual input)" if hit.get("odd") else "") + (", the reviewer sees no harm in it" if calm else ""))
                show(hit, ch, pair, i); note(ch, hit, (r or {}).get("why", ""))
                print()
            else: quiet.append(f"{where}: " + (f"couldn't run it ({stats['broken']})" if "broken" in stats else f"no difference in {stats['runs']} runs" if stats["touched"] else "the changed lines were never reached, so it wasn't really checked"))
        strange = foreign.result() if foreign else []; unread += [f"{f}: only a model can check {langs.lang_of(f).name}, so add --model" for f in others if not a.model]
        for i, row in enumerate(rows + strange):
            r, names = row["review"], ", ".join([ch["name"] for ch in row["part"]] + list(row.get("also", ())))
            if row.get("notes"): unread.append(f"{row['lang'].name} didn't build cleanly, so some scripts may not have run: {row['notes'][-1].strip().splitlines()[-1][:200]}")
            if x := row.get("slower"): quick.append(f"{', '.join(ch['name'] for ch in row['part'])}: {x['new'] / max(x['old'], 1e-6):.1f} times slower ({x['old'] * 1000:.0f} ms before, {x['new'] * 1000:.0f} ms now). {x['why']}\n" + textwrap.indent(f"{x['case']['setup']}\n{x['case']['code'][9:]}      # this line was timed", "      "))
            if not r: unread.append(f"{names}: {row['problem']}"); continue
            for k, m in enumerate(r["meant"]):
                print(f"BEHAVIOUR CHANGED, {dict(DELIBERATE='LOOKS DELIBERATE', RELEASED='BACK TO WHAT THE LAST RELEASE DOES', RARE='BUT HARDLY ANYBODY WOULD RUN INTO IT').get(m['verdict'], 'ONLY WITH INPUT NOBODY WOULD USE')}  {names}\n  {m['claim']}\n  Why it isn't called a bug: {m['why']}" + (f"\n  The change says: {m['quote']}" if m["quote"] else ""))
                if m["proof"]: show(m["proof"][1], m["proof"][0], row.get("lang") or pair, f"{i}_{k}"); note(*m["proof"], m["claim"])
                print()
            if r["proof"] and r["proof"][0]["name"] not in done | fine: ch, hit = r["proof"]; (done if r["bug"] else fine).add(ch["name"]); print(f"CHANGED  {ch['file']}  {ch['name']} {hit['kind']}" + ("" if r["bug"] else ", the reviewer sees no harm in it")); show(hit, ch, row.get("lang") or pair, len(todo) + i); note(ch, hit, r["why"]); print()
            if r["bug"]: bad.append(("proven above" if r["proof"] else "likely, not proven") + f": {r['why']}")
            else: print(f"The reviewer sees no harm in {names}: {r['why']}\n")
        pair.close(); warn = lint(old, new, files) if files else []
    for title, lines in (("Bugs, says the reviewer", bad), ("Not reviewed, only searched", unread), ("New lint warnings", ["Ruff isn't installed, so this was skipped"] if warn is None else warn), ("Speed", quick), ("Nothing found", quiet), ("Cleanups", tidy), ("Changed outside functions, " + ("only read by the reviewer" if a.model else "not checked"), rest)):
        if lines: print(title); print("\n".join("  " + l for l in lines) + "\n")
    calm = len(fine) + sum(len(row["review"]["meant"]) for row in rows + strange if row["review"]); print(f"{len(done)} changed function{'s' * (len(done) != 1)} shown to behave differently. Each one is real, but only you know if it was intended." + (f" {calm} more difference{'s' * (calm != 1)} above look{'s' * (calm == 1)} harmless or meant." if calm else "")); sys.exit(bool(done or bad))


if __name__ == "__main__": main()
