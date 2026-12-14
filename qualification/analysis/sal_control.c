//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze control (Q13). A plain parameter annotation and a write one byte past it
// must raise C6386; if not, the analysis setup itself reports nothing.
#include <sal.h>
#include <string.h>

void analysisControl(_Out_writes_bytes_(size) void* buffer, size_t size) {
    memset(buffer, 0, size + 1);
}
