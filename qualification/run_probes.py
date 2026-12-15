#!/usr/bin/env python3
#  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
#  SPDX-License-Identifier: MIT
"""Run the FlexAlloc qualification suite and classify every result.

Every case runs in its own process. Outcomes are compared with expectations.csv:
`predicted` is the outcome expected from the current implementation, recorded
before each change, and `baseline` keeps the prediction made for the original
code. The run fails whenever an assertion is not met, an infrastructure step
breaks, or a negative control goes undetected; failures are never reported as
passes.

Run it from a Visual Studio developer shell whose target architecture matches
--platform, so that cl.exe and MSBuild.exe are on PATH.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree

REPO_ROOT = Path(__file__).resolve().parent.parent
QUALIFICATION_DIR = REPO_ROOT / "qualification"
EXPECTATIONS_PATH = QUALIFICATION_DIR / "expectations.csv"
PROBES_DIR = QUALIFICATION_DIR / "probes"
ANALYSIS_DIR = QUALIFICATION_DIR / "analysis"
CONTROLS_DIR = QUALIFICATION_DIR / "controls"
SRC_DIR = REPO_ROOT / "src"
HEADER_DIR = SRC_DIR  # The single FlexAlloc.h shared by the demo, the tests and the probes.
DEMO_DIR = SRC_DIR / "FlexAlloc.Demo"
TESTS_DIR = SRC_DIR / "FlexAlloc.Tests"

PASS = "PASS"
FAIL = "FAIL"
FAULT = "FAULT"
TIMEOUT = "TIMEOUT"
INCONCLUSIVE = "INCONCLUSIVE"
INFRA = "INFRA"
NOT_IMPLEMENTED = "NOT_IMPLEMENTED"

CONFIGURATIONS = ("Debug", "Release")
PLATFORMS = ("x86", "x64")
KINDS = ("assert", "characterise", "control")
CAPTURE_LIMIT = 1 << 20
DEFAULT_TIMEOUT = 20.0

# Windows reports an unhandled exception as its NTSTATUS code (0xC0000005 for an
# access violation); the CRT's abort() exits with 3.
EXCEPTION_CODE_FLOOR = 0xC0000000
ABORT_EXIT_CODE = 3


class InfraError(Exception):
    """A qualification step could not run; this is never evidence of a defect."""


@dataclass(frozen=True)
class Expectation:
    case_id: str
    kind: str
    review: str
    spec: str
    configs: str
    baseline: str
    predicted: str
    phase: str

    def applies_to(self, configuration: str) -> bool:
        return self.configs in ("all", configuration)


@dataclass
class Observation:
    """What a case produced: an outcome class and, where relevant, an observed token."""

    outcome: str
    observed: str | None = None
    detail: str = ""


@dataclass
class Result:
    case_id: str
    kind: str
    review: str
    spec: str
    baseline: str
    predicted: str
    observed: str
    outcome: str
    prediction_held: bool
    blocking: bool
    detail: str


@dataclass
class ProcessResult:
    argv: list[str]
    returncode: int | None
    timed_out: bool
    output: bytes
    output_bytes: int

    @property
    def text(self) -> str:
        return self.output.decode("utf-8", errors="replace")


@dataclass
class BuildResult:
    ok: bool
    exe: Path | None
    log: str
    log_path: Path


def load_expectations(path: Path) -> list[Expectation]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = [Expectation(**row) for row in csv.DictReader(handle)]
    seen: set[str] = set()
    for row in rows:
        if row.kind not in KINDS:
            raise InfraError(f"{path.name}: unknown kind {row.kind!r} for {row.case_id}")
        if row.configs not in ("all", *CONFIGURATIONS):
            raise InfraError(f"{path.name}: unknown configs {row.configs!r} for {row.case_id}")
        if row.case_id in seen:
            raise InfraError(f"{path.name}: duplicate case {row.case_id}")
        seen.add(row.case_id)
    return rows


def run_process(
    argv: list[str],
    *,
    stdin: bytes = b"",
    env: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    capture_limit: int = CAPTURE_LIMIT,
) -> ProcessResult:
    """Run argv in its own process, keeping at most capture_limit bytes of output.

    The bound matters: the baseline demo spins on EOF and prints without limit.
    """
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
    )
    captured = bytearray()
    total = 0

    def drain() -> None:
        nonlocal total
        while chunk := process.stdout.read1(65536):
            total += len(chunk)
            room = capture_limit - len(captured)
            if room > 0:
                captured.extend(chunk[:room])

    def feed() -> None:
        try:
            process.stdin.write(stdin)
            process.stdin.close()
        except (BrokenPipeError, OSError):
            pass  # The child may exit or crash before reading its input.

    reader = threading.Thread(target=drain, daemon=True)
    writer = threading.Thread(target=feed, daemon=True)
    reader.start()
    writer.start()
    timed_out = False
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        process.wait()
    writer.join(timeout=5)
    reader.join(timeout=5)
    return ProcessResult(argv, process.returncode, timed_out, bytes(captured), total)


def is_abnormal_exit(returncode: int | None) -> bool:
    """True for an unhandled exception, a signal, or abort()."""
    if returncode is None:
        return True
    return returncode < 0 or returncode >= EXCEPTION_CODE_FLOOR or returncode == ABORT_EXIT_CODE


def describe_exit(result: ProcessResult) -> str:
    if result.timed_out:
        return f"timed out after producing {result.output_bytes} bytes"
    code = result.returncode
    if code is not None and code >= EXCEPTION_CODE_FLOOR:
        return f"exit 0x{code:08X}"
    return f"exit {code}"


def suppress_error_dialogs() -> None:
    """Keep crashing children from opening Windows error dialogs; children inherit the mode."""
    if sys.platform == "win32":
        import ctypes

        sem_failcriticalerrors, sem_nogpfaulterrorbox, sem_noopenfileerrorbox = 0x0001, 0x0002, 0x8000
        ctypes.windll.kernel32.SetErrorMode(
            sem_failcriticalerrors | sem_nogpfaulterrorbox | sem_noopenfileerrorbox
        )


class Toolchain:
    """MSVC driven from a developer shell; the shell decides the target architecture."""

    def __init__(self, configuration: str, target: str, work_dir: Path) -> None:
        self.configuration = configuration
        self.target = target
        self.work_dir = work_dir
        self.compiler = "cl, version unknown"

    def compiler_flags(self, *, sanitize: bool = False) -> list[str]:
        flags = ["/nologo", "/W3", "/D_CONSOLE"]
        if self.target == "x86":
            flags.append("/DWIN32")
        if self.configuration == "Debug":
            flags += ["/Od", "/MDd", "/RTC1", "/Z7", "/D_DEBUG"]
        else:
            flags += ["/O2", "/MD", "/DNDEBUG"]
        if sanitize:
            # ASan cannot be combined with /RTC; compile() also turns incremental linking off.
            flags = [flag for flag in flags if not flag.startswith("/RTC")] + ["/fsanitize=address"]
        return flags

    def check_target(self) -> None:
        """Fail early if cl.exe is missing or builds for another architecture; note its version."""
        if shutil.which("cl") is None:
            raise InfraError("cl.exe is not on PATH; run from a Visual Studio developer shell")
        banner = subprocess.run(["cl"], capture_output=True, text=True, errors="replace")
        text = banner.stdout + banner.stderr
        # cl prints its usage line to stdout and its banner to stderr, so find the banner
        # rather than taking the first line. Analysis findings hold only for this version.
        version = re.search(r"Version (\S+) for (\S+)", text)
        if f"for {self.target}" not in text:
            found = version.group(0) if version else "no compiler banner"
            raise InfraError(f"cl.exe does not target {self.target}: {found}")
        if version:
            self.compiler = f"cl {version.group(1)} for {version.group(2)}"

    def compile(
        self,
        name: str,
        sources: list[Path],
        *,
        include_dirs: tuple[Path, ...] = (),
        defines: tuple[str, ...] = (),
        sanitize: bool = False,
    ) -> BuildResult:
        out_dir = self.work_dir / "build" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        exe = out_dir / f"{name}.exe"
        argv = [
            "cl",
            *self.compiler_flags(sanitize=sanitize),
            *(f"/I{path}" for path in include_dirs),
            *(f"/D{define}" for define in defines),
            f"/Fe{exe}",
            f"/Fo{out_dir}{os.sep}",
            *(str(source) for source in sources),
        ]
        if sanitize:
            argv += ["/link", "/INCREMENTAL:NO"]
        return self._record(name, argv, exe, cwd=out_dir)

    def analyze(self, name: str, source: Path, *, include_dirs: tuple[Path, ...] = ()) -> BuildResult:
        """Compile one source under /analyze; analysis warnings never fail the compile."""
        out_dir = self.work_dir / "build" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        argv = [
            "cl",
            *self.compiler_flags(),
            "/analyze",
            "/c",
            *(f"/I{path}" for path in include_dirs),
            f"/Fo{out_dir}{os.sep}",
            str(source),
        ]
        return self._record(name, argv, out_dir / f"{source.stem}.obj", cwd=out_dir)

    def msbuild(self, name: str, project: Path) -> BuildResult:
        """Build an unchanged project file with its own settings, into this run's output."""
        if shutil.which("msbuild") is None:
            raise InfraError("MSBuild.exe is not on PATH; run from a Visual Studio developer shell")
        out_dir = self.work_dir / "build" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        argv = [
            "msbuild",
            str(project),
            "/nologo",
            "/t:Rebuild",
            "/v:normal",
            f"/p:Configuration={self.configuration}",
            f"/p:Platform={'Win32' if self.target == 'x86' else 'x64'}",
            f"/p:OutDir={out_dir}{os.sep}",
            f"/p:IntDir={out_dir / 'obj'}{os.sep}",
        ]
        return self._record(name, argv, out_dir / f"{project.stem}.exe", cwd=REPO_ROOT)

    def _record(self, name: str, argv: list[str], exe: Path, *, cwd: Path) -> BuildResult:
        completed = subprocess.run(argv, capture_output=True, text=True, errors="replace", cwd=cwd)
        log = f"$ {subprocess.list2cmdline(argv)}\n{completed.stdout}{completed.stderr}"
        log_path = self.work_dir / "logs" / f"build-{name}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(log, encoding="utf-8")
        ok = completed.returncode == 0 and exe.is_file()
        return BuildResult(ok, exe if ok else None, log, log_path)


@dataclass
class Context:
    toolchain: Toolchain
    work_dir: Path
    timeout: float
    builds: dict[str, BuildResult] = field(default_factory=dict)

    def build_once(self, key: str, factory: Callable[[], BuildResult]) -> BuildResult:
        if key not in self.builds:
            self.builds[key] = factory()
        return self.builds[key]

    def write_case_log(self, case_id: str, text: str) -> Path:
        path = self.work_dir / "logs" / f"case-{case_id}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


CaseRunner = Callable[[Context, Expectation], Observation]
REGISTRY: dict[str, CaseRunner] = {}


def register(*case_ids: str) -> Callable[[CaseRunner], CaseRunner]:
    def decorate(runner: CaseRunner) -> CaseRunner:
        for case_id in case_ids:
            if case_id in REGISTRY:
                raise RuntimeError(f"case {case_id} registered twice")
            REGISTRY[case_id] = runner
        return runner

    return decorate


def process_log(result: ProcessResult, stdin: bytes = b"") -> str:
    lines = [f"$ {subprocess.list2cmdline(result.argv)}"]
    if stdin:
        lines.append(f"stdin: {len(stdin)} bytes, first 200: {stdin[:200]!r}")
    lines.append(f"result: {describe_exit(result)}; captured {len(result.output)} of {result.output_bytes} bytes")
    lines.append(result.text)
    return "\n".join(lines)


# Exit codes of probes/probe_main.c; anything else is a FAULT.
PROBE_EXIT_OUTCOMES = {0: PASS, 10: FAIL, 11: INCONCLUSIVE, 12: INFRA}

PROBE_CASES = (
    "alloc_basic",
    "release_default",
    "release_align_1mib",
    "release_align_2mib",
    "dealloc_mismatch_pow2",
    "dealloc_nonpow2",
    "alignment_zero",
    "alignment_nonpow2",
    "zero_size_small_alignment",
    "zero_size_large_alignment",
    "overflow_large_alignment",
    "huge_size_small_alignment",
    "committed_capacity",
    "expand_within_page",
    "expand_null",
    "expand_empty",
    "expand_non_shrinking",
    "expand_beyond_reservation",
    "expand_page_to_page",
)


def build_probe(context: Context) -> BuildResult:
    """The probe executable, compiled against src/FlexAlloc.h."""
    return context.build_once(
        "probe",
        lambda: context.toolchain.compile("probe", [PROBES_DIR / "probe_main.c"], include_dirs=(HEADER_DIR,)),
    )


def run_probe_executable(
    context: Context,
    expectation: Expectation,
    build: BuildResult,
    probe_case: str | None = None,
    stdin: bytes = b"",
) -> Observation:
    """Run one probe case; probe_case names a different probe case than the expectation's."""
    if not build.ok:
        raise InfraError(f"probe build failed; see {build.log_path.name}")
    argv = [str(build.exe), probe_case or expectation.case_id]
    result = run_process(argv, stdin=stdin, timeout=context.timeout)
    context.write_case_log(expectation.case_id, process_log(result, stdin=stdin))
    lines = result.text.splitlines()
    details = [line[len("DETAIL "):] for line in lines if line.startswith("DETAIL ")]
    observed = next((line[len("OBSERVED "):].strip() for line in lines if line.startswith("OBSERVED ")), None)
    if result.timed_out:
        outcome = TIMEOUT
    else:
        outcome = PROBE_EXIT_OUTCOMES.get(result.returncode, FAULT)
    if outcome == PASS and expectation.kind == "characterise" and observed is None:
        outcome = INFRA
        details.append("characterisation printed no OBSERVED line")
    if outcome in (FAULT, TIMEOUT):
        details.insert(0, describe_exit(result))
    return Observation(outcome, observed, "; ".join(details))


@register(*PROBE_CASES)
def probe_case(context: Context, expectation: Expectation) -> Observation:
    return run_probe_executable(context, expectation, build_probe(context))


# Two translation units that both include the header. C and C++ copies of the
# header's functions mangle differently, so a mixed pair can link at baseline.
MULTI_TU_SOURCES = {
    "multi_tu_c": ("tu_a.c", "tu_main.c"),
    "multi_tu_cpp": ("tu_a.cpp", "tu_main.cpp"),
    "multi_tu_mixed": ("tu_a.c", "tu_main.cpp"),
}
# C symbols print bare (_allocate on x86); C++ symbols print as a quoted signature.
DUPLICATE_SYMBOL_PATTERN = re.compile(r'LNK2005: (?:"([^"]+)"|(\S+))')


@register(*MULTI_TU_SOURCES)
def multi_tu_case(context: Context, expectation: Expectation) -> Observation:
    sources = [PROBES_DIR / name for name in MULTI_TU_SOURCES[expectation.case_id]]
    build = context.toolchain.compile(expectation.case_id, sources, include_dirs=(HEADER_DIR,))
    if not build.ok:
        duplicates = sorted({quoted or bare for quoted, bare in DUPLICATE_SYMBOL_PATTERN.findall(build.log)})
        if not duplicates:
            raise InfraError(f"build failed without duplicate symbols; see {build.log_path.name}")
        return Observation(FAIL, detail=f"link failed, duplicate symbols: {', '.join(duplicates)}")
    result = run_process([str(build.exe)], timeout=context.timeout)
    context.write_case_log(expectation.case_id, process_log(result))
    if result.timed_out:
        return Observation(TIMEOUT, detail=describe_exit(result))
    if is_abnormal_exit(result.returncode):
        return Observation(FAULT, detail=describe_exit(result))
    if result.returncode != 0:
        return Observation(FAIL, detail=f"linked, but the allocation check {describe_exit(result)}")
    return Observation(PASS, detail="linked and ran")


DEMO_PROJECT = DEMO_DIR / "FlexAlloc.Demo.vcxproj"
ARRAY_SIZE_PATTERN = re.compile(r"Array size: (\d+), capacity: \d+")
# The demo's fgets reads at most 49 bytes, so this line arrives as two commands.
LONG_LINE = b"add 1" + b" " * 44 + b"add 2\n"

DemoCheck = Callable[[str, int], str]


def last_array_size(output: str) -> int | None:
    sizes = ARRAY_SIZE_PATTERN.findall(output)
    return int(sizes[-1]) if sizes else None


def expect_array(size: int, elements: str | None = None, prints: int | None = None) -> DemoCheck:
    """D01: after the input, the printed array has this size (and these elements, and print count)."""

    def check(output: str, returncode: int) -> str:
        if returncode != 0:
            return f"exit {returncode}"
        printed_count = len(ARRAY_SIZE_PATTERN.findall(output))
        if prints is not None and printed_count != prints:
            return f"array printed {printed_count} times; expected {prints}"
        printed = last_array_size(output)
        if printed != size:
            return f"array size {printed} after the input; expected {size}"
        if elements is not None and not re.search(rf"^{re.escape(elements)} *\r?$", output, re.MULTILINE):
            return f"elements {elements!r} not printed"
        return ""

    return check


def expect_clean_exit(output: str, returncode: int) -> str:
    return "" if returncode == 0 else f"exit {returncode}"


@dataclass(frozen=True)
class DemoCase:
    stdin: bytes
    check: DemoCheck
    timeout: float | None = None


DEMO_CASES = {
    "demo_valid": DemoCase(b"add 1\n  add -2  \nprint\nexit\n", expect_array(2, "1 -2")),
    "demo_add_missing": DemoCase(b"add\nprint\nexit\n", expect_array(0)),
    "demo_add_malformed": DemoCase(b"add abc\nprint\nexit\n", expect_array(0)),
    "demo_add_trailing": DemoCase(b"add 5 junk\nprint\nexit\n", expect_array(0)),
    "demo_add_out_of_range": DemoCase(b"add 2147483648\nprint\nexit\n", expect_array(0)),
    "demo_long_line": DemoCase(LONG_LINE + b"print\nexit\n", expect_array(0)),
    "demo_add_limits": DemoCase(
        b"add -2147483648\nadd +2147483647\nprint\nexit\n", expect_array(2, "-2147483648 2147483647")
    ),
    "demo_add_binary": DemoCase(b"add 1\x00extra\nprint\nexit\n", expect_array(0)),
    "demo_add_suffix": DemoCase(b"add 3x\nprint\nexit\n", expect_array(0)),
    "demo_print_extra": DemoCase(b"print abc\nprint\nexit\n", expect_array(0, prints=1)),
    "demo_exit_extra": DemoCase(b"exit abc\nadd 1\nprint\nexit\n", expect_array(1, "1")),
    "demo_eof": DemoCase(b"add 1\n", expect_clean_exit, timeout=5.0),
}


def build_demo(context: Context) -> BuildResult:
    """The unchanged demo, built from its own project file and settings."""
    return context.build_once("demo", lambda: context.toolchain.msbuild("demo", DEMO_PROJECT))


def run_demo(context: Context, expectation: Expectation, build: BuildResult, demo_case: DemoCase) -> Observation:
    if not build.ok:
        raise InfraError(f"demo build failed; see {build.log_path.name}")
    result = run_process([str(build.exe)], stdin=demo_case.stdin, timeout=demo_case.timeout or context.timeout)
    context.write_case_log(expectation.case_id, process_log(result, stdin=demo_case.stdin))
    if result.timed_out:
        return Observation(TIMEOUT, detail=describe_exit(result))
    if is_abnormal_exit(result.returncode):
        return Observation(FAULT, detail=describe_exit(result))
    reason = demo_case.check(result.text, result.returncode)
    return Observation(FAIL, detail=reason) if reason else Observation(PASS)


@register(*DEMO_CASES)
def demo_case_runner(context: Context, expectation: Expectation) -> Observation:
    return run_demo(context, expectation, build_demo(context), DEMO_CASES[expectation.case_id])


# probes/faults.c compiles the demo into its own translation unit and intercepts
# VirtualAlloc and GetProcAddress in process, so each case fails exactly the
# operation it names. Case ids map to the probe's own case names.
FAULT_CASES = {
    "alloc_failure": "alloc-failure",
    "alloc_commit_cleanup": "cleanup",
    "expand_commit_atomic": "atomic",
    "alloc2_unavailable": "no-export",
    "demo_initial_failure": "initial",
    "demo_resize_failure": "resize",
    "demo_resize_move": "move",
    "demo_capacity_overflow": "multiply",
    "demo_doubling_overflow": "double",
    "demo_committed_capacity": "demo-capacity",
}
# The baseline demo reads on after a failed initial allocation, so give it input to act on.
FAULT_STDIN = {"demo_initial_failure": b"add 1\nprint\nexit\n"}


def build_faults(context: Context) -> BuildResult:
    return context.build_once("faults", lambda: context.toolchain.compile("faults", [PROBES_DIR / "faults.c"]))


@register(*FAULT_CASES)
def fault_case(context: Context, expectation: Expectation) -> Observation:
    return run_probe_executable(
        context,
        expectation,
        build_faults(context),
        probe_case=FAULT_CASES[expectation.case_id],
        stdin=FAULT_STDIN.get(expectation.case_id, b""),
    )


@register("virtualalloc2_export")
def virtualalloc2_export(context: Context, expectation: Expectation) -> Observation:
    """A10/Q06: whether this host's KernelBase exports VirtualAlloc2."""
    build = context.build_once("compat", lambda: context.toolchain.compile("compat", [PROBES_DIR / "compat.c"]))
    if not build.ok:
        raise InfraError(f"compat build failed; see {build.log_path.name}")
    result = run_process([str(build.exe)], timeout=context.timeout)
    context.write_case_log(expectation.case_id, process_log(result))
    if result.timed_out:
        return Observation(TIMEOUT, detail=describe_exit(result))
    if is_abnormal_exit(result.returncode):
        return Observation(FAULT, detail=describe_exit(result))
    observed = {0: "present", 2: "absent"}.get(result.returncode)
    if observed is None:
        raise InfraError(f"KernelBase query failed: {describe_exit(result)}")
    return Observation(PASS, observed, detail=result.text.strip())


# probes/measure.c (Q15): measurements rather than contracts. Footprint parity with the
# baseline's reservation is asserted; growth rates and reservation adjacency are recorded.
MEASURE_CASES = {
    "measure_footprint_parity": "footprint-parity",
    "measure_growth_flexalloc": "growth-flexalloc",
    "measure_growth_expand": "growth-expand",
    "measure_growth_heaprealloc": "growth-heaprealloc",
    "measure_adjacency": "adjacency",
}


def build_measure(context: Context) -> BuildResult:
    return context.build_once(
        "measure",
        lambda: context.toolchain.compile("measure", [PROBES_DIR / "measure.c"], include_dirs=(HEADER_DIR,)),
    )


@register(*MEASURE_CASES)
def measure_case(context: Context, expectation: Expectation) -> Observation:
    return run_probe_executable(
        context, expectation, build_measure(context), probe_case=MEASURE_CASES[expectation.case_id]
    )


@dataclass(frozen=True)
class Control:
    """A defect injected at the API boundary by controls/FlexAlloc.h, and the probe that must catch it."""

    target_case: str
    selector: int


# Each target passes against src/FlexAlloc.h and must fail against its control.
CONTROLS = {
    "control_no_release": Control("release_default", 1),
    "control_expand_never": Control("expand_within_page", 2),
    "control_dirty_allocation": Control("alloc_basic", 3),
}


@register(*CONTROLS)
def negative_control(context: Context, expectation: Expectation) -> Observation:
    control = CONTROLS[expectation.case_id]
    build = context.build_once(
        expectation.case_id,
        lambda: context.toolchain.compile(
            expectation.case_id,
            [PROBES_DIR / "probe_main.c"],
            include_dirs=(CONTROLS_DIR,),
            defines=(f"FLEXALLOC_CONTROL={control.selector}",),
        ),
    )
    target = run_probe_executable(context, expectation, build, probe_case=control.target_case)
    detail = f"{control.target_case} under the control: {target.outcome}"
    if target.detail:
        detail += f"; {target.detail}"
    return Observation(target.outcome, target.outcome, detail)


ANALYSIS_WARNING_PATTERN = re.compile(r"warning (C6\d{3})")


def analysis_warnings(log: str, file_name: str) -> list[str]:
    """Code-analysis warnings (C6xxx) that the log reports against one file."""
    found = set()
    for line in log.splitlines():
        match = ANALYSIS_WARNING_PATTERN.search(line)
        if match and file_name.lower() in line.lower():
            found.add(match.group(1))
    return sorted(found)


def analyze_probe(context: Context, name: str) -> BuildResult:
    """analysis/<name>.c compiled under /analyze against src/FlexAlloc.h."""
    key = f"analyze_{name}"
    build = context.build_once(
        key, lambda: context.toolchain.analyze(key, ANALYSIS_DIR / f"{name}.c", include_dirs=(HEADER_DIR,))
    )
    if not build.ok:
        raise InfraError(f"/analyze build failed; see {build.log_path.name}")
    return build


# Each /analyze probe and what its warnings must show: a warning code asserts that the
# code is present, "absent" asserts no C6385 or C6386, and "observe" records warned or
# silent. The probes pin sizes with a branch, because the analyser does not flag a
# symbolic size + 1, which could wrap to zero. The setup controls and sal_control.c show
# that analysis runs and enforces a parameter annotation. The memory_block probes are
# observed only: /analyze on windows-2022 applied _Field_size_bytes_ in none of them, so
# "warned" there would mean that a later analyser has started to.
ANALYSIS_CASES = {
    "analyze_setup_null": ("setup_null", "C6011"),
    "analyze_setup_array": ("setup_array", "C6386"),
    "analyze_sal_control": ("sal_control", "C6386"),
    "analyze_overrun_parameter": ("overrun_parameter", "observe"),
    "analyze_overrun_ordered": ("overrun_ordered", "observe"),
    "analyze_overrun_local": ("overrun_local", "observe"),
    "analyze_growth_clean": ("growth", "absent"),
    "analyze_growth_unchecked": ("growth_unchecked", "observe"),
}
BUFFER_WARNINGS = ("C6385", "C6386")


@register(*ANALYSIS_CASES)
def analysis_case(context: Context, expectation: Expectation) -> Observation:
    """Q13/B02: what the analyser reports for one probe in analysis/."""
    name, mode = ANALYSIS_CASES[expectation.case_id]
    found = analysis_warnings(analyze_probe(context, name).log, f"{name}.c")
    buffer = [code for code in found if code in BUFFER_WARNINGS]
    detail = f"{name}.c: {', '.join(found) or 'no analysis warnings'}"
    if mode == "observe":
        return Observation(PASS, "warned" if buffer else "silent", detail)
    if mode == "absent":
        return Observation(FAIL if buffer else PASS, detail=detail)
    return Observation(PASS if mode in found else FAIL, detail=detail)


@register("analyze_header_warnings")
def analyze_header_warnings(context: Context, expectation: Expectation) -> Observation:
    """Q13/B02: the header itself raises no analysis warning in any probe that includes it."""
    found: set[str] = set()
    for name, _mode in ANALYSIS_CASES.values():
        found |= set(analysis_warnings(analyze_probe(context, name).log, "FlexAlloc.h"))
    return Observation(FAIL if found else PASS, detail=", ".join(sorted(found)))


# AddressSanitizer (Q14). The harness builds its own executables with /fsanitize=address;
# the projects stay unchanged. FlexAlloc.h does no manual poisoning, so ASan knows nothing
# about a block's bounds. The setup control shows that ASan is active in these builds.
ASAN_ERROR_PATTERN = re.compile(r"ERROR: AddressSanitizer: ([A-Za-z-]+)")
STATUS_DLL_NOT_FOUND = 0xC0000135

# Each asan.c case and the report an asserting row requires; None records the report.
ASAN_CASES = {
    "asan_setup_heap": ("setup-heap", "heap-buffer-overflow"),
    "asan_overrun_reserved": ("overrun-reserved", None),
    "asan_use_after_release": ("use-after-release", None),
}


def build_asan(context: Context, name: str, sources: list[Path], include_dirs: tuple[Path, ...] = ()) -> BuildResult:
    build = context.build_once(
        name, lambda: context.toolchain.compile(name, sources, include_dirs=include_dirs, sanitize=True)
    )
    if not build.ok:
        raise InfraError(f"{name} build failed; see {build.log_path.name}")
    return build


def run_asan(argv: list[str], *, stdin: bytes = b"", timeout: float) -> ProcessResult:
    result = run_process(argv, stdin=stdin, timeout=timeout)
    if result.returncode is not None and result.returncode & 0xFFFFFFFF == STATUS_DLL_NOT_FOUND:
        raise InfraError("the ASan runtime DLL was not found; it ships beside cl.exe")
    return result


def asan_report(result: ProcessResult) -> str | None:
    match = ASAN_ERROR_PATTERN.search(result.text)
    return match.group(1) if match else None


def probe_signature(result: ProcessResult) -> str:
    """A probe run's outcome class and OBSERVED line, which ASan must leave unchanged."""
    if result.timed_out:
        return TIMEOUT
    outcome = PROBE_EXIT_OUTCOMES.get(result.returncode, FAULT)
    observed = next((line for line in result.text.splitlines() if line.startswith("OBSERVED ")), "")
    return f"{outcome} {observed}".strip()


@register("asan_allocator_probes")
def asan_allocator_probes(context: Context, expectation: Expectation) -> Observation:
    """Q14/B02: under ASan every allocator probe ends as it does without it, with no report."""
    plain = build_probe(context)
    if not plain.ok:
        raise InfraError(f"probe build failed; see {plain.log_path.name}")
    asan = build_asan(context, "probe-asan", [PROBES_DIR / "probe_main.c"], (HEADER_DIR,))
    changed: list[str] = []
    logs: list[str] = []
    for case in PROBE_CASES:
        with_asan = run_asan([str(asan.exe), case], timeout=context.timeout)
        without = run_process([str(plain.exe), case], timeout=context.timeout)
        logs.append(process_log(with_asan))
        report = asan_report(with_asan)
        if report:
            changed.append(f"{case}: {report}")
        elif probe_signature(with_asan) != probe_signature(without):
            changed.append(f"{case}: {probe_signature(without)} became {probe_signature(with_asan)}")
    context.write_case_log(expectation.case_id, "\n\n".join(logs))
    return Observation(FAIL if changed else PASS, detail="; ".join(changed) or f"{len(PROBE_CASES)} probes unchanged")


@register("asan_demo_cases")
def asan_demo_cases(context: Context, expectation: Expectation) -> Observation:
    """Q14/B02: the demo built with ASan passes every demo case with no report."""
    build = build_asan(context, "demo-asan", [DEMO_DIR / "main.c"])
    failed: list[str] = []
    logs: list[str] = []
    for case_id, demo_case in DEMO_CASES.items():
        result = run_asan([str(build.exe)], stdin=demo_case.stdin, timeout=demo_case.timeout or context.timeout)
        logs.append(f"[{case_id}]\n{process_log(result, stdin=demo_case.stdin)}")
        report = asan_report(result)
        if report:
            failed.append(f"{case_id}: {report}")
        elif result.timed_out or is_abnormal_exit(result.returncode):
            failed.append(f"{case_id}: {describe_exit(result)}")
        elif reason := demo_case.check(result.text, result.returncode):
            failed.append(f"{case_id}: {reason}")
    context.write_case_log(expectation.case_id, "\n\n".join(logs))
    return Observation(FAIL if failed else PASS, detail="; ".join(failed) or f"{len(DEMO_CASES)} demo cases passed")


@register(*ASAN_CASES)
def asan_case(context: Context, expectation: Expectation) -> Observation:
    """Q14/B02: what ASan reports for one asan.c case: a report name, fault or silent."""
    name, required = ASAN_CASES[expectation.case_id]
    build = build_asan(context, "asan", [PROBES_DIR / "asan.c"], (HEADER_DIR,))
    result = run_asan([str(build.exe), name], timeout=context.timeout)
    context.write_case_log(expectation.case_id, process_log(result))
    if result.timed_out:
        return Observation(TIMEOUT, detail=describe_exit(result))
    if result.returncode == 12:
        raise InfraError(f"asan.c could not set up {name}")
    observed = asan_report(result) or ("fault" if is_abnormal_exit(result.returncode) else "silent")
    if required:
        return Observation(PASS if observed == required else FAIL, detail=f"{observed}; {describe_exit(result)}")
    return Observation(PASS, observed, detail=describe_exit(result))


MSBUILD_NAMESPACE = {"msb": "http://schemas.microsoft.com/developer/msbuild/2003"}


@register("header_identity")
def header_identity(context: Context, expectation: Expectation) -> Observation:
    """T4: how many copies of the header the demo and the tests compile, and whether they agree."""
    copies = sorted(SRC_DIR.rglob("FlexAlloc.h"))
    if not copies:
        raise InfraError("no FlexAlloc.h under src")
    names = ", ".join(str(path.relative_to(REPO_ROOT)) for path in copies)
    if len(copies) == 1:
        return Observation(PASS, "single", detail=names)
    identical = len({path.read_bytes() for path in copies}) == 1
    return Observation(PASS, "identical" if identical else "different", detail=names)


@register("tests_header_reference")
def tests_header_reference(context: Context, expectation: Expectation) -> Observation:
    """T4: every ClInclude in the tests project points at an existing file."""
    project = TESTS_DIR / "FlexAlloc.Tests.vcxproj"
    root = ElementTree.parse(project).getroot()
    includes = [item.get("Include", "") for item in root.iterfind(".//msb:ClInclude", MSBUILD_NAMESPACE)]
    dangling = [include for include in includes if not (project.parent / include.replace("\\", "/")).is_file()]
    if dangling:
        return Observation(PASS, "dangling", detail=f"missing: {', '.join(dangling)}")
    return Observation(PASS, "resolves")


# Diagnostics looked for in the unchanged demo's MSBuild log.
BUILD_DIAGNOSTICS = {
    "build_c4996": "warning C4996",
    "build_lnk4075_debug": "warning LNK4075",
    "build_lnk4075_release": "warning LNK4075",
}


@register(*BUILD_DIAGNOSTICS)
def build_diagnostic(context: Context, expectation: Expectation) -> Observation:
    build = build_demo(context)
    if not build.ok:
        raise InfraError(f"demo build failed; see {build.log_path.name}")
    marker = BUILD_DIAGNOSTICS[expectation.case_id]
    lines = sorted({line.strip() for line in build.log.splitlines() if marker in line})
    if lines:
        return Observation(PASS, "present", detail=f"{len(lines)} distinct line(s), first: {lines[0][:200]}")
    return Observation(PASS, "absent")


def judge(expectation: Expectation, observation: Observation) -> Result:
    if expectation.kind == "assert":
        observed = observation.outcome
        blocking = observation.outcome != PASS
    elif expectation.kind == "characterise":
        observed = observation.observed or observation.outcome
        blocking = observation.outcome != PASS
    else:  # control: the mutation must be detected by the targeted probe
        observed = observation.observed or observation.outcome
        blocking = observed != expectation.predicted
    return Result(
        case_id=expectation.case_id,
        kind=expectation.kind,
        review=expectation.review,
        spec=expectation.spec,
        baseline=expectation.baseline,
        predicted=expectation.predicted,
        observed=observed,
        outcome=observation.outcome,
        prediction_held=observed == expectation.predicted,
        blocking=blocking or observation.outcome in (INFRA, NOT_IMPLEMENTED),
        detail=observation.detail,
    )


def evaluate(context: Context, expectation: Expectation) -> Result:
    runner = REGISTRY.get(expectation.case_id)
    if runner is None:
        observation = Observation(NOT_IMPLEMENTED, detail="no runner registered")
    else:
        try:
            observation = runner(context, expectation)
        except InfraError as error:
            observation = Observation(INFRA, detail=str(error))
        except Exception:  # noqa: BLE001 - a broken runner must be reported, not crash the run
            observation = Observation(INFRA, detail=traceback.format_exc(limit=3).strip())
    return judge(expectation, observation)


def unregistered_predictions(all_expectations: list[Expectation]) -> list[Result]:
    """Runners without a pre-registered prediction break the evidence-first rule."""
    known = {expectation.case_id for expectation in all_expectations}
    return [
        Result(
            case_id=case_id,
            kind="unknown",
            review="",
            spec="",
            baseline="",
            predicted="",
            observed=INFRA,
            outcome=INFRA,
            prediction_held=False,
            blocking=True,
            detail="runner has no pre-registered prediction in expectations.csv",
        )
        for case_id in sorted(set(REGISTRY) - known)
    ]


def escape_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def write_reports(output: Path, metadata: dict[str, str], results: list[Result]) -> None:
    (output / "results.json").write_text(
        json.dumps({"metadata": metadata, "results": [asdict(r) for r in results]}, indent=2),
        encoding="utf-8",
    )
    lines = [
        f"# Qualification results: {metadata['configuration']} / {metadata['platform']}",
        "",
        f"Host: {metadata['host']}. Compiler: {metadata['compiler']}. "
        "Failures are listed as failures; 'Prediction' shows whether "
        "the recorded prediction for the current code held. 'Baseline' is the original prediction.",
        "",
        "| Case | Kind | Review | Spec | Baseline | Predicted | Observed | Prediction | Blocking | Detail |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.case_id} | {r.kind} | {r.review} | {r.spec} | {r.baseline} | {r.predicted} | {r.observed} | "
            f"{'held' if r.prediction_held else 'missed'} | {'yes' if r.blocking else 'no'} | "
            f"{escape_cell(r.detail)} |"
        )
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--configuration", choices=CONFIGURATIONS, required=True)
    parser.add_argument("--platform", choices=PLATFORMS, required=True)
    parser.add_argument("--output", type=Path, help="defaults to qualification/out/<configuration>-<platform>")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="per-case timeout in seconds")
    parser.add_argument("--case", action="append", dest="cases", help="run only this case (repeatable)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    output = (args.output or QUALIFICATION_DIR / "out" / f"{args.configuration}-{args.platform}").resolve()
    output.mkdir(parents=True, exist_ok=True)
    all_expectations = load_expectations(EXPECTATIONS_PATH)
    selected = [e for e in all_expectations if e.applies_to(args.configuration)]
    if args.cases:
        unknown = set(args.cases) - {e.case_id for e in all_expectations}
        if unknown:
            raise SystemExit(f"unknown case(s): {', '.join(sorted(unknown))}")
        selected = [e for e in selected if e.case_id in args.cases]

    suppress_error_dialogs()
    toolchain = Toolchain(args.configuration, args.platform, output)
    context = Context(toolchain, output, args.timeout)
    try:
        toolchain.check_target()
        results = [evaluate(context, expectation) for expectation in selected]
    except InfraError as error:
        results = [judge(e, Observation(INFRA, detail=str(error))) for e in selected]
    results += unregistered_predictions(all_expectations)

    metadata = {
        "configuration": args.configuration,
        "platform": args.platform,
        "host": platform.platform(),
        "compiler": toolchain.compiler,
        "python": platform.python_version(),
    }
    write_reports(output, metadata, results)
    blocking = [r for r in results if r.blocking]
    missed = [r for r in results if not r.prediction_held]
    print(f"{len(results)} cases, {len(blocking)} blocking, {len(missed)} predictions missed")
    for r in results:
        print(f"  {r.case_id:32} {r.observed:16} predicted {r.predicted:16} {'BLOCKING' if r.blocking else ''}")
    print(f"reports: {output / 'summary.md'}")
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
