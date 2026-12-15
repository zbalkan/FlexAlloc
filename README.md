# FlexAlloc

Single-file header library in C written for Windows. The idea is based on the [malloc() and free() are a bad API](https://www.foonathan.net/2022/08/malloc-interface/) article by [Jonathan Müller](https://github.com/foonathan).

## The idea

In the said article, the problems of malloc and free were mentioned and a `better interface` was defined like this:

```c
struct memory_block
{
    void* ptr;
    size_t size;
};

/// On success `result.ptr != NULL` and `result.size >= size`.
/// On failure, `result.ptr == NULL` and `result.size == 0`.
memory_block allocate(size_t size, size_t alignment);

void deallocate(memory_block block, size_t alignment);

/// If the block can be expanded in-place to `new_size`, returns true.
/// Otherwise, returns `false`.
bool try_expand(memory_block block, size_t new_size);
```

Here, I implemented the idea by using `VirtualAlloc` and `VirtualFree` provided by `windows.h`.

## Usage

Just add the header into a proper path and include it:

```c
#include "FlexAlloc.h"
````

That's it.

## API

FlexAlloc's declarations differ from the article's in one place: `try_expand` takes the block by pointer, so it can record the new capacity, and returns an `int`. The functions are `static inline`, so any number of C and C++ translation units can include the header.

```c
typedef struct {
    void* ptr;
    size_t size;
} memory_block;

memory_block allocate(size_t size, size_t alignment);
void deallocate(memory_block block, size_t alignment);
int try_expand(memory_block* block, size_t new_size);
```

- `allocate` returns zero-filled memory of at least `size` bytes, aligned to `alignment`, which must be a nonzero power of two. `block.size` is the committed capacity in whole pages, and every byte of it is usable. A zero size, an invalid or unsupported alignment, an unrepresentable size or a failed allocation returns `{NULL, 0}`.
- `deallocate` releases the block's whole reservation and ignores `block.size` and `alignment`, and a null `ptr` does nothing.
- `try_expand` commits the pages after the block until its capacity covers `new_size`, then updates `block->size`. The block never moves, its contents stay and the new bytes are zero. A request that would pass the block's reservation returns 0 and leaves the block unchanged, and a request within the current capacity succeeds without shrinking it.

## Reservations and growth

`allocate` reserves address space in whole allocation granules, 64 KiB on current Windows, and commits only the pages it reports. The rest of a granule would be unusable anyway, so this costs no extra address space. `try_expand` grows a block in place until it fills its reservation and never beyond it. A block that starts at one page can grow to 64 KiB, while a block allocated at 128 KiB cannot grow.

FlexAlloc has no `realloc`, so when `try_expand` fails the caller allocates a new block and copies the bytes in use, as the demo's array does. Blocks never shrink in place either, because LLVM's rules for allocation functions [forbid in-place shrinking](https://github.com/llvm/llvm-project/pull/218657) and its optimisations rely on that.

The CRT's [`_expand`](https://learn.microsoft.com/cpp/c-runtime-library/reference/expand) also grows a heap block without moving it, but only when the heap has free space after the block. FlexAlloc's growth depends only on the block's own reservation. The qualification doubles a 4 KiB block to 16 MiB and moves it whenever growth fails. `try_expand` grew in place at 4 of the 12 steps, while `_expand` and an in-place-only `HeapReAlloc` managed 3 on x86 and 2 on x64.

FlexAlloc therefore suits blocks of a page or more that grow, such as arrays and buffers. Each allocation takes at least one granule of address space, so many small objects belong on the heap.

## Requirements

FlexAlloc targets MSVC on Windows 10 version 1803 or later. Alignments up to the allocation granularity use `VirtualAlloc`. Larger alignments use `VirtualAlloc2`, which the header looks up at run time instead of importing it, and `allocate` returns `{NULL, 0}` where it is missing. Windows 10 1607 and Windows Server 2016 are not qualified, and neither are other compilers. The qualification runs on Windows Server 2022 with `cl` 19.44, for x86 and x64 in Debug and Release.

## Limits

- FlexAlloc does not trap overruns: a write past `block.size` faults only while reserved, uncommitted pages follow the block. Once a block fills its reservation, another mapping usually starts right after it, in 255 of 256 cases in the qualification, and an overrun silently corrupts that memory.
- Neither `/analyze` nor AddressSanitizer checks block bounds. `cl` 19.44 does not apply the header's `_Field_size_bytes_` annotation through a `memory_block`, and FlexAlloc does no ASan poisoning, so ASan reports an access only when it faults.
- `block.size` is the capacity, and the caller tracks how much of it is in use.
- Operations on the same block need the caller's synchronisation. Do not change a block's page protection or commitment, and keep `block.size` as FlexAlloc last reported it, or the block cannot grow.
- Release each block once, because its address can belong to a later allocation after release, and releasing a stale copy frees that allocation.
- `deallocate` does not wipe memory, so clear secrets first with a call the compiler cannot remove, such as `SecureZeroMemory`.

## Building

I developed the samples in Visual Studio. In order to run , just open the solution and you are good to go. Below, is an explanation about the samples.

### FlexAlloc.Demo

The demo application creates a `DynamicArray` in C. For the sake of simplicity, it is an array of integers with an initial capacity of 4. Then the size doubles when size gets larger than existing capacity.

![Screenshot of the demo application](demo.png "Demo app")

### FlexAlloc.Tests

Unit tests for each function of the interface. It demonstrates the usage as well.

### Qualification

The [qualification suite](qualification/README.md) checks these contracts on every push, for x86 and x64 in Debug and Release, and repeats the measurements above. It also runs locally from a developer prompt with `python qualification/run_probes.py`.
