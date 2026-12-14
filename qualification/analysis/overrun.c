//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13). Writing one byte past block.size must raise C6386,
// which shows that the SAL annotation on memory_block reaches the analyser.
#include "FlexAlloc.h"

void analysisOverrun(void) {
    memory_block block = allocate(4096, 16);
    if (block.ptr != NULL) {
        memset(block.ptr, 0, block.size + 1);
        deallocate(block, 16);
    }
}
