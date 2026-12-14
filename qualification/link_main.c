#include "FlexAlloc.h"
size_t other_page(void);
int main(void) {
    return getSystemPageSize() != other_page();
}
