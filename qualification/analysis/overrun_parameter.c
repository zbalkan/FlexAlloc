//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13), recorded only. A block passed in as a parameter carries the field
// annotation at function entry, so with its size pinned to 4096, writing 4097 bytes is a
// provable overrun once the analyser applies the annotation. On windows-2022 it did not.
#include "FlexAlloc.h"

void analysisOverrunParameter(memory_block block) {
    if (block.ptr != NULL && block.size == 4096) {
        memset(block.ptr, 0, 4097);
    }
}
