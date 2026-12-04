// Lossless 2K BGRA codec prototype for measured replay on Host and NX.
#include <cstddef>
#include <cstdint>
#include <memory>

#include <zstd.h>

#ifdef __aarch64__
#include <arm_neon.h>
#endif

namespace {
#ifndef STRATA_CAMERA_WIDTH
#define STRATA_CAMERA_WIDTH 2560
#define STRATA_CAMERA_HEIGHT 1536
#endif
constexpr std::size_t width = STRATA_CAMERA_WIDTH, height = STRATA_CAMERA_HEIGHT, channels = 4;
static_assert(width % 16 == 0 && height > 0, "codec shape must support full SIMD blocks");
constexpr std::size_t bytes = width * height * channels;

void planar_delta(const std::uint8_t* packed, std::uint8_t* planes, bool chroma) {
    for (std::size_t y = 0; y < height; ++y) {
        const auto* row = packed + y * width * channels;
#ifdef __aarch64__
        std::uint8_t previous[channels]{};
        for (std::size_t x = 0; x < width; x += 16) {
            auto current = vld4q_u8(row + x * channels);
            if (chroma) {
                current.val[0] = vsubq_u8(current.val[0], current.val[1]);
                current.val[2] = vsubq_u8(current.val[2], current.val[1]);
            }
            for (std::size_t c = 0; c < channels; ++c) {
                const auto prior = vextq_u8(vdupq_n_u8(previous[c]), current.val[c], 15);
                vst1q_u8(planes + (c * height + y) * width + x, vsubq_u8(current.val[c], prior));
                previous[c] = vgetq_lane_u8(current.val[c], 15);
            }
        }
#else
        for (std::size_t c = 0; c < channels; ++c) {
            auto* output = planes + (c * height + y) * width;
            std::uint8_t previous = 0;
            for (std::size_t x = 0; x < width; ++x) {
                const auto* pixel = row + x * channels;
                const auto current = static_cast<std::uint8_t>(
                    pixel[c] - (chroma && (c == 0 || c == 2) ? pixel[1] : 0));
                output[x] = static_cast<std::uint8_t>(current - previous);
                previous = current;
            }
        }
#endif
    }
}

void restore(const std::uint8_t* planes, std::uint8_t* packed, bool chroma) {
    for (std::size_t y = 0; y < height; ++y) {
        auto* row = packed + y * width * channels;
        std::uint8_t carry[channels]{};
#ifdef __aarch64__
        const auto zero = vdupq_n_u8(0);
        for (std::size_t x = 0; x < width; x += 16) {
            uint8x16x4_t pixel{};
            for (std::size_t c = 0; c < channels; ++c) {
                auto value = vld1q_u8(planes + (c * height + y) * width + x);
                value = vaddq_u8(value, vextq_u8(zero, value, 15));
                value = vaddq_u8(value, vextq_u8(zero, value, 14));
                value = vaddq_u8(value, vextq_u8(zero, value, 12));
                value = vaddq_u8(value, vextq_u8(zero, value, 8));
                value = vaddq_u8(value, vdupq_n_u8(carry[c]));
                carry[c] = vgetq_lane_u8(value, 15);
                pixel.val[c] = value;
            }
            if (chroma) {
                pixel.val[0] = vaddq_u8(pixel.val[0], pixel.val[1]);
                pixel.val[2] = vaddq_u8(pixel.val[2], pixel.val[1]);
            }
            vst4q_u8(row + x * channels, pixel);
        }
#else
        for (std::size_t c = 0; c < channels; ++c) {
            const auto* input = planes + (c * height + y) * width;
            for (std::size_t x = 0; x < width; ++x) {
                carry[c] = static_cast<std::uint8_t>(carry[c] + input[x]);
                row[x * channels + c] = carry[c];
            }
        }
        if (chroma) {
            for (std::size_t x = 0; x < width; ++x) {
                auto* pixel = row + x * channels;
                pixel[0] = static_cast<std::uint8_t>(pixel[0] + pixel[1]);
                pixel[2] = static_cast<std::uint8_t>(pixel[2] + pixel[1]);
            }
        }
#endif
    }
}

struct Codec {
    std::unique_ptr<std::uint8_t[]> scratch = std::make_unique<std::uint8_t[]>(bytes);
    ZSTD_CCtx* encoder = ZSTD_createCCtx();
    ZSTD_DCtx* decoder = ZSTD_createDCtx();
    ~Codec() { ZSTD_freeCCtx(encoder); ZSTD_freeDCtx(decoder); }
};
}

extern "C" void* strata_zstd_create() noexcept {
    try {
        auto codec = std::make_unique<Codec>();
        return codec->encoder && codec->decoder ? codec.release() : nullptr;
    } catch (...) { return nullptr; }
}

extern "C" void strata_zstd_destroy(void* value) noexcept { delete static_cast<Codec*>(value); }
extern "C" std::size_t strata_zstd_bound() noexcept { return ZSTD_compressBound(bytes); }

extern "C" std::size_t strata_zstd_compress(void* instance, int delta, int level,
    const std::uint8_t* input, std::size_t length, void* output, std::size_t capacity) noexcept {
    if (!instance || !input || !output || length != bytes || (delta < 0 || delta > 2)) return 0;
    auto& codec = *static_cast<Codec*>(instance);
    if (delta) {
        planar_delta(input, codec.scratch.get(), delta == 2);
        input = codec.scratch.get();
    }
    const auto used = ZSTD_compressCCtx(codec.encoder, output, capacity, input, bytes, level);
    return ZSTD_isError(used) ? 0 : used;
}

extern "C" int strata_zstd_decompress(void* instance, int delta, const void* input,
    std::size_t length, std::uint8_t* output, std::size_t capacity) noexcept {
    if (!instance || !input || !output || !length || capacity != bytes || (delta < 0 || delta > 2)) return 1;
    if (ZSTD_getFrameContentSize(input, length) != bytes ||
        ZSTD_findFrameCompressedSize(input, length) != length) return 2;
    auto& codec = *static_cast<Codec*>(instance);
    auto* decoded = delta ? codec.scratch.get() : output;
    const auto written = ZSTD_decompressDCtx(codec.decoder, decoded, bytes, input, length);
    if (ZSTD_isError(written) || written != bytes) return 3;
    if (delta) restore(decoded, output, delta == 2);
    return 0;
}

extern "C" std::size_t strata_zstd_frame_bytes() noexcept { return bytes; }
