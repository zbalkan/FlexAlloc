# Windows qualification results

## Q02 baseline

Commit 05832f5, Windows Server 2022, Visual Studio 2022.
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
at f71558e gave the same results in all four jobs. The test build, failed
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
'cl /W4 /WX qualification\compat.c' in a developer prompt and record
'ver' and 'compat.exe' on each candidate system. Exit 2 means the export
is absent, 3 means the module query failed. The Windows matrix checks the
modern API on Server 2022. Native 1607/LTSC 2016 remains unqualified.
