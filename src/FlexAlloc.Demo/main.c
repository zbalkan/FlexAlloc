#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../FlexAlloc.h"

// Constants for initial settings
#define INITIAL_CAPACITY 4
#define ALIGNMENT 16
#define COMMAND_SIZE 10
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

// Safe string comparison function
static int safe_strcmp(const char* s1, const char* s2) {
    if (s1 == NULL || s2 == NULL) {
        return -1;
    }
    return strcmp(s1, s2);
}

// Process user command
static void processCommand(DynamicArray* array, const char* command, int value) {
    if (safe_strcmp(command, "add") == 0) {
        if (!addElement(array, value)) {
            printf("Failed to add element %d\n", value);
        }
    }
    else if (safe_strcmp(command, "print") == 0) {
        printArray(array);
    }
    else if (safe_strcmp(command, "exit") == 0) {
        // Do nothing, the main loop will handle exiting
    }
    else {
        printf("Unknown command. Please try again.\n");
    }
}

int main() {
    DynamicArray array;
    if (!initArray(&array, INITIAL_CAPACITY, ALIGNMENT)) {
        fputs("Failed to allocate initial memory.\n", stderr);
        return EXIT_FAILURE;
    }

    char input[INPUT_BUFFER_SIZE];
    char command[COMMAND_SIZE];
    int value;

    while (1) {
        printf("Enter 'add <value>' to add an element, 'print' to display the array, or 'exit' to quit: ");
        if (fgets(input, sizeof(input), stdin) == NULL) {
            continue;
        }

        // Remove the newline character at the end if it exists
        size_t len = strlen(input);
        if (len > 0 && input[len - 1] == '\n') {
            input[len - 1] = '\0';
        }

        if (sscanf(input, "%9s %d", command, &value) == 2) {
            if (safe_strcmp(command, "add") == 0) {
                processCommand(&array, command, value);
            }
            else {
                printf("Invalid command format. Please use 'add <value>'.\n");
            }
        }
        else if (sscanf(input, "%9s", command) == 1) {
            if (safe_strcmp(command, "exit") == 0) {
                break;
            }
            processCommand(&array, command, 0);
        }
        else {
            printf("Unknown command. Please try again.\n");
        }
    }

    freeArray(&array);

    return 0;
}
