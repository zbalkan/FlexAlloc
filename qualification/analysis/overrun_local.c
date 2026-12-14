//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13), recorded only. A block returned by allocate and held in a local,
// size pinned to 4096: does the analyser apply the field annotation and flag a write of
// 4097 bytes? Earlier runs with an unpinned size reported no warning.
#include "FlexAlloc.h"

void analysisOverrunLocal(void) {
    memory_block block = allocate(4096, 16);
    if (block.ptr != NULL && block.size == 4096) {
        memset(block.ptr, 0, 4097);
    }
    deallocate(block, 16);
}
