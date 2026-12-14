//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13). A block passed in as a parameter: writes within block.size, and
// 8192 bytes after a successful try_expand(&block, 8192), must raise no C6385 or C6386.
#include "FlexAlloc.h"

void analysisGrowth(memory_block block) {
    if (block.ptr != NULL) {
        memset(block.ptr, 0, block.size);
        if (try_expand(&block, 8192)) {
            memset(block.ptr, 0, 8192);
        }
    }
}
