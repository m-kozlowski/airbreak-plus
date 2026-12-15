/* Freestanding memory primitives for the service and its LZ4 block codec. */

#include <stddef.h>
#include <stdint.h>

void *memcpy(void *destination, const void *source, size_t length)
{
    unsigned char *dst = destination;
    const unsigned char *src = source;

    while (length-- != 0u) {
        *dst++ = *src++;
    }
    return destination;
}

void *memset(void *destination, int value, size_t length)
{
    unsigned char *dst = destination;

    while (length-- != 0u) {
        *dst++ = (unsigned char)value;
    }
    return destination;
}

void *memmove(void *destination, const void *source, size_t length)
{
    unsigned char *dst = destination;
    const unsigned char *src = source;

    if ((uintptr_t)dst <= (uintptr_t)src || (uintptr_t)dst >= (uintptr_t)src + length) {
        return memcpy(destination, source, length);
    }
    while (length-- != 0u) {
        dst[length] = src[length];
    }
    return destination;
}

#include "lz4.c"
