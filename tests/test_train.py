import json
import ast, sys
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import asta as b, train as t

SRC = '''def price(n, vip=False):
    """Total."""
    if n <= 0:
        return 0
    é = "é"; total = n * 5 if n < 10 else n * 4
    return total
'''


def test_every_planted_bug_still_parses():
    kinds = {x[0] for x in t.bugs(ast.parse(SRC).body[0])}
    assert {"missing check", "wrong comparison", "off by one", "wrong operator"} <= kinds
    for x in t.bugs(ast.parse(SRC).body[0]): assert ast.parse(t.put(SRC, x)) and t.put(SRC, x) != SRC


def test_only_a_script_that_shows_the_bug_wins(tmp_path):
    for side, src in (("old", SRC), ("new", SRC.replace("n < 10", "n <= 10"))): (tmp_path / side).mkdir(); (tmp_path / side / "shop.py").write_text(src)
    old, new = tmp_path / "old", tmp_path / "new"; ch = b.changes(old, new, ["shop.py"])[0][0]; pair = b.Pair(old, new)
    say = lambda *s: "\n".join(f"```python\nfrom shop import price\n{x}\n```" for x in s)
    notes = []
    try: assert t.judge(pair, ch, say("price(10)", "price(3)", "price(-1)", "nope(1)", "import random\nrandom.random()"), notes)[0] == ["win", "touched", "miss", "miss", "miss"]
    finally: pair.close()
    assert len(notes) == 4 and "price(3)" in notes[0] and "both gave" in notes[0] and "never ran the changed lines" in notes[1]
    assert "Work out why not" in t.again({"prompt": "p"}, notes) and "Work out" not in t.again({"prompt": "p"}, [])


def test_the_teacher_is_never_asked_about_real_cases_and_can_resume(tmp_path, monkeypatch):
    asked = []
    class Said: stdout = '{"type": "step_start", "part": {}}\n{"type": "text", "part": {"text": "```python\\n1\\n```"}}\n'
    monkeypatch.setattr(t.subprocess, "run", lambda cmd, **k: asked.append(cmd[-1]) or Said)
    (tmp_path / "t.json").write_text(t.json.dumps([{"id": s, "set": s, "prompt": s} for s in ("train", "held", "real fix", "real refactor")]))
    assert t.teach(tmp_path / "t.json", tmp_path / "o.json") and t.teach(tmp_path / "t.json", tmp_path / "o.json")
    (tmp_path / "s.json").write_text(t.json.dumps([{"id": "train", "tries": [{"scripts": ["win"]}] * 2}, {"id": "held", "tries": [{"scripts": ["miss"]}]}]))
    (n := len(asked), t.teach(tmp_path / "t.json", tmp_path / "o2.json", tmp_path / "s.json")); assert asked[n:] == [asked[n]] and asked.pop().startswith("held")
    assert sorted(a.split()[0] for a in asked) == ["held", "train"] and t.json.loads((tmp_path / "o.json").read_text())["replies"]["train"] == ["```python\n1\n```"]


def test_it_only_learns_from_scripts_that_won():
    say = lambda *s: "\n".join(f"```python\n{x}\n```" for x in s); todo = [{"id": i, "set": s, "prompt": i} for i, s in (("a", "train"), ("b", "train"), ("c", "held"))]
    said = [{"model": "student", "replies": {"a": [say("lose1", "near1"), say("good1")], "b": [say("lose2")], "c": [say("held1")]}}, {"model": "teacher", "replies": {"a": [say("good2", "lose3")]}}]
    marks = [("student", "a", [["miss", "touched"], ["win"]]), ("student", "b", [["touched"]]), ("student", "c", [["win"]]), ("teacher", "a", [["win", "miss"]])]
    rows = t.pairs(todo, said, [{"model": m, "id": i, "tries": [{"scripts": s} for s in x]} for m, i, x in marks], t.random.Random(0))
    assert [r["prompt"][0]["content"] for r in rows] == ["a" + b.RULES] and sorted(x.strip() for x in t.blocks(rows[0]["completion"][0]["content"])) == ["good1", "good2", "near1"]


def test_the_reward_prefers_answers_that_show_the_bug():
    assert t.worth(["win"]) > t.worth(["touched"] * 6) > t.worth(["miss"] * 6) == 0 and t.worth(["win"] * 6) == 2 > t.worth(["win"] * 3) and t.worth(["win"] * 9) == 2
    e = t.edge([0, 0, 2, 0]); assert e[2] > 0 > e[0] and abs(sum(e)) < 1e-9 and t.edge([1, 1, 1]) == [0, 0, 0]


def test_an_agents_verdict_is_read_from_its_last_message():
    import versus as v
    assert v.verdict("I'll look.\nOK so far\n**BUG**\nIt drops `x`.\n```python\nf(1)\n```") == ("BUG", "**\nIt drops `x`.", ["f(1)\n"]) and v.verdict("OK\nSame thing.") == ("OK", "Same thing.", []) and v.verdict("hm")[0] is None


@pytest.mark.parametrize("mode", ["sample", "compare", "learn", "rl", "loop"])
def test_gpu_jobs_do_nothing_when_a_helper_process_loads_them(tmp_path, mode):
    import runpy
    t.build(mode, "1", tmp_path); runpy.run_path(str(tmp_path / "run.py"), run_name="__mp_main__")


def test_the_search_carries_on_from_a_models_script(tmp_path):
    for side, n in (("old", 3), ("new", 4)):
        d = tmp_path / side / "pkg"; d.mkdir(parents=True); (d / "__init__.py").write_text(""); (d / "deep.py").write_text(f"def cut(x): return x if x < {n} else 0\n")
    old, new = tmp_path / "old", tmp_path / "new"; ch = b.changes(old, new, ["pkg/deep.py"])[0][0]; pair = b.Pair(old, new); said = "```python\ncut(9)\n```"
    try: assert t.judge(pair, ch, said)[0] == ["touched"] and t.carry_on(pair, ch, [said], 15)["proven"] and t.carry_on(pair, ch, ["nothing"]) is None
    finally: pair.close()


def test_training_only_asks_for_the_teacher_when_told_to(tmp_path):
    import json
    for taught in ("", "yes"):
        t.build("learn", "0", tmp_path, taught); m = json.loads((tmp_path / "kernel-metadata.json").read_text())
        assert ("srioocode/asta-score-teacher" in m["kernel_sources"]) == bool(taught) == bool(m["dataset_sources"]) and "srioocode/asta-score-0" in m["kernel_sources"]


def test_a_planted_bug_copy_replaces_an_old_one(tmp_path):
    root = tmp_path / "lib"; (root / "pkg").mkdir(parents=True); (root / "pkg/a.py").write_text("x = 1\n"); to = tmp_path / "twin"
    for n in (2, 3): t.twin(root, {"file": "pkg/a.py", "new": f"x = {n}\n"}, to)
    assert (to / "pkg/a.py").read_text() == "x = 3\n" and not (to / "lib").exists() and (root / "pkg/a.py").read_text() == "x = 1\n"


def test_training_jobs_drop_the_old_torchao(tmp_path):
    for mode in ("learn", "rl"): t.build(mode, "0", tmp_path); assert "'uninstall', '-y', '-q', 'torchao'" in (tmp_path / "run.py").read_text()
    t.build("score", "0", tmp_path); assert "torchao" not in (tmp_path / "run.py").read_text()


def test_chunked_answer_logprob_matches_the_plain_one():
    torch = pytest.importorskip("torch"); tr = pytest.importorskip("transformers"); peft = pytest.importorskip("peft")
    torch.manual_seed(0); cfg = tr.Qwen3Config(vocab_size=300, hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=4, num_key_value_heads=2, head_dim=8)
    m = peft.get_peft_model(tr.Qwen3ForCausalLM(cfg), peft.LoraConfig(r=4, target_modules=["q_proj", "v_proj"], init_lora_weights=False)); x = torch.randint(0, 300, (1, 40)); n = 13
    plain = torch.log_softmax(m(x).logits[0, :-1].float(), -1)[-n:].gather(1, x[0, -n:, None]).mean()
    got = t.answer_logprob(m, x, n, chunk=5); assert torch.allclose(got, plain, atol=1e-5)
    got.backward(); assert all(p.grad is not None for p in m.parameters() if p.requires_grad)


def test_rl_trains_in_training_mode_so_checkpointing_is_on():
    import inspect; assert "m.train()" in inspect.getsource(t.rl)


def test_exam_jobs_use_fresh_sympy_and_the_right_model(tmp_path):
    t.build("tasks", "exam", tmp_path); assert "PART = 'fresh'" in (tmp_path / "run.py").read_text()
    t.build("sample", "exam0", tmp_path); m = json.loads((tmp_path / "kernel-metadata.json").read_text()); assert m["id"].endswith("sample-exam0") and m["kernel_sources"] == ["srioocode/asta-tasks-exam"]
    t.build("sample", "exam1", tmp_path); m = json.loads((tmp_path / "kernel-metadata.json").read_text()); assert m["kernel_sources"] == ["srioocode/asta-tasks-exam", "srioocode/asta-rl-0"]
    t.build("score", "exam1", tmp_path); m = json.loads((tmp_path / "kernel-metadata.json").read_text()); assert m["kernel_sources"] == ["srioocode/asta-tasks-exam", "srioocode/asta-sample-exam1"]
    t.build("sample", "1", tmp_path); assert json.loads((tmp_path / "kernel-metadata.json").read_text())["kernel_sources"] == ["srioocode/asta-tasks-0", "srioocode/asta-rl-0"]


def test_wild_exam_jobs_point_at_the_sealed_projects(tmp_path):
    t.build("tasks", "wexam", tmp_path); code = (tmp_path / "run.py").read_text(); assert "PART = 'wild'" in code and "wild_sealed.json" in code and "sqlalchemy" in code
    t.build("score", "wexam1", tmp_path); assert json.loads((tmp_path / "kernel-metadata.json").read_text())["kernel_sources"] == ["srioocode/asta-tasks-wexam", "srioocode/asta-sample-wexam1"] and "'greenlet'" in (tmp_path / "run.py").read_text()[-3000:]
    t.build("score", "exam1", tmp_path); assert "'greenlet'" not in (tmp_path / "run.py").read_text()[-3000:]
    t.build("sample", "wexam1", tmp_path); assert json.loads((tmp_path / "kernel-metadata.json").read_text())["kernel_sources"] == ["srioocode/asta-tasks-wexam", "srioocode/asta-rl-0"]


def test_luna_exam_scoring_reads_the_private_dataset(tmp_path):
    for rnd, base in (("examluna", "asta-tasks-exam"), ("wexamluna", "asta-tasks-wexam")):
        t.build("score", rnd, tmp_path); m = json.loads((tmp_path / "kernel-metadata.json").read_text())
        assert m["kernel_sources"] == ["srioocode/" + base] and m["dataset_sources"] == ["srioocode/asta-luna-exam"] and m["is_private"] == "true"


def test_a_regression_test_becomes_scripts_that_end_in_what_it_checks(tmp_path):
    text = """
import pytest
from lib import add, load
class TestAdd:
    def _twice(self, x): return add(x, x)
    def test_twice(self): assert self._twice(2) == 4
    def test_other(self): assert add(1, 1) == 2
@pytest.mark.parametrize("a", [1, 2])
def test_bad(a):
    y = a + 1
    with pytest.raises(ValueError):
        add(y, None)
async def test_later(tmp_path):
    assert await load(tmp_path) == 3
"""
    got = t.rewritten(t.only(text, {"test_twice", "test_bad", "test_later"}), {"test_twice", "test_bad", "test_later"})
    assert len(got) == 4 and not any("test_other" in g or "pytest.raises" in g.split("def test_")[0] for g in got)
    assert got[0].splitlines()[-4:] == ["a = 1", "y = a + 1", "got = add(y, None)", "got"] and "a = 2" in got[1]
    assert got[2].splitlines()[-1] == "asyncio.run(main())" and "got = await load(tmp_path)" in got[2] and "mkdtemp" in got[2]
    assert got[3].splitlines()[-2:] == ["got = self.twice_(2)", "got"]


def test_a_taught_script_is_short_and_shows_the_bug(tmp_path):
    import subprocess
    old, new, git = tmp_path / "case/old", tmp_path / "case/new", tmp_path / "git"
    for d, op in ((old, "a + b"), (new, "a - b")): (d / "tests").mkdir(parents=True); (d / "lib.py").write_text(f"def add(a, b):\n    return {op}\n")
    (git / "tests").mkdir(parents=True); (git / "tests/test_lib.py").write_text("import os\nfrom lib import add\nunused = 5\ndef test_add():\n    extra = [1]\n    x = 2\n    assert add(x, 3) == 5\n"); run = lambda *a: subprocess.run(["git", "-C", str(git), *a], check=True, capture_output=True, text=True).stdout.strip()
    run("init", "-q"); run("add", "."); run("-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x"); c = {"repo": "a/lib", "sha": run("rev-parse", "HEAD"), "shows": ["tests/test_lib.py::test_add"]}
    pair = b.Pair(old, new, sandbox=False); ch = b.changes(old, new, ["lib.py"])[0][0]
    try: got = t.taught(c, ch, old, git, pair)
    finally: pair.close()
    assert any(g["script"] == "from lib import add\nx = 2\nadd(x, 3)" for g in got) and all("unused" not in g["script"] and "extra" not in g["script"] for g in got)
    assert "def test_add" not in b.ideas_prompt(ch, new)


def real_task(tmp_path):
    """A small project whose last commit fixes a bug, and the task made from it."""
    import subprocess
    git = tmp_path / "work/lib"; (git / "tests").mkdir(parents=True); run = lambda *a: subprocess.run(["git", "-C", str(git), *a], check=True, capture_output=True, text=True).stdout.strip(); run("init", "-q"); shas = []
    for op in ("a - b", "a + b"): (git / "lib.py").write_text(f"def add(a, b):\n    return {op}\n"); run("add", "."); run("-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x"); shas.append(run("rev-parse", "HEAD"))
    case = {"repo": "a/lib", "kind": "fix", "sha": shas[1], "parent": shas[0], "files": ["lib.py"]}
    return {"id": f"{shas[1]} add", "set": "train fix", "repo": "a/lib", "case": case, "file": "lib.py", "name": "add", "prompt": "p", "gold": [{"script": "from lib import add\nadd(2, 3)", "shown": []}]}


def test_a_real_task_is_laid_out_backwards_and_its_own_answer_wins(tmp_path):
    task = real_task(tmp_path); old, new, ch, spare = t.laid_out(task, tmp_path / "work"); pair = b.Pair(old, new, sandbox=False)
    try: assert "a + b" in (old / "lib.py").read_text() and "a - b" in (new / "lib.py").read_text() and t.judge(pair, ch, f"```python\n{task['gold'][0]['script']}\n```")[0] == ["win"]
    finally: pair.close()
    again = t.laid_out(task, tmp_path / "work"); assert again[0].exists() and again[3] == spare; t.subprocess.run(["rm", "-rf", str(spare)]); assert (tmp_path / "work/lib/lib.py").exists()


def test_proven_answers_are_learned_from_and_held_out_ones_never(tmp_path):
    task = real_task(tmp_path); held = {**task, "id": "h", "set": "held fix"}; none = {**task, "id": "n", "gold": []}; long = {**task, "id": "l", "gold": [{"script": c * 1000} for c in "abcd"]}
    rows = t.pairs([task, held, none, long], [], [], t.random.Random(0)); assert len(rows) == 2
    assert t.blocks(rows[0]["completion"][0]["content"])[0].strip() == task["gold"][0]["script"] and len(t.blocks(rows[1]["completion"][0]["content"])) == 2


def test_the_verdict_follows_the_rule_and_counts_commits():
    def res(kind, won, of): return [{"id": f"{kind}{i} {f}", "set": f"held {kind}", "tries": [{"scripts": ["win" if i < won and f == "b" else "touched"]}]} for i in range(of) for f in "ab"]
    ok = lambda a, z, c, d: t.verdict(res("fix", a, 135) + res("refactor", c, 16), res("fix", z, 135) + res("refactor", d, 16))[0]
    assert ok(20, 30, 1, 2) and not ok(20, 29, 1, 1) and not ok(30, 44, 1, 1) and not ok(20, 40, 1, 3) and not ok(6, 15, 0, 0)
    assert "20 -> 30 of 135" in t.verdict(res("fix", 20, 135), res("fix", 30, 135))[1]


def test_real_bug_rounds_read_from_each_other(tmp_path):
    for mode, rnd, want in (("sample", "mine0", ["lessons-mine"]), ("score", "mine0", ["lessons-mine", "sample-mine0"]), ("learn", "mine0", ["lessons-mine", "sample-mine0", "score-mine0"]), ("rl", "mine0", ["lessons-mine", "score-mine0", "learn-mine0"]),
                            ("sample", "mine1", ["lessons-mine", "learn-mine0"]), ("sample", "mine2", ["lessons-mine", "rl-mine0"]), ("score", "mine2", ["lessons-mine", "sample-mine2"])):
        t.build(mode, rnd, tmp_path); m = json.loads((tmp_path / "kernel-metadata.json").read_text()); assert m["kernel_sources"] == ["srioocode/asta-" + w for w in want] and m["enable_gpu"] == str(mode != "score").lower()

