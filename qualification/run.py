"""Run from a VS 2022 developer prompt: python qualification/run.py Debug x86."""
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
HERE = ROOT / "qualification"
OUT = ROOT / "TestResults" / "qualification"
OUT.mkdir(parents=True, exist_ok=True)
config, arch = sys.argv[1:]
if config not in ("Debug", "Release") or arch not in ("x86", "x64"):
    sys.exit("Expected Debug|Release x86|x64")
if os.getenv("VSCMD_ARG_TGT_ARCH") != arch:
    sys.exit("Wrong VS developer prompt architecture")
flags = (["/MDd", "/Od", "/D_DEBUG", "/RTC1"] if config == "Debug"
         else ["/MD", "/O2", "/DNDEBUG"])
cl = ["cl", "/nologo", "/W3", *flags, f"/I{SRC}"]
summary = OUT / "results.txt"
summary.write_text("")
errors = []


def record(name, prediction, outcome, code, output=""):
    line = f"CASE {name} expected={prediction} actual={outcome} exit={code} {output[:160]!r}"
    print(line, flush=True)
    with summary.open("a", encoding="utf-8") as log:
        print(line, file=log)
    if outcome not in ("PASS", "OBSERVED"):
        errors.append(name)


def build(name, args, link=False):
    log = OUT / f"{name}.txt"
    with log.open("wb") as stream:
        result = subprocess.run(args, cwd=OUT, stdout=stream, stderr=subprocess.STDOUT)
    output = log.read_text(errors="replace")
    for line in output.splitlines():
        if "warning " in line or "error " in line:
            print(line)
    duplicate = link and "LNK2005" in output and "LNK1169" in output
    outcome = "PASS" if not result.returncode else "FAIL" if duplicate else "INFRA"
    record(name, "FAIL" if link else "PASS", outcome, result.returncode)
    return not result.returncode


def run(name, args, prediction, data=None, check=None):
    # EOF on the original demo produces an unbounded prompt loop.
    eof = name == "eof"
    log = OUT / f"{name}.txt"
    with log.open("wb") as stream:
        try:
            result = subprocess.run(args, cwd=OUT, input=data, timeout=3 if eof else 10,
                                    stdout=subprocess.DEVNULL if eof else stream,
                                    stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired:
            record(name, prediction, "TIMEOUT" if eof else "INFRA", "-")
            return
    output = log.read_text(errors="replace")
    code = result.returncode
    if code == 0:
        outcome = "PASS" if check is None or check(output) else "FAIL"
    elif code & 0xffffffff == 0xc0000005:
        outcome = "FAULT"
    else:
        outcome = {1: "FAIL", 2: "INCONCLUSIVE"}.get(code, "INFRA")
    record(name, prediction, outcome, code, output if data is None else "")


if build("compat-build", [*cl, HERE / "compat.c", "/Fe:compat.exe"]):
    run("compat", [OUT / "compat.exe"], "PASS")

if build("probe-build", [*cl, HERE / "probe.c", "/Fe:probe.exe"]):
    for prediction, names in {
        "PASS": "basic release invalid-align zero-size within empty beyond",
        "FAIL": "large1 large2 zero-align overflow capacity shrink growth",
        "FAULT": "null",
    }.items():
        for case in names.split():
            run(case, [OUT / "probe.exe", case], prediction)

for mode in ("TC", "TP"):
    if build(mode, [*cl, f"/{mode}", HERE / "link_main.c", HERE / "link_other.c",
                    f"/Fe:{mode}.exe"], link=True):
        run(mode + "-run", [OUT / f"{mode}.exe"], "PASS")

if build("solution", ["msbuild", SRC / "FlexAlloc.sln", "/t:Rebuild",
                      f"/p:Configuration={config}", f"/p:Platform={arch}"]):
    demos = list(SRC.rglob("FlexAlloc.Demo.exe"))
    if len(demos) != 1:
        sys.exit(f"Expected one freshly built demo, found {demos}")
    demo = demos[0]
    for name, commands, values in [
        ("valid", "  add -7  \nadd +4\n", [-7, 4]),
        ("limits", "add -2147483648\nadd +2147483647\n", [-2147483648, 2147483647]),
        ("binary", "add 1\x00extra\n", []),
        ("missing", "add\n", []),
        ("malformed", "add xyz\n", []),
        ("range", "add 2147483648\n", []),
        ("trailing", "add 5 extra\n", []),
        ("suffix", "add 3x\n", []),
        ("print-extra", "print abc\n", []),
        ("exit-extra", "exit abc\n", []),
        ("long", "add 1".ljust(49) + "add 2\n", []),
    ]:
        def correct(output):
            arrays = re.findall(r"Array size: (\d+), capacity: \d+\n([^\n]*)\n", output)
            return arrays == [(str(len(values)), "".join(f"{n} " for n in values))]
        run(name, [demo], "PASS" if name in ("valid", "limits") else "FAIL",
            (commands + "print\nexit\n").encode(), correct)
    run("eof", [demo], "TIMEOUT", b"")

if build("fault-build", [*cl, HERE / "faults.c", "/Fe:faults.exe"]):
    run("no-export", [OUT / "faults.exe", "no-export"], "PASS")
    for case in ("initial", "resize", "move", "cleanup", "atomic", "multiply", "double", "demo-capacity"):
        prediction = "PASS" if case in ("resize", "move") else "FAULT" if case in ("initial", "double") else "FAIL"
        run(case, [OUT / "faults.exe", case], prediction, b"add 1\nexit\n" if case == "initial" else None)

sys.exit(bool(errors))
