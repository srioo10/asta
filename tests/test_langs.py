"""The same small mistake in every language: a check for empty input goes missing. Asta has to show it, and stay quiet when nothing really changed."""
import shutil, sys, subprocess
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import asta, langs

PROJECTS = {      # other files, the file that changes, what it says, the check that goes missing, a script
"JavaScript":({"package.json":'{"name":"m","type":"module"}'},"lib/m.js","export function mean(x){ if(!x.length) return 0; return x.reduce((a,b)=>a+b)/x.length; }\n","if(!x.length) return 0; ","import {mean} from './lib/m.js'\nconsole.log(mean([]))\n"),
"TypeScript":({"package.json":'{"name":"m"}',"src/k.ts":"export enum K { A = 1, B }\n"},"src/m.ts","import { K } from './k';\nexport function mean(x: number[], k: K = K.B): number { if (!x.length) return 0; return x.reduce((a, b) => a + b) / x.length + k; }\n","if (!x.length) return 0; ","import { mean } from './src/m';\nconst v: number = mean([]);\nconsole.log(v);\n"),
"Go":({"go.mod":"module ex.com/m\n\ngo 1.22\n"},"m.go","package m\n\nfunc Mean(x []int) int {\n\tif len(x) == 0 {\n\t\treturn 0\n\t}\n\ts := 0\n\tfor _, v := range x {\n\t\ts += v\n\t}\n\treturn s / len(x)\n}\n","\tif len(x) == 0 {\n\t\treturn 0\n\t}\n","package main\nimport (\"fmt\"; \"ex.com/m\")\nfunc main() { fmt.Println(m.Mean(nil)) }\n"),
"Rust":({"Cargo.toml":'[package]\nname="m"\nversion="0.1.0"\nedition="2021"\n'},"src/lib.rs","pub fn mean(x: &[i32]) -> i32 {\n    if x.is_empty() { return 0; }\n    x.iter().sum::<i32>() / x.len() as i32\n}\n","    if x.is_empty() { return 0; }\n","fn main() { println!(\"{}\", m::mean(&[])); }\n"),
"Java":({"pom.xml":"<project/>"},"src/main/java/ex/M.java","package ex;\npublic class M {\n  public static int mean(int[] x) {\n    if (x.length == 0) return 0;\n    int s = 0; for (int v : x) s += v;\n    return s / x.length;\n  }\n}\n","    if (x.length == 0) return 0;\n","import ex.M;\npublic class AstaScript { public static void main(String[] a) { System.out.println(M.mean(new int[0])); } }\n"),
"C":({"m.h":"int last(const int *x, int n);\n"},"m.c","#include \"m.h\"\nint last(const int *x, int n) {\n  if (n == 0) return 0;\n  return x[n - 1];\n}\n","  if (n == 0) return 0;\n","#include <stdio.h>\n#include <stdlib.h>\n#include \"m.h\"\nint main(void) { int *p = malloc(4); printf(\"%d\\n\", last(p, 0)); return 0; }\n"),
"C++":({"CMakeLists.txt":"cmake_minimum_required(VERSION 3.10)\nproject(m CXX)\nadd_library(m src/m.cpp)\n","include/m.hpp":"#pragma once\n#include <vector>\nint first(const std::vector<int>& x);\n"},"src/m.cpp","#include \"../include/m.hpp\"\n#include <stdexcept>\nint first(const std::vector<int>& x) {\n  if (x.empty()) return 0;\n  return x.at(0);\n}\n","  if (x.empty()) return 0;\n","#include <iostream>\n#include \"m.hpp\"\nint main() { std::cout << first({}) << std::endl; }\n"),
"Ruby":({"Gemfile":""},"lib/m.rb","module M\n  def self.mean(x)\n    return 0 if x.empty?\n    x.sum / x.size\n  end\nend\n","    return 0 if x.empty?\n","require 'm'\nputs M.mean([])\n"),
"PHP":({"composer.json":'{"autoload":{"psr-4":{"Ex\\\\":"src/"}}}'},"src/M.php","<?php\nnamespace Ex;\nclass M {\n    public static function mean(array $x) {\n        if (!$x) return 0;\n        return intdiv(array_sum($x), count($x));\n    }\n}\n","        if (!$x) return 0;\n","<?php\nuse Ex\\M;\necho M::mean([]), \"\\n\";\n"),
"C#":({"M/M.csproj":'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>'},"M/M.cs","namespace Ex;\npublic static class M {\n    public static int Mean(int[] x) {\n        if (x.Length == 0) return 0;\n        int s = 0; foreach (var v in x) s += v;\n        return s / x.Length;\n    }\n}\n","        if (x.Length == 0) return 0;\n","using Ex;\nConsole.WriteLine(M.Mean(new int[0]));\n"),
"Kotlin":({"build.gradle.kts":""},"src/main/kotlin/M.kt","package ex\nfun mean(x: List<Int>): Int {\n    if (x.isEmpty()) return 0\n    return x.sum() / x.size\n}\n","    if (x.isEmpty()) return 0\n","import ex.mean\nfun main() { println(mean(emptyList())) }\n"),
"Swift":({"Package.swift":'// swift-tools-version:5.5\nimport PackageDescription\nlet package = Package(name: "M", products: [.library(name: "M", targets: ["M"])], targets: [.target(name: "M")])\n'},"Sources/M/M.swift","public func mean(_ x: [Int]) -> Int {\n    if x.isEmpty { return 0 }\n    return x.reduce(0, +) / x.count\n}\n","    if x.isEmpty { return 0 }\n","import M\nprint(mean([]))\n"),
"Dart":({"pubspec.yaml":"name: m\nenvironment:\n  sdk: ^3.0.0\n"},"lib/m.dart","int mean(List<int> x) {\n  if (x.isEmpty) return 0;\n  return x.reduce((a, b) => a + b) ~/ x.length;\n}\n","  if (x.isEmpty) return 0;\n","import 'package:m/m.dart';\nvoid main() => print(mean([]));\n"),
"Lua":({},"src/m.lua","local M = {}\nfunction M.mean(x)\n  if #x == 0 then return 0 end\n  local s = 0\n  for _, v in ipairs(x) do s = s + v end\n  return s // #x\nend\nreturn M\n","  if #x == 0 then return 0 end\n","print(require('m').mean({}))\n"),
"Bash":({},"m.sh","mean() {\n  [ $# = 0 ] && { echo 0; return; }\n  local s=0 v; for v; do s=$((s + v)); done\n  echo $((s / $#))\n}\n","  [ $# = 0 ] && { echo 0; return; }\n","source ./m.sh\nmean\n"),
"Perl":({},"lib/M.pm","package M;\nsub mean {\n    return 0 unless @_;\n    my $s = 0; $s += $_ for @_;\n    return $s / @_;\n}\n1;\n","    return 0 unless @_;\n","use M;\nprint M::mean(), \"\\n\";\n"),
}


@pytest.fixture(params=PROJECTS)
def project(request, tmp_path):
    lang = next(l for l in langs.LANGS if l.name == request.param); other, file, src, check, script = PROJECTS[request.param]
    if lang.missing(): pytest.skip(f"needs {lang.missing()}")
    assert check in src
    for side, text in (("old", src), ("new", src.replace(check, "")), ("same", src + "\n")):
        for f, t in {**other, file: text}.items(): p = tmp_path / side / f; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(t)
    return lang, tmp_path, file, script


def says(lang, script, look="HURTS\nWHY: empty input is normal"): return lambda p: look if "DELIBERATE" in p else f"BUG\nWHY: empty input crashes\n```{lang.fence}\n{script}```"


def test_a_missing_check_is_shown_in_every_language(project):
    lang, d, file, script = project; pair = langs.Twin(d / "old", d / "new", lang); todo = langs.changes(d / "old", d / "new", [file])
    r = asta.review(pair, todo, d / "new", says(lang, script)); assert r["bug"] and r["proof"][1]["kind"] == "now crashes" and r["proof"][1]["old"] == "0", (r, pair.notes)
    if "@" not in todo[0]["name"]: assert todo[0]["touched"][0].lower() in ("mean", "last", "first") and lang.name in lang.word
    assert langs.tried(langs.Twin(d / "old", d / "same", lang), todo, d / "same", f"```\n{script}```", told := []) is None and "gave 0 both times" in told[0]


def test_only_real_source_is_looked_at():
    for f in ("src/a.ts", "lib/m.rb", "pkg/x.go", "src/main/java/A.java"): assert langs.worth(f), f
    for f in ("src/a.test.ts", "x_test.go", "node_modules/a/i.js", "src/test/java/ATest.java", "types/a.d.ts", "README.md", "spec/m_spec.rb", "dist/a.js", "a.py"): assert not langs.worth(f), f


def test_what_counts_as_a_difference():
    ok, other, err, bad, hang = {"ok": "1"}, {"ok": "2"}, {"error": "E", "message": "m", "said": ""}, {"bad": "x"}, {}
    assert [langs.differs(ok, x) for x in (ok, other, err, bad, hang)] == [None, "now gives a different result", "now crashes", "can't be loaded any more", "now hangs"]
    assert langs.differs(bad, ok) is None and langs.differs(hang, ok) is None and langs.differs(err, {**err, "message": "n"}) is None and langs.differs(ok, {**bad, "compile": True}) == "no longer compiles"


def test_scripts_cannot_reach_out(tmp_path):
    lang = next(l for l in langs.LANGS if l.name == "JavaScript")
    if lang.missing(): pytest.skip("needs node")
    for s in ("old", "new"): (tmp_path / s).mkdir(); (tmp_path / s / "a.js").write_text("1\n")
    pair = langs.Twin(tmp_path / "old", tmp_path / "new", lang); home = str(Path.home())
    go = lambda src: pair.one(tmp_path / "old", src, 5)
    assert "error" in go(f"import {{readdirSync}} from 'node:fs'; console.log(readdirSync('{home}/.ssh'))") and "error" in go("await fetch('http://1.1.1.1')")
    assert go("import {writeFileSync} from 'node:fs'; writeFileSync('a.js','2'); console.log(1)")["ok"] == "1" and (tmp_path / "old/a.js").read_text() == "1\n"      # it writes to its own copy
    assert go("setInterval(()=>{},1000)") == {"lines": [], "kinds": []}


def test_the_command_reviews_other_languages(tmp_path, monkeypatch, capsys):
    if next(l for l in langs.LANGS if l.name == "JavaScript").missing(): pytest.skip("needs node")
    other, file, src, check, script = PROJECTS["JavaScript"]; g = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
    for f, t in {**other, file: src}.items(): (tmp_path / f).parent.mkdir(exist_ok=True); (tmp_path / f).write_text(t)
    g("init", "-q"); g("add", "-A"); g("commit", "-qm", "x"); (tmp_path / file).write_text(src.replace(check, ""))
    monkeypatch.setattr(asta, "ask", lambda m, p: says(langs.lang_of(file), script)(p)); monkeypatch.setattr(sys, "argv", ["asta", str(tmp_path), "--model", "a/b"])
    with pytest.raises(SystemExit) as e: asta.main()
    out = capsys.readouterr().out; assert e.value.code == 1 and "now crashes" in out and "Reduce of empty array" in out and "proven above" in out


def test_a_script_may_have_backticks_inside():
    lang = langs.lang_of("a.cs"); got = langs.scripts(lang, 'BUG\n```csharp\nvar md = "> ```\\n> code";\nConsole.WriteLine(md);\n```\nand\n```csharp\nConsole.WriteLine(12345);\n```\n')
    assert len(got) == 2 and got[0].endswith("Console.WriteLine(md);\n")
