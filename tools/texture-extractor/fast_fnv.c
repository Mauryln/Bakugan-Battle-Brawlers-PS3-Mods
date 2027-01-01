#include <stddef.h>
#include <stdint.h>

#ifdef _WIN32
#define TEX_EXPORT __declspec(dllexport)
#else
#define TEX_EXPORT
#endif

TEX_EXPORT uint64_t fnv_bytes(uint64_t h, const unsigned char *p, size_t n)
{
    for (size_t i = 0; i < n; ++i) {
        h ^= (uint64_t)p[i];
        h *= 0x100000001B3ULL;
    }
    return h;
}
