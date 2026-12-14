#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../FlexAlloc.h"

// Constants for initial settings
#define INITIAL_CAPACITY 4
#define ALIGNMENT 16
#define INPUT_BUFFER_SIZE 50

// Dynamic array structure
typedef struct {
    int* data;
    size_t size;
    size_t capacity;
    size_t alignment;
} DynamicArray;

static int initArray(DynamicArray* array, size_t initial_capacity, size_t alignment) {
    array->data = NULL;
    array->size = array->capacity = 0;
    array->alignment = alignment;
    if (initial_capacity > SIZE_MAX / sizeof(int)) return 0;
    memory_block block = allocate(initial_capacity * sizeof(int), alignment);
    if (!block.ptr) return 0;
    array->data = (int*)block.ptr;
    array->capacity = block.size / sizeof(int);
    return 1;
}

static void freeArray(DynamicArray* array) {
    memory_block block = { array->data, array->capacity * sizeof(int) };
    deallocate(block, array->alignment);
    array->data = NULL;
    array->size = array->capacity = 0;
}

static int resizeArray(DynamicArray* array, size_t new_capacity) {
    if (new_capacity <= array->capacity) return 1;
    if (new_capacity > SIZE_MAX / sizeof(int)) return 0;
    size_t bytes = new_capacity * sizeof(int);
    memory_block block = { array->data, array->capacity * sizeof(int) };
    if (!try_expand(&block, bytes)) {
        memory_block replacement = allocate(bytes, array->alignment);
        if (!replacement.ptr) return 0;
        if (array->size)
            memcpy(replacement.ptr, array->data, array->size * sizeof(int));
        deallocate(block, array->alignment);
        block = replacement;
    }
    array->data = (int*)block.ptr;
    array->capacity = block.size / sizeof(int);
    return 1;
}

static int addElement(DynamicArray* array, int element) {
    if (array->size == array->capacity) {
        if (!array->capacity || array->capacity > SIZE_MAX / 2 ||
            !resizeArray(array, array->capacity * 2)) return 0;
    }
    array->data[array->size++] = element;
    return 1;
}

// Print the dynamic array
static void printArray(const DynamicArray* array) {
    printf("Array size: %zu, capacity: %zu\n", array->size, array->capacity);
    for (size_t i = 0; i < array->size; i++) {
        printf("%d ", array->data[i]);
    }
    printf("\n");
}

static const char* skipSpace(const char* text) {
    while (isspace((unsigned char)*text)) ++text;
    return text;
}

int main(void) {
    DynamicArray array;
    if (!initArray(&array, INITIAL_CAPACITY, ALIGNMENT)) {
        fputs("Failed to allocate initial memory.\n", stderr);
        return EXIT_FAILURE;
    }

    int status = EXIT_SUCCESS;
    for (;;) {
        printf("Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: ");
        char input[INPUT_BUFFER_SIZE];
        size_t used = 0;
        int invalid = 0;
        int ch;
        /* Always consume a whole line, including an oversized or binary one. */
        while ((ch = getchar()) != EOF && ch != '\n') {
            if (!ch || used == sizeof(input) - 1) invalid = 1;
            else input[used++] = (char)ch;
        }
        if (ferror(stdin)) {
            status = EXIT_FAILURE;
            break;
        }
        if (ch == EOF && !used && !invalid) break;
        input[used] = '\0';
        const char* cmd = skipSpace(input);
        if (!invalid && !strncmp(cmd, "exit", 4) && !*skipSpace(cmd + 4)) break;
        if (!invalid && !strncmp(cmd, "print", 5) && !*skipSpace(cmd + 5)) {
            printArray(&array);
            continue;
        }
        if (!invalid && !strncmp(cmd, "add", 3) && isspace((unsigned char)cmd[3])) {
            const char* arg = skipSpace(cmd + 3);
            char* end;
            errno = 0;
            long value = strtol(arg, &end, 10);
            if (arg != end && errno != ERANGE && value >= INT_MIN && value <= INT_MAX &&
                !*skipSpace(end)) {
                if (!addElement(&array, (int)value))
                    fputs("Failed to add element.\n", stderr);
                continue;
            }
        }
        puts("Invalid command.");
    }
    freeArray(&array);
    return status;
}
