# FlexAlloc correctness and qualification roadmap

Baseline: `36345871a7989c9dc8c63dcbf2e89aff62485306` (Windows CI qualified: three native tests in four configurations). Review baseline: `0842774`. This branch is an evidence-first qualification branch, not a production fix. No existing allocator or demo behavior is changed until the baseline results have been examined.

## 1. Scope and contracts

Preserve the header-only C API and existing names/signatures; support C and C++ consumers. No realloc-style interface. Windows x86 and x64, Debug and Release are required. ARM64 and additional toolchains are deferred until explicitly qualified. Tests derive page size and allocation granularity from GetSystemInfo.

| Spec | Required behavior | Status |
|---|---|---|
| A01 | A successful allocation returns non-null, writable storage of at least the requested size, aligned to the requested nonzero power of two. | Existing minimum-size intent; clarify alignment domain |
| A02 | Invalid alignment (zero or non-power-of-two), zero size, unrepresentable size, unsupported alignment or allocation failure return {NULL, 0}. | Proposed explicit contract |
| A03 | All reported bytes are committed, readable/writable; report actual usable committed capacity from ptr. Initial bytes are zero. | Proposed stronger capacity semantics |
| A04 | Deallocate a valid block with its original alignment by releasing its entire reservation. A null pointer is a no-op. No requirement for invalid/stale/foreign pointers or mismatched alignment unless separately decided. | Existing intent |
| A05 | try_expand never moves the pointer. On success, capacity is at least requested and original bytes are preserved; newly committed bytes are zero. | Existing intent plus proposed commitment semantics |
| A06 | Failure leaves pointer, recorded size, content and reservation unchanged. Null block pointer and empty blocks return failure. Requests within existing capacity succeed without shrinking/decommitting. | Proposed explicit contract |
| A07 | Real in-place page commitment within the owned reservation; fail beyond its boundary. Reservation size/policy is a separate design decision, not an existing API promise. | Proposed architecture |
| A08 | Header is self-contained and links from multiple C/C++ translation units. Demo and tests eventually consume the same authoritative header. | Header-only requirement |
| A09 | Concurrent operations on a single block require caller synchronization; callers must not change its underlying page protection/commitment or copy ownership. | Proposed preconditions |
| D01 | Demo accepts add <signed int>, print, exit with optional surrounding whitespace; rejects missing, malformed, out-of-range or extra arguments and consumes/rejects oversized lines. EOF terminates; read error terminates with failure. | Proposed explicit grammar |
| D02 | Initial/resize failure and arithmetic overflow terminate or reject the operation without invalid writes, corruption or lost ownership. | Correctness requirement |
| D03 | Demo capacity tracks actual usable elements, copies only initialized elements when moving and frees the previous allocation. | Proposed capacity policy plus existing copy intent |
| B01 | All supported configurations build and test successfully; resolve compiler/linker warnings without blanket suppression. | Build quality |
| B02 | Static analysis and sanitizer claims must be experimentally established. No guarantee of boundary-overrun trapping or allocator-aware ASan without evidence. | Qualification requirement |

A03/A06/A07 are stronger proposed contracts: a failing baseline probe is a documented behavior difference, not automatically a violation of the original minimum-size API. A07's candidate granularity-rounded reservation, VirtualAlloc2 availability/fallback, deallocation diagnostics, zero-size policy and compatibility baseline must be decided after evidence. No arbitrary foreign pointer tests: ownership violations are outside the contract.

## 2. Baseline evidence matrix

The qualification workflow runs the unchanged demo and the allocator header used by the demo. Separate subprocesses isolate faults and timeouts. CI is intentionally red for unmet assertions; never mark expected failures as passing. Capture per-case outcome, expected baseline result, exit code/output and build logs. A test infrastructure error, timeout outside a specifically tested EOF case, unsupported feature, or inability to obtain the target address is not proof of an allocator defect. Existing CI remains independent.

| Probe | Review mapping | Spec | Predicted baseline |
|---|---|---|---|
| Basic allocation, alignment, zero-fill | Control | A01/A03 | Pass |
| Default release via VirtualQuery | T1 | A04 | Pass |
| Large alignment release, non-base pointer witnessed | L1 | A01/A04 | Fail if witness; otherwise inconclusive |
| Zero/nonpower alignment, zero size | L7 | A02 | Zero alignment fail; others pass |
| Addition overflow with large alignment | L3 | A02 | Fail if wrapped allocation succeeds |
| Committed capacity | L4 | A03 | Fail (stronger contract) |
| Expand within committed page, preserve data | T3/L6 | A05 | Pass |
| Expand null/empty | L6 | A06 | Null fault expected; empty pass |
| Non-shrinking metadata | L6 | A06 | Fail (stronger contract) |
| Expand beyond owned reservation | A06 | A05/A06 | Pass |
| Page-to-page growth within granularity | L5/L6 | A07 | Fail (design probe) |
| Multiple C and C++ translation units | L2/L8 | A08 | Link failure |
| Demo valid commands | Control | D01 | Pass |
| Demo malformed/missing/out-of-range/trailing arguments, long line, EOF | D1/D2 | D01 | Fail |
| Demo initial/resize failure, checked arithmetic | D3/N1/N2 | D02 | Pending controlled fault-injection harness |
| Build diagnostics | B1/N4 | B01 | Existing C4996/LNK4075 |
| Header path/identity | T4 | A08 | Source evidence; consolidate after baseline |

## 3. Execution gates

| Phase | Deliverable / gate | State |
|---|---|---|
| Q00 | Record specs, scope, baseline and expected outcomes before tests | In progress |
| Q01 | Add isolated native and demo baseline probes; retain normal CI | Planned |
| Q02 | Execute x86/x64 Debug/Release, classify every result, record logs and amend hypotheses; no fixes | Planned |
| Q03 | Add deterministic fault-injection/overflow and negative controls; classify remaining gaps | Planned |
| Q04 | Consolidate header/project paths, correct linkage and includes; all relevant regressions pass | Planned |
| Q05 | Qualify reservation/alignment alternatives and Windows compatibility; decide explicit contract | Planned |
| Q06 | Correct allocator arithmetic, allocation/release, size and expansion; verify preservation and cleanup under failure | Planned |
| Q07 | Correct demo allocation/arithmetic and command framing; integration tests pass | Planned |
| Q08 | Correct linker options; enable W4, then WX once warning-free; qualify /analyze and ASan separately | Planned |
| Q09 | Measure address-space cost and expansion behavior on x86/x64; document compatibility and API; full CI passes | Planned |

Do not merge the intentionally failing baseline suite into master. Fixes must follow measured evidence and separate commits. Keep original tests as controls. Final acceptance requires all applicable contract assertions pass in all supported configurations, no unexpected failures/inconclusive mandatory cases, and explicit documentation of deferred design choices.
