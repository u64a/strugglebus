"""CRAP per method for the Android app, from the JaCoCo report of its unit tests.

A report, not a gate: it prints a summary, writes the full table, and exits 0
whatever it finds. Only a missing or empty report is an error.

    CRAP = complexity^2 * (1 - coverage)^3 + complexity

as in windows/quality-gate.ps1. Per compiled method, from JaCoCo's XML:
  complexity  JaCoCo's COMPLEXITY counter (missed + covered), the cyclomatic
              complexity of the byte code after JaCoCo's Kotlin filters;
  coverage    the method's LINE counter, covered / (missed + covered), which
              is how the Windows gate measures it.

Methods are put in one of these groups:
  ui/compose   takes a Composer parameter: a @Composable function or lambda,
               rewritten by the Compose compiler, not reachable by unit tests;
  ui/other     any other lambda inside a file that has Compose code: onClick
               handlers, LazyColumn builders, remember blocks and the like;
  viewmodel    a *ViewModel class;
  platform     code that needs a device: the Activity, the Application and the
               Android Keystore stores;
  logic        everything else (core/, the *Logic.kt files and similar).

From app/, after the coverage task:

    ./gradlew --no-daemon :app:createDebugUnitTestCoverageReport
    python quality-report.py
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

DEFAULT_REPORT = Path("app/build/reports/coverage/test/debug/report.xml")
DEFAULT_OUT = Path("app/build/reports/crap")
DEFAULT_SOURCES = Path("app/src/main/java")
COMPOSER = "Landroidx/compose/runtime/Composer;"
GENERATED_CLASSES = re.compile(r"(^|/)(BuildConfig|R|R\$.*)$")
PLATFORM_FILES = {
    "MainActivity.kt",
    "StruggleBusApplication.kt",
    "AndroidCredentialStore.kt",
    "AndroidProfileStore.kt",
    "AndroidOperatorGrantStore.kt",
}
GROUPS = ("logic", "platform", "viewmodel", "ui/other", "ui/compose")
THRESHOLDS = (10, 20, 30)


@dataclass
class Row:
    file: str
    name: str
    group: str
    line: int
    complexity: int
    lines: int
    lines_hit: int
    branches: int
    branches_hit: int

    @property
    def coverage(self) -> float:
        return self.lines_hit / self.lines if self.lines else 0.0

    @property
    def crap(self) -> float:
        c = self.complexity
        return c * c * (1 - self.coverage) ** 3 + c


def counters(node: ET.Element) -> dict[str, tuple[int, int]]:
    """{type: (missed, covered)} for a node's own counters."""
    return {
        c.get("type"): (int(c.get("missed")), int(c.get("covered")))
        for c in node.findall("counter")
    }


def readable(class_name: str, method: str) -> str:
    """BusMonitorScreenKt$MonitorTab$2$1.invoke -> MonitorTab {lambda}."""
    simple = class_name.rsplit("/", 1)[-1]
    if "$$inlined$" in simple:
        simple, _, what = simple.partition("$$inlined$")
        inlined = f" {{inlined {what.split('$')[0]}}}"
        return readable(simple.rsplit("$", 1)[0] if simple.endswith("$invoke") else simple, "invoke") + inlined
    method = re.sub(r"-[0-9A-Za-z_]{7}$", "", method)  # inline-class mangling
    method = re.sub(r"\$app_\w+$", "", method)  # internal-name mangling
    synthetic = re.match(r"^(\w+?)\$lambda\$\d+$", method)  # a lambda compiled to a static method
    if synthetic:
        owner = readable(class_name, "x").removesuffix("x")
        return f"{owner}{synthetic.group(1)} {{lambda}}"
    parts = simple.split("$")
    if parts[0] == "ComposableSingletons":
        return f"{parts[1]} {parts[2] if len(parts) > 2 else ''} {{composable lambda}}".replace("  ", " ")
    outer = [p for p in parts[1:] if not p.isdigit()]
    head = "" if parts[0].endswith("Kt") else parts[0]
    if not outer:
        return f"{head}.{method}" if head else method
    lambda_tag = " {lambda}" if parts[-1].isdigit() or method in ("invoke", "invokeSuspend") else ""
    path = ".".join(([head] if head else []) + outer)
    if lambda_tag:
        return path + lambda_tag
    return f"{path}.{method}"


def group_of(file: str, class_name: str, method: str, desc: str, compose_files: set[str]) -> str:
    simple = class_name.rsplit("/", 1)[-1]
    top = simple.split("$")[0]
    if COMPOSER in desc:
        return "ui/compose"
    if file.split("/")[-1] in PLATFORM_FILES:
        return "platform"
    if top.endswith("ViewModel"):
        return "viewmodel"
    is_lambda = "$" in simple or top == "ComposableSingletons" or "$lambda$" in method
    if file in compose_files and is_lambda:
        return "ui/other"
    return "logic"


def own_file(pkg: str, cls: ET.Element, files_of: dict[str, str]) -> str:
    """The app source file a class belongs to. Code Kotlin inlined from a
    library (LazyDsl.kt, Comparisons.kt) is put under the class it was
    inlined into."""
    name = cls.get("name")
    if "$$inlined$" in name:
        outer = name.split("$$inlined$")[0]
        while outer and outer not in files_of:
            outer = outer.rsplit("$", 1)[0] if "$" in outer else ""
        if outer:
            return files_of[outer]
    return f"{pkg}/{cls.get('sourcefilename')}"


def load(report: Path, sources: Path) -> tuple[list[Row], dict[str, tuple[int, int]], dict[str, tuple[int, int]]]:
    root = ET.parse(report).getroot()
    files_of = {
        cls.get("name"): f"{package.get('name')}/{cls.get('sourcefilename')}"
        for package in root.iter("package") for cls in package.findall("class")
        if "$$inlined$" not in cls.get("name")
    }
    raw = []
    compose_files: set[str] = set()
    files_lines: dict[str, tuple[int, int]] = {}
    files_branches: dict[str, tuple[int, int]] = {}
    for package in root.iter("package"):
        pkg = package.get("name")
        for source in package.findall("sourcefile"):
            key = f"{pkg}/{source.get('name')}"
            if not (sources / key).is_file():
                continue  # a library file whose code was inlined; counted with its methods
            own = counters(source)
            files_lines[key] = own.get("LINE", (0, 0))
            files_branches[key] = own.get("BRANCH", (0, 0))
        for cls in package.findall("class"):
            name = cls.get("name")
            if GENERATED_CLASSES.search(name):
                continue
            file = own_file(pkg, cls, files_of)
            for method in cls.findall("method"):
                own = counters(method)
                lm, lc = own.get("LINE", (0, 0))
                if lm + lc == 0:
                    continue
                desc = method.get("desc")
                if COMPOSER in desc:
                    compose_files.add(file)
                raw.append((file, name, method, own, desc))
    rows = []
    for file, name, method, own, desc in raw:
        lm, lc = own["LINE"]
        bm, bc = own.get("BRANCH", (0, 0))
        xm, xc = own.get("COMPLEXITY", (0, 1))
        rows.append(Row(
            file=file.split("com/strugglebus/app/", 1)[-1],
            name=readable(name, method.get("name")),
            group=group_of(file, name, method.get("name"), desc, compose_files),
            line=int(method.get("line") or 0),
            complexity=max(1, xm + xc),
            lines=lm + lc,
            lines_hit=lc,
            branches=bm + bc,
            branches_hit=bc,
        ))
    strip = lambda d: {k.split("com/strugglebus/app/", 1)[-1]: v for k, v in d.items()}
    return rows, strip(files_lines), strip(files_branches)


def pct(hit: int, total: int) -> str:
    return f"{100 * hit / total:.1f}%" if total else "n/a"


def summarise(label: str, rows: list[Row]) -> str:
    if not rows:
        return f"{label:<12} no methods"
    lines = sum(r.lines for r in rows)
    hit = sum(r.lines_hit for r in rows)
    br = sum(r.branches for r in rows)
    bh = sum(r.branches_hit for r in rows)
    worst = max(rows, key=lambda r: r.crap)
    over = " ".join(f">={t}:{sum(r.crap >= t for r in rows)}" for t in THRESHOLDS)
    return (f"{label:<12} {len(rows):>4} methods  lines {pct(hit, lines):>6} of {lines:>5}"
            f"  branches {pct(bh, br):>6} of {br:>4}  max CRAP {worst.crap:7.1f}  {over}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="JaCoCo XML report")
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES, help="the app's Kotlin source root")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="folder for the full tables")
    parser.add_argument("--top", type=int, default=20, help="how many of the worst methods to print")
    args = parser.parse_args(argv)

    if not args.report.is_file():
        print(f"No JaCoCo report at {args.report}. Run "
              "./gradlew --no-daemon :app:createDebugUnitTestCoverageReport first.", file=sys.stderr)
        return 1
    rows, file_lines, file_branches = load(args.report, args.sources)
    if not rows:
        print("The coverage report measured no methods.", file=sys.stderr)
        return 1
    rows.sort(key=lambda r: (-r.crap, r.file, r.line))

    args.out.mkdir(parents=True, exist_ok=True)
    with open(args.out / "crap-methods.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["crap", "group", "file", "line", "method", "complexity",
                    "line_coverage", "lines", "lines_hit", "branches", "branches_hit"])
        for r in rows:
            w.writerow([f"{r.crap:.2f}", r.group, r.file, r.line, r.name, r.complexity,
                        f"{r.coverage:.3f}", r.lines, r.lines_hit, r.branches, r.branches_hit])

    by_file: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_file[r.file].append(r)
    with open(args.out / "crap-files.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "methods", "lines", "lines_hit", "branches", "branches_hit",
                    "ui_method_lines", "ui_share", "max_crap", "methods_crap_10_plus"])
        for file in sorted(by_file):
            fr = by_file[file]
            lm, lc = file_lines.get(file, (0, 0))
            bm, bc = file_branches.get(file, (0, 0))
            method_lines = sum(r.lines for r in fr)
            ui = sum(r.lines for r in fr if r.group.startswith("ui/"))
            w.writerow([file, len(fr), lm + lc, lc, bm + bc, bc, ui,
                        f"{ui / method_lines:.3f}" if method_lines else "0",
                        f"{max(r.crap for r in fr):.2f}", sum(r.crap >= 10 for r in fr)])

    total_lines = sum(m + c for m, c in file_lines.values())
    total_hit = sum(c for _, c in file_lines.values())
    total_br = sum(m + c for m, c in file_branches.values())
    total_bh = sum(c for _, c in file_branches.values())
    worst = rows[0]
    print(f"CRAP report: {len(rows)} methods in {len(by_file)} files, line coverage "
          f"{pct(total_hit, total_lines)} ({total_hit}/{total_lines}), branch coverage "
          f"{pct(total_bh, total_br)} ({total_bh}/{total_br})")
    print(f"highest CRAP {worst.crap:.1f}: {worst.file} {worst.name}")
    print("methods at or over: " + ", ".join(
        f"CRAP {t}: {sum(r.crap >= t for r in rows)}" for t in THRESHOLDS))
    ui_files = {f for f, fr in by_file.items() if any(r.group == "ui/compose" for r in fr)}
    for label, chosen in (("files with Compose code", ui_files),
                          ("files without Compose code", set(file_lines) - ui_files)):
        lh = sum(file_lines[f][1] for f in chosen)
        lt = sum(sum(file_lines[f]) for f in chosen)
        bh = sum(file_branches[f][1] for f in chosen)
        bt = sum(sum(file_branches[f]) for f in chosen)
        print(f"{label}: {len(chosen)} files, line coverage {pct(lh, lt)} ({lh}/{lt}), "
              f"branch coverage {pct(bh, bt)} ({bh}/{bt})")
    print()
    print("by group (lines and branches summed over methods, so a line shared by a")
    print("function and a lambda on it counts twice; the file figures above do not):")
    print(summarise("all", rows))
    for g in GROUPS:
        print(summarise(g, [r for r in rows if r.group == g]))
    print(summarise("not ui", [r for r in rows if not r.group.startswith("ui/")]))
    print()
    print(f"worst {args.top}:")
    for r in rows[:args.top]:
        print(f"  {r.crap:7.1f}  cx {r.complexity:>3}  cov {r.coverage:4.0%}  {r.group:<11} "
              f"{r.file}:{r.line} {r.name}")
    print()
    print(f"full tables: {args.out / 'crap-methods.csv'} and {args.out / 'crap-files.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
