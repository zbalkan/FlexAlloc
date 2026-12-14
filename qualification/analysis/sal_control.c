//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze control (Q13). A plain parameter annotation; with the size pinned by the
// branch, writing one byte past it is a provable overrun and must raise C6386.
#include <sal.h>
#include <string.h>

void analysisControl(_Out_writes_bytes_(size) void* buffer, size_t size) {
    if (size == 16) {
        memset(buffer, 0, 17);
    }
}
