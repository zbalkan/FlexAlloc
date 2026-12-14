# Windows qualification results

## Q02 baseline

Commit 05832f5 (on master as 96eee8c, with identical sources), Windows Server 2022, Visual Studio 2022.
[Control suite](https://github.com/zbalkan/FlexAlloc/actions/runs/49296094058)
passed. The [qualification run](https://github.com/zbalkan/FlexAlloc/actions/runs/49296094669)
retains build logs and individual outputs as artifacts. The following classification
is identical across [Debug x86](https://github.com/zbalkan/FlexAlloc/actions/runs/49296094669/job/151675781496),
[Debug x64](https://github.com/zbalkan/FlexAlloc/actions/runs/49296094669/job/151675781958),
[Release x86](https://github.com/zbalkan/FlexAlloc/actions/runs/49296094669/job/151675781980)
and [Release x64](https://github.com/zbalkan/FlexAlloc/actions/runs/49296094669/job/151675782051).

| Cases | Observation | Interpretation |
|---|---|---|
| probe-build, solution, basic, release, invalid-align, zero-size, within, empty, beyond, valid | Passed | Controls and supported behavior |
| large1, large2 | First allocation returned an interior pointer in all eight trials. Reservation remained after release. | L1 confirmed |
| zero-align, overflow | Returned allocations instead of empty blocks | A02 unmet |
| capacity, shrink, growth | Reported request only, shrank metadata, could not commit next page | Stronger A03/A06/A07 contracts unmet |
| null | Exit 3221225477 | A06 null check missing |
| other-power, other-invalid | Released with 32, retained with 3 | L7 observation only, both outside contract |
| TC, TP | LNK2005 and LNK1169 | A08 duplicate definitions in C and C++ |
| missing, malformed, range, trailing, suffix, print-extra, exit-extra, long | Incorrect array contents or print count | D01 command boundaries and validation |
| eof | Timed out at three seconds | D01 EOF loop |
| Build logs | C4996 in all builds, LNK4075 only in Release | B01 confirmed |

All 31 outcomes matched predictions. No infrastructure failures or inconclusive
cases. The two tracked headers compared byte for byte equal. The test project
already listed the absent parent header while the compiler found its local copy.
The baseline prediction column remains historical as fixes land.

## Q03 controlled failures

[Run 49297522289](https://github.com/zbalkan/FlexAlloc/actions/runs/49297522289)
at f71558e (on master as df24d7e) gave the same results in all four jobs. The test build, failed
resize ownership and successful move controls passed. Initial allocation
failure followed by add and the synthetic doubling case faulted. The
multiplication case reached the allocator and the demo ignored committed
capacity. The arithmetic cases use artificial unit inputs only. The cleanup
and atomic cases did not reach a separate commitment call on this baseline.
They are regression requirements for the new implementation. The baseline
results give no evidence of a cleanup failure on a separate commit path.

## Q06 reservation and platform decision

Use the system allocation granularity for the reservation and commit only
the requested pages. Reject zero sizes. Keep the reservation base as the
public pointer. This avoids extra ownership metadata or address searches.
For power-of-two alignments through the allocation granularity use VirtualAlloc.
Above it, resolve VirtualAlloc2 from KernelBase at runtime. Return an empty block
if unavailable. A legacy over-allocation path would require a second release
and growth model. There is no requirement to support that cost.

Target the Windows 10 1803 API set or later for extended alignment. Run
'cl /W4 /WX qualification\probes\compat.c' in a developer prompt and record
'ver' and 'compat.exe' on each candidate system. Exit 2 means the export
is absent, 3 means the module query failed. The Windows matrix checks the
modern API on Server 2022. Native 1607/LTSC 2016 remains unqualified.

## Consolidation on master

Q00-Q12 were rebased onto master, after the second baseline harness
(`run_probes.py`); the rebase rewrote their hashes without changing their
sources. The suite was then consolidated into `run_probes.py`;
`run.py`, `probe.c` and `link_*.c` were retired, and `faults.c` and
`compat.c` moved to `qualification/probes/`. The Q02 and Q03 runs above used
the retired harness. Its cases continue under these IDs:

| Retired case | Current case |
|---|---|
| basic, release | alloc_basic, release_default |
| large1, large2 | release_align_1mib, release_align_2mib |
| zero-align, invalid-align, zero-size, overflow | alignment_zero, alignment_nonpow2, zero_size_small_alignment, overflow_large_alignment |
| capacity, within, shrink, growth, beyond, null, empty | committed_capacity, expand_within_page, expand_non_shrinking, expand_page_to_page, expand_beyond_reservation, expand_null, expand_empty |
| other-power, other-invalid | dealloc_mismatch_pow2, dealloc_nonpow2 |
| TC, TP | multi_tu_c, multi_tu_cpp |
| valid, limits, binary, missing, malformed, range, trailing, suffix | demo_valid, demo_add_limits, demo_add_binary, demo_add_missing, demo_add_malformed, demo_add_out_of_range, demo_add_trailing, demo_add_suffix |
| print-extra, exit-extra, long, eof | demo_print_extra, demo_exit_extra, demo_long_line, demo_eof |
| initial, resize, move | demo_initial_failure, demo_resize_failure, demo_resize_move |
| cleanup, atomic, no-export | alloc_commit_cleanup, expand_commit_atomic, alloc2_unavailable |
| multiply, double, demo-capacity | demo_capacity_overflow, demo_doubling_overflow, demo_committed_capacity |
| compat | virtualalloc2_export |
| solution | Demo project build; the solution and native tests run in `windows-tests.yml` |

Cases without a retired counterpart: zero_size_large_alignment,
huge_size_small_alignment, multi_tu_mixed, alloc_failure, the three
negative controls, header_identity, tests_header_reference and the build
diagnostics. `qualification/expectations.csv` records each case's baseline
prediction and its expectation for the current code. Windows runs of Q04-Q12
and of the consolidated suite are still to be recorded here.
