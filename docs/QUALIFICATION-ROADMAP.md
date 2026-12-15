# FlexAlloc correctness and qualification roadmap

Baseline: `3334cae`, identical to `3634587` before the rebase ([Windows CI qualified](https://github.com/zbalkan/FlexAlloc/actions/runs/49270545542) at `3634587`: three native tests in four configurations). Review baseline: `0842774`. The work started as an evidence-first qualification branch that changed no allocator or demo behaviour until the baseline results had been examined; Q04–Q12 then changed both, and all of it is on master. Rebasing onto master rewrote the commit hashes; Windows runs name the original commits, whose sources match the rewritten ones.

## 1. Scope and contracts

Preserve the header-only C API and existing names/signatures; support C and C++ consumers. No realloc-style interface. Windows x86 and x64, Debug and Release are required. ARM64 and additional toolchains are deferred until explicitly qualified. Tests derive page size and allocation granularity from GetSystemInfo.

| Spec | Required behavior | Status |
|---|---|---|
| A01 | A successful allocation returns non-null, writable storage of at least the requested size, aligned to the requested nonzero power of two. | Implemented (Q07) |
| A02 | Invalid alignment (zero or non-power-of-two), zero size, unrepresentable size, unsupported alignment or allocation failure return {NULL, 0}. | Implemented (Q07) |
| A03 | All reported bytes are committed, readable/writable; report actual usable committed capacity from ptr. Initial bytes are zero. | Implemented (Q08) |
| A04 | Deallocate a valid block with its original alignment by releasing its entire reservation. A null pointer is a no-op. Release uses neither `block.size` nor `alignment`; a caller may pass any size between the requested and returned size. No requirement for invalid/stale/foreign pointers or mismatched alignment unless separately decided. | Implemented (Q07) |
| A05 | try_expand never moves the pointer. On success, capacity is at least requested and original bytes are preserved; newly committed bytes are zero. allocate and try_expand carry no malloc- or alloc_size-style attributes, so growth relies on compilers treating VirtualAlloc memory as opaque. | Implemented (Q09); no attributes |
| A06 | Failure leaves pointer, recorded size, content and reservation unchanged. Null block pointer and empty blocks return failure. Requests within existing capacity succeed without shrinking/decommitting. | Implemented (Q09) |
| A07 | Real in-place page commitment within the owned reservation; fail beyond its boundary. Reservation size/policy is a separate design decision, not an existing API promise. | Implemented (Q06, Q09) |
| A08 | Header is self-contained and links from multiple C/C++ translation units. Demo and tests eventually consume the same authoritative header. | Implemented (Q04, Q05) |
| A09 | Concurrent operations on a single block require caller synchronization; callers must not change its underlying page protection/commitment or copy ownership. A protection change splits the region VirtualQuery reports, which expansion depends on. try_expand requires the block's size to be the capacity the allocator last reported; a block rebuilt with a smaller size does not grow. | Caller preconditions, documented in the README (Q16) |
| A10 | Alignment above the allocation granularity uses VirtualAlloc2 resolved at run time; the header never imports it statically. Where it is unavailable, allocate returns {NULL, 0} unless Q06 adopts a legacy fallback. | Implemented (Q06, Q07); no fallback |
| D01 | Demo accepts add <signed int>, print, exit with optional surrounding whitespace; rejects missing, malformed, out-of-range or extra arguments and consumes/rejects oversized lines. EOF terminates; read error terminates with failure. | Implemented (Q11) |
| D02 | Initial/resize failure and arithmetic overflow terminate or reject the operation without invalid writes, corruption or lost ownership. | Implemented (Q10) |
| D03 | Demo capacity tracks actual usable elements, copies only initialized elements when moving and frees the previous allocation. | Implemented (Q10) |
| B01 | All supported configurations build and test successfully; resolve compiler/linker warnings without blanket suppression. | Implemented (Q12): W4 and WX |
| B02 | Static analysis and sanitizer claims must be experimentally established. No guarantee of boundary-overrun trapping or allocator-aware ASan without evidence; trapping needs an inaccessible neighbouring page, and a fully committed reservation has none. | /analyze qualified (Q13), with no bounds check through a block; ASan qualified in the harness without poisoning (Q14); overrun exposure measured (Q15) |

A03/A06/A07 are stronger than the original minimum-size API, so their baseline failures recorded behaviour differences rather than violations. Implemented means the code on master has it and the suite asserts it; [the results](QUALIFICATION-RESULTS.md) record the Windows runs. A07's granularity-rounded reservation adds no address space over the baseline, because the baseline already leaves the rest of each granule unusable. Q15 confirms this parity rather than weighing it as a cost. Q06 decided VirtualAlloc2 availability and fallback (A10), the compatibility baseline and the zero-size policy; see [the results](QUALIFICATION-RESULTS.md). Deallocation diagnostics default to a documented precondition plus a Debug assertion, since under A04 release can fail only when a caller breaks that precondition. A06 excludes decommit-on-shrink because LLVM does not allow allocations to shrink in place. No arbitrary foreign pointer tests: ownership violations are outside the contract.

### Established inputs

| Input | Evidence | Consequence |
|---|---|---|
| A nonzero alignment must be at least the allocation granularity | [MEM_ADDRESS_REQUIREMENTS](https://learn.microsoft.com/windows/win32/api/winnt/ns-winnt-mem_address_requirements) | VirtualAlloc2 only above the granularity; plain VirtualAlloc below it |
| Alignment requests through VirtualAlloc2 date from Windows 10 version 1803 | [The Old New Thing](https://devblogs.microsoft.com/oldnewthing/20231229-00/?p=109204) | The documented Windows 10 / Server 2016 minimum is not a usable baseline |
| A DPDK developer could not load VirtualAlloc2 on Server 2016 Datacenter build 14393 | [dpdk-dev](https://mails.dpdk.org/archives/dev/2020-April/164827.html) | A static import would stop consumer binaries loading on such hosts (A10) |
| A one-page reservation occupies an entire 64 KiB block of address space | [The Old New Thing](https://devblogs.microsoft.com/oldnewthing/20221216-00/?p=107598) | Granule-rounded reservation costs no extra address space (A07) |
| LLVM's LangRef does not allow in-place shrinking, and optimisations rely on it | [llvm-project#218657](https://github.com/llvm/llvm-project/pull/218657) | No decommit-on-shrink (A06); no allocator attributes (A05) |
| Writing past the requested size of a malloc block is unsupported without realloc | [malloc_usable_size(3)](https://man7.org/linux/man-pages/man3/malloc_usable_size.3.html) | A03 reports usable capacity together with the pointer instead of a later query |
| The CRT's _expand grows or contracts heap blocks in place when the heap has room; on 64-bit it may leave a sub-16 KiB LFH block unshrunk and still return it | [_expand](https://learn.microsoft.com/cpp/c-runtime-library/reference/expand) | Q15 compares growth against it; Q16 positions FlexAlloc relative to it |
| Custom allocators need manual ASan poisoning | [ASan runtime](https://learn.microsoft.com/cpp/sanitizers/asan-runtime) | No allocator-aware ASan claim without explicit poisoning (B02) |
| ASan cannot be combined with /RTC, incremental linking, Edit-and-Continue, or precompiled headers built without ASan | [ASan known issues](https://learn.microsoft.com/cpp/sanitizers/asan-known-issues) | The harness's ASan builds drop /RTC and link without incremental linking; the projects and the Tests PCH stay out of ASan (Q14) |

## 2. Baseline evidence matrix

The baseline workflow ran the unchanged demo and the allocator header used by the demo, with separate subprocesses isolating faults and timeouts. At baseline, CI was red for unmet assertions by design, and expected failures were never marked as passing. It captured per-case outcome, expected baseline result, exit code/output and build logs. A test infrastructure error, timeout outside a specifically tested EOF case, unsupported feature, or inability to obtain the target address is not proof of an allocator defect. The native tests workflow ran independently. The legacy release mask leaves every pointer `allocate` returns unchanged, so the L1 oracle is `ptr == VirtualQuery(ptr).AllocationBase`, checked before release. This table records the baseline predictions, which the Q02 and Q03 runs confirmed; [`qualification/expectations.csv`](../qualification/expectations.csv) keeps each as `baseline` beside the `predicted` outcome for the current code.

| Probe | Review mapping | Spec | Predicted baseline |
|---|---|---|---|
| Basic allocation, alignment, zero-fill | Control | A01/A03 | Pass |
| Default release via VirtualQuery | T1 | A04 | Pass |
| Large alignment (1 MiB, 2 MiB): hold up to 64 blocks until a non-base pointer appears, then release all | L1 | A01/A04 | Fail: the non-base block's reservation survives deallocate. With no non-base pointer in 64 blocks, every release must still succeed |
| Deallocate with another power-of-two or a non-power-of-two alignment | L7 | A04 | Characterisation only: unchanged outcome; silent leak via early return |
| Zero/nonpower alignment, zero size | L7 | A02 | Zero alignment fail; zero size with alignment above the page size fail; others pass |
| Addition overflow with large alignment | L3 | A02 | Fail if wrapped allocation succeeds |
| Committed capacity | L4 | A03 | Fail (stronger contract) |
| Expand within committed page, preserve data | T3/L6 | A05 | Pass |
| Expand null/empty | L6 | A06 | Null fault expected; empty pass |
| Non-shrinking metadata | L6 | A06 | Fail (stronger contract) |
| Expand beyond owned reservation | A06 | A05/A06 | Pass |
| Page-to-page growth within granularity | L5/L6 | A07 | Fail (design probe) |
| Multiple C and C++ translation units | L2/L8 | A08 | Link failure for two C or two C++ files; one C plus one C++ file links, because the symbols mangle differently |
| Allocation failure (injected) | Control | A02 | Pass |
| Demo valid commands | Control | D01 | Pass |
| Demo malformed/missing/out-of-range/trailing/suffixed arguments, extra print/exit arguments, long line, EOF | D1/D2/N3 | D01 | Fail; EOF times out |
| Demo initial failure; failed and successful resize (injected) | D3 | D02/D03 | Initial fault (write through NULL); resize and move pass |
| Commit-failure cleanup, failed-growth atomicity, demo committed capacity (injected) | Design/L6/D4 | A02/A06/D03 | Fail |
| Demo checked arithmetic | N1/N2 | D02 | Unit-level only: neither wrap is reachable end-to-end (N1 needs 2³¹ ints on x86; N2 needs a 2 GiB block without LAA). Synthetic inputs: element-count overflow fails; doubling overflow faults |
| Negative controls (defect injected around the header) | T1/T3/Control | A03/A04/A05 | Each targeted probe fails under its control |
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
| Q04 | Consolidate header and project paths (T4); behaviour-neutral, existing CI passes | Q02 | [Complete](QUALIFICATION-RESULTS.md) in `deff741` |
| Q05 | Correct linkage, prototypes and includes (L2, L8); multi-TU C and C++ probes pass | Q04 | [Complete](QUALIFICATION-RESULTS.md) in `f85afec` |
| Q06 | Decide reservation policy and compatibility baseline: probe the VirtualAlloc2 export on 1607/LTSC 2016 and 1803+, choose {NULL, 0} or legacy fallback, choose reservation headroom, record the decision (A07, A10) | Q02 | [Decided](QUALIFICATION-RESULTS.md): granule reservation, run-time VirtualAlloc2, no fallback; 1607/LTSC 2016 unqualified |
| Q07 | Reservation-base invariant in allocate/deallocate with overflow checks (L1, L3, L5, L7); release, alignment, overflow and commit-failure cleanup probes pass | Q05, Q06 | [Complete](QUALIFICATION-RESULTS.md) in `8255692` |
| Q08 | Report committed capacity (L4, A03) | Q07 | [Complete](QUALIFICATION-RESULTS.md) in `20cf105` |
| Q09 | try_expand page commitment and non-shrinking policy (L6, A05–A07); growth, failure-atomicity and data-preservation probes pass | Q08 | [Complete](QUALIFICATION-RESULTS.md) in `ddb9382` |
| Q10 | Demo allocation failure, capacity tracking and checked arithmetic (D3, D4, N1, N2) | Q08 | [Complete](QUALIFICATION-RESULTS.md) in `59f3a28` |
| Q11 | Demo command framing and EOF (D1, D2, D5, N3); removes `sscanf` and its C4996 | Q02 | [Complete](QUALIFICATION-RESULTS.md) in `e70c9f7` |
| Q12 | Correct linker options (N4); enable W4, then WX once warning-free (B1) | Q05, Q11 | [Complete](QUALIFICATION-RESULTS.md): linker flags and W4 in `733bb53`, WX in `0a9dbbf` |
| Q13 | Qualify /analyze with SAL probes: expected C6386 on `memset(b.ptr, 0, b.size + 1)`, none after try_expand (B02) | Q09, Q12 | [Complete](QUALIFICATION-RESULTS.md): C6386 expectation refuted; header clean, no bounds-check claim |
| Q14 | Dedicated ASan configuration without /RTC, incremental linking or /ZI, with PCH built under ASan; decide manual poisoning (B02) | Q09, Q12 | [Complete](QUALIFICATION-RESULTS.md): ASan builds in the harness only, no manual poisoning; `ad5b38b` |
| Q15 | Measure on x86/x64: reservation footprint parity (expected identical), try_expand success rate, frequency of adjacent reservations as overrun exposure, growth compared with `_expand` and `HeapReAlloc` | Q09 | [Complete](QUALIFICATION-RESULTS.md) in `168092c` |
| Q16 | Document API, scope (blocks of a page or more), compatibility baseline, no-realloc rationale, position relative to `_expand` and overrun non-guarantee in README; full CI passes | Q13, Q14, Q15 | [Complete](QUALIFICATION-RESULTS.md) in `65f92ea` |

The baseline phase is closed: Q00–Q16 are on master, and the qualification suite there asserts the current contracts on every push, so it must stay green. A behaviour change updates `predicted` in `qualification/expectations.csv` in the same commit, before the run that tests it; `baseline` never changes. Fixes must follow measured evidence and separate commits. Keep original tests as controls. Final acceptance requires all applicable contract assertions pass in all supported configurations, no unexpected failures/inconclusive mandatory cases, and explicit documentation of deferred design choices.
