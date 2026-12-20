"""Runs small cases against one copy of the code and says what each one did. Started inside the sandbox by bugproof.py.
Each line on stdin is {"file", "names", "cases"}; each answer is one line of JSON. Every case gets its own forked process."""
import io, itertools, json, os, re, resource, signal, sys, traceback

ROOT, LIMIT, JOBS = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
sys.path[:0] = [ROOT, os.path.join(ROOT, "src")]; sys.dont_write_bytecode = True; os.chdir(ROOT)


def show(x, deep=True):
    if isinstance(x, (set, frozenset)): return type(x).__name__ + str(sorted(show(i, False) for i in x))
    if hasattr(x, "__next__"): return type(x).__name__ + show(list(itertools.islice(x, 50)))
    text = repr(vars(x)) if deep and type(x).__repr__ is object.__repr__ and hasattr(x, "__dict__") else repr(x)
    return clean(text)


def clean(text): return re.sub(r"0x[0-9a-f]+", "0x", text).replace(ROOT, "")


def watch(path, names, lines):
    """Records which lines of the changed function run. Everything else is switched off after its first call, so it stays fast."""
    mon, tool = sys.monitoring, 4
    def enter(code, _):
        q = code.co_qualname
        if code.co_filename == path and any(q == n or q.startswith(n + ".<locals>") for n in names): lines.add(code.co_firstlineno); mon.set_local_events(tool, code, mon.events.LINE)
        return mon.DISABLE
    def line(_, n): lines.add(n); return mon.DISABLE
    mon.use_tool_id(tool, "bugproof"); mon.register_callback(tool, mon.events.PY_START, enter); mon.register_callback(tool, mon.events.LINE, line); mon.set_events(tool, mon.events.PY_START)


def case(c, file, names):
    lines = set()
    out = sys.stdout = io.StringIO(); ns = {"__name__": "case", "__package__": c.get("pkg") or None}
    try:
        exec(compile(c["setup"], "<setup>", "exec"), ns); watch(os.path.join(ROOT, file), names, lines)
        exec(compile(c["code"], "<case>", "exec"), ns); r = ns.get("result"); said = clean(out.getvalue())
        got = {"ok": f"{type(r).__name__}: {show(r)}"[:3000] + (f" | printed {said[:500]!r}" if said else "")}
    except BaseException as e:
        tb = traceback.extract_tb(e.__traceback__); last = tb[-1].filename if tb else "<case>"
        # a missing name or import in the case itself says nothing about the code under test
        if last == "<setup>" or isinstance(e, SyntaxError) or (last == "<case>" and isinstance(e, (NameError, ImportError))) or isinstance(e, MemoryError): got = {"bad": type(e).__name__}
        else: got = {"error": type(e).__name__, "message": str(e)[:200]}
    return {**got, "lines": sorted(lines)[:400]}


def start(c, file, names, limit):
    r, w = os.pipe(); pid = os.fork()
    if pid: os.close(w); return pid, r
    try:
        signal.signal(signal.SIGALRM, signal.SIG_DFL); signal.setitimer(signal.ITIMER_REAL, limit); resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
        os.write(w, json.dumps(case(c, file, names)).encode()[:60000])
    finally: os._exit(0)


def main():
    real = os.fdopen(os.dup(1), "w"); null = os.open(os.devnull, os.O_WRONLY); os.dup2(null, 1); os.dup2(null, 2)
    for line in sys.stdin:
        job = json.loads(line); mod = job["file"].removeprefix("src/")[:-3].replace("/", ".").removesuffix(".__init__")
        try: __import__(mod)                                    # once, so every fork starts with it loaded
        except BaseException as e: real.write(json.dumps({"broken": f"{type(e).__name__}: {e}"[:300]}) + "\n"); real.flush(); continue
        todo, live, out = list(enumerate(job["cases"])), {}, [None] * len(job["cases"])
        while todo or live:
            while todo and len(live) < JOBS: i, c = todo.pop(0); pid, r = start(c, job["file"], job["names"], job.get("limit", LIMIT)); live[pid] = (i, r)
            pid, _ = os.wait()
            if pid not in live: continue
            i, r = live.pop(pid); raw = b""
            while b := os.read(r, 65536): raw += b
            os.close(r); out[i] = json.loads(raw) if raw else {"timeout": True, "lines": []}
        real.write(json.dumps(out) + "\n"); real.flush()


main()
