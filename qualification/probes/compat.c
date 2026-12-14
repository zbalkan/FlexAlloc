#include <windows.h>
#include <stdio.h>

/* Compile with cl /W4 /WX compat.c and run on each candidate Windows image. */
int main(void) {
    HMODULE base = GetModuleHandleW(L"KernelBase.dll");
    if (!base) return 3;
    int available = GetProcAddress(base, "VirtualAlloc2") != NULL;
    printf("KernelBase VirtualAlloc2=%d\n", available);
    return available ? 0 : 2;
}
