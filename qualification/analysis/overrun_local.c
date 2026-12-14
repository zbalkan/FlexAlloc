//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13), recorded only. A block returned by allocate and held in a
// local: does the analyser apply the field annotation and flag a write one byte past
// block.size? The first Windows run (c8a7e80) reported no warning.
#include "FlexAlloc.h"

void analysisOverrun(void) {
    memory_block block = allocate(4096, 16);
    if (block.ptr != NULL) {
        memset(block.ptr, 0, block.size + 1);
        deallocate(block, 16);
    }
}
