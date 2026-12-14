#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "FlexAlloc.h"

enum { FAIL = 1, INCONCLUSIVE = 2, INFRA = 3 };
#define CHECK(expr) do { if (!(expr)) { puts(#expr); return FAIL; } } while (0)
#define QUERY(ptr, info) do { if (VirtualQuery(ptr, &info, sizeof(info)) != sizeof(info)) return INFRA; } while (0)

static int large_alignment(size_t alignment) {
    memory_block held[32];
    for (size_t i = 0; i < 32; ++i) {
        MEMORY_BASIC_INFORMATION info;
        held[i] = allocate(37, alignment);
        void *ptr = held[i].ptr;
        if (!ptr) return INCONCLUSIVE;
        QUERY(ptr, info);
        CHECK((uintptr_t)ptr % alignment == 0 && held[i].size >= 37);
        if (ptr != info.AllocationBase) {
            void *base = info.AllocationBase;
            deallocate(held[i], alignment);
            QUERY(base, info);
            printf("attempt=%zu interior pointer, released=%d\n", i + 1, info.State == MEM_FREE);
            return FAIL;
        }
    }
    for (size_t i = 0; i < 32; ++i) {
        MEMORY_BASIC_INFORMATION info;
        deallocate(held[i], alignment);
        QUERY(held[i].ptr, info);
        CHECK(info.State == MEM_FREE);
    }
    return INCONCLUSIVE; /* Baseline witness budget exhausted. */
}

static int rejected(size_t size, size_t alignment) {
    memory_block b = allocate(size, alignment);
    CHECK(!b.ptr && b.size == 0);
    return 0;
}

int main(int argc, char **argv) {
    SYSTEM_INFO sys;
    GetSystemInfo(&sys);
    SetErrorMode(SEM_NOGPFAULTERRORBOX | SEM_FAILCRITICALERRORS);
    size_t page = sys.dwPageSize, granule = sys.dwAllocationGranularity;
    if (argc != 2) return INFRA;
#define CASE(name) (strcmp(argv[1], name) == 0)
    if (CASE("large1")) return large_alignment(1u << 20);
    if (CASE("large2")) return large_alignment(2u << 20);
    if (CASE("zero-align")) return rejected(1, 0);
    if (CASE("invalid-align")) return rejected(1, 3);
    if (CASE("zero-size")) return rejected(0, 16);
    if (CASE("overflow")) return rejected(SIZE_MAX - granule + 2, granule);
    if (CASE("null")) {
        CHECK(!try_expand(NULL, page));
        return 0;
    }
    if (CASE("empty")) {
        memory_block empty = { NULL, 0 };
        deallocate(empty, 16);
        CHECK(!try_expand(&empty, page) && !empty.ptr && !empty.size);
        return 0;
    }
    memory_block b = allocate(37, 16);
    unsigned char *p = (unsigned char *)b.ptr;
    MEMORY_BASIC_INFORMATION info;
    CHECK(p && b.size >= 37 && (uintptr_t)p % 16 == 0);
    QUERY(p, info);
    CHECK(info.State == MEM_COMMIT && info.Protect == PAGE_READWRITE);
    CHECK(info.AllocationBase == p && info.RegionSize >= b.size);
    for (size_t i = 0; i < b.size; ++i) CHECK(p[i] == 0);
    memset(p, 0x5a, b.size);
    size_t old = b.size;
    if (CASE("capacity")) {
        CHECK(b.size == info.RegionSize);
    } else if (CASE("within")) {
        CHECK(try_expand(&b, page) && b.size >= page);
    } else if (CASE("shrink")) {
        CHECK(try_expand(&b, 1) && b.size == old);
    } else if (CASE("beyond")) {
        CHECK(!try_expand(&b, granule + 1) && b.size == old);
        MEMORY_BASIC_INFORMATION after;
        QUERY(p, after);
        CHECK(after.RegionSize == info.RegionSize && after.AllocationBase == p);
    } else if (CASE("growth")) {
        if (page >= granule) return INCONCLUSIVE;
        CHECK(try_expand(&b, page + 1) && b.size >= page + 1 && b.ptr == p);
        QUERY(p, info);
        CHECK(info.RegionSize == b.size && info.State == MEM_COMMIT);
        for (size_t i = old; i < b.size; ++i) CHECK(p[i] == 0);
        memset(p + old, 1, b.size - old);
    } else if (CASE("other-power") || CASE("other-invalid")) {
        deallocate(b, CASE("other-power") ? 32 : 3);
        QUERY(p, info);
        printf("released=%d\n", info.State == MEM_FREE);
        return 0;
    } else if (!CASE("basic") && !CASE("release")) {
        return INFRA;
    }
    CHECK(b.ptr == p);
    for (size_t i = 0; i < old; ++i) CHECK(p[i] == 0x5a);
    deallocate(b, 16);
    QUERY(p, info);
    CHECK(info.State == MEM_FREE);
    return 0;
}
