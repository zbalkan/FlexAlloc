//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13). Writes within block.size, before and after a successful
// try_expand, must raise no buffer warning (C6385 or C6386).
#include "FlexAlloc.h"

void analysisGrowth(void) {
    memory_block block = allocate(4096, 16);
    if (block.ptr != NULL) {
        memset(block.ptr, 0, block.size);
        if (try_expand(&block, 8192)) {
            memset(block.ptr, 0, 8192);
        }
        deallocate(block, 16);
    }
}
