//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13), recorded only. The same pinned write through a struct whose size
// field comes before the annotated pointer. Compared with overrun_parameter.c, it shows
// whether naming a field declared later is what stops the annotation.
#include <sal.h>
#include <stddef.h>
#include <string.h>

typedef struct {
    size_t size;
    _Field_size_bytes_(size) void* ptr;
} ordered_block;

void analysisOverrunOrdered(ordered_block block) {
    if (block.ptr != NULL && block.size == 4096) {
        memset(block.ptr, 0, 4097);
    }
}
