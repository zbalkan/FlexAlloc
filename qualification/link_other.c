#include "FlexAlloc.h"
size_t other_page(void) {
    return getSystemPageSize();
}
