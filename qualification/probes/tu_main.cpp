//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// C++ entry point for the multi-translation-unit link probes (A08).
#include "FlexAlloc.h"

extern "C" int probeTranslationUnitA(void);

int main() {
    memory_block block = allocate(64, 16);
    int ok = block.ptr != NULL && probeTranslationUnitA();
    deallocate(block, 16);
    return ok ? 0 : 1;
}
