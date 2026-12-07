// Linux/Vulkan 960x576 RGB and encoded depth. The stream and exposure header
// belong to this capture even if physics advances while the GPU copy completes.
#include "Carla/Game/CarlaEngine.h"
#include "Async/Async.h"
#include "RHIGPUReadback.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include <atomic>
#include <chrono>
#include <cstdio>
#include <thread>

namespace {
namespace WallCamera {
static uint64 ClockNs() {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}
static bool Enabled() {
  static const bool Value = FParse::Param(FCommandLine::Get(), TEXT("StrataM12CameraReadback"));
  return Value;
}
struct Image {
  uint32 GetImageWidth() const { return 960; }
  uint32 GetImageHeight() const { return 576; }
  float Fov;
  float GetFOVAngle() const { return Fov; }
};
template <class SensorType>
void Send(SensorType &Sensor, FAsyncDataStream StreamValue, const char *Kind) {
  check(IsInGameThread());
  if (!Sensor.HasActorBegunPlay() || Sensor.IsPendingKill())
    return;
  static std::atomic<unsigned> Pending{0};
  const uint64 Frame = FCarlaEngine::GetFrameCounter();
  if (Pending.fetch_add(1) >= 3) {
    --Pending;
    std::fprintf(stderr, "M12_CAPTURE_DROP %s %llu\n", Kind, (unsigned long long)Frame);
    return;
  }
  static const bool Deferred =
      FParse::Param(FCommandLine::Get(), TEXT("StrataM12DeferredReadback"));
  auto Stream = std::make_shared<FAsyncDataStream>(std::move(StreamValue));
  Stream->SetFrameNumber(Frame);
  Stream->SetTimestamp(Sensor.GetEpisode().GetElapsedGameTime());
  Stream->SetTransform(Sensor.GetActorTransform());
  const Image D{Sensor.GetFOVAngle()};
  auto *Target = Sensor.GetCaptureRenderTarget();
  const auto Capture = ClockNs();
  Sensor.EnqueueRenderSceneImmediate();
  // EndPlay flushes render commands. Only the stream and GPU readback survive
  // onto the completion worker, which never dereferences a sensor UObject.
  ENQUEUE_RENDER_COMMAND(StrataWallCameraCopy)
  ([=](FRHICommandListImmediate &Cmd) {
    const auto Render = ClockNs();
    auto *Resource = static_cast<const FTextureRenderTarget2DResource *>(Target->Resource);
    FTexture2DRHIRef Texture = Resource->GetRenderTargetTexture();
    if (!Texture || Texture->GetFormat() != PF_B8G8R8A8 ||
        Texture->GetSizeXY() != FIntPoint(960, 576)) {
      --Pending;
      std::fprintf(stderr, "M12_CAPTURE_FORMAT %s %llu\n", Kind, (unsigned long long)Frame);
      return;
    }
    auto Readback = std::make_unique<FRHIGPUTextureReadback>(TEXT("WallCamera"));
    Readback->EnqueueCopy(Cmd, Texture, FResolveRect(0, 0, 960, 576));
    const auto Copy = ClockNs();
    if (Deferred) {
      Cmd.SubmitCommandsHint();
    } else {
      FRenderQueryRHIRef Query = RHICreateRenderQuery(RQT_AbsoluteTime);
      Cmd.EndRenderQuery(Query);
      Cmd.ImmediateFlush(EImmediateFlushType::FlushRHIThread);
      uint64 Value = 0;
      Cmd.GetRenderQueryResult(Query, Value, true);
    }
    const auto Submitted = ClockNs();
    AsyncTask(ENamedThreads::HighTaskPriority, [=, Readback = std::move(Readback)]() mutable {
      while (!Readback->IsReady())
        std::this_thread::sleep_for(std::chrono::microseconds(100));
      const auto Ready = ClockNs();
      constexpr uint32 Bytes = 960 * 576 * 4;
      if (void *Data = Readback->Lock(Bytes)) {
        auto Buffer = Stream->PopBufferFromPool();
        using Serializer = carla::sensor::s11n::ImageSerializer;
        Buffer.copy_from(Serializer::header_offset, boost::asio::buffer(Data, Bytes));
        auto View = carla::BufferView::CreateFrom(Serializer::Serialize(D, std::move(Buffer)));
        auto Dimensions = D;
        Stream->Send(Dimensions, View);
      }
      Readback->Unlock();
      Readback.reset();
      --Pending;
      std::fprintf(stderr, "M12_CAPTURE %s %llu %llu %llu %llu %llu %llu\n", Kind,
                   (unsigned long long)Frame, (unsigned long long)Capture,
                   (unsigned long long)Render, (unsigned long long)Copy,
                   (unsigned long long)Submitted, (unsigned long long)Ready);
    });
  });
}
} // namespace WallCamera
} // namespace
