"""The exam for languages besides Python: real commits from popular projects.

    python3 abroad.py dig CASES.json practice|exam FIXES REFACTORS     # per project
    python3 abroad.py build CASES.json                                 # do both sides build here?
    python3 abroad.py review CASES.json OUT.json MODEL [JOBS]

A fix is played backwards, so the bug comes in, and it gets neither its message nor its tests, which would give it away. A refactor is played as it happened."""
import json, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import asta, langs

HOME = Path.home() / ".cache/asta/abroad"
PRACTICE = "marked/markedjs colinhacks/zod tidwall/gjson rust-itertools/itertools apache/commons-csv DaveGamble/cJSON fmtlib/fmt Shopify/liquid thephpleague/commonmark xoofx/markdig".split()
PRACTICE[0] = "markedjs/marked"
EXAM = ("npm/node-semver ljharb/qs date-fns/date-fns open-circle/valibot pelletier/go-toml yuin/goldmark servo/rust-url indexmap-rs/indexmap apache/commons-lang jhy/jsoup "
        "ibireme/yyjson akheron/jansson CLIUtils/CLI11 zeux/pugixml sporkmonger/addressable ruby-i18n/i18n briannesbitt/Carbon guzzle/psr7 FluentValidation/FluentValidation JoshClose/CsvHelper").split()


def clone(repo, since="2024-01-01"):
    d = HOME / repo.split("/")[1]
    if not d.exists(): subprocess.run(["git", "clone", "-q", "--shallow-since", since, f"https://github.com/{repo}", str(d)], check=True)
    return d


def dig(repo, fixes, refactors):
    """The newest commits that fit: small, only existing source files, and for a fix a test that came with it."""
    try: d = clone(repo)
    except subprocess.CalledProcessError: return []
    want, out = {"fix": fixes, "refactor": refactors}, []
    for row in asta.git(d, "log", "--no-merges", "--format=%H%x09%P%x09%cs%x09%s").splitlines():
        sha, parent, date, title = (row + "\t").split("\t")[:4]
        kind = "fix" if re.search(r"(?i)\b(fix(e[sd])?|bug|regression|crash|panic|overflow|incorrect|wrong)\b", title) else "refactor" if re.search(r"(?i)\b(refactor|simplif\w+|clean ?up|restructur\w+|reuse|extract|dedup\w*|inline|modernize|moderni[sz]e|internal)\b", title) else None
        if not kind or not want[kind] or not parent or " " in parent or re.search(r"(?i)\b(docs?|typos?|ci|lint|types?|typings?|readme|build|deps?|tests?|warnings?|format(ting)?|comments?|changelog|javadoc|checkstyle|website)\b", title): continue
        try: names = [l.split("\t") for l in asta.git(d, "diff", "--name-status", "--no-renames", parent, sha).splitlines()]
        except subprocess.CalledProcessError: continue                       # where the clone ends
        src = [f for s, f in names if langs.worth(f)]; tests = [f for s, f in names if re.search(langs.TESTS, f)]
        if not 1 <= len(src) <= 3 or any(s != "M" for s, f in names if f in src) or kind == "fix" and not tests: continue
        size = sum(int(x) for l in asta.git(d, "diff", "--numstat", parent, sha, "--", *src).splitlines() for x in l.split("\t")[:2] if x.isdigit())
        if not 2 <= size <= 150: continue
        want[kind] -= 1; out.append({"repo": repo, "sha": sha, "parent": parent, "date": date, "kind": kind, "title": title, "files": src, "size": size, "language": langs.lang_of(src[0], d).name})
        if not any(want.values()): break
    return out


def trees(c):
    """Both sides of a case. Outside the changed source files a fix is the same on both, so its test and changelog don't tell."""
    git = HOME / c["repo"].split("/")[1]; d = HOME / "cases" / f"{git.name}-{c['sha'][:10]}"; shutil.rmtree(d, True); old, new = d / "old", d / "new"
    if c["kind"] == "refactor": asta.export(git, c["parent"], old); asta.export(git, c["sha"], new); return old, new
    asta.export(git, c["parent"], old); asta.export(git, c["parent"], new)       # the parent has neither the test nor the note about the fix
    for f in c["files"]: (old / f).write_text(asta.git(git, "show", f"{c['sha']}:{f}"))
    return old, new


def build(c):
    t0 = time.time(); old, new = trees(c); lang = langs.lang_of(c["files"][0], new); pair = langs.Twin(old, new, lang, langs.installed(lang, HOME / c["repo"].split("/")[1])); return {"notes": [n[-400:] for n in pair.notes], "seconds": round(time.time() - t0)}


def review(c, model):
    git = HOME / c["repo"].split("/")[1]; t0 = time.time(); old, new = trees(c); ctx = {}
    if c["kind"] == "refactor":
        tag = asta.last_release(git, c["parent"]); to = old.parent / "release"
        if tag: asta.export(git, tag, to)
        ctx = {"message": asta.said_by_author(git, c["parent"], c["sha"]), "release": tag and (tag, to)}
    calls = [0]
    def say(p):
        for _ in range(12):
            calls[0] += 1
            try: return asta.ask(model, p)
            except asta.Limited as e: print(f"  waiting {e.seconds / 60:.0f} min for the model", flush=True); time.sleep(min(e.seconds, 3900) + 20)
        raise asta.Unreachable("limited too often")
    rows = langs.examine(old, new, c["files"], say, git, **ctx); r = next((x["review"] for x in rows if x["review"] and x["review"]["bug"]), None) or rows[0]["review"] or {}
    hit = r.get("proof") and r["proof"][1]; problem = "; ".join(x["problem"] for x in rows if x["problem"])
    return {**c, "bug": r.get("bug"), "why": r.get("why", ""), "rounds": r.get("rounds"), "proof": hit, "meant": [{**m, "proof": m["proof"] and m["proof"][1]} for m in r.get("meant", ())], "problem": problem, "notes": [n[-300:] for x in rows for n in x["notes"]], "calls": calls[0], "seconds": round(time.time() - t0)}


def main():
    what, file, *a = sys.argv[1:]; HOME.mkdir(parents=True, exist_ok=True)
    if what == "dig":
        with ThreadPoolExecutor(5) as ex: got = list(ex.map(lambda r: dig(r, int(a[1]), int(a[2])), PRACTICE if a[0] == "practice" else EXAM))
        Path(file).write_text(json.dumps([c for g in got for c in g], indent=1))
        for r, g in zip(PRACTICE if a[0] == "practice" else EXAM, got): print(f"{r}: {sum(c['kind'] == 'fix' for c in g)} fixes, {sum(c['kind'] == 'refactor' for c in g)} refactors")
        return
    cases = json.loads(Path(file).read_text())
    if what == "build":
        with ThreadPoolExecutor(3) as ex:
            for c, r in zip(cases, ex.map(build, cases)): print(c["language"], c["repo"], c["sha"][:8], c["kind"], r["seconds"], "s", "ok" if not any(r["notes"]) else r["notes"], flush=True)
        return
    out = Path(a[0]); done = json.loads(out.read_text()) if out.exists() else []; have = {r["sha"] for r in done}
    with ThreadPoolExecutor(int(a[2]) if len(a) > 2 else 2) as ex:
        for f in as_completed([ex.submit(review, c, a[1]) for c in cases if c["sha"] not in have]):
            r = f.result(); done.append(r); out.write_text(json.dumps(done, indent=1)); print(f"{r['language']:10} {r['repo'].split('/')[1]} {r['sha'][:8]} {r['kind']} -> {'BUG' if r['bug'] else 'ok' if r['bug'] is False else 'NOTHING'}{' with a script' if r['proof'] and r['bug'] else ''} {r['calls']} calls {r['seconds']} s | {r['title'][:60]} | {(r['why'] or r['problem'])[:200]}", flush=True)


if __name__ == "__main__": main()
