import json, subprocess, sys
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).parents[1]))
import asta as b

OLD = '''
def mean(xs, skip=0):
    """Average."""
    if not xs: return 0
    total = 0
    for x in xs[skip:]: total += x
    return total / len(xs)

class Box:
    def __init__(self, n): self.n = n
    def _grow(self, k): return self.n + k if k > 7 else self.n
    def grow(self, k): return self._grow(k)
'''
TESTS = '''
from pkg.calc import mean, Box
def test_mean():
    a = [1, 2, 3]
    assert mean(a) == 2
def test_box():
    assert Box(4).grow(3) == 4
'''


@pytest.fixture
def go(tmp_path):
    def run(new, old=OLD, tests=TESTS, seconds=20):
        for side, src in (("old", old), ("new", new)): d = tmp_path / side; (d / "pkg").mkdir(parents=True); (d / "tests").mkdir(); (d / "pkg/__init__.py").write_text(""); (d / "pkg/calc.py").write_text(src); (d / "tests/test_calc.py").write_text(tests)
        o, n = tmp_path / "old", tmp_path / "new"; todo, _ = b.changes(o, n, ["pkg/calc.py"]); pair = b.Pair(o, n)
        try: return {c["name"]: b.check(pair, c, n, seconds) for c in todo}
        finally: pair.close()
    return run


def test_crash_on_empty_list_is_found(go):
    hit = go(OLD.replace("    if not xs: return 0\n", ""))["mean"]
    assert hit["kind"] == "now crashes" and "ZeroDivisionError" in hit["new"]


def test_off_by_one_behind_a_private_method(go): assert go(OLD.replace("k > 7", "k > 8"))["Box._grow"]["kind"] == "now gives a different result"


def test_rewrite_with_same_behaviour_is_quiet(go):
    hit = go(OLD.replace("for x in xs[skip:]: total += x", "total = sum(xs[skip:])"), seconds=5)["mean"]; assert hit is None or hit["odd"]      # sum() rounds better than a loop does, and that is only ever minor


def test_random_results_are_not_reported(go):
    src = "import random\ndef pick(n):\n    return random.random() + n\n"
    assert go(src.replace("+ n", "+ n + 0"), src, "from pkg.calc import pick\ndef test_p(): assert pick(1)\n", 5) == {"pick": None}


def test_hang_is_found(go):
    src = "def down(n):\n    while n > 0: n -= 1\n    return n\n"
    assert go(src.replace("n > 0", "n != 0"), src, "from pkg.calc import down\ndef test_d(): assert down(3) == 0\n", 12)["down"]["kind"] == "now hangs"


def test_docs_and_hints_are_not_changes(tmp_path):
    for d, s in (("o", OLD), ("n", OLD.replace("Average.", "The average.").replace("skip=0", "skip: int = 0"))): (tmp_path / d).mkdir(); (tmp_path / d / "a.py").write_text(s)
    assert b.changes(tmp_path / "o", tmp_path / "n", ["a.py"])[0] == []


def test_sandbox_hides_home_and_network(go, tmp_path):
    (secret := tmp_path / "secret").write_text("x")
    src = f"import os, socket\ndef look():\n    r = os.path.exists({str(secret)!r})\n    try: socket.create_connection(('1.1.1.1', 53), 1); n = True\n    except OSError: n = False\n    return 0\n"
    hit = go(src.replace("return 0", "return (r, n)"), src, "from pkg.calc import look\ndef test_l(): look()\n")["look"]
    assert hit["new"] == "tuple: (False, False)"


def test_model_replies_become_cases():
    got = b.cases_from("x\n```python\nfrom m import f\nf(1)\n```\n```python\nbad(\n```\n```python\nimport m\n```")
    assert [c["code"] for c in got] == ["from m import f\nresult = f(1)"]
    two = b.cases_from("```python\nx = [1]\nprint(f(x))\nx.pop()\n```"); assert [c["code"] for c in two] == ["x = [1]\nresult = f(x)", "x = [1]\nprint(f(x))\nresult = x.pop()"]


def test_cleanups_only_report_what_got_worse():
    ch = {"file": "a.py", "name": "f", "old": "def f(a):\n    return a", "new": "def f(a):\n    b = 2\n    return a"}
    assert b.cleanups(ch, None) == ["sets but never uses: b"] and b.cleanups({**ch, "old": ch["new"]}, None) == []


def test_command_on_a_real_repo(tmp_path):
    r = tmp_path / "r"; (r / "tests").mkdir(parents=True); (r / "calc.py").write_text(OLD); (r / "tests/test_calc.py").write_text(TESTS.replace("pkg.calc", "calc"))
    for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]): subprocess.run(["git", "-C", str(r), *c], check=True)
    (r / "calc.py").write_text(OLD.replace("    if not xs: return 0\n", "")); x = subprocess.run([sys.executable, str(Path(b.__file__)), str(r), "--seconds", "20"], capture_output=True, text=True)
    assert x.returncode == 1 and "now crashes" in x.stdout and "def test_mean_0" in x.stdout, x.stdout + x.stderr


def test_attributes_lead_to_private_methods(go):
    src = "class N:\n    def __init__(self, v): self.v = v\n    def _check_is_small(self): return self.v < 5\n    @property\n    def is_small(self): return self._check_is_small()\n"
    assert go(src.replace("< 5", "<= 5"), src, "from pkg.calc import N\ndef test_n():\n    assert N(3).is_small\n")["N._check_is_small"]["kind"] == "now gives a different result"


def test_printed_addresses_are_ignored(go):
    src = "def say(x):\n    print(object()); return x\n"
    assert go(src.replace("return x", "return x + 0"), src, "from pkg.calc import say\ndef test_s(): assert say(1) == 1\n", 3) == {"say": None}


def test_rounding_noise_and_type_names_are_minor():
    assert b.tiny("float: -3.4e-17", "float: -2.7e-17") and b.tiny("bool: True", "BooleanTrue: True") and b.tiny("tuple: (1.0, 2.0000000000001)", "tuple: (1.0, 2.0)")
    assert not b.tiny("float: 1.5", "float: 1.6") and not b.tiny("int: 3", "int: 4") and not b.tiny("list: [1.0]", "list: [1.0, 1.0]")


NEW = OLD.replace("    if not xs: return 0\n", "")


def one(tmp_path, new, text, old=OLD, tests=TESTS, seconds=8):
    for side, src in (("old", old), ("new", new)): d = tmp_path / side; (d / "pkg").mkdir(parents=True); (d / "tests").mkdir(); (d / "pkg/__init__.py").write_text(""); (d / "pkg/calc.py").write_text(src); (d / "tests/test_calc.py").write_text(tests)
    o, n = tmp_path / "old", tmp_path / "new"; todo, _ = b.changes(o, n, ["pkg/calc.py"]); pair = b.Pair(o, n)
    try: return b.prove(pair, n, todo, b.read_claims(text)[0], seconds)
    finally: pair.close()


def test_a_right_claim_is_proven_with_its_own_example(tmp_path):
    r = one(tmp_path, NEW, '{"fileName": "pkg/calc.py", "startLine": 4, "comment": "`mean([])` now divides by zero."}')
    assert r["verdict"] == "proven" and r["hit"]["case"]["code"] == "result = mean([])" and r["hit"]["case"]["setup"] == "from pkg.calc import mean"


def test_values_in_a_claim_are_put_together(tmp_path):
    r = one(tmp_path, OLD.replace("k > 7", "k > 8"), '{"file": "pkg/calc.py", "line": 12, "comment": "For `b = Box(1)` and `k = 8` the result is wrong."}'); assert r["verdict"] == "proven" and "b._grow(k)" in r["hit"]["case"]["code"]


def test_a_wrong_claim_gets_no_proof(tmp_path):
    r = one(tmp_path, OLD.replace("for x in xs[skip:]: total += x", "total = sum(xs[skip:])"), "pkg/calc.py:5 mean([1, 2]) returns the wrong total"); assert r["verdict"] == "none" and r["same"] == [("result = mean([1, 2])", "float: 1.5")]


def test_a_changed_signature_counts(go):
    src = "class Zero:\n    def __new__(cls): return object.__new__(cls)\n    def __repr__(self): return 'zero'\n"
    assert go(src.replace("(cls)", "(cls, *a)", 1), src, "from pkg.calc import Zero\ndef test_z(): assert repr(Zero()) == 'zero'\n")["Zero.__new__"]["kind"] == "used to raise an error, now returns"


def test_rewrites_are_checked(tmp_path):
    slow = "def total(n):\n    out = 0\n    for i in range(n):\n        for _ in range(3000): out += 0\n        out += i\n    return out\n"; (d := tmp_path / "new" / "pkg").mkdir(parents=True); (tmp_path / "new/tests").mkdir(); (d / "__init__.py").write_text(""); (d / "calc.py").write_text(slow)
    (tmp_path / "new/tests/test_calc.py").write_text("from pkg.calc import total\ndef test_t():\n    assert total(4) == 6\n    assert total(9) == 36\n"); ch = {"file": "pkg/calc.py", "name": "total", "new": slow.rstrip(), "old": ""}
    good = b.rewritten(ch, "```python\ndef total(n):\n    return sum(range(n))\n```"); bad = b.rewritten(ch, "```python\ndef total(n):\n    return n * (n - 1) // 2\n```")
    assert b.improve(tmp_path / "new", ch, good, tmp_path, budget=6)["verdict"] == "faster" and b.improve(tmp_path / "new", ch, bad, tmp_path, budget=15)["verdict"] == "breaks"


def test_a_slowdown_is_measured(tmp_path):
    for side, k in (("old", 1), ("new", 20000000)): d = tmp_path / side; (d / "pkg").mkdir(parents=True); (d / "pkg/__init__.py").write_text(""); (d / "pkg/calc.py").write_text(f"def f(n):\n    for _ in range({k}): pass\n    return n\n")
    pair = b.Pair(tmp_path / "old", tmp_path / "new"); ch = b.changes(tmp_path / "old", tmp_path / "new", ["pkg/calc.py"])[0][0]; stats = {}
    try: assert b.hunt(pair, ch, [b.as_case("from pkg.calc import f\nf(1)")], 3, stats=stats) is None and stats["slower"]["new"] > 3 * stats["slower"]["old"]
    finally: pair.close()


@pytest.mark.parametrize("old, new, call, slow", [
    ("return sorted(set(xs))", "out = []\n    for x in xs:\n        if x not in out: out.append(x)\n    return sorted(out)", "f([3, 1, 2])", True),
    ("return ''.join(c for c in xs if c != ' ')", "while ' ' in xs: xs = xs.replace(' ', '', 1)\n    return xs", "f('a b c')", True),
    ("return sorted(set(xs))", "return sorted(dict.fromkeys(xs))", "f([3, 1, 2])", False)])
def test_slow_only_when_the_input_is_big(tmp_path, old, new, call, slow):
    for side, body in (("old", old), ("new", new)): d = tmp_path / side; (d / "pkg").mkdir(parents=True); (d / "pkg/__init__.py").write_text(""); (d / "pkg/calc.py").write_text(f"def f(xs):\n    {body}\n")
    pair = b.Pair(tmp_path / "old", tmp_path / "new"); ch = b.changes(tmp_path / "old", tmp_path / "new", ["pkg/calc.py"])[0][0]
    try: assert bool(b.slows(pair, ch, [b.as_case("from pkg.calc import f\n" + call)])) == slow
    finally: pair.close()


def test_the_clock_decides_what_is_slower(tmp_path):
    for side, body in (("old", "seen = set(ys)"), ("new", "seen = list(ys)")): d = tmp_path / side; (d / "pkg").mkdir(parents=True); (d / "pkg/__init__.py").write_text(""); (d / "pkg/calc.py").write_text(f"def f(xs, ys):\n    {body}\n    return sum(x in seen for x in xs)\n")
    pair = b.Pair(tmp_path / "old", tmp_path / "new"); todo = b.changes(tmp_path / "old", tmp_path / "new", ["pkg/calc.py"])[0]; say = "SLOWER\nWHY: a list is scanned\n```python\nfrom pkg.calc import f\nxs = list(range({}))\nf(xs, xs)\n```"; asked = []
    try:
        got = b.slower(pair, todo, tmp_path / "new", lambda p: asked.append(p) or say.format(3 if len(asked) == 1 else 15000)); assert got["new"] > 5 * got["old"] and "range(15000)" in got["case"]["setup"] and " ms before" in asked[1]
        assert b.slower(pair, todo, tmp_path / "new", lambda p: say.format(3)) is None
    finally: pair.close()


def test_a_package_missing_here_is_no_proof(tmp_path):
    for side in ("old", "new"): d = tmp_path / side; (d / "pkg").mkdir(parents=True); (d / "pkg/__init__.py").write_text(""); (d / "pkg/calc.py").write_text("def f(x): return x + 0\n")
    (tmp_path / "new/pkg/calc.py").write_text("import not_on_this_machine\ndef f(x): return x + 0 + 0\n"); pair = b.Pair(tmp_path / "old", tmp_path / "new"); todo = b.changes(tmp_path / "old", tmp_path / "new", ["pkg/calc.py"])[0]
    try:
        hit = b.hunt(pair, todo[0], [b.as_case("from pkg.calc import f\nf(1)")], 3); assert hit["odd"] and "not_on_this_machine" in hit["new"]
        seen = []; assert b.review(pair, todo, tmp_path / "new", lambda p: seen.append(p) or "OK\nWHY: the project lists it.", found=lambda: [(todo[0], hit)])["bug"] is False and len(seen) == 3 and "only be this machine" in seen[2]
        (tmp_path / "new/pkg/calc.py").write_text("import pkg.gone\ndef f(x): return x + 0 + 0\n")
    finally: pair.close()
    pair = b.Pair(tmp_path / "old", tmp_path / "new")
    try: assert not b.hunt(pair, todo[0], [b.as_case("from pkg.calc import f\nf(1)")], 3)["odd"]
    finally: pair.close()


def test_values_from_a_comment_go_into_calls_from_the_tests(tmp_path):
    src = "def _inner(xs): return abs(xs[0])\ndef outer(xs, k): return _inner(xs) + k\n"; tests = "from pkg.calc import outer\ndef test_o():\n    assert outer([4], 1) == 5\n"
    r = one(tmp_path, src.replace("abs(xs[0])", "xs[0]"), '{"file": "pkg/calc.py", "line": 1, "comment": "With `[-7, 2]` the sign is lost."}', src, tests)
    assert r["verdict"] == "likely" and r["hit"]["case"]["code"] == "result = outer([-7, 2], 1)"


def test_a_call_without_its_object_is_completed(tmp_path):
    r = one(tmp_path, OLD.replace("k > 7", "k > 8"), "pkg/calc.py:13 `grow(8)` forgets the extra one"); assert r["verdict"] == "likely" and r["hit"]["case"]["code"] == "result = Box(4).grow(8)"


def test_a_method_that_only_changes_its_object(go):
    src = "class Bag:\n    def __init__(self): self.n = 0\n    def put(self, k, end=None):\n        self.n += k if end is not None else 2 * k\n    @property\n    def total(self): return self.n\n"
    hit = go(src.replace("end is not None", "end"), src, "from pkg.calc import Bag\ndef test_b():\n    b = Bag()\n    b.put(5, end=3)\n    assert b.total == 5\n")["Bag.put"]
    assert hit["kind"] == "now gives a different result" and "put(" in hit["case"]["code"]


def test_what_a_method_leaves_behind(go, tmp_path):
    src = "class Bag:\n    def __init__(self): self.n = 0\n    def put(self, k, end=None):\n        self.n += k if end is not None else 2 * k\n"; use = "from pkg.calc import Bag\ndef test_b():\n    b = Bag()\n    b.put(5, end=3)\n"
    r = one(tmp_path / "a", src.replace("end is not None", "end"), "pkg/calc.py:4 `put(5, end=0)` ignores the end", src, use); assert r["verdict"] == "likely" and "put(5, end=0)\nresult = vars(it)" in r["hit"]["case"]["code"]
    assert go(src.replace("self.n", "self.count"), src, use, 4)["Bag.put"] is None


def test_command_with_a_reviewers_comments(tmp_path):
    r = tmp_path / "r"; (r / "tests").mkdir(parents=True); (r / "calc.py").write_text(OLD); (r / "other.py").write_text("x = 1\n"); (r / "tests/test_calc.py").write_text(TESTS.replace("pkg.calc", "calc"))
    for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]): subprocess.run(["git", "-C", str(r), *c], check=True)
    (r / "calc.py").write_text(NEW.replace("return self._grow(k)", "return self._grow(k) + 0"))
    said = "calc.py:4 `mean([])` now divides by zero\ncalc.py:13 `Box(4).grow(3)` returns the wrong size\nother.py:1 x should be 2\n"
    x = subprocess.run([sys.executable, str(Path(b.__file__)), str(r), "--seconds", "6", "--claims", "-"], input=said, capture_output=True, text=True); print(x.stdout, x.stderr)
    assert x.returncode == 1 and "PROVEN  calc.py:4" in x.stdout and "def test_mean_claim0" in x.stdout and "NO PROOF  calc.py:13" in x.stdout and "NOT CHECKED  other.py:1" in x.stdout


def test_which_class_a_method_comes_from_is_not_a_change(go):
    assert go(OLD.replace("    def _grow(self, k): return self.n + k if k > 7 else self.n\n    def grow", "    def grow").replace("class Box:", "class Base:\n    def _grow(self, k): return self.n + k if k > 7 else self.n\n\nclass Box(Base):"),
              tests=TESTS.replace("Box(4).grow(3) == 4", "[Box(4)._grow]"), seconds=5).get("Box._grow") is None


def test_only_new_lint_warnings_are_reported(tmp_path):
    for side, src in (("old", "import os\n"), ("new", "import os\ndef f(x=[]):\n    return y\n")): (tmp_path / side).mkdir(); (tmp_path / side / "a.py").write_text(src)
    assert [w.split()[:2] for w in b.lint(tmp_path / "old", tmp_path / "new", ["a.py"])] == [["a.py:2", "B006"], ["a.py:3", "F821"]]


def test_the_model_hears_what_its_scripts_did_and_tries_again(tmp_path):
    for side, src in (("old", OLD), ("new", OLD.replace("k > 7", "k > 8"))): d = tmp_path / side; (d / "pkg").mkdir(parents=True); (d / "pkg/__init__.py").write_text(""); (d / "pkg/calc.py").write_text(src)
    old, new = tmp_path / "old", tmp_path / "new"; ch = b.changes(old, new, ["pkg/calc.py"])[0][0]; pair = b.Pair(old, new); heard = []
    def ask(p): heard.append(p); return f"```python\nfrom pkg.calc import Box\nBox(4).grow({7 + len(heard) // 2})\n```"
    try: hit = b.dig(pair, ch, new, ask)
    finally: pair.close()
    assert (hit["old"], hit["new"]) == ("int: 12", "int: 4") and len(heard) == 2 and "in Box.grow" in heard[0] and "both gave int: 4" in heard[1]


@pytest.mark.parametrize("script, why", [("import pkg.calc as m\nm.mean = len\nm.mean([1])", "changes the library itself"), ("from pkg.calc import Box\nsetattr(Box, 'n', 3)\nBox(1).n", "changes the library itself"),
    ("from pkg.calc import mean\ntry:\n    r = mean(1)\nexcept TypeError:\n    r = 0\nr", "catches exceptions"), ("from pkg.calc import Box\nBox(1)._grow(8)", "uses a private name"), ("from pkg.calc import _hidden\n_hidden(1)", "uses a private name"),
    ("from pkg.calc import Box\nb = Box(1)\nb.n = 5\nb.grow(9)", None), ("from pkg.calc import Box\nclass Mine(Box):\n    def _own(self): return 1\nMine(1)._own()", None)])
def test_scripts_that_force_a_difference_are_noticed(script, why): assert b.unfair(b.cases_from(f"```python\n{script}\n```")[-1]) == why


def test_a_usage_limit_is_not_an_empty_answer(monkeypatch):
    class Said: stdout = '{"type": "step_start", "part": {}}\n{"type": "error", "error": {"type": "provider.free-limit", "status": 429, "retryAfterMs": 90000}}\n'
    monkeypatch.setattr(b.subprocess, "run", lambda *a, **k: Said)
    with pytest.raises(b.Limited) as e: b.ask("some/model", "hi")
    assert e.value.seconds == 90


def test_a_model_that_fails_says_so_after_a_second_try(monkeypatch):
    """An empty answer would count as "yes, that's a bug"."""
    bad = '{"type": "error", "error": {"type": "provider.no-route", "message": "Model unavailable: x/y"}}'; good = '{"type": "text", "part": {"text": "HURTS"}}'; left = []
    monkeypatch.setattr(b.subprocess, "run", lambda *a, **k: type("Said", (), {"stdout": left.pop(0)}))
    left[:] = [bad, bad]
    with pytest.raises(b.Unreachable, match="Model unavailable"): b.ask("x/y", "hi")
    left[:] = [bad, good]; assert b.ask("x/y", "hi") == "HURTS"


@pytest.mark.parametrize("file, packages, want", [("pkg/a.py", ["pkg"], (".", "pkg.a")), ("src/pkg/a.py", ["src/pkg"], ("src", "pkg.a")), ("lib/pkg/sub/a.py", ["lib/pkg", "lib/pkg/sub"], ("lib", "pkg.sub.a")), ("libs/one/pkg/a.py", ["libs/one/pkg"], ("libs/one", "pkg.a")),
    ("src/space/pkg/a.py", ["src/space/pkg"], ("src", "space.pkg.a")), ("pkg/hole/a.py", ["pkg"], (".", "pkg.hole.a")), ("pkg/__init__.py", ["pkg"], (".", "pkg")), ("a.py", [], (".", "a"))])
def test_where_code_is_imported_from(tmp_path, file, packages, want):
    for p in packages: (tmp_path / p).mkdir(parents=True, exist_ok=True); (tmp_path / p / "__init__.py").write_text("")
    assert b.home(tmp_path, file) == want


def test_a_package_deep_inside_a_big_repo(tmp_path):
    for side, src in (("old", "def f(x): return x + 1\n"), ("new", "def f(x): return x + 2\n")): d = tmp_path / side / "libs/one/pkg"; d.mkdir(parents=True); (d / "__init__.py").write_text(""); (d / "a.py").write_text(src)
    old, new = tmp_path / "old", tmp_path / "new"; ch = b.changes(old, new, ["libs/one/pkg/a.py"])[0][0]; pair = b.Pair(old, new)
    try: assert b.dig(pair, ch, new, lambda p: "```python\nfrom pkg.a import f\nf(1)\n```" if "`pkg.a`" in p else "")["new"] == "int: 3"
    finally: pair.close()





def test_names_a_model_forgot_are_filled_in(tmp_path):
    import train
    for side, n in (("old", 1), ("new", 2)):
        d = tmp_path / side / "pkg"; d.mkdir(parents=True); (d / "__init__.py").write_text(""); (d / "deep.py").write_text(f"def add(x): return x + {n}\n")
        t = tmp_path / side / "tests"; t.mkdir(); (t / "test_deep.py").write_text("from pkg.deep import add\nseven = 7\ndef test_it(): assert add(seven)\n")
    old, new = tmp_path / "old", tmp_path / "new"; ch = b.changes(old, new, ["pkg/deep.py"])[0][0]; pair = b.Pair(old, new)
    try: assert train.judge(pair, ch, "```python\nadd(seven)\n```\n```python\nadd(nowhere)\n```")[0] == ["win", "miss"]
    finally: pair.close()
    assert b.filled([{"setup": "", "code": "from other import add\nresult = add(1)", "pkg": ""}], new, ch)[0]["setup"] == ""


@pytest.mark.parametrize("body", ["if x and not os.fork(): time.sleep(60); os._exit(0)", "if x and not os.fork(): time.sleep(60); os._exit(0)\n    while x: pass", "if x: sys.stdin.readline()"])
def test_a_case_cant_freeze_the_runner(tmp_path, body):
    import time
    for side in "12": d = tmp_path / side / "pkg"; d.mkdir(parents=True); (d / "__init__.py").write_text(""); (d / "a.py").write_text(f"import os, sys, time\ndef f(x):\n    {body}\n    return {side}\n")
    ch = b.changes(tmp_path / "1", tmp_path / "2", ["pkg/a.py"])[0][0]; pair = b.Pair(tmp_path / "1", tmp_path / "2", jobs=1); pair.sides[0].wait = 20; t0 = time.time()
    try: pair.run(ch, [{"setup": "from pkg.a import f", "code": "result = f(1)", "pkg": ""}]); got = pair.run(ch, [{"setup": "from pkg.a import f", "code": "result = f(0)", "pkg": ""}])
    finally: pair.close()
    assert [s[0]["ok"] for s in got] == ["int: 1", "int: 2"] and time.time() - t0 < 20


def test_fingerprints_are_minor_and_real_hangs_are_not():
    assert b.stamps("<mul-35c617a9d54c, shape=(2, 1)>", "<mul-dcec0d11e961, shape=(2, 1)>") and b.stamps("FromGraph(08d2e73)", "FromGraph(ef166e4)") and b.odd({"ok": "A: x-1234567"}, {"ok": "A: x-12a4567"})
    assert not b.stamps("int: 1234567", "int: 7654321") and not b.stamps("str: 'a1'", "str: 'b2'") and not b.stamps("f(08d2e73, 1)", "f(ef166e4, 2)")
    assert not b.odd({"ok": "int: 1", "t": .01}, {"timeout": True}) and b.odd({"ok": "int: 1", "t": 1.5}, {"timeout": True})


def test_tests_with_rows_classes_and_fixtures_are_used(tmp_path):
    for side, cut in (("old", 50), ("new", 5)):
        d = tmp_path / side / "pkg"; d.mkdir(parents=True); (d / "__init__.py").write_text(""); (d / "deep.py").write_text(f"def cap(x): return min(x, {cut})\n"); t = tmp_path / side / "tests"; t.mkdir()
        (t / "test_deep.py").write_text("import pytest\nfrom pkg.deep import cap\n@pytest.fixture\ndef two(): return 2\n@pytest.mark.parametrize('a, b', [(1, 1), pytest.param(2, 2, id='x')])\ndef test_rows(a, b): assert cap(a) == b\nclass TestCap:\n    def setup_method(self): self.n = 3\n    @pytest.mark.parametrize('m', [1])\n    def test_in_class(self, two, m): assert cap(self.n * two * m) == 6\ndef test_needs_more(tmp_path): cap(1)\n")
    old, new = tmp_path / "old", tmp_path / "new"; ch = b.changes(old, new, ["pkg/deep.py"])[0][0]; pair = b.Pair(old, new); tests = b.whole_tests(new, ch)
    try:
        assert sorted(c["test"].split("::")[1] for c in tests) == ["test_in_class", "test_rows", "test_rows"]; got = pair.run(ch, tests)
        assert all("ok" in r for r in got[0]) and sum("error" in r for r in got[1]) == 1 and not b.check(pair, ch, new, 20)["odd"]
    finally: pair.close()


@pytest.mark.parametrize("code", ["from inspect import signature\nresult = signature(f).return_annotation", "result = f.__annotations__", "result = f.__doc__", "class X:\n    def __getattribute__(self, n): raise AttributeError(n)\nresult = f(X())"])
def test_reading_hints_or_faking_attributes_is_not_a_bug(code):
    assert b.unfair({"setup": "from m import f", "code": code}) and not b.unfair({"setup": "from m import f", "code": "result = f(3)"})


def test_calls_are_built_from_the_signature(tmp_path):
    (tmp_path / "pk").mkdir(); (tmp_path / "pk/__init__.py").write_text("")
    src = "class C:\n    def __init__(self, size=3): self.size = size\n    def g(self, items): return len(items) + self.size\n\ndef f(n: int, name: str = 'x'):\n    return n\n"; (tmp_path / "pk/m.py").write_text(src)
    f = b.made(tmp_path, {"name": "f", "file": "pk/m.py", "new": "def f(n: int, name: str = 'x'):\n    return n\n"})
    g = b.made(tmp_path, {"name": "C.g", "file": "pk/m.py", "new": "    def g(self, items): return len(items) + self.size\n"})
    assert f[0] == {"setup": "from pk.m import f", "code": "result = f(0)", "pkg": ""} and any("name='a'" in c["code"] for c in f)
    assert g[0]["code"] == "result = C().g([])" and all(c["setup"] == "from pk.m import C" for c in g)


def test_a_change_no_test_reaches_is_still_found(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    for d, body in ((old, "    return n * 2\n"), (new, "    return n * 2 if n < 5 else n\n")):
        (d / "pk").mkdir(parents=True); (d / "pk/__init__.py").write_text(""); (d / "pk/m.py").write_text("def double(n: int):\n" + body)
    ch = b.changes(old, new, ["pk/m.py"])[0][0]; pair = b.Pair(old, new, sandbox=False, jobs=1)
    try: hit = b.check(pair, ch, new, 20)
    finally: pair.close()
    assert hit and not hit.get("odd") and "double(" in hit["case"]["code"]


def test_lint_labels_slow_and_simpler_warnings(tmp_path):
    for side, body in (("old", "def f(xs):\n    out = []\n    for x in xs:\n        out.append(x * 2)\n    return out\n"), ("new", "def f(xs):\n    out = []\n    for x in xs:\n        out.append(x * 2)\n    if len(xs) == 0:\n        return []\n    return [y for y in list(out)]\n")):
        (tmp_path / side).mkdir(); (tmp_path / side / "a.py").write_text(body)
    got = b.lint(tmp_path / "old", tmp_path / "new", ["a.py"], sys.executable)
    assert got is not None and all("(" in w for w in got) and any("(simpler)" in w for w in got), got


def test_running_the_suite_finds_tests_that_reach_a_private_helper(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    for d, body in ((old, "    return n * 2\n"), (new, "    return n * 2 if n < 5 else n\n")):
        (d / "pk").mkdir(parents=True); (d / "pk/__init__.py").write_text(""); (d / "pk/m.py").write_text("def _scale(n):\n" + body + "\ndef area(w, h):\n    return _scale(w) * h\n")
        (d / "tests").mkdir(); (d / "tests/conftest.py").write_text("import pytest\n\n@pytest.fixture\ndef size():\n    return 7\n")
        (d / "tests/test_api.py").write_text("from pk.m import area\n\ndef test_area(size):\n    assert area(size, 3) > 0\n\ndef test_other():\n    assert 1 + 1 == 2\n")
    ch = b.changes(old, new, ["pk/m.py"])[0][0]
    assert b.covering(ch, new) == ["tests/test_api.py::test_area"]
    pair = b.Pair(old, new, jobs=1); stats = {}
    try: hit = b.check(pair, ch, new, 30, stats=stats, cover=True)
    finally: pair.close()
    assert stats["covered"] == 1 and hit["case"]["test"] == "tests/test_api.py::test_area" and hit["old"].endswith("14") and hit["new"].endswith("7"), (stats, hit)


@pytest.mark.parametrize("old, new, minor", [(["1"], [], True), (["(<function f.<locals>.a at 0x>, <function f.<locals>.b at 0x>)"], ["(<function f.<locals>.a at 0x>)"], True), (["1"], ["2"], False)])
def test_calls_and_helper_functions_are_inside_business(monkeypatch, old, new, minor):
    logs = [__import__("json").dumps({"t.py::t": {"calls": c, "outcome": "passed"}}) for c in (old, old, new, new)]
    monkeypatch.setattr(b, "under_pytest", lambda *a: logs.pop(0))
    pair = type("P", (), {"trees": ("o", "n"), "how": (sys.executable, True)})
    assert b.replayed(pair, {"name": "f", "old": "x", "new": "y"}, ["t.py::t"])["odd"] is minor


def changed(tmp_path, was, now):
    for side, src in (("old", was), ("new", now)): (tmp_path / side / "pkg").mkdir(parents=True); (tmp_path / side / "pkg/__init__.py").write_text(""); (tmp_path / side / "pkg/calc.py").write_text(src)
    old, new = tmp_path / "old", tmp_path / "new"; return b.Pair(old, new), b.changes(old, new, ["pkg/calc.py"])[0], new


BUG, FINE = "BUG\nWHY: mean([]) crashes now\n```python\nfrom pkg.calc import mean\nmean([])\n```", "OK\nWHY: same thing, written shorter\n```python\nfrom pkg.calc import mean\nmean([1, 2])\n```"
MEAN = "def mean(x):\n    if not x: return 0\n    return sum(x) / len(x)\n"


def says(*replies, look="HURTS\nWHY: people pass empty lists", fix="People pass empty lists.\nFIX: 90"):
    """A model that gives these reviews in turn, the last one again and again, and always the same second look. `asked` and `looked` keep the prompts."""
    def ask(p):
        if "DELIBERATE" in p: ask.looked.append(p); return look
        if "FIX: and a number" in p: return fix
        ask.asked.append(p); return replies[min(len(ask.asked), len(replies)) - 1]
    ask.asked, ask.looked = [], []; return ask


def test_the_reviewer_backs_up_a_bug_with_a_run(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); ask = says(BUG)
    r = b.review(pair, todo, new, ask); pair.close()
    assert r["bug"] and r["proof"][1]["old"] == "int: 0" and "ZeroDivisionError" in r["proof"][1]["new"] and "mean([])" in r["why"] and r["rounds"] == 1 and len(ask.looked) == 1 and "ZeroDivisionError" in ask.looked[0]


def test_the_reviewer_sees_its_scripts_fail_and_can_change_its_mind(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    if len(x) == 0: return 0\n    return sum(x) / len(x)\n"); ask = says(BUG, BUG, FINE)
    r = b.review(pair, todo, new, ask); pair.close()
    assert not r["bug"] and r["proof"] is None and "both gave int: 0" in ask.asked[2] and not ask.looked


def test_a_claim_gets_its_own_scripts_before_it_can_fall(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); missed = "BUG\nWHY: mean([]) crashes now\n```python\nfrom pkg.calc import mean\nmean([1])\n```"
    ask = says(missed, missed, missed, "```python\nfrom pkg.calc import mean\nmean([])\n```"); r = b.review(pair, todo, new, ask); pair.close()
    assert r["bug"] and "ZeroDivisionError" in r["proof"][1]["new"] and "exactly this" in ask.asked[3] and "mean([]) crashes now" in ask.asked[3] and "ZeroDivisionError" in ask.looked[0]


def test_two_reviewers_who_see_nothing_are_enough(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    if len(x) == 0: return 0\n    return sum(x) / len(x)\n"); ask = says(FINE)
    r = b.review(pair, todo, new, ask); pair.close(); assert not r["bug"] and len(ask.asked) == 2


GONE = "BUG\nWHY: average is gone, so importing it fails\n```python\nimport pkg.calc\npkg.calc.average([1])\n```"


@pytest.mark.parametrize("now, reply, look, bug", [
    ("def _average(x): return sum(x) / len(x)\n", GONE, "DELIBERATE\nWHY: renamed\nQUOTE: `average` is gone from pkg/calc.py, it's called `_average` now", False),
    ("def _average(x): return sum(x) / len(x)\n", GONE, "DELIBERATE\nWHY: renamed\nQUOTE: Removed the public average function.", True),                    # nothing in the change says that
    ("def _average(x): return sum(x) / len(x)\n", GONE, "I am not sure about this one.", True), ("def _average(x): return sum(x) / len(x)\n", GONE, "", True),
    ("def average(x): return sum(x) / len(x)  # empty lists raise now\n", "BUG\nWHY: average([]) crashes\n```python\nfrom pkg.calc import average\naverage([])\n```", "DELIBERATE\nWHY: the comment says so\nQUOTE: # empty lists raise now", True),
    ("def average(x): return sum(x) / len(x) if x else None  # nothing in, nothing out\n", "BUG\nWHY: average([]) is None\n```python\nfrom pkg.calc import average\naverage([])\n```", "DELIBERATE\nWHY: the comment says so\nQUOTE: # nothing in, nothing out", False),
    ("def average(x): return sum(x) / len(x) if x else -1\n", "BUG\nWHY: average([]) is -1\n```python\nfrom pkg.calc import average\naverage([])\n```", "SENSELESS\nWHY: nobody averages nothing", False)])
def test_the_second_look_needs_a_reason_from_the_change(tmp_path, now, reply, look, bug):
    pair, todo, new = changed(tmp_path, "def average(x): return sum(x) / len(x) if x else 0\n", now); r = b.review(pair, todo, new, says(reply, look=look)); pair.close()
    assert r["bug"] is bug and (bug or r["meant"][0]["proof"][1]["new"] and r["meant"][0]["claim"])                       # what isn't called a bug is still there, with its script


@pytest.mark.parametrize("released, verdict", [("def mean(x):\n    return sum(x) / len(x)\n", "RELEASED"), (MEAN, None), ("def median(x): return x\n", None)])
def test_going_back_to_the_last_release_breaks_nobody(tmp_path, released, verdict):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); r3 = tmp_path / "release"; (r3 / "pkg").mkdir(parents=True); (r3 / "pkg/__init__.py").write_text(""); (r3 / "pkg/calc.py").write_text(released); ask = says(BUG, FINE)
    r = b.review(pair, todo, new, ask, release=("v1.2", r3)); pair.close()
    assert r["bug"] is (verdict is None) and [m["verdict"] for m in r["meant"]] == ([verdict] if verdict else []) and len(ask.looked) == (0 if verdict else 1)
    assert not ask.looked or ("doesn't have what this script uses" in ask.looked[0]) is ("median" in released)


def test_the_authors_message_is_a_claim_to_check(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); look = "DELIBERATE\nWHY: the message says so\nQUOTE: mean() raises on empty lists now"
    r = b.review(pair, todo, new, says(BUG, FINE, look=look), message="mean() raises on empty lists now"); ask = says(BUG, look=look); s = b.review(pair, todo, new, ask, message="drop a check that's always true"); pair.close()
    assert not r["bug"] and r["meant"][0]["verdict"] == "DELIBERATE" and s["bug"] and "drop a check that's always true" in ask.looked[0]      # a quote the message doesn't have excuses nothing


def test_the_message_and_the_last_release_come_from_git(tmp_path):
    import os, subprocess
    def g(*a, day=1): return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True, env={**os.environ, "GIT_COMMITTER_DATE": f"2026-01-{day:02}T00:00:00Z"}).stdout.strip()
    def commit(day, text): g("commit", "-q", "--allow-empty", "-m", text, day=day); return g("rev-parse", "HEAD")
    g("init", "-q"); a = commit(1, "start"); assert b.last_release(tmp_path, a) is None
    g("tag", "v1.9.0"); commit(2, "more"); g("tag", "-a", "v1.10.0", "-m", "x", day=2); commit(3, "beta"); g("tag", "v2.0.0rc1"); g("tag", "nightly"); c = commit(4, "work"); d = commit(6, "drop a check\n\nIt's never true.\n\nSigned-off-by: T <t@t>"); g("tag", "v2.0.0")
    assert b.last_release(tmp_path, c) == "v1.10.0" and b.last_release(tmp_path, d) == "v2.0.0" and b.said_by_author(tmp_path, c, d) == "drop a check\n\nIt's never true." and b.said_by_author(tmp_path, c, None) == ""


def test_a_helper_that_went_away_is_no_excuse_for_a_wrong_result(tmp_path):
    pair, todo, new = changed(tmp_path, "def _safe(x): return x or [0]\ndef mean(x): return sum(x) / len(_safe(x))\n", "def mean(x): return sum(x) / len(x)\n")
    r = b.review(pair, todo, new, says(BUG, look="DELIBERATE\nWHY: the helper is gone\nQUOTE: `_safe` is gone from pkg/calc.py")); pair.close(); assert r["bug"]


def test_who_still_uses_a_name_that_went_away(tmp_path):
    pair, _, new = changed(tmp_path, "LIMIT = 1\ndef mean(x): return x\ndef total(x): return x\n", "def _mean(x): return x\n"); pair.close(); (new / "app.py").write_text("from pkg.calc import total\n")
    said = "\n".join(b.gone(tmp_path / "old", new, ["pkg/calc.py"])); assert "`mean` is gone from pkg/calc.py, it's called `_mean` now" in said and "`total` is gone from pkg/calc.py. Still named in 1 places: app.py:1" in said and "`LIMIT` is gone" in said


def test_what_the_change_wrote_down(tmp_path):
    for side, news, test in (("old", "1.0\n- first\n", "def test_a(): assert f(1) == 1\n"), ("new", "1.1\n- f returns None for 0\n1.0\n- first\n", "def test_a(): assert f(0) is None\n")):
        (tmp_path / side / "tests").mkdir(parents=True); (tmp_path / side / "CHANGES.md").write_text(news); (tmp_path / side / "tests/test_a.py").write_text(test); (tmp_path / side / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.10"\ndependencies = ["numpy>=2"]\n')
    said = "\n".join(b.written(tmp_path / "old", tmp_path / "new")); assert "- f returns None for 0" in said and "assert f(0) is None" in said and "- first" not in said and "f(1) == 1" not in said
    assert b.supports(tmp_path / "new") == ["The project needs Python >=3.10.", "It declares these dependencies: numpy>=2."]


def test_the_reviewer_sees_what_changed_outside_functions(tmp_path):
    pair, todo, new = changed(tmp_path, "LIMIT = 10\n\n\n" + MEAN, "LIMIT = 1\n\n\ndef mean(x):\n    return sum(x) / len(x)\n"); asked = []
    b.review(pair, todo, new, lambda p: asked.append(p) or FINE); assert "-LIMIT = 10\n+LIMIT = 1\n" in asked[0]
    asked.clear(); r = b.review(pair, [], new, lambda p: asked.append(p) or BUG, also=[todo[0]["file"]]); pair.close(); assert r["bug"] and not r["proof"] and "+LIMIT = 1\n" in asked[0]


def test_a_likely_bug_is_kept_when_nothing_can_show_it(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    if len(x) == 0: return 0\n    return sum(x) / len(x)\n")
    r = b.review(pair, todo, new, says("BUG\nWHY: only on Python 3.9, where x is None")); assert r["bug"] and not r["proof"] and r["rounds"] == 2
    assert b.review(pair, todo, new, lambda p: "") is None; pair.close()


def test_a_dead_runner_costs_one_batch_and_not_the_review(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); case = b.as_case("from pkg.calc import mean\nmean([2])"); pair.sides[1].p.kill()
    with pytest.raises(b.Stuck): pair.run(todo[0], [case])
    assert pair.run(todo[0], [case])[1][0]["ok"] == "float: 2.0"
    pair.sides[0].p.kill(); r = b.review(pair, todo, new, says(BUG)); pair.close(); assert r["bug"] and r["proof"]


def fake_agy(tmp_path, monkeypatch, *steps, status="SUCCESS", response="BUG", also=""):
    monkeypatch.setenv("PATH", f"{tmp_path}:{b.os.environ['PATH']}"); monkeypatch.setattr(b, "SPARE", {}); fake = tmp_path / "agy"
    fake.write_text("#!/bin/sh\nread q\ncat <<'X'\n" + "\n".join([*(json.dumps({"event": "step_update", "step_update": {"step_type": x}}) for x in steps), also, json.dumps({"event": "result", "result": {"status": status, "response": response}})]) + "\nX\n"); fake.chmod(0o755)


def test_an_answer_that_used_a_tool_is_thrown_away(tmp_path, monkeypatch):
    fake_agy(tmp_path, monkeypatch, "user_input", "agent_response"); assert b.ask("agy/x", "hi" * 200000) == "BUG"      # and a long prompt fits
    fake_agy(tmp_path, monkeypatch, "user_input", "web_search", "agent_response", response="HTTP 429 means rate limit"); assert b.ask("agy/x", "hi") == ""


def test_a_model_that_cant_answer_says_why(tmp_path, monkeypatch):
    fake_agy(tmp_path, monkeypatch, status="ERROR", response="", also="quota exhausted. Resets in 1h2m3s")
    with pytest.raises(b.Limited) as e: b.ask("agy/x", "hi")
    assert e.value.seconds == 3753
    with pytest.raises(b.Unreachable): b.ask("http://127.0.0.1:9", "hi")


@pytest.mark.parametrize("agy, said", [("echo '[1, 2'; echo 7", "the model gave no answer that could be used"), ("exit 1", "the model gave no answer that could be used"), ("echo 'quota exhausted'; exit 1", "Going on without the model: the model's usage limit is reached"), (None, "Going on without the model: agy/x can't be reached")])
def test_a_broken_model_still_leaves_an_honest_report(tmp_path, agy, said):
    repo, bin_ = tmp_path / "repo", tmp_path / "bin"; repo.mkdir(); bin_.mkdir(); [(bin_ / t).symlink_to(b.shutil.which(t)) for t in ("git", "bwrap", "tar", "cat", "sh")]
    if agy: (bin_ / "agy").write_text(f"#!/bin/sh\n{agy}\n"); (bin_ / "agy").chmod(0o755)
    def g(*a): subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@a", *a], cwd=repo, check=True, capture_output=True)
    (repo / "shop.py").write_text("def average(prices):\n    return sum(prices) / len(prices) if prices else 0\n"); (repo / "test_shop.py").write_text("from shop import average\n\n\ndef test_average(): assert average([2, 4]) == 3\n"); (repo / "template.py").write_text("average({{ broken }}\n")
    g("init", "-q"); g("add", "-A"); g("commit", "-qm", "a"); (repo / "shop.py").write_text("def average(prices):\n    return sum(prices) / len(prices)\n")
    r = subprocess.run([sys.executable, b.__file__, str(repo), "--seconds", "5", "--model", "agy/x", "--python", sys.executable], capture_output=True, text=True, env={**b.os.environ, "PATH": str(bin_)})
    assert r.returncode == 1 and "Traceback" not in r.stderr and said in r.stdout and "average now crashes" in r.stdout and "Not reviewed, only searched" in r.stdout, r.stdout + r.stderr


def test_the_whole_command(tmp_path):
    """Everything main() does, the way someone would run it."""
    def g(*a): subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@a", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "shop.py").write_text("def average(prices):\n    return sum(prices) / len(prices) if prices else 0\n"); (tmp_path / "test_shop.py").write_text("from shop import average\n\n\ndef test_average(): assert average([2, 4]) == 3\n")
    g("init", "-q"); g("add", "-A"); g("commit", "-qm", "a"); (tmp_path / "shop.py").write_text("import os\n\n\ndef average(prices):\n    return sum(prices) / len(prices)\n")
    r = subprocess.run([sys.executable, b.__file__, str(tmp_path), "--seconds", "10", "--python", sys.executable], capture_output=True, text=True)
    assert r.returncode == 1 and not r.stderr and "average now crashes" in r.stdout and ("F401 (unused)" in r.stdout or "Ruff isn't installed" in r.stdout), r.stdout + r.stderr


def test_an_exam_hides_the_fixs_tests_and_stops_when_the_quota_is_gone(tmp_path, monkeypatch, capsys):
    import wild
    repo = tmp_path / "work/shop"; (repo / "tests").mkdir(parents=True); monkeypatch.setattr(wild, "WORK", tmp_path / "work"); g = lambda *a: subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@a", *a], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    def commit(src, test): (repo / "shop.py").write_text(src); (repo / "tests/test_shop.py").write_text(test); g("add", "-A"); g("commit", "-qm", "x"); return g("rev-parse", "HEAD")
    g("init", "-q"); was = commit(MEAN.replace("if not x: return 0", "pass"), "def test_a(): pass\n"); fix = commit(MEAN, "from shop import mean\ndef test_a(): assert mean([]) == 0\n")
    case = {"repo": "me/shop", "kind": "fix", "sha": fix, "parent": was, "title": "fix empty", "date": "2026-12-01", "files": ["shop.py"]}; old, new = wild.copies(case, wild.WORK)
    assert (old / "shop.py").read_text() == MEAN and (old / "tests/test_shop.py").read_text() == (new / "tests/test_shop.py").read_text() == "def test_a(): pass\n"
    def ask(model, prompt): raise b.Limited(5000)
    monkeypatch.setattr(b, "ask", ask); (tmp_path / "w.json").write_text(json.dumps([{"repo": "me/shop", "cases": [case]}]))
    wild.review(tmp_path / "w.json", tmp_path / "out.json", sys.executable, "agy/x", "2"); assert not (tmp_path / "out.json").exists() and "quota is gone: 0 cases done" in capsys.readouterr().out


def test_a_real_difference_that_hardly_anybody_runs_into_is_shown_but_no_bug(tmp_path):
    def look(*said): left = list(said); return b.second_look("- a\n+ b", "", "a helper's repr changed", None, [], lambda p: left.pop() if "FIX: and a number" in p else "HURTS\nWHY: it differs")[:2]
    assert look(*["It's internal.\nFIX: 10"] * 4, "Someone prints it.\nFIX: 95") == ("RARE", "It's internal.")                   # one reviewer who is alarmed doesn't decide
    assert look(*["Everyone prints it.\nFIX: 80"] * 4, "It's internal.\nFIX: 5") == ("HURTS", "Everyone prints it.")
    assert look(*["I can't say"] * 5)[0] == "HURTS"
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); r = b.review(pair, todo, new, says(BUG, FINE, fix="Nobody does.\nFIX: 5")); pair.close()
    assert not r["bug"] and r["meant"][0]["verdict"] == "RARE" and r["meant"][0]["proof"]


def test_it_says_which_names_the_docs_never_mention(tmp_path):
    (tmp_path / "README.md").write_text("Use `render` to render.\n" * 1000); proof = {"kind": "now gives a different result", "old": "1", "new": "2", "case": {"setup": "", "code": "render('cached_hint'); _cached_box()"}}
    assert b.unsaid(tmp_path, proof, "+ def _cached_box(): render() # cached_hint") == ["_cached_box"]
    asked = []; b.second_look("+ def _cached_box(): render()", "", "x", proof, [], lambda p: asked.append(p) or "HURTS", root=tmp_path); assert "never mention `_cached_box`" in asked[1]
    (tmp_path / "small").mkdir(); (tmp_path / "small/README.md").write_text("hi"); assert b.unsaid(tmp_path / "small", proof, "+ def _cached_box(): render()") == []


def test_code_alone_doesnt_show_that_a_change_was_meant():
    said = lambda line: b.second_look(f"-    return self.old\n+{line}", "", "it returns another object now", None, [], lambda p: f"DELIBERATE\nWHY: it does so\nQUOTE: {line}")[0]
    assert said("    return SelfDrop.new(self) if key == SELF_INDEX") == "HURTS"
    assert said("    # a new object for every lookup, on purpose") == "DELIBERATE"
    assert said('    raise ValueError("an empty name is no longer allowed")') == "DELIBERATE"
    assert said("    Lookups now give a new object every time") == "DELIBERATE"


def test_one_ok_doesnt_drop_what_two_reviewers_found(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); claim = "BUG\nWHY: mean() fails when there is nothing to add up"; shows = "```python\nfrom pkg.calc import mean\nmean([])\n```"
    ask = says(claim, claim, FINE, shows); r = b.review(pair, todo, new, ask); assert r["bug"] and "ZeroDivisionError" in r["proof"][1]["new"]
    ask = says(claim, FINE, FINE, shows); r = b.review(pair, todo, new, ask); pair.close(); assert not r["bug"] and len(ask.asked) == 3      # only one said it, and nobody else sees it


def test_a_script_that_never_started_gets_another_try(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, "def mean(x):\n    return sum(x) / len(x)\n"); claim = "BUG\nWHY: mean() fails when there is nothing to add up"
    ask = says(claim, claim, claim, "```python\nfrom pkg.calc import meen\nmeen([])\n```", "```python\nfrom pkg.calc import mean\nmean([])\n```"); r = b.review(pair, todo, new, ask); pair.close()
    assert r["bug"] and r["proof"] and "cannot import name 'meen'" in ask.asked[4]


def test_scripts_live_in_a_real_module(tmp_path):
    pair, todo, new = changed(tmp_path, MEAN, MEAN.replace("0", "1", 1))
    code = "import inspect, sys\ndef f(): return 7\nresult = (sys.modules[f.__module__].f(), 'return 7' in inspect.getsource(sys.modules[f.__module__]), inspect.getsource(f))"
    a, _ = pair.run(todo[0], [{"setup": "", "code": code, "pkg": ""}], 6); pair.close()
    assert a[0]["ok"] == "tuple: (7, True, 'def f(): return 7\\n')"


def test_a_wrong_quote_gets_one_more_chance():
    def look(*replies): left = list(replies); return b.second_look("- a\n+ b", "The author's message:\nlists may be empty now", "empty lists pass", None, [], lambda p: left.pop(0))[0], len(left)
    right, wrong = "DELIBERATE\nWHY: it says so\nQUOTE: lists may be empty now", "DELIBERATE\nWHY: it says so\nQUOTE: The author wants it."
    assert look(wrong, right) == ("DELIBERATE", 0) and look(wrong, wrong) == ("HURTS", 0) and look(right, wrong) == ("DELIBERATE", 1)


def test_the_second_look_hears_that_an_error_is_old():
    asked = []; tell = lambda why, told: (asked.clear(), b.second_look("- a\n+ b", "", why, None, [told], lambda p: asked.append(p) or "SENSELESS"), "FrozenError came up before" in asked[0])[-1]
    old = "```ruby\nx\n```\nThis gave FrozenError: can't modify both times."
    assert tell("a frozen hash raises `FrozenError` now", old) and not tell("a frozen hash raises `KeyError` now", old) and not tell("a frozen hash raises `FrozenError` now", "```ruby\nx\n```\nThis gave 1 both times.")


def test_it_knows_when_a_claim_is_about_unreleased_code(tmp_path):
    for d, text in (("old", "def allowed_origins(): pass\ndef check(): pass\n"), ("rel", "def check(): pass\n")): (tmp_path / d).mkdir(); (tmp_path / d / "web.py").write_text(text)
    is_new = lambda why, rel="rel": b.unreleased(why, tmp_path / "old", tmp_path / rel, [{"file": "web.py"}])
    assert is_new("`allowed_origins` with capitals is refused") and not is_new("`check()` is refused") and not is_new("allowed_origins is refused") and not is_new("`allowed_origins` is refused", "nowhere")
