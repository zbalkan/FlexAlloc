//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13). A block passed in as a parameter carries the field annotation
// at function entry. With its size pinned to 4096, writing 4097 bytes must raise C6386.
#include "FlexAlloc.h"

void analysisOverrunParameter(memory_block block) {
    if (block.ptr != NULL && block.size == 4096) {
        memset(block.ptr, 0, 4097);
    }
}
