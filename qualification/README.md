# Baseline qualification

This directory holds the evidence-first qualification suite described in [the roadmap](../docs/QUALIFICATION-ROADMAP.md). It exercises the unchanged allocator header used by the demo, and the unchanged demo, so that every later fix starts from measured behaviour. The suite is intentionally red at baseline and must not be merged into `master`.

## Layout

| Path | Purpose |
|---|---|
| `expectations.csv` | Pre-registered prediction for every case, committed before the probes |
| `run_probes.py` | Builds the probes, runs each case in its own process and classifies the result |
| `probes/probe_main.c` | Allocator probes; includes the demo's `FlexAlloc.h` first and unchanged, and runs one case per invocation |
| `probes/tu_*.c`, `probes/tu_*.cpp` | Translation-unit pairs for the A08 link probes: two C files, two C++ files, and one of each |

The demo cases build `src/FlexAlloc.Demo/FlexAlloc.Demo.vcxproj` unchanged with MSBuild, feed each one a scripted input on stdin, and judge it by the last `Array size` line it prints. A command the D01 grammar rejects must leave the array empty. The EOF case gets a five-second timeout; the harness keeps only the first MiB of output, because the baseline demo prints its prompt without end after EOF.

Fault injection uses `probes/fault_shim.h`, forced into a separate build with `/FI`. It routes every `VirtualAlloc` call in the compiled sources through a wrapper that fails the Nth call when `FLEXALLOC_FAIL_VIRTUALALLOC_AT=N`; the CRT and Windows are unaffected, and no source file changes. The injected cases are an allocation failure in the probe, a failed initial allocation in the demo, and a failed resize on the demo's 1025th element, the first growth beyond one page. The injected demo is compiled with `cl` rather than MSBuild, so its compiler options follow the harness, not the project file.

Negative controls show that the probes detect the defects they guard against. Each control copies the demo's header, replaces one anchor that must occur exactly once (dropping the `VirtualFree` in `deallocate`, refusing all growth in `try_expand`, or filling new allocations with `0xCD`), builds the unchanged probes against the copy, and runs one probe that passes against the original header. The control holds when that probe fails.

Source and build characterisations record facts that later gates change: whether the demo and test copies of `FlexAlloc.h` are byte-identical, whether every `ClInclude` in the tests project exists, and whether the demo's own MSBuild log contains C4996 and, per configuration, LNK4075.

The allocator probes use `VirtualQuery` as their oracle rather than the allocator's own bookkeeping: release is checked by the reservation's state after `deallocate`, capacity by the committed region, and growth limits by the reservation's extent. The large-alignment release probes hold up to 64 blocks so that successive reservations land at new addresses; at baseline a pointer that is not its reservation's base appears within a few attempts, and every held reservation must be free after `deallocate`.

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

`.github/workflows/qualification.yml` runs the suite on `windows-2022` for Debug and Release on x86 and x64, on pushes to `test/allocator-contract-qualification` and on manual dispatch. Each job enters a Visual Studio developer shell for its target architecture, writes `summary.md` to the job summary, and uploads `summary.md`, `results.json` and the logs as an artifact, also when the job fails. The jobs are red at baseline by design. The existing `windows-tests.yml` workflow is unchanged and stays independent.

## Running locally

From a Visual Studio 2022 developer shell whose target architecture matches `--platform`:

```
python qualification/run_probes.py --configuration Debug --platform x64
python qualification/run_probes.py --configuration Release --platform x86 --case release_align_1mib
```

Reports go to `qualification/out/<configuration>-<platform>/`: `summary.md`, `results.json`, and per-case and per-build logs under `logs/`.
