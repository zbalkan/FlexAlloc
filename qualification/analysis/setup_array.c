//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze setup control (Q13). Microsoft's documented C6386 example: clearing one
// byte more than a 25-byte array holds.
#include <string.h>

void analysisSetupArray(void) {
    char buffer[25];
    memset(buffer, 0, sizeof buffer + 1);
}
