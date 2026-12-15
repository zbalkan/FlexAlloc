//  SPDX-FileCopyrightText: 2024 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

#ifndef FLEX_ALLOC_H
#define FLEX_ALLOC_H

#include <windows.h>
#include <sal.h>
#include <stddef.h>
#include <stdint.h>
#include <assert.h>
#include <string.h>

/* The SAL annotation records that ptr spans size bytes. It is empty outside /analyze,
   and qualification found that /analyze does not enforce it through a memory_block. */
typedef struct {
    _Field_size_bytes_(size) void* ptr;
    size_t size;
} memory_block;

/// Retrieve the system's page size.
static inline size_t getSystemPageSize(void) {
    SYSTEM_INFO sysInfo;
    GetSystemInfo(&sysInfo);
    return sysInfo.dwPageSize;
}

/* The page size and allocation granularity are powers of two on Windows. */
static inline size_t flex_round_up(size_t size, size_t unit) {
    size_t mask = unit - 1;
    return size > SIZE_MAX - mask ? 0 : (size + mask) & ~mask;
}

static inline void *flex_reserve(size_t bytes, size_t alignment, size_t granularity) {
    if (alignment <= granularity)
        return VirtualAlloc(NULL, bytes, MEM_RESERVE, PAGE_READWRITE);

    typedef PVOID (WINAPI *alloc2_fn)(HANDLE, PVOID, SIZE_T, ULONG, ULONG,
                                      PMEM_EXTENDED_PARAMETER, ULONG);
    HMODULE module = GetModuleHandleW(L"KernelBase.dll");
    FARPROC address = module ? GetProcAddress(module, "VirtualAlloc2") : NULL;
    if (!address) return NULL;
    alloc2_fn reserve;
    /* Use the SDK signature and Windows function pointer representation. */
    memcpy(&reserve, &address, sizeof(reserve));
    MEM_ADDRESS_REQUIREMENTS requirements = { 0 };
    MEM_EXTENDED_PARAMETER parameter = { 0 };
    requirements.Alignment = alignment;
    parameter.Type = MemExtendedParameterAddressRequirements;
    parameter.Pointer = &requirements;
    return reserve(GetCurrentProcess(), NULL, bytes, MEM_RESERVE,
                   PAGE_READWRITE, &parameter, 1);
}

static inline void flex_release(void *base) {
    BOOL released = VirtualFree(base, 0, MEM_RELEASE);
    assert(released);
    (void)released;
}

static inline memory_block allocate(size_t size, size_t alignment) {
    memory_block result = { NULL, 0 };
    if (!size || !alignment || (alignment & (alignment - 1))) return result;

    SYSTEM_INFO sys;
    GetSystemInfo(&sys);
    size_t reserved = flex_round_up(size, sys.dwAllocationGranularity);
    if (!reserved) return result;
    void *base = flex_reserve(reserved, alignment, sys.dwAllocationGranularity);
    if (!base) return result;
    if (!VirtualAlloc(base, size, MEM_COMMIT, PAGE_READWRITE)) {
        flex_release(base);
        return result;
    }
    result.ptr = base;
    result.size = flex_round_up(size, sys.dwPageSize);
    return result;
}

/// Release the entire reservation, independent of the recorded capacity.
static inline void deallocate(memory_block block, size_t alignment) {
    (void)alignment;
    if (block.ptr) flex_release(block.ptr);
}

/// Grow within the original reservation. Never move or shrink the block.
/// On success the block holds at least new_size bytes.
_Success_(return != 0) _Post_satisfies_(block->size >= new_size)
static inline int try_expand(_Inout_opt_ memory_block *block, size_t new_size) {
    if (!block || !block->ptr || !block->size) return 0;
    if (new_size <= block->size) return 1;

    size_t capacity = flex_round_up(new_size, getSystemPageSize());
    if (!capacity) return 0;

    /* A neighboring reservation can start exactly at the end of this one.
       Check ownership before attempting to commit even a single page. */
    unsigned char *tail = (unsigned char *)block->ptr + block->size;
    MEMORY_BASIC_INFORMATION info;
    if (!VirtualQuery(tail, &info, sizeof(info)) ||
        info.State != MEM_RESERVE || info.AllocationBase != block->ptr ||
        info.BaseAddress != tail || capacity - block->size > info.RegionSize)
        return 0;
    if (!VirtualAlloc(tail, capacity - block->size, MEM_COMMIT, PAGE_READWRITE))
        return 0;
    block->size = capacity;
    return 1;
}

#endif /* FLEX_ALLOC_H */
