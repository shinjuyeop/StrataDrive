#pragma once
#include "visual_wheels.hpp"

namespace StrataM10VisualInspect {
// Runs in the authenticated receipt query on the game thread, after a completed
// step. A missing reading is explicit. The cached physics receipt is immutable.
inline Json WallWheelObservation(UCarlaEpisode& Episode, uint32 Actor, const Json& Receipt) {
  if (!IsInGameThread() || !Receipt.IsValid() || !Receipt->GetBoolField(TEXT("interval_work_valid")))
    return nullptr;
  const uint64 Frame = FCarlaEngine::GetFrameCounter();
  if (Receipt->GetStringField(TEXT("frame")) != Decimal(Frame) ||
      Receipt->GetNumberField(TEXT("simulation_end_seconds")) != Episode.GetElapsedGameTime())
    return nullptr;
  const uint64 Begin = Clock();
  auto Wheels = OriginalWheels(Episode, Actor);
  const uint64 End = Clock();
  if (Wheels.Num() != 4 || Begin == 0 || End < Begin || FCarlaEngine::GetFrameCounter() != Frame)
    return nullptr;
  auto Out = Object();
  for (const auto* Name : {TEXT("session"), TEXT("run"), TEXT("actor"), TEXT("physics_generation"), TEXT("frame"), TEXT("ticket")})
    Out->SetStringField(Name, Receipt->GetStringField(Name));
  Out->SetNumberField(TEXT("simulation_end_seconds"), Episode.GetElapsedGameTime());
  Out->SetStringField(TEXT("begin_ns"), Decimal(Begin));
  Out->SetStringField(TEXT("end_ns"), Decimal(End));
  Out->SetArrayField(TEXT("wheel_animation"), Wheels);
  return Out;
}
}

namespace StrataM10VisualInspect {
inline bool ReadRendererWheels(UCarlaEpisode& Episode,const std::string& Input,bool Locked,std::string& Output) {
  if (!FParse::Param(FCommandLine::Get(),TEXT("StrataM10ReplayWheels")) || Input.size()>1024) return false;
  Json J;
  if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(UTF8_TO_TCHAR(Input.c_str())),J) || !J.IsValid()) return false;
  FString Op,Key,Frame;
  if (!J->TryGetStringField(TEXT("op"),Op) || Op!=TEXT("read_renderer_wheels")) return false;
  const auto Expected=FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M10_VISUAL_INSPECT_KEY"));
  auto R=Object();
  R->SetBoolField(TEXT("ok"),false);
  double Id=0;
  if (!Locked && IsInGameThread() && !FParse::Param(FCommandLine::Get(),TEXT("StrataM7NativeProbe")) &&
      !FParse::Param(FCommandLine::Get(),TEXT("nullrhi")) && Episode.GetSettings().bSynchronousMode &&
      Expected.Len()==64 && J->TryGetStringField(TEXT("key"),Key) && Key==Expected &&
      J->TryGetStringField(TEXT("frame"),Frame) && Frame==Decimal(FCarlaEngine::GetFrameCounter()) &&
      J->TryGetNumberField(TEXT("actor"),Id) && FMath::IsFinite(Id) && Id>=1 && Id<=MAX_uint32 && Id==uint32(Id) &&
      WheelAnimation(Episode,uint32(Id),true)) {
    const auto Begin=Clock();
    auto Wheels=OriginalWheels(Episode,uint32(Id));
    const auto End=Clock();
    if (Begin && End>=Begin && Wheels.Num()==4) {
      R->SetBoolField(TEXT("ok"),true);
      R->SetStringField(TEXT("frame"),Frame);
      R->SetStringField(TEXT("begin_ns"),Decimal(Begin));
      R->SetStringField(TEXT("end_ns"),Decimal(End));
      R->SetNumberField(TEXT("actor"),Id);
      R->SetNumberField(TEXT("source_seconds"),Episode.GetElapsedGameTime());
      R->SetArrayField(TEXT("wheel_animation"),Wheels);
    }
  }
  FString Text;FJsonSerializer::Serialize(R.ToSharedRef(),TJsonWriterFactory<>::Create(&Text));
  Output=TCHAR_TO_UTF8(*Text);return true;
}
}
