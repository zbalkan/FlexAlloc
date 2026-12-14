//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13), recorded only. Writing 8192 bytes into a block pinned to 4096
// bytes without growing it; the counterpart of growth.c.
#include "FlexAlloc.h"

void analysisGrowthUnchecked(memory_block block) {
    if (block.ptr != NULL && block.size == 4096) {
        memset(block.ptr, 0, 8192);
    }
}
