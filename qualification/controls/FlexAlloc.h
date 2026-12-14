//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// Negative-control wrapper. Probes built with /I qualification/controls include this file
// as "FlexAlloc.h". It includes the real header with its entry points renamed and exposes
// the API again with one defect, chosen by FLEXALLOC_CONTROL. The defect sits at the API
// boundary, so each control works against whatever src/FlexAlloc.h currently implements.

#ifndef FLEXALLOC_CONTROL_H
#define FLEXALLOC_CONTROL_H

#define allocate flexallocRealAllocate
#define deallocate flexallocRealDeallocate
#define try_expand flexallocRealTryExpand
#include "../../src/FlexAlloc.h"
#undef allocate
#undef deallocate
#undef try_expand

#define FLEXALLOC_CONTROL_NO_RELEASE 1
#define FLEXALLOC_CONTROL_EXPAND_NEVER 2
#define FLEXALLOC_CONTROL_DIRTY_ALLOCATION 3

#if !defined(FLEXALLOC_CONTROL) || FLEXALLOC_CONTROL < 1 || FLEXALLOC_CONTROL > 3
#error "Define FLEXALLOC_CONTROL as 1, 2 or 3 to select a negative control"
#endif

/// Control 3 fills every new block with 0xCD, so zero-initialisation probes must fail.
static memory_block allocate(size_t size, size_t alignment) {
    memory_block block = flexallocRealAllocate(size, alignment);
#if FLEXALLOC_CONTROL == FLEXALLOC_CONTROL_DIRTY_ALLOCATION
    unsigned char* bytes = (unsigned char*)block.ptr;
    for (size_t i = 0; i < block.size; ++i) {
        bytes[i] = 0xCD;
    }
#endif
    return block;
}

/// Control 1 drops the release, so release probes must find the reservation alive.
static void deallocate(memory_block block, size_t alignment) {
#if FLEXALLOC_CONTROL == FLEXALLOC_CONTROL_NO_RELEASE
    (void)block;
    (void)alignment;
#else
    flexallocRealDeallocate(block, alignment);
#endif
}

/// Control 2 refuses all growth, so in-place growth probes must fail.
static int try_expand(memory_block* block, size_t newSize) {
#if FLEXALLOC_CONTROL == FLEXALLOC_CONTROL_EXPAND_NEVER
    (void)block;
    (void)newSize;
    return 0;
#else
    return flexallocRealTryExpand(block, newSize);
#endif
}

#endif // FLEXALLOC_CONTROL_H
