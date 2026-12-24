"""Runs small cases against one copy of the code and says what each one did. Started inside the sandbox by asta.py.
Each line on stdin is {"file", "names", "cases"}; each answer is one line of JSON. Every case gets its own forked process;
cases with the same setup share one that has already run it."""
import gc, io, itertools, json, linecache, os, re, resource, select, selectors, signal, sys, time, traceback, types

ROOT, LIMIT, JOBS = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
sys.path[:0] = [ROOT, os.path.join(ROOT, "src")]; sys.dont_write_bytecode = True; os.chdir(ROOT)


def show(x, deep=True):
    if isinstance(x, (set, frozenset)): return type(x).__name__ + str(sorted(show(i, False) for i in x))
    if type(x) is type(iter(set())): return "set_iterator" + str(sorted(show(i, False) for i in itertools.islice(x, 5000)))      # a set has no order, so walking one hasn't either
    if hasattr(x, "__next__"): return type(x).__name__ + show(list(itertools.islice(x, 50)))
    text = repr(vars(x)) if deep and type(x).__repr__ is object.__repr__ and hasattr(x, "__dict__") else repr(x)
    return clean(text)


def clean(text): return re.sub(r"<(bound method|function) (?:[\w<>]+\.)+(\w+)", r"<\1 \2", re.sub(r"0x[0-9a-f]+", "0x", text)).replace(ROOT, "")      # which class a method comes from isn't behaviour


def watch(path, names, lines):
    """Records which lines of the changed function run. Everything else is switched off after its first call, so it stays fast."""
    mon, tool = sys.monitoring, 4
    def enter(code, _):
        q = code.co_qualname
        if code.co_filename == path and any(q == n or q.startswith(n + ".<locals>") for n in names): lines.add(code.co_firstlineno); mon.set_local_events(tool, code, mon.events.LINE)
        return mon.DISABLE
    def line(_, n): lines.add(n); return mon.DISABLE
    mon.use_tool_id(tool, "asta"); mon.register_callback(tool, mon.events.PY_START, enter); mon.register_callback(tool, mon.events.LINE, line); mon.set_events(tool, mon.events.PY_START)


def ready(c):
    """The setup, run once and then shared by forking. If it fails, the case says nothing about the code under test."""
    sys.stdout = io.StringIO(); m = sys.modules["case"] = types.ModuleType("case"); m.__file__ = "<case>"; m.__package__ = c.get("pkg") or None; ns = vars(m)      # a real module, since some libraries look their caller up
    source("<setup>", c["setup"])
    try: exec(compile(c["setup"], "<setup>", "exec"), ns); return ns
    except BaseException as e: return {"bad": type(e).__name__, "said": clean(str(e))[:200]}


def source(name, text): linecache.cache[name] = (len(text), None, text.splitlines(True), name)      # so a library that reads its caller's source finds it


def case(c, ns, file, names):
    lines = set(); out = sys.stdout = io.StringIO()
    if "bad" in ns and "said" in ns and "__name__" not in ns: return {**ns, "lines": []}
    source("<case>", c["code"])
    if names: watch(os.path.join(ROOT, file), names, lines)
    kinds, had, t0 = [], set(sys.modules), time.perf_counter()
    try:
        exec(compile(c["code"], "<case>", "exec"), ns); t = time.perf_counter() - t0; r = ns.get("result"); said = clean(out.getvalue()); kinds = [k.__name__ for k in type(r).__mro__[:-1]][:12]
        got = {"ok": f"{type(r).__name__}: {show(r)}"[:3000] + (f" | printed {said[:500]!r}" if said else "")}
        if type(r).__repr__ is object.__repr__ and hasattr(r, "__dict__"): got["fields"] = {k: show(v, False)[:500] for k, v in vars(r).items()} | {"(printed)": said[:500]}
    except BaseException as e:
        t = time.perf_counter() - t0; tb = traceback.extract_tb(e.__traceback__); last = tb[-1].filename if tb else "<case>"
        # a missing name or import in the case itself says nothing about the code under test
        if isinstance(e, SyntaxError) and last == "<case>" or (last in ("<case>", "<setup>") and isinstance(e, (NameError, ImportError))) or isinstance(e, MemoryError): got = {"bad": type(e).__name__, "said": clean(str(e))[:200]}
        else: got = {"error": type(e).__name__, "message": clean(str(e))[:200]}
    return {**got, "lines": sorted(lines)[:400], "kinds": kinds, "t": round(t, 5), "mods": [m for m in sys.modules if m not in had][:300]}


def forked(work):
    """Runs work() in a child and gives back its process id and the end to read from."""
    r, w = os.pipe(); pid = os.fork()
    if pid: os.close(w); return pid, r
    try: os.setpgid(0, 0); os.close(r); work(w)
    finally: os.killpg(0, signal.SIGKILL)                       # takes along anything the case left running, or it would keep the pipe open forever


def wipe(pid):
    try: os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError): pass


def drain(r, pid, limit):
    """Everything the child wrote. If the pipe is still open after its time is up, something it started is holding it."""
    raw, end = b"", time.monotonic() + limit + 1
    while True:
        if not select.select([r], [], [], max(0, end - time.monotonic()))[0]: wipe(pid); break
        if not (b := os.read(r, 65536)): break
        raw += b
    os.close(r); return raw


def group(todo, file, names, limit):
    """One child for a setup, one grandchild per case."""
    def work(w):
        signal.signal(signal.SIGALRM, signal.SIG_DFL); resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30)); signal.setitimer(signal.ITIMER_REAL, LIMIT); ns = ready(todo[0][1]); signal.setitimer(signal.ITIMER_REAL, 0)
        for i, c in todo:
            def one(w2): signal.setitimer(signal.ITIMER_REAL, limit); raw = json.dumps(case(c, ns, file, names)).encode(); [os.write(w2, raw[k:k + 60000]) for k in range(0, len(raw), 60000)]
            pid, r = forked(one); raw = drain(r, pid, limit); os.waitpid(pid, 0); raw = (raw or b'{"timeout": true, "lines": []}') + b"\n"; os.write(w, str(i).encode() + b" " + raw)
    return forked(work)


def main():
    real = os.fdopen(os.dup(1), "w"); null = os.open(os.devnull, os.O_WRONLY); os.dup2(null, 1); os.dup2(null, 2)
    jobs = os.fdopen(os.dup(0)); os.dup2(os.open(os.devnull, os.O_RDONLY), 0)      # a case that reads the keyboard must not eat the next job
    for line in jobs:
        job = json.loads(line); base, mod = job.get("home") or ("src", job["file"].removeprefix("src/")[:-3].replace("/", ".").removesuffix(".__init__")); base = os.path.join(ROOT, base) if base != "." else ROOT
        if base not in sys.path: sys.path.insert(0, base)
        try: __import__(mod)                                    # once, so every fork starts with it loaded
        except BaseException as e: real.write(json.dumps({"broken": f"{type(e).__name__}: {e}"[:300]}) + "\n"); real.flush(); continue
        same = {}; out = [{"bad": "setup", "lines": []} for _ in job["cases"]]
        for i, c in enumerate(job["cases"]): same.setdefault((c["setup"], c.get("pkg")), []).append((i, c))
        most = max(1, -(-len(out) // JOBS)); todo = [g[k:k + most] for g in same.values() for k in range(0, len(g), most)]; sel, live = selectors.DefaultSelector(), {}
        while todo or live:
            while todo and len(live) < JOBS: pid, r = group(todo.pop(0), job["file"], job["names"], job.get("limit", LIMIT)); live[r] = (pid, []); sel.register(r, selectors.EVENT_READ)
            for key, _ in sel.select():
                r = key.fd; pid, raw = live[r]; b = os.read(r, 65536)
                if b: raw.append(b); continue
                sel.unregister(r); os.close(r); os.waitpid(pid, 0); del live[r]
                for l in b"".join(raw).splitlines(): i, _, text = l.partition(b" "); out[int(i)] = json.loads(text)
        late = {m: 1 for r in out for m in r.pop("mods", ())}
        real.write(json.dumps(out) + "\n"); real.flush()
        for m in late:                                          # modules the cases loaded on the way: load them here once, or every fork pays for them again
            try: __import__(m)
            except BaseException: pass
        gc.collect(); gc.freeze()


main()
