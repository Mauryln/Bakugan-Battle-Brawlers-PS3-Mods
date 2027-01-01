#include <cstddef>
#include <cstdint>
#include <cstring>
#include <mutex>
#include "portrait_patch.h"

namespace {

bakugan::PortraitPatchCache g_cache;
std::mutex g_mtx;

} // namespace

extern "C" __declspec(dllexport) int pp_load_cache(const char* root)
{
    try {
        std::lock_guard<std::mutex> lock(g_mtx);
        g_cache = bakugan::PortraitPatchCache{};
        return bakugan::load_portrait_patch_cache(root, g_cache) ? 1 : 0;
    } catch (...) {
        return 0;
    }
}

extern "C" __declspec(dllexport) unsigned pp_species_loaded()
{
    try {
        std::lock_guard<std::mutex> lock(g_mtx);
        return static_cast<unsigned>(g_cache.species_loaded);
    } catch (...) {
        return 0;
    }
}

extern "C" __declspec(dllexport) unsigned pp_patch_portrait_par(uint8_t* buf, size_t len, int require_dummy)
{
    try {
        std::lock_guard<std::mutex> lock(g_mtx);
        return static_cast<unsigned>(
            bakugan::patch_bakugan_portrait_par(buf, len, &g_cache, require_dummy != 0));
    } catch (...) {
        return 0;
    }
}

extern "C" __declspec(dllexport) unsigned pp_patch_model_container(uint8_t* buf, size_t len, unsigned target_attr)
{
    try {
        std::lock_guard<std::mutex> lock(g_mtx);
        size_t total = bakugan::patch_bakugan_model_container(buf, 0u, len, true);
        if (target_attr < 6u)
            total += bakugan::patch_bakugan_model_container_for_attr(buf, 0u, len, target_attr);
        return static_cast<unsigned>(total);
    } catch (...) {
        return 0;
    }
}

extern "C" __declspec(dllexport) unsigned pp_patch_model_par_for_attr(uint8_t* buf, size_t len, unsigned target_attr)
{
    try {
        std::lock_guard<std::mutex> lock(g_mtx);
        if (target_attr >= 6u)
            return 0;
        return static_cast<unsigned>(bakugan::patch_bakugan_model_par_for_attr(buf, len, target_attr));
    } catch (...) {
        return 0;
    }
}

extern "C" __declspec(dllexport) const char* pp_bridge_version()
{
    return "ppbridge 1.0";
}
