"""Asta gets better at a project the more it's used on it, and never by hiding something."""
import subprocess, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import asta, memory

SAFE, BARE = "def mean(x):\n    if not x: return 0\n    return sum(x) / len(x)\n", "def mean(x):\n    return sum(x) / len(x)\n"
CASE = {"setup": "from pkg.calc import mean", "code": "result = mean([])", "imports": ""}
HIT = {"kind": "now crashes", "case": CASE, "old": "int: 0", "new": "ZeroDivisionError: division by zero", "odd": False}
CH = {"file": "pkg/calc.py", "name": "mean"}


@pytest.fixture
def project(tmp_path):
    def g(*a): return subprocess.run(["git", "-C", str(tmp_path / "repo"), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout
    (tmp_path / "repo/pkg").mkdir(parents=True); g("init", "-q"); (tmp_path / "repo/pkg/__init__.py").write_text(""); (tmp_path / "repo/pkg/calc.py").write_text(SAFE); g("add", "-A"); g("commit", "-qm", tmp_path.as_posix())
    m = memory.Memory(tmp_path / "repo", asta.git)
    def pair(a, b):
        for side, src in (("old", a), ("new", b)): (tmp_path / side / "pkg").mkdir(parents=True, exist_ok=True); (tmp_path / side / "pkg/__init__.py").write_text(""); (tmp_path / side / "pkg/calc.py").write_text(src)
        return asta.Pair(tmp_path / "old", tmp_path / "new")
    return tmp_path, m, pair


def test_an_old_proof_runs_first_when_the_same_function_breaks_again(project):
    d, m, pair = project; assert m.keep(CH, HIT) == 1 == m.keep(CH, HIT) and len(m.rows) == 1
    p = pair(SAFE, "def mean(x):\n    total = sum(x)\n    return total / len(x)\n"); again = memory.Memory(d / "repo", asta.git).again(p, CH); p.close()          # read back from disk
    assert again["seen"] == 1 and "ZeroDivisionError" in again["new"] and again["kind"] == "now crashes"
    p = pair(SAFE, SAFE + "# same\n"); assert m.again(p, CH) is None and m.again(p, {**CH, "name": "median"}) is None; p.close()


def test_a_difference_that_was_put_back_was_a_bug(project):
    d, m, pair = project; m.keep(CH, HIT); p = pair(SAFE, BARE); assert m.put_back(p) == []; p.close()                       # still there, so nobody took it back
    p = pair(BARE, BARE); assert m.put_back(p) == []; p.close()                                                              # it stayed, which says nothing
    p = pair(SAFE, SAFE); assert [r["verdict"] for r in m.put_back(p)] == ["bug"] and m.put_back(p) == []; p.close()


def test_what_the_author_said_is_evidence_for_the_next_review(project):
    d, m, pair = project; m.keep(CH, HIT, "mean([]) crashes"); assert m.said([{**CH, "old": SAFE, "new": BARE}]) == [] and m.settle(7, "meant", "x") is None
    m.settle(1, "meant", "callers have to check for empty lists themselves"); todo = asta.changes(d / "old", d / "new", ["pkg/calc.py"])[0] if (p := pair(SAFE, BARE)) else None; looked = []
    def ask(q):
        if "DELIBERATE" not in q: return "BUG\nWHY: mean([]) crashes\n```python\nfrom pkg.calc import mean\nmean([])\n```" if not looked else "OK\nWHY: fine"
        looked.append(q); return "DELIBERATE\nWHY: the author has a rule for it\nQUOTE: callers have to check for empty lists themselves"
    r = asta.review(p, todo, d / "new", ask, past=m.said(todo)); p.close()
    assert not r["bug"] and r["meant"][0]["proof"] and "that was meant. callers have to check" in looked[0]                   # not a bug any more, but still shown with its script
    assert m.said([{"file": "other.py", "name": "parse", "old": "def parse(t): return t", "new": "def parse(t): return t.strip()"}]) == []      # nothing to do with it


def test_the_command_learns(project, monkeypatch, capsys):
    d, _, _ = project; repo = d / "repo"
    def run(*a):
        monkeypatch.setattr(sys, "argv", ["asta", str(repo), "--seconds", "4", *a])
        with pytest.raises(SystemExit) as e: asta.main()
        return e.value.code, capsys.readouterr().out
    (repo / "pkg/calc.py").write_text(BARE); code, out = run(); assert code == 1 and "(#1. If that was meant" in out
    assert "the same script showed something here before" in run()[1]; assert run("--meant", "1", "on purpose") == (0, "Noted: mean now crashes, that was meant.\n") and run("--bug", "5")[0] == "there's no finding with that number"
