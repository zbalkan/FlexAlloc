//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// Baseline probes for the allocator header used by the demo.
// The header is included first and unchanged, the way the demo consumes it.
// Each invocation runs one case; the exit code carries the outcome:
//   0  PASS, or a characterisation that printed an OBSERVED line
//   10 FAIL: the assertion did not hold
//   11 INCONCLUSIVE: the precondition could not be produced
//   12 INFRA: the probe itself could not run
// Any other termination (an exception code or abort) is a FAULT for the driver.

#include "FlexAlloc.h"

#include <stdio.h>
#include <string.h>

enum {
    PROBE_PASS = 0,
    PROBE_FAIL = 10,
    PROBE_INCONCLUSIVE = 11,
    PROBE_INFRA = 12
};

#define MIB ((size_t)1 << 20)

static size_t g_pageSize;
static size_t g_granularity;

static int check(int condition, const char* what) {
    if (!condition) {
        printf("DETAIL failed: %s\n", what);
    }
    return condition;
}

static int query(const void* address, MEMORY_BASIC_INFORMATION* info) {
    return VirtualQuery(address, info, sizeof *info) == sizeof *info;
}

static const char* stateName(DWORD state) {
    switch (state) {
    case MEM_COMMIT: return "MEM_COMMIT";
    case MEM_RESERVE: return "MEM_RESERVE";
    case MEM_FREE: return "MEM_FREE";
    default: return "unknown";
    }
}

static DWORD stateOf(const void* address) {
    MEMORY_BASIC_INFORMATION info;
    return query(address, &info) ? info.State : 0;
}

static void* allocationBase(const void* address) {
    MEMORY_BASIC_INFORMATION info;
    return query(address, &info) && info.State != MEM_FREE ? info.AllocationBase : NULL;
}

/// Committed bytes from address to the end of its committed region, or 0.
static size_t committedFrom(const void* address) {
    MEMORY_BASIC_INFORMATION info;
    if (!query(address, &info) || info.State != MEM_COMMIT) {
        return 0;
    }
    return info.RegionSize - (size_t)((const char*)address - (const char*)info.BaseAddress);
}

/// Bytes of address space owned by the reservation that starts at base.
static size_t reservationSize(void* base) {
    MEMORY_BASIC_INFORMATION info;
    size_t total = 0;
    const char* cursor = (const char*)base;
    while (query(cursor, &info) && info.State != MEM_FREE && info.AllocationBase == base) {
        total += info.RegionSize;
        cursor += info.RegionSize;
    }
    return total;
}

/// Cleans up a reservation that deallocate failed to release, so later probes start clean.
static void releaseReservation(void* base) {
    if (base != NULL && stateOf(base) != MEM_FREE) {
        VirtualFree(base, 0, MEM_RELEASE);
    }
}

static int allZero(const void* bytes, size_t count) {
    const unsigned char* cursor = (const unsigned char*)bytes;
    for (size_t i = 0; i < count; ++i) {
        if (cursor[i] != 0) {
            return 0;
        }
    }
    return 1;
}

static unsigned char patternAt(size_t index) {
    return (unsigned char)(index * 31u + 7u);
}

static void fillPattern(void* bytes, size_t count) {
    unsigned char* cursor = (unsigned char*)bytes;
    for (size_t i = 0; i < count; ++i) {
        cursor[i] = patternAt(i);
    }
}

static int hasPattern(const void* bytes, size_t count) {
    const unsigned char* cursor = (const unsigned char*)bytes;
    for (size_t i = 0; i < count; ++i) {
        if (cursor[i] != patternAt(i)) {
            return 0;
        }
    }
    return 1;
}

/// A02 cases: the call must return exactly {NULL, 0}. The returned pointer is never
/// touched or released, because after an overflow it may lie outside any allocation.
static int expectEmpty(memory_block block, const char* call) {
    if (block.ptr == NULL && block.size == 0) {
        return PROBE_PASS;
    }
    printf("DETAIL %s returned ptr=%p size=%zu instead of {NULL, 0}\n", call, block.ptr, block.size);
    return PROBE_FAIL;
}

// A01/A03: storage of at least the requested size, aligned, committed, zeroed and writable.
static int caseAllocBasic(void) {
    memory_block block = allocate(1024, 16);
    if (!check(block.ptr != NULL, "allocate(1024, 16) returned NULL")) {
        return PROBE_FAIL;
    }
    int ok = 1;
    ok &= check(block.size >= 1024, "size below the request");
    ok &= check(((uintptr_t)block.ptr & 15u) == 0, "pointer not 16-byte aligned");
    ok &= check(committedFrom(block.ptr) >= block.size, "reported bytes not committed");
    ok &= check(allZero(block.ptr, block.size), "initial bytes not zero");
    fillPattern(block.ptr, block.size);
    ok &= check(hasPattern(block.ptr, block.size), "written bytes not read back");
    deallocate(block, 16);
    return ok ? PROBE_PASS : PROBE_FAIL;
}

// T1/A04: deallocate releases the whole reservation.
static int caseReleaseDefault(void) {
    memory_block block = allocate(1024, 16);
    void* base = block.ptr != NULL ? allocationBase(block.ptr) : NULL;
    if (base == NULL) {
        printf("DETAIL could not allocate and locate a block\n");
        return PROBE_INFRA;
    }
    deallocate(block, 16);
    DWORD state = stateOf(base);
    printf("DETAIL base=%p state after deallocate=%s\n", base, stateName(state));
    if (!check(state == MEM_FREE, "reservation not released")) {
        releaseReservation(base);
        return PROBE_FAIL;
    }
    return PROBE_PASS;
}

// L1, A01/A04: large-alignment blocks are aligned, and deallocate releases every reservation,
// including one whose returned pointer is not its base. Blocks are held so that successive
// reservations land at new addresses; at baseline a non-base pointer appears within a few
// attempts. If none appears in the budget, every pointer was a reservation base.
static int releaseWithAlignment(size_t alignment) {
    enum { attempts = 64 };
    memory_block held[attempts];
    void* bases[attempts];
    size_t count = 0;
    int misaligned = 0;
    int witnessed = 0;

    while (count < attempts && !witnessed && !misaligned) {
        memory_block block = allocate(g_pageSize, alignment);
        void* base = block.ptr != NULL ? allocationBase(block.ptr) : NULL;
        if (base == NULL) {
            printf("DETAIL allocation %zu failed or could not be located\n", count);
            for (size_t i = 0; i < count; ++i) {
                deallocate(held[i], alignment);
                releaseReservation(bases[i]);
            }
            return PROBE_INFRA;
        }
        misaligned = ((uintptr_t)block.ptr & (alignment - 1)) != 0;
        witnessed = base != block.ptr;
        if (witnessed) {
            printf("DETAIL non-base pointer after %zu blocks: ptr=%p base=%p\n", count, block.ptr, base);
        }
        held[count] = block;
        bases[count] = base;
        ++count;
    }
    check(!misaligned, "pointer not aligned to the requested alignment");
    if (!witnessed) {
        printf("DETAIL all %zu pointers were reservation bases\n", count);
    }

    size_t leaked = 0;
    for (size_t i = 0; i < count; ++i) {
        deallocate(held[i], alignment);
        if (stateOf(bases[i]) != MEM_FREE) {
            printf("DETAIL reservation %p (ptr=%p) survived deallocate\n", bases[i], held[i].ptr);
            releaseReservation(bases[i]);
            ++leaked;
        }
    }
    return misaligned || leaked != 0 ? PROBE_FAIL : PROBE_PASS;
}

static int caseReleaseAlign1MiB(void) {
    return releaseWithAlignment(MIB);
}

static int caseReleaseAlign2MiB(void) {
    return releaseWithAlignment(2 * MIB);
}

// L7 characterisation: deallocate with a different power-of-two alignment.
static int caseDeallocMismatchPow2(void) {
    memory_block block = allocate(g_pageSize, 16);
    void* base = block.ptr != NULL ? allocationBase(block.ptr) : NULL;
    if (base == NULL) {
        return PROBE_INFRA;
    }
    deallocate(block, g_granularity);
    int released = stateOf(base) == MEM_FREE;
    releaseReservation(base);
    printf("OBSERVED %s\n", released ? "released" : "retained");
    return PROBE_PASS;
}

// L7 characterisation: deallocate with a non-power-of-two alignment.
static int caseDeallocNonPow2(void) {
    memory_block block = allocate(g_pageSize, 16);
    void* base = block.ptr != NULL ? allocationBase(block.ptr) : NULL;
    if (base == NULL) {
        return PROBE_INFRA;
    }
    deallocate(block, 24);
    int released = stateOf(base) == MEM_FREE;
    releaseReservation(base);
    printf("OBSERVED %s\n", released ? "released" : "retained");
    return PROBE_PASS;
}

static int caseAlignmentZero(void) {
    return expectEmpty(allocate(1024, 0), "allocate(1024, 0)");
}

static int caseAlignmentNonPow2(void) {
    return expectEmpty(allocate(1024, 24), "allocate(1024, 24)");
}

static int caseZeroSizeSmallAlignment(void) {
    return expectEmpty(allocate(0, 16), "allocate(0, 16)");
}

static int caseZeroSizeLargeAlignment(void) {
    return expectEmpty(allocate(0, MIB), "allocate(0, 1 MiB)");
}

// L3: size + alignment wraps to 1 byte.
static int caseOverflowLargeAlignment(void) {
    return expectEmpty(allocate(SIZE_MAX - MIB + 2, MIB), "allocate(SIZE_MAX - 1 MiB + 2, 1 MiB)");
}

static int caseHugeSizeSmallAlignment(void) {
    return expectEmpty(allocate(SIZE_MAX - g_pageSize, 16), "allocate(SIZE_MAX - page, 16)");
}

// L4/A03: the reported size is the usable committed capacity from ptr.
static int caseCommittedCapacity(void) {
    size_t requests[3];
    requests[0] = 1;
    requests[1] = g_pageSize - 1;
    requests[2] = g_pageSize + 1;
    int ok = 1;
    for (size_t i = 0; i < sizeof requests / sizeof requests[0]; ++i) {
        memory_block block = allocate(requests[i], 16);
        if (block.ptr == NULL) {
            printf("DETAIL allocate(%zu, 16) returned NULL\n", requests[i]);
            return PROBE_INFRA;
        }
        size_t committed = committedFrom(block.ptr);
        printf("DETAIL request=%zu size=%zu committed=%zu\n", requests[i], block.size, committed);
        ok &= check(block.size == committed, "reported size differs from committed capacity");
        deallocate(block, 16);
    }
    return ok ? PROBE_PASS : PROBE_FAIL;
}

// T3/L6, A05: growth inside the committed page keeps the pointer and the data.
static int caseExpandWithinPage(void) {
    memory_block block = allocate(1024, 16);
    if (block.ptr == NULL) {
        return PROBE_INFRA;
    }
    void* original = block.ptr;
    fillPattern(original, 1024);
    int ok = 1;
    ok &= check(try_expand(&block, 2048) == 1, "try_expand(&block, 2048) did not succeed");
    ok &= check(block.ptr == original, "pointer moved");
    ok &= check(block.size >= 2048, "size below the request");
    ok &= check(hasPattern(original, 1024), "original bytes changed");
    ok &= check(allZero((const char*)original + 1024, 1024), "bytes beyond the old size not zero");
    deallocate(block, 16);
    return ok ? PROBE_PASS : PROBE_FAIL;
}

// L6/A06: a null block pointer is rejected. The volatile keeps the call from being folded away.
static int caseExpandNull(void) {
    memory_block* volatile target = NULL;
    int result = try_expand(target, 1);
    return check(result == 0, "try_expand(NULL, 1) did not return 0") ? PROBE_PASS : PROBE_FAIL;
}

// L6/A06: an empty block cannot grow and stays empty.
static int caseExpandEmpty(void) {
    memory_block block = { NULL, 0 };
    int ok = 1;
    ok &= check(try_expand(&block, 1) == 0, "try_expand on an empty block succeeded");
    ok &= check(block.ptr == NULL && block.size == 0, "empty block changed");
    return ok ? PROBE_PASS : PROBE_FAIL;
}

// L6/A06: a request within capacity succeeds and never lowers the size.
static int caseExpandNonShrinking(void) {
    memory_block block = allocate(2048, 16);
    if (block.ptr == NULL) {
        return PROBE_INFRA;
    }
    void* original = block.ptr;
    size_t before = block.size;
    int result = try_expand(&block, 1024);
    printf("DETAIL result=%d size before=%zu after=%zu\n", result, before, block.size);
    int ok = 1;
    ok &= check(result == 1, "request within capacity did not succeed");
    ok &= check(block.ptr == original, "pointer moved");
    ok &= check(block.size >= before, "size was lowered");
    deallocate(block, 16);
    return ok ? PROBE_PASS : PROBE_FAIL;
}

// A05/A06: growth past the owned reservation fails and leaves the block untouched.
static int caseExpandBeyondReservation(void) {
    memory_block block = allocate(1024, 16);
    void* base = block.ptr != NULL ? allocationBase(block.ptr) : NULL;
    if (base == NULL) {
        return PROBE_INFRA;
    }
    fillPattern(block.ptr, 1024);
    memory_block before = block;
    size_t owned = reservationSize(base) - (size_t)((char*)block.ptr - (char*)base);
    int result = try_expand(&block, owned + 1);
    printf("DETAIL owned from ptr=%zu request=%zu result=%d\n", owned, owned + 1, result);
    int ok = 1;
    ok &= check(result == 0, "growth beyond the reservation succeeded");
    ok &= check(block.ptr == before.ptr && block.size == before.size, "block changed");
    ok &= check(hasPattern(block.ptr, 1024), "contents changed");
    deallocate(block, 16);
    return ok ? PROBE_PASS : PROBE_FAIL;
}

// L5/L6, A07: growth by one page within the allocation granularity commits it in place.
static int caseExpandPageToPage(void) {
    memory_block block = allocate(g_pageSize, 16);
    if (block.ptr == NULL) {
        return PROBE_INFRA;
    }
    void* original = block.ptr;
    fillPattern(original, g_pageSize);
    int result = try_expand(&block, 2 * g_pageSize);
    size_t committed = committedFrom(original);
    printf("DETAIL result=%d size=%zu committed=%zu\n", result, block.size, committed);
    int ok = 1;
    ok &= check(result == 1, "growth to two pages did not succeed");
    ok &= check(block.ptr == original, "pointer moved");
    ok &= check(block.size >= 2 * g_pageSize, "size below the request");
    ok &= check(hasPattern(original, g_pageSize), "original page changed");
    if (check(committed >= 2 * g_pageSize, "second page not committed")) {
        ok &= check(allZero((const char*)original + g_pageSize, g_pageSize), "second page not zero");
    }
    else {
        ok = 0;
    }
    deallocate(block, 16);
    return ok ? PROBE_PASS : PROBE_FAIL;
}

// A02 under an injected failure: when VirtualAlloc fails, allocate returns {NULL, 0}.
// Meaningful only in the fault-injection build run with FLEXALLOC_FAIL_VIRTUALALLOC_AT=1.
static int caseAllocFailure(void) {
#ifndef FLEXALLOC_FAULT_SHIM_H
    printf("DETAIL built without probes/fault_shim.h\n");
    return PROBE_INFRA;
#else
    return expectEmpty(allocate(1024, 16), "allocate(1024, 16) with the first VirtualAlloc failing");
#endif
}

typedef int (*ProbeCase)(void);

static const struct {
    const char* name;
    ProbeCase run;
} g_cases[] = {
    { "alloc_basic", caseAllocBasic },
    { "release_default", caseReleaseDefault },
    { "release_align_1mib", caseReleaseAlign1MiB },
    { "release_align_2mib", caseReleaseAlign2MiB },
    { "dealloc_mismatch_pow2", caseDeallocMismatchPow2 },
    { "dealloc_nonpow2", caseDeallocNonPow2 },
    { "alignment_zero", caseAlignmentZero },
    { "alignment_nonpow2", caseAlignmentNonPow2 },
    { "zero_size_small_alignment", caseZeroSizeSmallAlignment },
    { "zero_size_large_alignment", caseZeroSizeLargeAlignment },
    { "overflow_large_alignment", caseOverflowLargeAlignment },
    { "huge_size_small_alignment", caseHugeSizeSmallAlignment },
    { "committed_capacity", caseCommittedCapacity },
    { "expand_within_page", caseExpandWithinPage },
    { "expand_null", caseExpandNull },
    { "expand_empty", caseExpandEmpty },
    { "expand_non_shrinking", caseExpandNonShrinking },
    { "expand_beyond_reservation", caseExpandBeyondReservation },
    { "expand_page_to_page", caseExpandPageToPage },
    { "alloc_failure", caseAllocFailure },
};

int main(int argc, char** argv) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    setvbuf(stdout, NULL, _IONBF, 0); // Unbuffered, so DETAIL lines survive a fault.

    SYSTEM_INFO info;
    GetSystemInfo(&info);
    g_pageSize = info.dwPageSize;
    g_granularity = info.dwAllocationGranularity;
    printf("ENV page=%zu granularity=%zu pointer_bits=%zu\n", g_pageSize, g_granularity, sizeof(void*) * 8);

    if (argc != 2) {
        printf("DETAIL usage: probe <case>\n");
        return PROBE_INFRA;
    }
    for (size_t i = 0; i < sizeof g_cases / sizeof g_cases[0]; ++i) {
        if (strcmp(argv[1], g_cases[i].name) == 0) {
            return g_cases[i].run();
        }
    }
    printf("DETAIL unknown case %s\n", argv[1]);
    return PROBE_INFRA;
}
