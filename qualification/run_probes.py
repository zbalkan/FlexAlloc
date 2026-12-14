#!/usr/bin/env python3
#  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
#  SPDX-License-Identifier: MIT
"""Run the FlexAlloc baseline qualification probes and classify every result.

Every case runs in its own process. Outcomes are compared with the predictions
pre-registered in expectations.csv. The run fails whenever an assertion is not
met, an infrastructure step breaks, or a negative control goes undetected;
expected failures are reported as failures, never as passes.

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
DEMO_DIR = REPO_ROOT / "src" / "FlexAlloc.Demo"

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

    def compiler_flags(self) -> list[str]:
        flags = ["/nologo", "/W3", "/D_CONSOLE"]
        if self.target == "x86":
            flags.append("/DWIN32")
        if self.configuration == "Debug":
            flags += ["/Od", "/MDd", "/RTC1", "/Z7", "/D_DEBUG"]
        else:
            flags += ["/O2", "/MD", "/DNDEBUG"]
        return flags

    def check_target(self) -> None:
        """Fail early if cl.exe is missing or builds for another architecture."""
        if shutil.which("cl") is None:
            raise InfraError("cl.exe is not on PATH; run from a Visual Studio developer shell")
        banner = subprocess.run(["cl"], capture_output=True, text=True, errors="replace")
        text = banner.stdout + banner.stderr
        if f"for {self.target}" not in text:
            first_line = text.strip().splitlines()[0] if text.strip() else "no banner"
            raise InfraError(f"cl.exe does not target {self.target}: {first_line}")

    def compile(
        self,
        name: str,
        sources: list[Path],
        *,
        include_dirs: tuple[Path, ...] = (),
        forced_includes: tuple[Path, ...] = (),
    ) -> BuildResult:
        out_dir = self.work_dir / "build" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        exe = out_dir / f"{name}.exe"
        argv = [
            "cl",
            *self.compiler_flags(),
            *(f"/I{path}" for path in include_dirs),
            *(f"/FI{path}" for path in forced_includes),
            f"/Fe{exe}",
            f"/Fo{out_dir}{os.sep}",
            *(str(source) for source in sources),
        ]
        return self._record(name, argv, exe, cwd=out_dir)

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


def process_log(result: ProcessResult, stdin: bytes = b"", env_overrides: dict[str, str] | None = None) -> str:
    lines = [f"$ {subprocess.list2cmdline(result.argv)}"]
    if env_overrides:
        lines.append(f"environment: {env_overrides}")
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
    """The probe executable, compiled against the demo's unchanged header."""
    return context.build_once(
        "probe",
        lambda: context.toolchain.compile("probe", [PROBES_DIR / "probe_main.c"], include_dirs=(DEMO_DIR,)),
    )


def with_environment(overrides: dict[str, str] | None) -> dict[str, str] | None:
    return {**os.environ, **overrides} if overrides else None


def run_probe_executable(
    context: Context,
    expectation: Expectation,
    build: BuildResult,
    env_overrides: dict[str, str] | None = None,
    probe_case: str | None = None,
) -> Observation:
    """Run one probe case; probe_case names a different probe case than the expectation's."""
    if not build.ok:
        raise InfraError(f"probe build failed; see {build.log_path.name}")
    argv = [str(build.exe), probe_case or expectation.case_id]
    result = run_process(argv, env=with_environment(env_overrides), timeout=context.timeout)
    context.write_case_log(expectation.case_id, process_log(result, env_overrides=env_overrides))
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
    build = context.toolchain.compile(expectation.case_id, sources, include_dirs=(DEMO_DIR,))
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


def expect_array(size: int, elements: str | None = None) -> DemoCheck:
    """D01: after the input, the printed array has this size (and these elements)."""

    def check(output: str, returncode: int) -> str:
        if returncode != 0:
            return f"exit {returncode}"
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
    "demo_eof": DemoCase(b"add 1\n", expect_clean_exit, timeout=5.0),
}


def build_demo(context: Context) -> BuildResult:
    """The unchanged demo, built from its own project file and settings."""
    return context.build_once("demo", lambda: context.toolchain.msbuild("demo", DEMO_PROJECT))


def run_demo(
    context: Context,
    expectation: Expectation,
    build: BuildResult,
    demo_case: DemoCase,
    env_overrides: dict[str, str] | None = None,
) -> Observation:
    if not build.ok:
        raise InfraError(f"demo build failed; see {build.log_path.name}")
    result = run_process(
        [str(build.exe)],
        stdin=demo_case.stdin,
        env=with_environment(env_overrides),
        timeout=demo_case.timeout or context.timeout,
    )
    context.write_case_log(
        expectation.case_id, process_log(result, stdin=demo_case.stdin, env_overrides=env_overrides)
    )
    if result.timed_out:
        return Observation(TIMEOUT, detail=describe_exit(result))
    if is_abnormal_exit(result.returncode):
        return Observation(FAULT, detail=describe_exit(result))
    reason = demo_case.check(result.text, result.returncode)
    return Observation(FAIL, detail=reason) if reason else Observation(PASS)


@register(*DEMO_CASES)
def demo_case_runner(context: Context, expectation: Expectation) -> Observation:
    return run_demo(context, expectation, build_demo(context), DEMO_CASES[expectation.case_id])


FAULT_SHIM = PROBES_DIR / "fault_shim.h"
FAIL_AT_VARIABLE = "FLEXALLOC_FAIL_VIRTUALALLOC_AT"


def build_fault_probe(context: Context) -> BuildResult:
    """The probe with every VirtualAlloc call routed through the fault shim."""
    return context.build_once(
        "probe_fault",
        lambda: context.toolchain.compile(
            "probe_fault",
            [PROBES_DIR / "probe_main.c"],
            include_dirs=(DEMO_DIR,),
            forced_includes=(FAULT_SHIM,),
        ),
    )


def build_fault_demo(context: Context) -> BuildResult:
    """The unchanged demo source with the fault shim forced in; compiled with cl, not MSBuild."""
    return context.build_once(
        "demo_fault",
        lambda: context.toolchain.compile("demo_fault", [DEMO_DIR / "main.c"], forced_includes=(FAULT_SHIM,)),
    )


@register("alloc_failure")
def alloc_failure(context: Context, expectation: Expectation) -> Observation:
    return run_probe_executable(context, expectation, build_fault_probe(context), {FAIL_AT_VARIABLE: "1"})


def expect_rejected_or_terminated(output: str, returncode: int) -> str:
    """D02 after a failed initial allocation: exit with an error, or reject the add."""
    if returncode != 0:
        return ""
    printed = last_array_size(output)
    return "" if printed == 0 else f"array size {printed} without a backing allocation"


# The demo grows in place up to one page (1024 ints) without calling VirtualAlloc,
# so the 1025th add is the first that needs the second VirtualAlloc call.
RESIZE_FAILURE_ELEMENTS = 1025


def expect_resize_rejected(output: str, returncode: int) -> str:
    """D02 after a failed resize: the add is rejected and the array keeps its elements."""
    reason = expect_array(RESIZE_FAILURE_ELEMENTS - 1)(output, returncode)
    if reason:
        return reason
    if f"Failed to add element {RESIZE_FAILURE_ELEMENTS - 1}" not in output:
        return "failed add not reported"
    return ""


FAULT_DEMO_CASES = {
    "demo_initial_failure": ("1", DemoCase(b"add 1\nprint\nexit\n", expect_rejected_or_terminated)),
    "demo_resize_failure": (
        "2",
        DemoCase(
            b"".join(f"add {i}\n".encode() for i in range(RESIZE_FAILURE_ELEMENTS)) + b"print\nexit\n",
            expect_resize_rejected,
        ),
    ),
}


@register(*FAULT_DEMO_CASES)
def fault_demo_case(context: Context, expectation: Expectation) -> Observation:
    fail_at, demo_case = FAULT_DEMO_CASES[expectation.case_id]
    return run_demo(context, expectation, build_fault_demo(context), demo_case, {FAIL_AT_VARIABLE: fail_at})


@dataclass(frozen=True)
class Mutation:
    """A deliberate defect in a copy of the demo's header, and the probe that must catch it."""

    target_case: str
    anchor: str
    replacement: str


# Each target passes against the unchanged header and must fail against its mutant.
CONTROLS = {
    "control_no_release": Mutation(
        "release_default",
        "VirtualFree(block.ptr, 0, MEM_RELEASE);",
        "(void)0; /* control: release dropped */",
    ),
    "control_expand_never": Mutation(
        "expand_within_page",
        "return 1;",
        "return 0; /* control: growth always refused */",
    ),
    "control_dirty_allocation": Mutation(
        "alloc_basic",
        "result.size = size;",
        "result.size = size; /* control: non-zero initial bytes */ "
        "{ unsigned char* dirty = (unsigned char*)result.ptr; "
        "for (size_t i = 0; i < size; ++i) { dirty[i] = 0xCD; } }",
    ),
}


def build_mutant(context: Context, control_id: str, mutation: Mutation) -> BuildResult:
    header = (DEMO_DIR / "FlexAlloc.h").read_text(encoding="utf-8")
    occurrences = header.count(mutation.anchor)
    if occurrences != 1:
        raise InfraError(f"mutation anchor {mutation.anchor!r} found {occurrences} times; expected once")
    mutant_dir = context.work_dir / "mutants" / control_id
    mutant_dir.mkdir(parents=True, exist_ok=True)
    (mutant_dir / "FlexAlloc.h").write_text(header.replace(mutation.anchor, mutation.replacement), encoding="utf-8")
    return context.build_once(
        control_id,
        lambda: context.toolchain.compile(control_id, [PROBES_DIR / "probe_main.c"], include_dirs=(mutant_dir,)),
    )


@register(*CONTROLS)
def negative_control(context: Context, expectation: Expectation) -> Observation:
    mutation = CONTROLS[expectation.case_id]
    build = build_mutant(context, expectation.case_id, mutation)
    target = run_probe_executable(context, expectation, build, probe_case=mutation.target_case)
    detail = f"{mutation.target_case} under the mutation: {target.outcome}"
    if target.detail:
        detail += f"; {target.detail}"
    return Observation(target.outcome, target.outcome, detail)


TESTS_DIR = REPO_ROOT / "src" / "FlexAlloc.Tests"
MSBUILD_NAMESPACE = {"msb": "http://schemas.microsoft.com/developer/msbuild/2003"}


@register("header_identity")
def header_identity(context: Context, expectation: Expectation) -> Observation:
    """T4: the demo and the tests compile separate copies of the header."""
    copies = (DEMO_DIR / "FlexAlloc.h", TESTS_DIR / "FlexAlloc.h")
    missing = [str(path.relative_to(REPO_ROOT)) for path in copies if not path.is_file()]
    if missing:
        raise InfraError(f"header copy missing: {', '.join(missing)}")
    identical = copies[0].read_bytes() == copies[1].read_bytes()
    return Observation(PASS, "identical" if identical else "different")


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
        f"Host: {metadata['host']}. Expected failures are listed as failures; "
        "'Prediction' shows whether the pre-registered baseline prediction held.",
        "",
        "| Case | Kind | Review | Spec | Predicted | Observed | Prediction | Blocking | Detail |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.case_id} | {r.kind} | {r.review} | {r.spec} | {r.predicted} | {r.observed} | "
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
