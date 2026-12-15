//  SPDX-FileCopyrightText: 2026 Zafer Balkan <zafer@zaferbalkan.com>
//  SPDX-License-Identifier: MIT

// AddressSanitizer probes (Q14). The harness builds this file with /fsanitize=address and
// names the report ASan prints. setup-heap overruns a malloc block, which ASan must report
// as heap-buffer-overflow; the other cases record what ASan does with a FlexAlloc block,
// which the header never poisons. Exit 0 means the access went unnoticed; 12 means the
// case could not be set up.

#include "FlexAlloc.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { ASAN_SILENT = 0, ASAN_INFRA = 12 };

static int setup_heap(void) {
    char* buffer = malloc(16);
    if (!buffer) return ASAN_INFRA;
    ((volatile char*)buffer)[16] = 1;
    free(buffer);
    return ASAN_SILENT;
}

// One byte past the reported size lands in the reserved, uncommitted page after the block.
static int overrun_reserved(void) {
    memory_block block = allocate(1, 16);
    if (!block.ptr) return ASAN_INFRA;
    ((volatile unsigned char*)block.ptr)[block.size] = 1;
    deallocate(block, 16);
    return ASAN_SILENT;
}

// The released reservation is free address space until another allocation claims it.
static int use_after_release(void) {
    memory_block block = allocate(1, 16);
    if (!block.ptr) return ASAN_INFRA;
    volatile unsigned char* bytes = block.ptr;
    deallocate(block, 16);
    bytes[0] = 1;
    return ASAN_SILENT;
}

int main(int argc, char** argv) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    setvbuf(stdout, NULL, _IONBF, 0);
    if (argc != 2) return ASAN_INFRA;
    if (strcmp(argv[1], "setup-heap") == 0) return setup_heap();
    if (strcmp(argv[1], "overrun-reserved") == 0) return overrun_reserved();
    if (strcmp(argv[1], "use-after-release") == 0) return use_after_release();
    printf("unknown case %s\n", argv[1]);
    return ASAN_INFRA;
}
