"""Every language besides Python. Here a model writes whole programs, and what they print is what gets compared.

A language is one entry in LANGS: how to build a project, how to compile and run one script inside it, and what a crash looks like.
Each version is built once. Every script then gets its own throwaway copy of that build, in a sandbox with no network."""
import atexit, difflib, functools, os, re, shutil, signal, subprocess, tempfile, textwrap, threading, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import asta

HERE, KEEP = Path(__file__).resolve().parent, Path.home() / ".cache/asta"
TOOLS = KEEP / "tools"
WORK = "/work"                                                              # both versions live at the same path, so a path in the output is no difference
SKIP = r"(^|/)(node_modules|vendor|third_party|dist|build|target|\.git)/"
TESTS = r"(?i)(^|/)(t|xt|tests?|(?:common|jvm|js|native)test|specs?|__tests__|testdata|testing|fixtures|examples?|bench(marks?|es)?|[\w.]+[.-]tests?)/|[._-](test|spec|bench)\.\w+$|\.(t|bats)$|(Tests?|Spec|TestCase)\.(java|kt|php|cs|scala|swift)$|(^|/)test_[^/]*$"

RULES = ("\n\nUse the library the way its users do. A script doesn't count if it changes or patches the library, reaches for something private, catches errors to hide them, or prints anything that's different on every run, like the time, a random number or an address.")


class Lang:
    def __init__(self, name, ends, fence, script, how, run, build=(), compile=(), crash=r"$^", defs=r"$^", manifest=(), tools=(), env=None, fetch=None, bad=r"$^", caches=()):
        self.name, self.ends, self.fence, self.script, self.how, self.run, self.build, self.compile, self.crash, self.defs, self.manifest, self.tools, self.env, self.fetch, self.bad, self.caches = name, ends, fence, script, f"is a whole program that prints the value to compare, and only that. {how}" + RULES, run, build, compile, crash, defs, manifest, tools, env or {}, fetch, bad, caches

    word = property(lambda self: self.name)
    def change(self, todo, root, old, also): return change_text(self, todo, root)
    def facts(self, todo, root, old, also): return [*gone(self, todo, root), *asta.written(old, root)]
    def tried(self, *a): return tried(*a)
    def outcome(self, r): return outcome(r)
    def differs(self, x, y): return differs(x, y)
    def missing(self): return [t for t in self.tools if not shutil.which(t, path=path())]


def path(): return ":".join([str(d) for d in sorted(TOOLS.glob("*/bin")) + sorted(TOOLS.glob("dotnet"))] + ["/usr/bin", os.environ.get("PATH", "")])


@functools.cache
def homes(tools):
    """Where these tools really live, when that isn't /usr. rustup keeps a stand-in on the PATH and the real one elsewhere."""
    out = []
    for t in tools:
        if not (p := shutil.which(t, path=path())): continue
        if t in ("cargo", "rustc") and "rustup" in os.path.realpath(p): p = subprocess.run(["rustc", "--print", "sysroot"], capture_output=True, text=True).stdout.strip() + f"/bin/{t}"
        real = Path(os.path.realpath(p)); root = real.parent.parent if real.parent.name == "bin" else real.parent
        if not real.is_relative_to("/usr") and root != Path.home() and len(root.parts) > 2 and (str(real.parent), str(root)) not in out: out.append((str(real.parent), str(root)))
    return out


C_BUILD = r"""
if [ -f CMakeLists.txt ] && command -v cmake >/dev/null; then
  off=$(grep -rohiE --include=CMakeLists.txt '(option|cmake_dependent_option) *\( *\w*(TEST|EXAMPLE|BENCH|DOC|FUZZ|SAMPLE)\w*' . | sed -E 's/.*\( *//; s/$/=OFF/; s/^/-D/' | sort -u | tr '\n' ' ')
  cmake -S . -B .asta $off -DCMAKE_BUILD_TYPE=Debug -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTING=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_C_FLAGS="$SAN" -DCMAKE_CXX_FLAGS="$SAN" -DCMAKE_POLICY_VERSION_MINIMUM=3.5 && cmake --build .asta -j4 -- -k
fi
if [ -z "$(find .asta -name '*.a' 2>/dev/null | head -1)" ]; then
  mkdir -p .asta/o; for f in $(git ls-files 2>/dev/null || find . -maxdepth 3 \( -name '*.c' -o -name '*.cc' -o -name '*.cpp' \) | grep -viE '/(tests?|examples?|bench[a-z]*|fuzz[a-z]*|tools?|contrib|docs?|\.asta)/|test|example|fuzz|bench'); do
    grep -qE '^\s*(int|void)\s+main\s*\(' $f && continue; case $f in *.c) cc=gcc;; *) cc=g++;; esac; $cc $SAN -w -I. -Iinclude -Isrc -Ilib -c $f -o .asta/o/$(echo $f | tr '/.' '__').o || true
  done; ar rcs .asta/o/libproject.a .asta/o/*.o 2>/dev/null
else                                                                        # parts that are off by default can be what the change is about
  mkdir -p .asta/more; for f in $(find . -maxdepth 2 -name '*.c' -not -path './.asta/*' | grep -viE 'test|example|fuzz|bench|sample' | head -40); do
    [ -n "$(find .asta -name "$(basename $f)*.o" -o -name "$(basename $f .c).o" | head -1)" ] && continue; grep -qE '^\s*(int|void)\s+main\s*\(' $f || gcc $SAN -w -I. -Iinclude -Isrc -c $f -o .asta/more/$(basename $f .c).o || true
  done; [ -z "$(ls .asta/more)" ] || ar rcs .asta/more/libmore.a .asta/more/*.o
fi; [ -n "$(find .asta -name '*.a')" ]"""
C_RUN = """find . \\( -name '*.h' -o -name '*.hpp' \\) -not -path './.asta/CMakeFiles/*' -printf '%h\\n' | sort -u | grep -viE 'test|example|bench' | head -60 | sed 's/^/-I/' > /tmp/inc; {cc} $SAN -w {std} -I. -Iinclude $(cat /tmp/inc) {script} -Wl,--start-group $(find .asta -name '*.a' | grep -viE 'gtest|gmock|test') -Wl,--end-group -lm -lpthread -ldl -o /tmp/asta-script"""
SAN = "-g -O1 -fno-omit-frame-pointer -D_GLIBCXX_ASSERTIONS "


@functools.cache
def sanitizers():
    """GCC's memory checker is a package of its own. Without it, undefined behaviour still stops the program, it just isn't named."""
    with tempfile.TemporaryDirectory() as d:
        Path(d, "a.c").write_text("int main(void) { return 0; }"); lib = TOOLS / "san/lib"
        for extra in ("-fsanitize=address,undefined -fno-sanitize-recover=undefined", f"-fsanitize=address,undefined -fno-sanitize-recover=undefined -L{lib} -Wl,-rpath,{lib}"):
            if shutil.which("gcc") and not subprocess.run(["gcc", *extra.split(), "a.c", "-o", "a"], cwd=d, capture_output=True).returncode: return SAN + extra
    return SAN + "-fsanitize=undefined -fsanitize-trap=undefined"


CS_READY = r"""
rm -f global.json; p=$(find . -name '*.csproj' | grep -viE 'test|bench|sample|example|asta_script' | while read f; do echo "$(find "$(dirname "$f")" -name '*.cs' | wc -l) $f"; done | sort -rn | head -1 | cut -d' ' -f2-)
find . \( -name '*.csproj' -o -name '*.props' -o -name '*.targets' \) -exec sed -i -E 's#<TargetFrameworks?( [^>]*)?>[^<]*</TargetFrameworks?>#<TargetFramework>net10.0</TargetFramework>#' {} +
mkdir -p asta_script; echo 'Console.WriteLine(1);' > asta_script/Program.cs
echo "<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings><Nullable>disable</Nullable><ManagePackageVersionsCentrally>false</ManagePackageVersionsCentrally></PropertyGroup><ItemGroup><ProjectReference Include=\"../$p\" /></ItemGroup></Project>" > asta_script/asta_script.csproj
dotnet restore asta_script -v q -nologo -p:NuGetAudit=false"""
JAVA_JARS = "$(find .asta-jars -name '*.jar' 2>/dev/null | tr '\\n' ':')"

KOTLIN = "$(dirname $(dirname $(command -v kotlinc)))"

NODE = dict(crash=r"^(?:Uncaught )?(\w*(?:Error|Exception))(?: \[\w+\])?: (.*)", run="node --no-warnings --enable-source-maps --import {hook} {script}", tools=("node",), manifest=("package.json",), env={"npm_config_cache": "/npm"}, caches=((lambda: KEEP / "npm", "/npm"),),
            fetch="[ -d node_modules ] || npm install --omit=dev --ignore-scripts --no-audit --no-fund --no-package-lock --legacy-peer-deps",
            defs=r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|interface|type|enum)\s+(\w+)|^\s*(?:(?:public|private|protected|static|async|get|set|override|readonly)\s+)*(\w+)\s*\([^;]*\)\s*(?::[^{=]+)?\{\s*$|^(?:module\.)?exports\.(\w+)\s*=",
            bad=r"SyntaxError|ERR_MODULE_NOT_FOUND|ERR_REQUIRE|ERR_UNSUPPORTED|ReferenceError: (\w+) is not defined")

LANGS = [
    Lang("JavaScript", (".js", ".mjs", ".cjs", ".jsx"), "js", "asta-script.mjs", "It's an ES module at the top of the project, run with Node. Import the source by its path from there, like './lib/index.js' (`import x from` for CommonJS files), not by the package's name.", **NODE),
    Lang("TypeScript", (".ts", ".tsx", ".mts", ".cts"), "ts", "asta-script.mts", "It's an ES module at the top of the project, run with Node, and types aren't checked. Import the source by its path from there, like './src/index.ts', not by the package's name.", **NODE),
    Lang("Go", (".go",), "go", "asta_script/main.go", "It's `package main` inside the project's module, so import its packages by their full path. That includes internal ones. It has to compile: no unused imports or variables.", "/tmp/asta-script",
         build="go build ./... ; rc=$?; go build bufio bytes context encoding/json errors fmt io maps os reflect slices sort strconv strings sync time; exit $rc", compile="go build -o /tmp/asta-script ./asta_script", crash=r"^(panic|fatal error): (.*)", defs=r"^func\s+(?:\([^)]*\)\s*)?(\w+)|^type\s+(\w+)", manifest=("go.mod",), tools=("go",),
         env={"GOFLAGS": "-mod=mod", "GOPROXY": "off", "GOTOOLCHAIN": "local", "GOCACHE": "/work/.asta-cache", "GONOSUMDB": "*", "GONOSUMCHECK": "1", "GOPATH": "/go"}, fetch="go mod download", caches=((lambda: Path(os.environ.get("GOPATH", Path.home() / "go")), "/go"),)),
    Lang("Rust", (".rs",), "rust", "examples/asta_script.rs", "It's a file with a `fn main()`, compiled like one of the crate's examples, so it uses the crate by its name and only what is `pub`.", "/work/target/debug/examples/asta_script",
         build="cargo build --offline --quiet --lib", compile="cargo build --offline --quiet --example asta_script", crash=r"^thread '[^']*'(?: \(\d+\))? (panicked) at [^\n]*\n(.*)", defs=r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+|async\s+|unsafe\s+)*(?:fn|struct|enum|trait|macro_rules!)\s+(\w+)", manifest=("Cargo.toml",), tools=("cargo", "rustc"),
         env={"CARGO_HOME": "/cargo", "CARGO_TARGET_DIR": "/work/target", "CARGO_INCREMENTAL": "0"}, fetch="cargo fetch", caches=((lambda: Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")), "/cargo"),)),
    Lang("Java", (".java",), "java", "asta_script/AstaScript.java", "It's a file with `public class AstaScript` and a `main` method, no package line. It's compiled against the project's classes, so import them.", f"java -ea -cp /tmp/out:.asta-out:{JAVA_JARS} AstaScript",
         build=f"mkdir -p .asta-out; find . -path '*/src/main/java/*.java' -not -name module-info.java > /tmp/src; [ -s /tmp/src ] || find . -name '*.java' -not -path '*/test/*' -not -path '*/tests/*' -not -name module-info.java > /tmp/src; javac -nowarn -proc:none -d .asta-out -cp .:{JAVA_JARS} @/tmp/src; rc=$?; for r in $(find . -path '*/src/main/resources' -type d); do cp -r $r/. .asta-out/; done; exit $rc",
         compile=f"javac -nowarn -proc:none -d /tmp/out -cp .asta-out:{JAVA_JARS} asta_script/AstaScript.java", crash=r'^Exception in thread "[^"]*" (?:[\w.$]+\.)?([\w$]+)(?:: (.*))?', defs=r"^\s*(?:(?:public|protected|private|static|final|abstract|synchronized|default)\s+)*(?:<[^>]+>\s+)?(?:class|interface|enum|record|[\w<>\[\],.? ]+?)\s+(\w+)\s*(?:\([^;]*|\{|extends|implements)", manifest=("pom.xml", "build.gradle", "build.gradle.kts"), tools=("javac", "java"), env={"JAVA_TOOL_OPTIONS": "-Xmx1g"}),
    Lang("C", (".c", ".h"), "c", "asta_script.c", "It's a C file with a `main`, linked with the project's own library and built with the address and undefined behaviour sanitizers. Include the project's headers.", "/tmp/asta-script", build=C_BUILD, compile=C_RUN.replace("{cc}", "gcc").replace("{std}", ""),
         crash=r"ERROR: AddressSanitizer: ([\w-]+)(.*)|runtime error: ((?:[a-z]+ ){1,3})(.*)", defs=r"^(?!\s|else|typedef|return)[\w\s*]+?\b(\w+)\s*\([^;]*$|^#define\s+(\w+)|^(?:typedef\s+)?struct\s+(\w+)", manifest=("CMakeLists.txt", "Makefile"), tools=("gcc", "make"), env={"SAN": sanitizers, "ASAN_OPTIONS": "detect_leaks=0", "UBSAN_OPTIONS": "print_stacktrace=0"}),
    Lang("C++", (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".ipp", ".inl"), "cpp", "asta_script.cpp", "It's a C++ file with a `main`, linked with the project's own library and built with the address and undefined behaviour sanitizers. Include the project's headers.", "/tmp/asta-script", build=C_BUILD, compile=C_RUN.replace("{cc}", "g++").replace("{std}", "-std=c++20"),
         crash=r"ERROR: AddressSanitizer: ([\w-]+)(.*)|runtime error: ((?:[a-z]+ ){1,3})(.*)|terminate called after throwing an instance of '([^']+)'(?:\n\s*what\(\):\s*(.*))?", defs=r"^(?!\s*(?:else|return|if|for|while|switch))[\w\s*&:<>,~\[\]]+?\b(~?\w+)\s*\([^;]*$|^\s*(?:class|struct)\s+(\w+)|^#define\s+(\w+)", manifest=("CMakeLists.txt",), tools=("g++", "gcc", "make"), env={"SAN": sanitizers, "ASAN_OPTIONS": "detect_leaks=0"}),
    Lang("Ruby", (".rb",), "ruby", "asta_script.rb", "It's run from the top of the project with ./lib on the load path, so `require` the library the way its users do.", "ruby -W0 -Ilib {script}", crash=r"^[^\n]*?:\d+:in [^\n]*?: (.*) \(([\w:]+)\)$", defs=r"^\s*(?:def\s+(?:self\.)?([\w?!=]+)|(?:class|module)\s+([\w:]+))", manifest=("Gemfile",), tools=("ruby",), bad=r"cannot load such file", env={"GEM_HOME": "/gems"}, caches=((lambda: KEEP / "gems", "/gems"),),
         fetch="""ruby -e 'g = Dir["*.gemspec"][0] or exit; Gem::Specification.load(g).runtime_dependencies.each { |d| d.matching_specs.empty? and system("gem", "install", "--no-document", d.name, "-v", d.requirement.to_s) }'"""),
    Lang("PHP", (".php",), "php", "asta_script.php", "It starts with `<?php`. The project's classes are found by the autoload rules of its composer.json, so just `use` them.", "php -d display_errors=stderr -d error_reporting=E_ALL -d auto_prepend_file={hook} {script}", crash=r"Uncaught (?:[\w\\]+\\)?(\w+): (.*)", defs=r"^\s*(?:(?:public|protected|private|static|final|abstract)\s+)*(?:function\s+&?(\w+)|(?:class|interface|trait|enum)\s+(\w+))", manifest=("composer.json",), tools=("php",), env={"COMPOSER_HOME": "/composer", "COMPOSER_CACHE_DIR": "/composer/cache"}, caches=((lambda: KEEP / "composer", "/composer"),),
         fetch=f"[ -d vendor ] || $(command -v composer || echo php {TOOLS}/php/composer.phar) install --no-dev --no-scripts --no-plugins --no-interaction --ignore-platform-reqs --quiet", bad=r"Parse error"),
    Lang("C#", (".cs",), "csharp", "asta_script/Program.cs", "It's a console program with top-level statements that references the project's library.", "dotnet /tmp/out/asta_script.dll",
         build="dotnet build asta_script --no-restore -v q -nologo -nodeReuse:false -p:UseSharedCompilation=false -p:TreatWarningsAsErrors=false -p:SignAssembly=false -o /work/.asta-out",
         fetch=CS_READY, compile="dotnet build asta_script --no-restore -p:SignAssembly=false -v q -nologo -nodeReuse:false -p:UseSharedCompilation=false -o /tmp/out", crash=r"^Unhandled exception\. (?:[\w.]+\.)?(\w+): (.*)", defs=r"^\s*(?:(?:public|protected|private|internal|static|sealed|abstract|virtual|override|async|partial|readonly)\s+)+(?:class|struct|interface|enum|record|[\w<>\[\],.?]+)\s+(\w+)", tools=("dotnet",), env={"DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "DOTNET_ROOT": lambda: next((d for _, d in homes(("dotnet",))), "/usr/lib/dotnet"), "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1", "DOTNET_CLI_HOME": "/tmp", "NUGET_PACKAGES": "/nuget", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1"}, caches=((lambda: Path(os.environ.get("NUGET_PACKAGES", Path.home() / ".nuget/packages")), "/nuget"),)),
    Lang("Kotlin", (".kt",), "kotlin", "asta_script/AstaScript.kt", "It's a file with a top-level `fun main()`, no package line. It's compiled against the project's classes for the JVM, so import them.", f"java -ea -cp /tmp/out:.asta-out:{JAVA_JARS}:{KOTLIN}/lib/kotlin-stdlib.jar AstaScriptKt",
         build=rf"""mkdir -p .asta-out; find . -path '*/src/*' \( -path '*/main/*' -o -path '*/commonMain/*' -o -path '*/jvmMain/*' \) \( -name '*.kt' -o -name '*.java' \) -not -name module-info.java > /tmp/src; [ -s /tmp/src ] || find . \( -name '*.kt' -o -name '*.java' \) -not -path '*/test/*' -not -path '*/tests/*' -not -path './asta_script/*' > /tmp/src
grep -viE '/(buildSrc|[^/]*(samples?|examples?|tests?|benchmarks?)[^/]*)/' /tmp/src > /tmp/own; [ -s /tmp/own ] && mv /tmp/own /tmp/src
c=$(grep /commonMain/ /tmp/src | grep 'kt$' | tr '\n' ','); kotlinc -nowarn -Xskip-prerelease-check ${{c:+-Xmulti-platform -Xcommon-sources=$c}} -d .asta-out -cp .:{JAVA_JARS} @/tmp/src; rc=$?; grep 'java$' /tmp/src > /tmp/java && {{ javac -nowarn -proc:none -d .asta-out -cp .asta-out:{JAVA_JARS}:{KOTLIN}/lib/kotlin-stdlib.jar @/tmp/java || rc=$?; }}; exit $rc""",
         compile=f"kotlinc -nowarn -Xskip-prerelease-check -d /tmp/out -cp .asta-out:{JAVA_JARS} asta_script/AstaScript.kt", crash=r'^Exception in thread "[^"]*" (?:[\w.$]+\.)?([\w$]+)(?:: (.*))?', defs=r"^\s*(?:(?:public|protected|private|internal|open|abstract|final|override|inline|suspend|operator|infix|tailrec|data|sealed|value|enum|annotation|companion|const|lateinit)\s+)*(?:fun\s+(?:<[^>]+>\s+)?(?:[\w<>?,. ]+\.)?(\w+)|(?:class|interface|object|val|var)\s+(\w+))",
         manifest=("pom.xml", "build.gradle", "build.gradle.kts"), tools=("kotlinc", "javac", "java"), env={"JAVA_TOOL_OPTIONS": "-Xmx2g"}),
    Lang("Swift", (".swift",), "swift", "asta_script/main.swift", "It's a file with top-level code, linked with the package's own modules, so import them by name. `@testable import` works too.", "/tmp/asta-script",
         build="swift build --disable-sandbox --skip-update -j 4", fetch="swift package resolve --disable-sandbox",
         compile=r"b=$(swift build --disable-sandbox --skip-update --show-bin-path 2>/dev/null); swiftc -suppress-warnings -I $b/Modules -I $b $(find $b .build/checkouts -name module.modulemap 2>/dev/null | sed 's/^/-Xcc -fmodule-map-file=/') asta_script/main.swift $(find $b/ -name '*.o' | grep -viE 'tests?\.build/|plugin') -o /tmp/asta-script", crash=r"(Fatal error)(?:: (.*))?", defs=r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|open|internal|private|fileprivate|static|class|final|mutating|override|convenience|required|indirect|nonisolated)\s+)*(?:func|class|struct|enum|protocol|extension|actor|var|let)\s+(\w+)", manifest=("Package.swift",), tools=("swift", "swiftc")),
    Lang("Dart", (".dart",), "dart", "asta_script.dart", "It's a file with a `main()` at the top of the package. Import the library the way its users do, like 'package:name/name.dart'.", "dart {script}", fetch="dart pub get --no-example", env={"PUB_CACHE": "/pub", "DART_SUPPRESS_ANALYTICS": "true"}, caches=((lambda: KEEP / "pub", "/pub"),),
         crash=r"^(Unhandled exception):\n(.*)", bad=r"Error: (?:Couldn't resolve|Not found|Error when reading)|^\S+\.dart:\d+:\d+: Error: ", defs=r"^\s*(?:(?:abstract|final|sealed|base|static|external|const|late|mixin)\s+)*(?:(?:class|mixin|enum|extension|typedef)\s+(\w+)|(?:[\w<>?,\[\] ]+\s+)?(?:get\s+)?(\w+)\s*(?:\([^;]*|=>.*)$)", manifest=("pubspec.yaml",), tools=("dart",)),
    Lang("Lua", (".lua",), "lua", "asta_script.lua", "It's run from the top of the project, with ./, ./src, ./lib and ./lua on the path, so `require` the library the way its users do.", "lua {script}", crash=r"^lua\S*: (?:[^\n]*?:\d+: )?()(.*)", bad=r"module '[^']+' not found", defs=r"^\s*(?:local\s+)?function\s+(?:[\w.]+[.:])?(\w+)|^\s*(?:local\s+)?(?:[\w.]+\.)?(\w+)\s*=\s*function", tools=("lua",), env={"LUA_PATH": ";".join(f"./{d}?{e}" for d in ("", "src/", "lib/", "lua/") for e in (".lua", "/init.lua")) + ";;"}),
    Lang("Bash", (".sh", ".bash"), "bash", "asta_script.sh", "It's a bash script run from the top of the project. `source` a file to call its functions, or run it the way its users do. Nothing outside the project is there except the usual command line tools.", "bash {script}", crash=r"^[^\n]*?line \d+: ()(.*)", defs=r"^\s*(?:function\s+)?([\w:.-]+)\s*\(\s*\)|^\s*function\s+([\w:.-]+)", bad=r"asta_script\.sh: line \d+: \S+: No such file or directory", tools=("bash",)),
    Lang("Perl", (".pl", ".pm"), "perl", "asta_script.pl", "It's run from the top of the project with ./lib on the path, so `use` the module the way its users do.", "perl -Ilib {script}", crash=r"^()(.*) at \S+ line \d+", defs=r"^\s*(?:sub|package)\s+([\w:]+)", bad=r"Can't locate \S+ in @INC|^syntax error|had compilation errors", tools=("perl",)),
]
LIMIT = 10


def lang_of(file, root=None):
    """A header belongs to C++ when the project next to it is written in C++."""
    l = next((l for l in LANGS if file.endswith(l.ends) and not file.endswith((".d.ts", ".min.js"))), None)
    if root and l and l.name == "C" and any(Path(root).rglob("*.c[cpx][px]")) | any(Path(root).rglob("*.cc")): return lang_of("a.cpp")
    return l


def worth(file): return lang_of(file) and not re.search(SKIP, file) and not re.search(TESTS, file)


# ---------- running ----------

@functools.cache
def someone():
    """A made-up user list: some tools hang without one, and the real one is nobody's business."""
    f = Path(tempfile.mkdtemp(prefix="asta-user-"), "passwd"); f.write_text(f"asta:x:{os.getuid()}:{os.getgid()}::/tmp:/bin/sh\n"); atexit.register(shutil.rmtree, f.parent, True); return str(f)


def box(lang, tree, write=False, net=False):
    """No network and no home folder. A build may write to its own tree, a script only to a copy that's gone afterwards."""
    a = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", someone(), "/etc/passwd", "--setenv", "HOME", "/tmp", "--setenv", "PATH", ":".join([b for b, _ in homes(lang.tools)] + ["/usr/bin", "/usr/local/bin"])]
    for p in ("/lib", "/lib64", "/bin", "/sbin"): a += ["--symlink", "usr" + p, p] if os.path.islink(p) else ["--ro-bind", p, p] if os.path.isdir(p) else []
    for p in ("/etc/ld.so.cache", "/etc/alternatives", "/etc/java", "/etc/crypto-policies", str(TOOLS), str(HERE / "hooks"), *(d for _, d in homes(lang.tools))): a += ["--ro-bind-try", p, p]
    a += ["--bind", str(tree), WORK] if write else ["--overlay-src", str(tree), "--tmp-overlay", WORK]
    if net: a += ["--share-net"]
    for p in ("/etc/resolv.conf", "/etc/pki", "/etc/ssl", "/etc/hosts") if net else (): a += ["--ro-bind-try", p, p]
    for have, at in lang.caches if net else (): have().mkdir(parents=True, exist_ok=True); a += ["--bind", str(have()), at]
    for have, at in () if net else lang.caches: a += ["--overlay-src", str(have()), "--tmp-overlay", at] if have().is_dir() else ["--tmpfs", at]
    for k, v in lang.env.items(): a += ["--setenv", k, v() if callable(v) else v]
    if net: a += ["--setenv", "GOPROXY", "https://proxy.golang.org", "--setenv", "GOFLAGS", "-mod=mod"]
    return a + ["--chdir", WORK]


def clean(t): return re.sub(r"0x[0-9a-fA-F]{6,}", "0x", t).replace(WORK + "/", "")


def sh(cmd, limit):
    """Runs a command and gives back (exit code or None if it took too long, stdout, stderr). Everything it started is stopped with it."""
    with tempfile.TemporaryFile() as o, tempfile.TemporaryFile() as e:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=o, stderr=e, start_new_session=True)
        try: code = p.wait(limit)
        except subprocess.TimeoutExpired: code = None
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait(); out = []
        for f in (o, e): f.seek(0); out.append(f.read(200000).decode(errors="replace"))
        return code, *out


BUILT, LOCK, FETCH = {}, threading.Lock(), threading.Lock()


def prepare(tree, lang, extra=()):
    """Builds a tree once, whoever asks first. Gives back what went wrong, if anything."""
    with LOCK: mine = BUILT.setdefault((str(tree), lang.build), threading.Lock())
    if isinstance(mine, str): return mine
    with mine:
        if isinstance(BUILT[str(tree), lang.build], str): return BUILT[str(tree), lang.build]
        said = ""
        if lang.fetch and (not lang.manifest or any((Path(tree) / m).exists() for m in lang.manifest)): 
            with FETCH: sh([*box(lang, tree, write=True, net=True), *extra, "/bin/sh", "-c", lang.fetch], 300)      # one at a time, they share a cache
        if lang.name in ("Java", "Kotlin"): jars(Path(tree))
        if lang.build: code, out, err = sh([*box(lang, tree, write=True), *extra, "/bin/sh", "-c", lang.build], 900); said = "" if code == 0 else (err + out)[-1500:] or "the build failed"
        BUILT[str(tree), lang.build] = said; return said


def from_central(tree):
    """Fetches the libraries a pom.xml names from Maven Central, and what those need, so it works without Maven."""
    keep = KEEP / "jars"; keep.mkdir(parents=True, exist_ok=True); seen = set()
    def text(url):
        try: return urllib.request.urlopen("https://repo1.maven.org/maven2/" + url, timeout=30).read()
        except OSError: return b""
    def needs(pom, deep):
        try: x = ET.fromstring(re.sub(rb'\sxmlns="[^"]+"', b"", pom, count=1))
        except ET.ParseError: return
        props = {e.tag: (e.text or "").strip() for e in x.iterfind("properties/*")} | {"project.version": x.findtext("version") or x.findtext("parent/version") or ""}
        full = lambda v: re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m[1], ""), v or "").strip()
        for d in x.iterfind("dependencies/dependency"):
            g, a, v = (full(d.findtext(k)) for k in ("groupId", "artifactId", "version"))
            if (d.findtext("scope") or "compile") == "test" or deep and (d.findtext("scope") == "provided" or d.findtext("optional") == "true") or not (g and a and v) or a in seen: continue
            seen.add(a); at = f"{g.replace('.', '/')}/{a}/{v}/{a}-{v}"; jar = keep / f"{a}-{v}.jar"
            if not jar.exists() and (got := text(at + ".jar")): jar.write_bytes(got)
            if deep < 3: needs(text(at + ".pom"), deep + 1)
    for p in tree.rglob("*"):                                                 # Gradle: only what's written out as group:name:version
        if p.name in ("build.gradle", "build.gradle.kts") and not re.search(TESTS, p.relative_to(tree).as_posix()):
            for g, a, v in re.findall(r"(?m)^\s*(?:api|implementation|compileOnly)\b.*?[\"']([\w.-]+):([\w.-]+):(\d[\w.-]*)[\"']", p.read_text(errors="replace")): needs(f"<p><dependencies><dependency><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version></dependency></dependencies></p>".encode(), 0)
    for p in [p for p in tree.rglob("pom.xml") if not re.search(TESTS, p.relative_to(tree).as_posix())][:20]: needs(p.read_bytes(), 0)


def jars(tree):
    """The libraries on this machine, for a project's classpath: the version its build file names, or else the newest."""
    from_central(tree)
    said = "\n".join(p.read_text(errors="replace") for p in tree.rglob("*") if p.name in ("pom.xml", "build.gradle", "build.gradle.kts", "libs.versions.toml")); best = {}
    for p in [*(KEEP / "jars").glob("*.jar"), *(Path.home() / ".m2/repository").rglob("*.jar"), *(Path.home() / ".gradle/caches/modules-2").rglob("*.jar")]:
        if re.search(r"-(sources|javadoc|tests)\.jar$", p.name) or not (m := re.match(r"(.+?)-(\d[\w.\-]*)\.jar$", p.name)): continue
        rank = (m[2] in said, [int(x) for x in re.findall(r"\d+", m[2])]); best[m[1]] = max(best.get(m[1], ((False, []), None)), (rank, str(p)), key=lambda x: x[0])
    (tree / ".asta-jars").mkdir(exist_ok=True)
    for _, p in best.values():
        if p: shutil.copyfile(p, tree / ".asta-jars" / Path(p).name)


def installed(lang, repo):
    """What the project has already installed in its own folder. The scripts may read it."""
    want = {"JavaScript": "node_modules", "TypeScript": "node_modules", "PHP": "vendor"}.get(lang.name); out = []
    for d in sorted(Path(repo).glob("**/" + want)) if want else ():
        r = d.relative_to(repo)
        if len(r.parts) <= 4 and want not in r.parts[:-1] and d.is_dir() and not d.is_symlink(): out += ["--ro-bind", str(d), f"{WORK}/{r}"]
    return tuple(out)


class Twin:
    """Both versions of a project in one of LANGS, built and ready to run scripts. Same face as Pair, so the review doesn't care."""
    def __init__(self, old, new, lang, extra=()):
        self.lang = self.kit = lang; self.trees, self.how, self.extra = (Path(old), Path(new)), (lang, extra), extra
        with ThreadPoolExecutor(2) as ex: self.notes = list(ex.map(lambda t: prepare(t, lang, extra), self.trees))

    def one(self, tree, src, limit):
        """What one script does in one version: {"ok"}, {"error", "message"}, {"bad"} if it can't start, or {} if it never ends."""
        l = self.lang; hook = next((str(h) for h in (HERE / "hooks").glob(f"{'php' if l.name == 'PHP' else 'node'}.*")), "")
        with tempfile.TemporaryDirectory(prefix="asta-script-") as d:
            f = Path(d, "script"); f.write_text(src); fill = lambda c: c.replace("{script}", l.script).replace("{hook}", hook)
            step = f"mkdir -p $(dirname {l.script}) && cp /tmp/given {l.script} && mkdir -p /tmp/out && " + (f"{{ {fill(l.compile)}; }} >/tmp/said 2>&1 || {{ cat /tmp/said >&2; exit 97; }}; " if l.compile else "") + f"echo '@@asta@@' >&2; ulimit -c 0; exec timeout -k 1 {limit} {fill(l.run)}"
            code, out, err = sh([*box(l, tree), *self.extra, "--ro-bind", str(f), "/tmp/given", "/bin/sh", "-c", step], limit + 240)
        started = "@@asta@@" in err; err = err.split("@@asta@@")[-1].strip(); base = {"lines": [], "kinds": []}
        if not started: return {"bad": clean(next((x for x in err.splitlines() if re.search(r"error|cannot|undefined|not ", x)), err[-300:]) or "it doesn't compile")[:400], "compile": True, **base}
        if code is None or code in (124, 137): return base
        if code == 0: return {"ok": clean(out).strip()[:3000], **base}
        if m := re.search(l.bad, err): return {"bad": clean(next((x for x in err.splitlines() if m[0] in x and not x.lstrip().startswith("throw ")), m[0]))[:300], **base}          # node shows the line that throws before it says what's missing
        m = re.search(l.crash, err, re.M); g = [x for x in m.groups() if x] if m else []
        if l.name == "Ruby" and len(g) == 2: g = g[::-1]
        kind = g[0].strip() if g else signal.Signals(code - 128).name if 128 < code < 160 else f"exit code {code}"
        return {"error": kind, "message": clean(g[1] if len(g) > 1 else err[-200:])[:200], "said": clean(out).strip()[:800], **base}

    def run(self, ch, cases, limit=LIMIT, trace=False):
        with ThreadPoolExecutor(4) as ex: got = list(ex.map(lambda a: self.one(a[0], a[1]["code"], limit), [(t, c) for t in self.trees for c in cases]))
        return [got[:len(cases)], got[len(cases):]]

    def steady(self, ch, c, kind):
        """The same thing has to happen twice more in both versions."""
        first = self.run(ch, [c, c]); return all(plain(s[0]) == plain(s[1]) for s in first) and differs(first[0][0], first[1][0]) == kind

    def close(self): pass


def plain(r): return {k: v for k, v in r.items() if k in ("ok", "error", "bad")}


def differs(x, y):
    """What kind of difference this is, or None. A script that never worked before the change says nothing."""
    if "bad" in x: return None
    if "bad" in y: return "no longer compiles" if y.get("compile") else "can't be loaded any more"
    if "ok" in x: return ("now gives a different result" if x["ok"] != y["ok"] else None) if "ok" in y else "now crashes" if "error" in y else "now hangs"
    if "error" in x: return "used to fail, now works" if "ok" in y else "now fails in another way" if "error" in y and (x["error"], x["said"]) != (y["error"], y["said"]) else "now hangs" if "error" not in y else None
    return None                                                             # it didn't end before either


def outcome(r): return r["ok"] or "(nothing printed)" if "ok" in r else f"{r['error']}: {r['message']}" + (f" (after printing {r['said'][:200]!r})" if r["said"] else "") if "error" in r else f"it can't start: {r['bad']}" if "bad" in r else f"no answer in {LIMIT} seconds"


# ---------- what the model gets to read ----------

def names(lang, text): return [n for l in text.splitlines() if (m := re.search(lang.defs, l)) for n in [next((g for g in m.groups() if g), "")] if n and n not in ("if", "for", "while", "switch", "catch", "return", "constructor", "main", "else")]


def around(lang, src, line):
    """The function a line is in: the closest definition above it that isn't indented deeper."""
    depth = lambda s: len(s) - len(s.lstrip()); at = src[line] if line < len(src) else ""; most = depth(at) if at.strip() else 99
    for i in range(min(line, len(src) - 1), -1, -1):
        if src[i].strip() and (depth(src[i]) <= most or i == line) and (n := names(lang, src[i])): return n[0]
    return ""


def changes(old, new, files):
    """One entry per changed file, with the names of what changed in it."""
    out = []
    for f in files:
        l = lang_of(f, new); a, b = ((d / f).read_text(errors="replace").splitlines() if (d / f).exists() else [] for d in (old, new)); hit = []
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, False).get_opcodes():
            if tag != "equal": hit += [around(l, a, i) for i in range(i1, i2) if a[i].strip()] + [around(l, b, j) for j in range(j1, j2) if b[j].strip()]
        hit = [n for n in dict.fromkeys(hit) if n]; out.append({"file": f, "name": ", ".join(hit[:4]) or Path(f).name, "touched": hit, "old": "\n".join(a), "new": "\n".join(b), "span": (0, 0)})
    return out


def used(root, name, own, lang, most=3):
    """Places that use a changed name, the project's code before its tests."""
    word = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])"); found = []
    for p in sorted(root.rglob("*")):
        f = p.relative_to(root).as_posix()
        if not f.endswith(lang.ends) or f == own or re.search(SKIP, f) or f.startswith(".asta") or not p.is_file() or p.is_symlink() or p.stat().st_size > 400000: continue
        s = p.read_text(errors="replace").splitlines(); at = next((i for i, l in enumerate(s) if word.search(l) and not re.match(r"\s*(import|use|#include|require|const .*require)", l)), None)
        if at is not None: found.append((bool(re.search(TESTS, f)), f"// {f}:{at + 1}\n" + "\n".join(s[max(0, at - 4):at + 8])[:900]))
    return [t for _, t in sorted(found, key=lambda x: x[0])[:most]]


def change_text(lang, todo, root, room=60000):
    out = []
    for m in lang.manifest:
        if (p := root / m).is_file(): out.append(f"`{m}`:\n```\n{p.read_text(errors='replace')[:1500]}\n```")
    for ch in todo:
        a, b = ch["old"].splitlines(), ch["new"].splitlines(); d = "\n".join(difflib.unified_diff(a, b, "before", "after", lineterm="", n=40)); f = ch["file"]
        out.append(f"`{f}`, in {ch['name']}:\n```diff\n{d[:16000]}\n```" + (f"\nThe whole file, after the change:\n```{lang.fence}\n{ch['new']}\n```" if len(ch["new"]) < 14000 else ""))
        uses = [u for n in ch["touched"][:4] for u in used(root, n, f, lang, 2)]
        if uses: out.append("Used like this:\n" + "\n".join(f"```{lang.fence}\n{u}\n```" for u in dict.fromkeys(uses)))
    return "\n\n".join(out)[:room]


def gone(lang, todo, root):
    """Names a change takes away, and how often the project still says them."""
    out = []
    for ch in todo:
        for n in [n for n in dict.fromkeys(names(lang, ch["old"])) if n not in set(names(lang, ch["new"]))][:8]:
            left = len(used(root, n, ch["file"], lang, 50)) + len(re.findall(rf"(?<!\w){re.escape(n)}(?!\w)", ch["new"])); out.append(f"`{n}` is gone from {ch['file']}. " + (f"Still named in {left} places" if left else "Nothing in the project names it any more"))
    return out


def scripts(lang, text):
    """The programs in a model's reply. Any label will do, models mix up js and javascript."""
    whole = re.findall(r"^[ \t]*```[\w+#-]*[ \t]*\n(.*?)^[ \t]*```[ \t]*$", text, re.S | re.M); got = [g.strip() + "\n" for g in whole or re.findall(r"```[\w+#-]*[ \t]*\n(.*?)```", text, re.S)]          # a script may have ``` inside a string
    return [g for g in dict.fromkeys(got) if len(g) > 15 and not re.search(r"^(---|\+\+\+|@@) ", g, re.M)][:6]


def minor(x, y): return "bad" in y or "error" in x and "error" in y


def tried(pair, todo, root, reply, told):
    """Runs a reply's programs on both versions and writes down what each one did. Gives back the first steady difference that counts, as (what changed, hit)."""
    cases = [{"setup": "", "code": s, "imports": ""} for s in scripts(pair.lang, reply)]
    if not cases: return None
    rows = sorted(zip(cases, *pair.run(todo[0], cases)), key=lambda r: (minor(r[1], r[2]), len(r[0]["code"])))
    for c, x, y in rows:
        if (kind := differs(x, y)) and pair.steady(todo[0], c, kind):
            told.append(f"```{pair.lang.fence}\n{c['code'][-1500:]}\n```\nThis gave {outcome(x)[:300]} before and {outcome(y)[:300]} after.")
            return next((ch for ch in todo if any(n in c["code"] for n in ch["touched"])), todo[0]), {"kind": kind, "case": c, "old": outcome(x)[:1500], "new": outcome(y)[:1500], "odd": False}
        what = f"couldn't start: {x['bad']}" if "bad" in x else f"gave different output on every run" if kind else f"gave {outcome(x)[:300]} both times"
        told.append(f"```{pair.lang.fence}\n{c['code'][-1200:]}\n```\nThis {what}.")
    return None


# ---------- the whole change ----------

def examine(old, new, files, say, repo=None, message="", release=None, memory=None):
    """A review of every changed file that isn't Python, six files at a time. One dict per part: the language, what changed, the review, and what went wrong."""
    groups = {}
    for ch in changes(old, new, files): groups.setdefault(lang_of(ch["file"], new).name, []).append(ch)
    if {"JavaScript", "TypeScript"} <= groups.keys(): groups["TypeScript"] += groups.pop("JavaScript")                 # one project, and the TypeScript side can import both
    if {"C", "C++"} <= groups.keys(): groups["C++"] += groups.pop("C")
    def read(name, part):
        lang = next(l for l in LANGS if l.name == name); row = {"lang": lang, "part": part, "review": None, "problem": "", "notes": []}
        if lack := lang.missing(): row["problem"] = f"{', '.join(lack)} isn't installed"; return row
        try:
            pair = Twin(old, new, lang, installed(lang, repo) if repo else ()); row["notes"] = [n for n in pair.notes if n]; row["review"] = asta.review(pair, part, new, say, first=3, message=message, release=release, past=memory.said(part) if memory else (), found=lambda: [(ch, h) for ch in part if (h := memory.again(pair, ch))] if memory else ())
            if not row["review"]: row["problem"] = "the model gave no answer that could be used"
        except Exception as e: row["problem"] = str(e)[:300] or type(e).__name__
        return row
    parts = [(name, todo[i:i + 6]) for name, todo in groups.items() for i in range(0, len(todo), 6)]
    with ThreadPoolExecutor(3) as ex: return list(ex.map(lambda p: read(*p), parts))


def show(hit): print(textwrap.indent(hit["case"]["code"].strip(), "  ") + f"\n\n  before: {hit['old'][:600]}\n  now:    {hit['new'][:600]}")
