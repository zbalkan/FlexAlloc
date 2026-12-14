//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// Fault injection for the qualification probes (Q03), compiled in with /FI so that the
// demo and allocator sources stay unchanged. Every VirtualAlloc call in the translation
// unit goes through a wrapper that fails the Nth call when
// FLEXALLOC_FAIL_VIRTUALALLOC_AT=N. Calls made inside the CRT and Windows are unaffected.

#ifndef FLEXALLOC_FAULT_SHIM_H
#define FLEXALLOC_FAULT_SHIM_H

#include <windows.h>
#include <stdlib.h>

static LPVOID WINAPI flexallocProbeVirtualAlloc(LPVOID address, SIZE_T size, DWORD type, DWORD protect) {
    static long calls = 0;
    static long failAt = -1;
    if (failAt < 0) {
        char value[32];
        DWORD length = GetEnvironmentVariableA("FLEXALLOC_FAIL_VIRTUALALLOC_AT", value, sizeof value);
        failAt = length > 0 && length < sizeof value ? strtol(value, NULL, 10) : 0;
    }
    if (++calls == failAt) {
        SetLastError(ERROR_NOT_ENOUGH_MEMORY);
        return NULL;
    }
    return VirtualAlloc(address, size, type, protect);
}

#define VirtualAlloc flexallocProbeVirtualAlloc

#endif // FLEXALLOC_FAULT_SHIM_H
