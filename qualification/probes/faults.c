/* Compile the demo in this test translation unit only. Intercept allocation
   requests at the Windows API boundary without changing production code.
   Exit codes follow probe_main.c: 0 pass, 10 fail, 12 unknown case. */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int reject_all, reject_commit, requests;
static void *reservation;
static LPVOID WINAPI controlled_alloc(LPVOID address, SIZE_T size, DWORD type, DWORD protect) {
    ++requests;
    if (reject_all || (reject_commit && type == MEM_COMMIT)) return NULL;
    void *result = VirtualAlloc(address, size, type, protect);
    if (type & MEM_RESERVE) reservation = result;
    return result;
}

static int no_export;
static FARPROC WINAPI lookup(HMODULE module, LPCSTR name) {
    return no_export ? NULL : GetProcAddress(module, name);
}

#define GetProcAddress lookup
#define VirtualAlloc controlled_alloc
#define main demo_main
#include "../../src/FlexAlloc.Demo/main.c"
#undef main
#undef VirtualAlloc
#undef GetProcAddress

#define CHECK(expr) do { if (!(expr)) { printf("DETAIL failed: %s\n", #expr); return 10; } } while (0)

int main(int argc, char **argv) {
    if (argc != 2) return 12;
    SetErrorMode(SEM_NOGPFAULTERRORBOX | SEM_FAILCRITICALERRORS);
    setvbuf(stdout, NULL, _IONBF, 0);
    DynamicArray a;
    MEMORY_BASIC_INFORMATION info;
    size_t page = getSystemPageSize();
    if (!strcmp(argv[1], "alloc-failure")) {
        reject_all = 1;
        memory_block b = allocate(1024, 16);
        CHECK(!b.ptr && !b.size && requests == 1);
    } else if (!strcmp(argv[1], "no-export")) {
        no_export = 1;
        memory_block b = allocate(16, 1u << 20);
        CHECK(!b.ptr && !b.size);
        b = allocate(16, 16);
        CHECK(b.ptr);
        b.size = 16;
        deallocate(b, 16);
        CHECK(VirtualQuery(reservation, &info, sizeof(info)) && info.State == MEM_FREE);
    } else if (!strcmp(argv[1], "initial")) {
        reject_all = 1;
        CHECK(demo_main() != 0 && requests == 1);
    } else if (!strcmp(argv[1], "cleanup")) {
        reject_commit = 1;
        memory_block b = allocate(16, 16);
        CHECK(!b.ptr && !b.size && reservation && requests == 2);
        CHECK(VirtualQuery(reservation, &info, sizeof(info)) && info.State == MEM_FREE);
    } else if (!strcmp(argv[1], "atomic")) {
        memory_block b = allocate(page, 16);
        CHECK(b.ptr && b.size == page);
        void *ptr = b.ptr;
        memset(ptr, 7, page);
        reject_commit = 1;
        int before = requests;
        CHECK(!try_expand(&b, page + 1));
        CHECK(b.ptr == ptr && b.size == page);
        for (size_t i = 0; i < page; ++i) CHECK(((unsigned char *)ptr)[i] == 7);
        CHECK(requests == before + 1);
        CHECK(VirtualQuery((char *)ptr + page, &info, sizeof(info)));
        CHECK(info.State == MEM_RESERVE && info.AllocationBase == ptr);
        reject_commit = 0;
        CHECK(try_expand(&b, page + 1));
        deallocate(b, 16);
    } else if (!strcmp(argv[1], "multiply")) {
        reject_all = 1;
        initArray(&a, SIZE_MAX / sizeof(int) + 2, 16);
        CHECK(!requests && !a.data && !a.capacity);
    } else if (!strcmp(argv[1], "double")) {
        /* Synthetic full array. Stop before any element access on overflow. */
        a.size = a.capacity = SIZE_MAX / 2 + 1;
        a.data = NULL;
        a.alignment = 16;
        reject_all = 1;
        CHECK(!addElement(&a, 1) && !requests && a.size == a.capacity);
    } else if (!strcmp(argv[1], "resize") || !strcmp(argv[1], "move")) {
        initArray(&a, page / sizeof(int), 16);
        CHECK(a.data && a.capacity == page / sizeof(int));
        int *old = a.data;
        for (size_t i = 0; i < a.capacity; ++i) CHECK(addElement(&a, (int)i));
        reject_all = !strcmp(argv[1], "resize");
        reject_commit = 0;
        SYSTEM_INFO sys;
        GetSystemInfo(&sys);
        size_t target = sys.dwAllocationGranularity / sizeof(int) + 1;
        CHECK(resizeArray(&a, target) == !reject_all);
        CHECK(a.size == page / sizeof(int));
        for (size_t i = 0; i < a.size; ++i) CHECK(a.data[i] == (int)i);
        if (reject_all) {
            CHECK(a.data == old && a.capacity == a.size);
        } else {
            CHECK(a.data != old && a.capacity >= target);
            CHECK(VirtualQuery(old, &info, sizeof(info)) && info.State == MEM_FREE);
        }
        freeArray(&a);
    } else if (!strcmp(argv[1], "demo-capacity")) {
        initArray(&a, 4, 16);
        CHECK(a.data && a.capacity == page / sizeof(int));
        freeArray(&a);
    } else return 12;
    return 0;
}
