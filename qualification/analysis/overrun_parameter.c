//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13). A block passed in as a parameter carries the field annotation
// at function entry, so a write one byte past block.size must raise C6386.
#include "FlexAlloc.h"

void analysisOverrunParameter(memory_block block) {
    if (block.ptr != NULL) {
        memset(block.ptr, 0, block.size + 1);
    }
}
