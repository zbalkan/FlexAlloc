# FlexAlloc

Single-file header library in C written for Windows. The idea is based on the [malloc() and free() are a bad API](https://www.foonathan.net/2022/08/malloc-interface/) article by [Jonathan Müller](https://github.com/foonathan).

## The idea

In the said article, the problems of malloc and free were mentioned and a better interface was proposed. There, an allocation returns its usable size together with the pointer, and a block can try to grow in place before anything is copied. Here, I implemented the idea by using `VirtualAlloc` and `VirtualFree` provided by `windows.h`.

## Interface

The header defines a block type and three functions. The functions are `static inline`, so any number of C or C++ source files can include the header.

```c
typedef struct {
    void* ptr;
    size_t size;
} memory_block;

memory_block allocate(size_t size, size_t alignment);
void deallocate(memory_block block, size_t alignment);
int try_expand(memory_block* block, size_t new_size);
```

- `allocate` returns zero-filled memory of at least `size` bytes, aligned to `alignment`, which must be a nonzero power of two. `block.size` is the usable capacity, rounded up to whole pages. A zero size, an invalid alignment or a failed allocation returns `{NULL, 0}`.
- `try_expand` grows the block in place to at least `new_size` bytes and updates `block->size`. It returns 1 on success, and 0 when the block cannot grow without moving, in which case the block is unchanged. The block never moves, its contents stay and the new bytes are zero.
- `deallocate` releases the whole block, and a block with a null `ptr` is ignored. Pass the alignment you used for `allocate`.

## Usage

Just add the header into a proper path and include it. When `try_expand` fails, allocate a new block and copy the bytes you use, because FlexAlloc has no `realloc`:

```c
#include "FlexAlloc.h"
#include <string.h>

int main(void) {
    /* 100 bytes, 16-byte aligned. block.size reports the whole page: 4096. */
    memory_block block = allocate(100, 16);
    if (!block.ptr) return 1;
    memset(block.ptr, 'a', 100);

    /* Grow to at least 10000 bytes. Here it grows in place, because the
       block's reservation has room; when it has none, move the block. */
    if (!try_expand(&block, 10000)) {
        memory_block bigger = allocate(10000, 16);
        if (!bigger.ptr) {
            deallocate(block, 16);
            return 1;
        }
        memcpy(bigger.ptr, block.ptr, 100);
        deallocate(block, 16);
        block = bigger;
    }

    /* block.size is now at least 10000, and the first 100 bytes are unchanged. */
    deallocate(block, 16);
    return 0;
}
```

## How a block grows

Each block lives in its own reservation of address space, made in 64 KiB granules. `try_expand` commits more pages inside that reservation and fails at its end. A block that starts at one page can therefore grow to 64 KiB in place, while a block allocated at 128 KiB cannot grow. The figure follows the demo's array as it doubles from 4 KiB:

![How a FlexAlloc block grows](growth.svg)

FlexAlloc therefore suits buffers of a page or more that grow, such as arrays. Every block takes at least 64 KiB of address space, so many small objects belong on the heap.

## Requirements

- Windows 10 version 1803 or later, x86 or x64.
- MSVC; other compilers may work but are not tested.
- Alignments above 64 KiB use `VirtualAlloc2`, which the header looks up at run time. Where it is missing, `allocate` returns `{NULL, 0}` for those alignments.

## Limitations

- There is no overrun protection. A write past `block.size` faults only while the block still has reserved, uncommitted pages after it. A full block usually has other memory right after it, and an overrun corrupts that memory silently.
- Static analysis (`/analyze`) and AddressSanitizer do not check accesses against `block.size`.
- `block.size` is the capacity, so track how much of it you use.
- Separate blocks are independent, but operations on the same block need your own synchronisation. Do not change a block's page protection, and keep `block.size` as FlexAlloc last set it, or the block cannot grow.
- Release each block once, because a later allocation can reuse a released address, and releasing a stale copy would free that allocation.
- `deallocate` does not wipe memory, so clear secrets first with `SecureZeroMemory`.

## Building

I developed the samples in Visual Studio. In order to run, just open the solution and you are good to go. Below, is an explanation about the samples.

### FlexAlloc.Demo

The demo application creates a `DynamicArray` in C. For the sake of simplicity, it is an array of integers that asks for an initial capacity of 4. FlexAlloc rounds that up to a whole page, so the array starts with room for 1024 integers. When the array is full, its capacity doubles, in place while the block's reservation has room. A session looks like this:

```text
Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: print
Array size: 0, capacity: 1024

Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: add 10
Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: add 9
Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: add 8
Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: add 7
Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: print
Array size: 4, capacity: 1024
10 9 8 7
Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: exit
```

### FlexAlloc.Tests

Unit tests for each function of the interface. It demonstrates the usage as well.

### Qualification suite

The [qualification suite](qualification/README.md) checks the behaviour above on every push, for x86 and x64 in Debug and Release. To run it locally, use `python qualification/run_probes.py` from a Visual Studio developer prompt.
