//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze probe (Q13), recorded only. Writing 8192 bytes into a block of unknown size
// without growing it. If this warns and growth.c does not, the success postcondition on
// try_expand is what makes growth.c safe for the analyser.
#include "FlexAlloc.h"

void analysisGrowthUnchecked(memory_block block) {
    if (block.ptr != NULL) {
        memset(block.ptr, 0, 8192);
    }
}
