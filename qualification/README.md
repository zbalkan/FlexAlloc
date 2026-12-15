# Allocator qualification

This directory holds the qualification suite for the contracts in [the README](../README.md). The roadmap that planned it and the results of each gate are kept at the [`qualification-record` tag](https://github.com/zbalkan/FlexAlloc/tree/qualification-record/docs), which defines the spec and gate IDs used here. It started as an evidence-first baseline suite run against the original code; the baseline phase is closed, and the suite now asserts the contracts of `src/FlexAlloc.h` and the demo on every push. `expectations.csv` keeps two predictions per case: `baseline`, made for the original code before any probe existed, and `predicted`, the expectation for the current code, updated in the same change that alters behaviour. The Q02 and Q03 Windows runs in the tagged results used an earlier harness (`run.py`, retired); its cases live on here under the IDs listed there.

## Layout

| Path | Purpose |
|---|---|
| `expectations.csv` | Baseline and current prediction for every case |
| `run_probes.py` | Builds the probes, runs each case in its own process and classifies the result |
| `probes/probe_main.c` | Allocator probes; includes `src/FlexAlloc.h` first and unchanged, and runs one case per invocation |
| `probes/tu_*.c`, `probes/tu_*.cpp` | Translation-unit pairs for the A08 link probes: two C files, two C++ files, and one of each |
| `probes/faults.c` | Fault probes; compiles the demo into its own translation unit and intercepts `VirtualAlloc` and `GetProcAddress` |
| `probes/compat.c` | Reports whether this host's KernelBase exports `VirtualAlloc2`; also runnable by hand on candidate systems |
| `probes/asan.c` | AddressSanitizer probes: a heap-overrun control and two accesses outside a block |
| `probes/measure.c` | Measurements: footprint against the baseline, in-place growth against `_expand` and `HeapReAlloc`, reservation adjacency |
| `controls/FlexAlloc.h` | Negative-control wrapper that injects one defect around the real header |
| `analysis/*.c` | `/analyze` probes for the SAL annotations in `src/FlexAlloc.h`, with controls |

The demo cases build `src/FlexAlloc.Demo/FlexAlloc.Demo.vcxproj` unchanged with MSBuild, feed each one a scripted input on stdin, and judge it by the last `Array size` line it prints. A command the D01 grammar rejects must leave the array empty, and a rejected `print` must not print. The EOF case gets a five-second timeout; the harness keeps only the first MiB of output, because the original demo printed its prompt without end after EOF.

Fault injection uses `probes/faults.c`. It compiles the demo's `main.c` into its own translation unit, renaming `main`, and routes `VirtualAlloc` and `GetProcAddress` through in-process switches: reject every call, reject only commits, or hide `VirtualAlloc2`. Each case fails exactly the operation it names, so the cases do not depend on how many calls an implementation makes. The cases cover allocation failure, commit-failure cleanup, failed-growth atomicity, a missing `VirtualAlloc2` export, the demo's initial allocation failure, failed and successful resizes, element-count and doubling overflow, and the demo's use of committed capacity. Production sources are unchanged.

Negative controls show that the probes detect the defects they guard against. `controls/FlexAlloc.h` includes the real header with its entry points renamed and exposes the API again with one defect selected by `FLEXALLOC_CONTROL`: `deallocate` releases nothing, `try_expand` refuses all growth, or new blocks are filled with `0xCD`. Each control builds the unchanged probes against the wrapper and runs one probe that passes against the real header; the control holds when that probe fails. Because the defect sits at the API boundary, the controls follow any implementation of the header.

The `/analyze` cases compile each probe in `analysis/` with `cl /analyze /c` and read the C6xxx warnings reported against it. Two setup controls come first: `setup_null.c` dereferences a null pointer and must raise C6011, and `setup_array.c` clears one byte more than a 25-byte array and must raise C6386, so a silent run elsewhere is a finding rather than a broken setup. The analyser does not flag a write of a symbolic `size + 1` bytes, which could wrap to zero, so the other probes pin the size with a branch before writing one byte too many. `sal_control.c` does that through a plain `_Out_writes_bytes_` parameter and must raise C6386, and `growth.c` writes within a pinned block, and 8192 bytes after a successful `try_expand`, and must raise no C6385 or C6386. The four `memory_block` probes are recorded rather than asserted, because `/analyze` on `windows-2022` raised nothing for any of them. They cover a block parameter (`overrun_parameter.c`), a struct whose size field comes first (`overrun_ordered.c`), a block returned by `allocate` (`overrun_local.c`) and 8192 bytes written into a 4096-byte block (`growth_unchecked.c`). The `_Field_size_bytes_(size)` annotation therefore documents the contract without enforcing it, and a `warned` result in these cases would mean that a later analyser applies it. A last case asserts that the header itself raises no analysis warning in any probe.

The AddressSanitizer cases build their own executables with `/fsanitize=address`, and the projects stay unchanged. ASan supports neither `/RTC` nor incremental linking, so these builds drop `/RTC1` and link with `/INCREMENTAL:NO`. `asan_setup_heap` overruns a 16-byte `malloc` block and must produce a `heap-buffer-overflow` report, which shows that ASan is active. `asan_allocator_probes` runs every allocator probe with and without ASan and requires the same outcome and no report, and `asan_demo_cases` runs every demo case against an ASan build of the demo. `FlexAlloc.h` does no manual poisoning, so ASan has no record of a block's bounds. Two cases record what happens instead: a write one byte past `block.size`, into the reserved page that follows, and a write after `deallocate`.

The measurements live in `probes/measure.c`. `measure_footprint_parity` asserts that a FlexAlloc block makes no more address space unusable than the baseline's own reservation call: the same amount up to a page alignment, and no more above it. The growth cases double a 4 KiB block to 16 MiB, moving it whenever growth in place fails, and record how many of the 12 steps grew in place with `try_expand`, with the CRT's `_expand` and with `HeapReAlloc` given `HEAP_REALLOC_IN_PLACE_ONLY`. `measure_adjacency` holds 256 fully committed one-granule blocks and records how many end where another mapping starts, which is where an overrun corrupts memory instead of faulting.

Source and build characterisations record facts that the gates changed: how many copies of `FlexAlloc.h` exist under `src` and whether they agree, whether every `ClInclude` in the tests project exists, whether the demo's own MSBuild log contains C4996 and, per configuration, LNK4075, and whether the host exports `VirtualAlloc2`.

The allocator probes use `VirtualQuery` as their oracle rather than the allocator's own bookkeeping: release is checked by the reservation's state after `deallocate`, capacity by the committed region, and growth limits by the reservation's extent. The large-alignment release probes hold up to 64 blocks so that successive reservations land at new addresses; with the original code a pointer that was not its reservation's base appeared on the first attempt, and every held reservation must be free after `deallocate`.

## Outcome classes

| Outcome | Meaning |
|---|---|
| `PASS` | The assertion held |
| `FAIL` | The assertion did not hold |
| `FAULT` | The process ended through an unhandled exception or `abort()` |
| `TIMEOUT` | The process did not finish within the timeout and was killed |
| `INCONCLUSIVE` | The probe could not produce the precondition it needs (for example, a non-base pointer) |
| `INFRA` | A build or harness step failed; never evidence of an allocator defect |
| `NOT_IMPLEMENTED` | A prediction exists but no runner has been written yet |

Characterisation cases record an observed token (for example `released` or `retained`) instead of asserting a contract. A run fails when any assertion is not `PASS`, any characterisation cannot be observed, any negative control goes undetected, any runner lacks a pre-registered prediction, or any infrastructure step breaks. The summary shows separately whether each prediction held.

## Continuous integration

`.github/workflows/qualification.yml` runs the suite on `windows-2022` for Debug and Release on x86 and x64, on every push and pull request and on manual dispatch. Each job enters a Visual Studio developer shell for its target architecture, writes `summary.md` to the job summary, and uploads `summary.md`, `results.json` and the logs as an artifact, also when the job fails. `windows-tests.yml` runs the native unit tests alongside it.

## Running locally

From a Visual Studio 2022 developer shell whose target architecture matches `--platform`:

```
python qualification/run_probes.py --configuration Debug --platform x64
python qualification/run_probes.py --configuration Release --platform x86 --case release_align_1mib
```

Reports go to `qualification/out/<configuration>-<platform>/`: `summary.md`, `results.json`, and per-case and per-build logs under `logs/`. Both reports name the host and the `cl` version, because the `/analyze` findings hold only for the compiler that produced them.
