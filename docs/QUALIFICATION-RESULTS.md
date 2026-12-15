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
prediction and its expectation for the current code. The Windows runs of the
consolidated suite follow.

## Q04-Q12 on Windows

At `1939016`, [qualification run
49555617687](https://github.com/zbalkan/FlexAlloc/actions/runs/49555617687)
passed all 61 cases in all four jobs, and every prediction held. It ran on
Windows Server 2022 build 20348 with `cl` 19.44.35230. [Native tests run
49555617820](https://github.com/zbalkan/FlexAlloc/actions/runs/49555617820)
passed 3 of 3 tests in each configuration, so the demo and the tests build
with `/W4 /WX` (B01). [Run
49390927703](https://github.com/zbalkan/FlexAlloc/actions/runs/49390927703) at
`9f9c930` gave the same contract results, and only a Q13 probe blocked there.

## Q13 static analysis

The gate expected C6386 for `memset(b.ptr, 0, b.size + 1)` and no warning
after `try_expand`. Four runs settled it, each with the same result in all
four jobs:

| Commit | Observation |
|---|---|
| `c8a7e80` | `overrun.c`, which writes a symbolic `size + 1` bytes, raised no warning |
| `63ac25f` | Every probe stayed silent, including `sal_control.c`, which uses no FlexAlloc code |
| [`9f9c930`](https://github.com/zbalkan/FlexAlloc/actions/runs/49390927703) | The setup controls raised C6011 and C6386, and `sal_control.c` raised C6386 once its size was pinned; no `memory_block` probe warned |
| [`1939016`](https://github.com/zbalkan/FlexAlloc/actions/runs/49555617687) | Every analysis prediction held, including `silent` for the four block probes |

The early silence came from the probes: the analyser does not flag a write of
a symbolic `size + 1` bytes, which can wrap to zero, so the later probes pin
the size with a branch. With sizes pinned, the parameter annotation in
`sal_control.c` raised C6386. The `_Field_size_bytes_(size)` annotation on
`memory_block` raised nothing for a block parameter, a struct with its size
field first, a block returned by `allocate`, or 8192 bytes written into a
4096-byte block.

At `9f9c930` the recorded predictions were `PASS` for
`analyze_overrun_parameter` and `warned` for `analyze_overrun_ordered` and
`analyze_growth_unchecked`, and all three missed. `7dbc63c` turned the four
block probes into characterisations predicted `silent`, so an analyser that
starts to apply the annotation surfaces as a missed prediction without failing
a job. The header raised no analysis warning in any run, and
`analyze_header_warnings` now asserts that.

Under B02, FlexAlloc claims no static bounds checking through a block for `cl`
19.44.35230. The annotation stays in `src/FlexAlloc.h` as documentation of the
contract, and `growth.c` shows that it causes no false positive.

## Q14 AddressSanitizer decision

ASan builds live in the qualification harness, which compiles the probes, the
demo and `probes/asan.c` with `/fsanitize=address`; the projects stay
unchanged. An ASan configuration in the solution would also need the Tests PCH
built under ASan and a vstest host that has not been tried with it, while the
harness already runs the same contracts.

`FlexAlloc.h` does no manual poisoning. Every reported byte is usable under
A03, and uncommitted or released pages already fault, so poisoning would
mainly turn access violations into ASan reports. FlexAlloc therefore claims no
allocator-aware ASan support (B02).

## Q14 on Windows

At `ad5b38b` the qualification run passed all 66 cases in all four jobs with
every prediction held, using `cl` 19.44.35230, and the native tests passed 3
of 3 in each configuration. `asan_setup_heap` reported `heap-buffer-overflow`
in every job, so ASan was active in each build. All 19 allocator probes ended
as they do without ASan, and all 12 demo cases passed, with no ASan report in
either.

A write one byte past `block.size` and a write after `deallocate` both ended
in an ASan `access-violation` report, as predicted. Both reports come from the
page fault: the first address was one page past the block's base, in its
reserved remainder, and the second was the released base. FlexAlloc runs under
ASan without false positives and claims no allocator-aware checking (B02).

## Q15 measurements

At `168092c` the qualification run passed all 71 cases in all four jobs with
every prediction held, using `cl` 19.44.35230, and the native tests passed 3
of 3 in each configuration. Debug and Release gave the same figures on each
platform:

| Measurement | x86 | x64 |
|---|---|---|
| Footprint parity, 8 sizes by 4 alignments | Held | Held |
| `try_expand` in place, doubling 4 KiB to 16 MiB | 4/12 | 4/12 |
| `_expand` in place, same sequence | 3/12 | 2/12 |
| `HeapReAlloc` in place only, same sequence | 3/12 | 2/12 |
| Fully committed blocks with a mapped neighbour | 255/256 | 255/256 |

A FlexAlloc block makes no more address space unusable than the baseline's
reservation did, which confirms the parity that A07 argued. `try_expand` grew
in place at every step inside the first 64 KiB granule and at none after a
move, because a moved block's reservation is exactly its size. On the same
sequence the heap grew in place less often, and `_expand` and `HeapReAlloc`
returned the same counts.

Nearly every fully committed block ended where another mapping started, so an
overrun past such a block writes into its neighbour instead of faulting. B02's
warning therefore describes the usual case: an overrun faults only while
reserved, uncommitted pages follow the block, as Q14 showed, and FlexAlloc
makes no trapping guarantee.

## Q16 README

At `65f92ea` the README documents the API, growth within a block's own
reservation, the requirements and the limits that Q13-Q15 established,
including the A09 caller preconditions. The qualification run there passed all
71 cases in all four jobs with every prediction held, and the native tests
passed 3 of 3 in each configuration, so full CI passes and every gate from Q00
to Q16 is complete.

The `_expand` row of the roadmap's established inputs is corrected here.
Microsoft's 16 KiB note concerns shrinking on 64-bit, where `_expand` may
leave a Low Fragmentation Heap block unchanged; it places no limit on growth,
and the README does not repeat the old wording.
