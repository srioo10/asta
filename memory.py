"""What Asta remembers about a project: every difference it has shown, and what its author said about them. One small file per project, on this machine only.

It makes the next review better in three ways. Old proof scripts run again before anything else when the same function changes. What the author called "meant" is evidence when something
similar turns up, though it's still shown. And a difference that was put back afterwards counts as a real bug, without anyone saying so."""
import hashlib, json, os, re, time
from pathlib import Path

HOME = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "asta"


class Memory:
    def __init__(self, repo, git):
        first = git(repo, "rev-list", "--max-parents=0", "HEAD").split()[-1:] or [str(repo)]      # the first commit, so every clone shares it
        self.file = HOME / f"{Path(repo).name}-{hashlib.sha256(first[0].encode()).hexdigest()[:10]}.json"
        try: self.rows = json.loads(self.file.read_text())
        except (OSError, ValueError): self.rows = []

    def write(self):
        self.file.parent.mkdir(parents=True, exist_ok=True); new = self.file.with_suffix(f".{os.getpid()}"); new.write_text(json.dumps(self.rows, indent=1)); new.replace(self.file)

    def keep(self, ch, hit, claim=""):
        """Writes a finding down and gives back its number. The same script on the same function keeps the one it has."""
        code = hit["case"] and hit["case"].get("code")
        old = next((r for r in self.rows if r["file"] == ch["file"] and r["name"] == ch["name"] and (r["code"], r["setup"]) == (code, (hit["case"] or {}).get("setup"))), None)
        if old: return old["id"]
        self.rows.append({"id": max((r["id"] for r in self.rows), default=0) + 1, "when": time.strftime("%Y-%m-%d"), "file": ch["file"], "name": ch["name"], "kind": hit["kind"], "claim": claim[:600], "before": hit["old"][:600], "after": hit["new"][:600],
                          "code": code, "setup": (hit["case"] or {}).get("setup"), "minor": bool(hit.get("odd")), "verdict": None, "why": ""}); self.write(); return self.rows[-1]["id"]

    def settle(self, number, verdict, why=""):
        for r in self.rows:
            if r["id"] == number: r.update(verdict=verdict, why=why[:600]); self.write(); return r

    def scripts(self, ch, most=20):
        """Proofs from earlier changes to this function, or for a language where a file is one entry, to this file. Real bugs first."""
        mine = [r for r in self.rows if r["code"] and r["file"] == ch["file"] and (r["name"] == ch["name"] or "touched" in ch)]
        return sorted(mine, key=lambda r: (r["verdict"] != "bug", -r["id"]))[:most]

    def again(self, pair, ch):
        """The first old proof that shows a difference in this change too."""
        rows = self.scripts(ch); cases = [case(r) for r in rows]
        if not cases: return None
        for r, c, x, y in zip(rows, cases, *pair.run(ch, cases, 10)):
            if (kind := pair.kit.differs(x, y)) and pair.steady(ch, c, kind): return {"kind": kind, "case": c, "old": pair.kit.outcome(x)[:1500], "new": pair.kit.outcome(y)[:1500], "odd": r["minor"], "seen": r["id"]}

    def put_back(self, pair, fits=lambda r: True, most=20):
        """Differences nobody commented on that are gone again from both versions: somebody took them back, so they were bugs."""
        open_ = [r for r in self.rows if not r["verdict"] and r["code"] and fits(r)][-most:]; out = []
        for r in open_:
            x, y = (s[0] for s in pair.run({"file": r["file"], "name": r["name"]}, [case(r)], 10))
            if pair.kit.outcome(x)[:600] == pair.kit.outcome(y)[:600] == r["before"]: out.append(self.settle(r["id"], "bug", "it was put back later"))
        return out

    def said(self, todo, most=5):
        """What the author said about earlier findings, closest first: this function, this file, then the same words."""
        words = lambda t: set(re.findall(r"[a-z]{4,}", t.lower())); here = words(" ".join(ch["name"] + ch["old"] + ch["new"] for ch in todo)); files, names = {ch["file"] for ch in todo}, {ch["name"] for ch in todo}
        def close(r): return 3 * (r["name"] in names) + 2 * (r["file"] in files) + len(words(r["claim"] + r["why"]) & here) / (len(words(r["claim"] + r["why"])) or 1)
        best = sorted((r for r in self.rows if r["verdict"] and r["why"] and close(r) >= .5), key=close, reverse=True)[:most]
        if not best: return []
        return ["What the author said about earlier changes. It counts here only if the reason is a rule that covers this change too:\n" + "\n".join(
            f"- `{r['name']}` in {r['file']} {r['kind']} ({r['before'][:120]} before, {r['after'][:120]} after): " + ("that was meant. " if r["verdict"] == "meant" else "that was a real bug. ") + r["why"] for r in best)]


def case(r): return {"setup": r["setup"] or "", "code": r["code"], "imports": ""}
