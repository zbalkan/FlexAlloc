//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// /analyze setup control (Q13). Dereferencing a pointer that is always NULL must raise
// C6011. If this is silent, the harness is not seeing analysis output at all.
void analysisSetupNull(void) {
    int* value = (int*)0;
    *value = 1;
}
