# FlexAlloc correctness and qualification roadmap

Baseline: `36345871a7989c9dc8c63dcbf2e89aff62485306` ([Windows CI qualified](https://github.com/zbalkan/FlexAlloc/actions/runs/49270545542): three native tests in four configurations). Review baseline: `0842774`. This branch is an evidence-first qualification branch, not a production fix. No existing allocator or demo behavior is changed until the baseline results have been examined.

## 1. Scope and contracts

Preserve the header-only C API and existing names/signatures; support C and C++ consumers. No realloc-style interface. Windows x86 and x64, Debug and Release are required. ARM64 and additional toolchains are deferred until explicitly qualified. Tests derive page size and allocation granularity from GetSystemInfo.

| Spec | Required behavior | Status |
|---|---|---|
| A01 | A successful allocation returns non-null, writable storage of at least the requested size, aligned to the requested nonzero power of two. | Existing minimum-size intent; clarify alignment domain |
| A02 | Invalid alignment (zero or non-power-of-two), zero size, unrepresentable size, unsupported alignment or allocation failure return {NULL, 0}. | Proposed explicit contract |
| A03 | All reported bytes are committed, readable/writable; report actual usable committed capacity from ptr. Initial bytes are zero. | Proposed stronger capacity semantics |
| A04 | Deallocate a valid block with its original alignment by releasing its entire reservation. A null pointer is a no-op. Release uses neither `block.size` nor `alignment`; a caller may pass any size between the requested and returned size. No requirement for invalid/stale/foreign pointers or mismatched alignment unless separately decided. | Existing intent; size clause added |
| A05 | try_expand never moves the pointer. On success, capacity is at least requested and original bytes are preserved; newly committed bytes are zero. | Existing intent plus proposed commitment semantics |
| A06 | Failure leaves pointer, recorded size, content and reservation unchanged. Null block pointer and empty blocks return failure. Requests within existing capacity succeed without shrinking/decommitting. | Proposed explicit contract |
| A07 | Real in-place page commitment within the owned reservation; fail beyond its boundary. Reservation size/policy is a separate design decision, not an existing API promise. | Proposed architecture |
| A08 | Header is self-contained and links from multiple C/C++ translation units. Demo and tests eventually consume the same authoritative header. | Header-only requirement |
| A09 | Concurrent operations on a single block require caller synchronization; callers must not change its underlying page protection/commitment or copy ownership. A protection change splits the region VirtualQuery reports, which expansion depends on. | Proposed preconditions |
| A10 | Alignment above the allocation granularity uses VirtualAlloc2 resolved at run time; the header never imports it statically. Where it is unavailable, allocate returns {NULL, 0} unless Q06 adopts a legacy fallback. | Proposed compatibility contract |
| D01 | Demo accepts add <signed int>, print, exit with optional surrounding whitespace; rejects missing, malformed, out-of-range or extra arguments and consumes/rejects oversized lines. EOF terminates; read error terminates with failure. | Proposed explicit grammar |
| D02 | Initial/resize failure and arithmetic overflow terminate or reject the operation without invalid writes, corruption or lost ownership. | Correctness requirement |
| D03 | Demo capacity tracks actual usable elements, copies only initialized elements when moving and frees the previous allocation. | Proposed capacity policy plus existing copy intent |
| B01 | All supported configurations build and test successfully; resolve compiler/linker warnings without blanket suppression. | Build quality |
| B02 | Static analysis and sanitizer claims must be experimentally established. No guarantee of boundary-overrun trapping or allocator-aware ASan without evidence; trapping needs an inaccessible neighbouring page, and a fully committed reservation has none. | Qualification requirement |

A03/A06/A07 are stronger proposed contracts: a failing baseline probe is a documented behavior difference, not automatically a violation of the original minimum-size API. A07's granularity-rounded reservation adds no address space over the baseline, because the baseline already leaves the rest of each granule unusable. Q15 confirms this parity rather than weighing it as a cost. VirtualAlloc2 availability and fallback (A10), the compatibility baseline and the zero-size policy must be decided after evidence. Deallocation diagnostics default to a documented precondition plus a Debug assertion, since under A04 release can fail only when a caller breaks that precondition. No arbitrary foreign pointer tests: ownership violations are outside the contract.

### Established inputs

| Input | Evidence | Consequence |
|---|---|---|
| A nonzero alignment must be at least the allocation granularity | [MEM_ADDRESS_REQUIREMENTS](https://learn.microsoft.com/windows/win32/api/winnt/ns-winnt-mem_address_requirements) | VirtualAlloc2 only above the granularity; plain VirtualAlloc below it |
| Alignment requests through VirtualAlloc2 date from Windows 10 version 1803 | [The Old New Thing](https://devblogs.microsoft.com/oldnewthing/20231229-00/?p=109204) | The documented Windows 10 / Server 2016 minimum is not a usable baseline |
| A DPDK developer could not load VirtualAlloc2 on Server 2016 Datacenter build 14393 | [dpdk-dev](https://mails.dpdk.org/archives/dev/2020-April/164827.html) | A static import would stop consumer binaries loading on such hosts (A10) |
| A one-page reservation occupies an entire 64 KiB block of address space | [The Old New Thing](https://devblogs.microsoft.com/oldnewthing/20221216-00/?p=107598) | Granule-rounded reservation costs no extra address space (A07) |
| Custom allocators need manual ASan poisoning | [ASan runtime](https://learn.microsoft.com/cpp/sanitizers/asan-runtime) | No allocator-aware ASan claim without explicit poisoning (B02) |
| ASan cannot be combined with /RTC, incremental linking, Edit-and-Continue, or precompiled headers built without ASan | [ASan known issues](https://learn.microsoft.com/cpp/sanitizers/asan-known-issues) | Dedicated ASan configuration; the Tests PCH must be built with the flag |

## 2. Baseline evidence matrix

The qualification workflow runs the unchanged demo and the allocator header used by the demo. Separate subprocesses isolate faults and timeouts. CI is intentionally red for unmet assertions; never mark expected failures as passing. Capture per-case outcome, expected baseline result, exit code/output and build logs. A test infrastructure error, timeout outside a specifically tested EOF case, unsupported feature, or inability to obtain the target address is not proof of an allocator defect. Existing CI remains independent. The legacy release mask leaves every pointer `allocate` returns unchanged, so the L1 oracle is `ptr == VirtualQuery(ptr).AllocationBase`, checked before release.

| Probe | Review mapping | Spec | Predicted baseline |
|---|---|---|---|
| Basic allocation, alignment, zero-fill | Control | A01/A03 | Pass |
| Default release via VirtualQuery | T1 | A04 | Pass |
| Large alignment (1 MiB, 2 MiB): hold blocks until a non-base pointer is witnessed, then release | L1 | A01/A04 | Fail on witness; inconclusive only if no witness within the attempt budget |
| Deallocate with another power-of-two or a non-power-of-two alignment | L7 | A04 | Characterisation only: unchanged outcome; silent leak via early return |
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
| Demo malformed/missing/out-of-range/trailing arguments, long line, EOF | D1/D2/N3 | D01 | Fail |
| Demo initial/resize failure | D3 | D02 | Pending controlled fault-injection harness |
| Demo checked arithmetic | N1/N2 | D02 | Unit-level only: neither wrap is reachable end-to-end (N1 needs 2³¹ ints on x86; N2 needs a 2 GiB block without LAA); low priority |
| Build diagnostics | B1/N4 | B01 | C4996 (`sscanf`, Demo); LNK4075 (Release `/INCREMENTAL` with `/OPT:REF /OPT:ICF`) |
| Header path/identity | T4 | A08 | Source evidence (copies byte-identical); consolidate after baseline |

## 3. Execution gates

Each gate after Q03 is one PR that solves one problem.

| Phase | Deliverable / gate | Depends on | State |
|---|---|---|---|
| Q00 | Record specs, scope, baseline and expected outcomes before tests | — | Complete |
| Q01 | Add isolated native and demo baseline probes; retain normal CI | Q00 | [Complete](QUALIFICATION-RESULTS.md) |
| Q02 | Execute x86/x64 Debug/Release, classify every result, record logs and amend hypotheses; no fixes | Q01 | [Complete](QUALIFICATION-RESULTS.md) |
| Q03 | Add deterministic fault-injection/overflow and negative controls; classify remaining gaps | Q02 | [Complete](QUALIFICATION-RESULTS.md) |
| Q04 | Consolidate header and project paths (T4); behaviour-neutral, existing CI passes | Q02 | Planned |
| Q05 | Correct linkage, prototypes and includes (L2, L8); multi-TU C and C++ probes pass | Q04 | Planned |
| Q06 | Decide reservation policy and compatibility baseline: probe the VirtualAlloc2 export on 1607/LTSC 2016 and 1803+, choose {NULL, 0} or legacy fallback, record the decision (A07, A10) | Q02 | Planned |
| Q07 | Reservation-base invariant in allocate/deallocate with overflow checks (L1, L3, L5, L7); release, alignment, overflow and commit-failure cleanup probes pass | Q05, Q06 | Planned |
| Q08 | Report committed capacity (L4, A03) | Q07 | Planned |
| Q09 | try_expand page commitment and non-shrinking policy (L6, A05–A07); growth, failure-atomicity and data-preservation probes pass | Q08 | Planned |
| Q10 | Demo allocation failure, capacity tracking and checked arithmetic (D3, D4, N1, N2) | Q08 | Planned |
| Q11 | Demo command framing and EOF (D1, D2, D5, N3); removes `sscanf` and its C4996 | Q02 | Planned |
| Q12 | Correct linker options (N4); enable W4, then WX once warning-free (B1) | Q05, Q11 | Planned |
| Q13 | Qualify /analyze with SAL probes: expected C6386 on `memset(b.ptr, 0, b.size + 1)`, none after try_expand (B02) | Q09, Q12 | Planned |
| Q14 | Dedicated ASan configuration without /RTC, incremental linking or /ZI, with PCH built under ASan; decide manual poisoning (B02) | Q09, Q12 | Planned |
| Q15 | Measure on x86/x64: reservation footprint parity (expected identical), try_expand success rate, frequency of adjacent reservations as overrun exposure | Q09 | Planned |
| Q16 | Document API, compatibility baseline, no-realloc rationale and overrun non-guarantee in README; full CI passes | Q13, Q14, Q15 | Planned |

Do not merge the intentionally failing baseline suite into master. Fixes must follow measured evidence and separate commits. Keep original tests as controls. Final acceptance requires all applicable contract assertions pass in all supported configurations, no unexpected failures/inconclusive mandatory cases, and explicit documentation of deferred design choices.
