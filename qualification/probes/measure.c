//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// Measurements (Q15). Each invocation runs one case and uses the exit codes of
// probe_main.c: 0 with an OBSERVED line for a measurement, 10 when the footprint
// assertion fails, 12 when a case cannot set up its allocations.
//   footprint-parity    FlexAlloc's address-space footprint against the baseline's
//                       reservation call: equal up to a page alignment, never larger above
//   growth-*            in-place growth while doubling a 4 KiB block to 16 MiB, moving it
//                       when growth fails, the way the demo grows its array
//   adjacency           how many fully committed one-granule blocks have a mapped
//                       neighbour, where an overrun corrupts memory instead of faulting

#include "FlexAlloc.h"

#include <malloc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { PROBE_PASS = 0, PROBE_FAIL = 10, PROBE_INFRA = 12 };

#define GROWTH_START ((size_t)4096)
#define GROWTH_STEPS 12 /* 8 KiB to 16 MiB */
#define ADJACENCY_BLOCKS 256

static size_t g_page;
static size_t g_granularity;

static size_t round_to(size_t size, size_t unit) {
    return (size + unit - 1) & ~(unit - 1);
}

// The address space a reservation makes unusable: its regions, up to the next granule.
static size_t footprint(void* base) {
    size_t total = 0;
    unsigned char* address = base;
    MEMORY_BASIC_INFORMATION info;
    while (VirtualQuery(address, &info, sizeof info) && info.AllocationBase == base) {
        total += info.RegionSize;
        address = (unsigned char*)info.BaseAddress + info.RegionSize;
    }
    return round_to(total, g_granularity);
}

// The baseline's reservation (3334cae): the size itself up to a page alignment,
// otherwise size + alignment, aligned by hand inside it.
static void* baseline_reserve(size_t size, size_t alignment) {
    size_t total = alignment <= g_page ? size : size + alignment;
    return VirtualAlloc(NULL, total, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
}

static int footprint_parity(void) {
    static const size_t sizes[] = { 1, 4095, 4096, 4097, 65535, 65536, 65537, ((size_t)1 << 20) + 1 };
    static const size_t alignments[] = { 16, 8192, 65536, (size_t)1 << 20 };
    int failures = 0;
    for (size_t a = 0; a < sizeof alignments / sizeof alignments[0]; ++a) {
        for (size_t s = 0; s < sizeof sizes / sizeof sizes[0]; ++s) {
            size_t size = sizes[s], alignment = alignments[a];
            memory_block block = allocate(size, alignment);
            void* baseline = baseline_reserve(size, alignment);
            if (!block.ptr || !baseline) {
                printf("DETAIL size %zu alignment %zu could not be allocated\n", size, alignment);
                if (block.ptr) deallocate(block, alignment);
                if (baseline) VirtualFree(baseline, 0, MEM_RELEASE);
                return PROBE_INFRA;
            }
            size_t flex = footprint(block.ptr), base = footprint(baseline);
            int held = alignment <= g_page ? flex == base : flex <= base;
            if (!held) {
                printf("DETAIL size %zu alignment %zu: FlexAlloc %zu bytes, baseline %zu\n",
                       size, alignment, flex, base);
                ++failures;
            }
            deallocate(block, alignment);
            VirtualFree(baseline, 0, MEM_RELEASE);
        }
    }
    return failures ? PROBE_FAIL : PROBE_PASS;
}

static const char* share(int count, int total) {
    if (count == 0) return "none";
    if (count == total) return "all";
    return 2 * count > total ? "most" : "some";
}

static int growth_flexalloc(void) {
    memory_block block = allocate(GROWTH_START, 16);
    if (!block.ptr) return PROBE_INFRA;
    int in_place = 0;
    for (int step = 1; step <= GROWTH_STEPS; ++step) {
        size_t target = GROWTH_START << step;
        if (try_expand(&block, target)) {
            ++in_place;
            continue;
        }
        memory_block moved = allocate(target, 16);
        if (!moved.ptr) {
            deallocate(block, 16);
            return PROBE_INFRA;
        }
        memcpy(moved.ptr, block.ptr, block.size);
        deallocate(block, 16);
        block = moved;
    }
    deallocate(block, 16);
    printf("OBSERVED %d/%d\n", in_place, GROWTH_STEPS);
    return PROBE_PASS;
}

static int growth_expand(void) {
    void* p = malloc(GROWTH_START);
    if (!p) return PROBE_INFRA;
    int in_place = 0;
    for (int step = 1; step <= GROWTH_STEPS; ++step) {
        size_t target = GROWTH_START << step;
        if (_expand(p, target)) {
            ++in_place;
            continue;
        }
        void* moved = realloc(p, target);
        if (!moved) {
            free(p);
            return PROBE_INFRA;
        }
        p = moved;
    }
    free(p);
    printf("DETAIL %d/%d in place\n", in_place, GROWTH_STEPS);
    printf("OBSERVED %s\n", share(in_place, GROWTH_STEPS));
    return PROBE_PASS;
}

static int growth_heaprealloc(void) {
    HANDLE heap = GetProcessHeap();
    void* p = HeapAlloc(heap, 0, GROWTH_START);
    if (!p) return PROBE_INFRA;
    int in_place = 0;
    for (int step = 1; step <= GROWTH_STEPS; ++step) {
        size_t target = GROWTH_START << step;
        if (HeapReAlloc(heap, HEAP_REALLOC_IN_PLACE_ONLY, p, target)) {
            ++in_place;
            continue;
        }
        void* moved = HeapReAlloc(heap, 0, p, target);
        if (!moved) {
            HeapFree(heap, 0, p);
            return PROBE_INFRA;
        }
        p = moved;
    }
    HeapFree(heap, 0, p);
    printf("DETAIL %d/%d in place\n", in_place, GROWTH_STEPS);
    printf("OBSERVED %s\n", share(in_place, GROWTH_STEPS));
    return PROBE_PASS;
}

static int adjacency(void) {
    static memory_block blocks[ADJACENCY_BLOCKS];
    int held = 0, exposed = 0;
    while (held < ADJACENCY_BLOCKS && (blocks[held] = allocate(g_granularity, 16)).ptr) ++held;
    for (int i = 0; i < held && held == ADJACENCY_BLOCKS; ++i) {
        MEMORY_BASIC_INFORMATION info;
        unsigned char* end = (unsigned char*)blocks[i].ptr + blocks[i].size;
        if (VirtualQuery(end, &info, sizeof info) && info.State != MEM_FREE) ++exposed;
    }
    for (int i = 0; i < held; ++i) deallocate(blocks[i], 16);
    if (held < ADJACENCY_BLOCKS) {
        printf("DETAIL only %d of %d blocks allocated\n", held, ADJACENCY_BLOCKS);
        return PROBE_INFRA;
    }
    printf("DETAIL %d/%d blocks end where another mapping starts\n", exposed, ADJACENCY_BLOCKS);
    printf("OBSERVED %s\n", share(exposed, ADJACENCY_BLOCKS));
    return PROBE_PASS;
}

int main(int argc, char** argv) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    setvbuf(stdout, NULL, _IONBF, 0);
    SYSTEM_INFO info;
    GetSystemInfo(&info);
    g_page = info.dwPageSize;
    g_granularity = info.dwAllocationGranularity;
    printf("ENV page=%zu granularity=%zu pointer_bits=%zu\n", g_page, g_granularity, sizeof(void*) * 8);
    if (argc != 2) return PROBE_INFRA;
    if (strcmp(argv[1], "footprint-parity") == 0) return footprint_parity();
    if (strcmp(argv[1], "growth-flexalloc") == 0) return growth_flexalloc();
    if (strcmp(argv[1], "growth-expand") == 0) return growth_expand();
    if (strcmp(argv[1], "growth-heaprealloc") == 0) return growth_heaprealloc();
    if (strcmp(argv[1], "adjacency") == 0) return adjacency();
    printf("DETAIL unknown case %s\n", argv[1]);
    return PROBE_INFRA;
}
