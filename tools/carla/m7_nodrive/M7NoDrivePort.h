#pragma once

#include "CoreMinimal.h"
#include <string>

class UCarlaEpisode;

// All state is owned by the server game thread. Legacy RPC guards use IsLocked.
namespace M7NoDrive {
  enum class InterFramePhase {
    SnapshotComplete, SensorsComplete, CarlaPostTickComplete, EngineEndFrame,
    EngineBeginFrame, CarlaPreTick, NextPump, Count
  };
  void MarkInterFrame(InterFramePhase Phase);
  bool IsLocked();
  bool RejectLegacyRpc(const char* Name);
  std::string Request(UCarlaEpisode& Episode, const std::string& Json, bool& Tick);
  bool PumpWall(UCarlaEpisode& Episode);
  void RpcWindow(bool Begin);
  bool BeforeTick(UCarlaEpisode& Episode, uint64 Frame, float DeltaSeconds);
  void AfterTick(UCarlaEpisode& Episode, uint64 Frame, float DeltaSeconds);
  void EndEpisode();
  void Shutdown();
}
