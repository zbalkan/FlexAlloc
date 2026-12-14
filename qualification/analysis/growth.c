//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13). A 4096-byte block passed in as a parameter: writes within it,
// and 8192 bytes after a successful try_expand(&block, 8192), must raise no C6385 or
// C6386. This guards against false positives; it cannot show the postcondition alone,
// because the analyser forgets block.size after any call that takes the block by pointer.
#include "FlexAlloc.h"

void analysisGrowth(memory_block block) {
    if (block.ptr != NULL && block.size == 4096) {
        memset(block.ptr, 0, 4096);
        if (try_expand(&block, 8192)) {
            memset(block.ptr, 0, 8192);
        }
    }
}
