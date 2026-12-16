#include "Carla.h"
#include "M7NoDrivePort.h"
#include "M7NoDriveMovement.h"
#include "M7NoDriveModelConstants.h"
#include "Carla/Game/CarlaEngine.h"
#include "Carla/Game/CarlaEpisode.h"
#include "Carla/Game/CarlaStatics.h"
#include "Carla/Actor/CarlaActor.h"
#include "Carla/Vehicle/CarlaWheeledVehicle.h"
#include "Carla/Walker/WalkerController.h"
#include "GameFramework/Pawn.h"
#include "Dom/JsonObject.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonSerializer.h"
#include "structured_json.hpp"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "Misc/CoreDelegates.h"
#include "Misc/FileHelper.h"
#include "Containers/Ticker.h"
#include "Components/PrimitiveComponent.h"
#include "HAL/PlatformMisc.h"
#include "HAL/IConsoleManager.h"
#include "UObject/UObjectGlobals.h"
#include "Engine/Engine.h"
#include "RenderingThread.h"
#include "RHICommandList.h"
#include <time.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include "wall_signal.hpp"

#include <compiler/disable-ue4-macros.h>
#include <memory>
#pragma GCC visibility push(default)
#include "steering_receiver.hpp"
#include "brake_receiver.hpp"
#include "drive_receiver.hpp"
#include "native_admission.hpp"
#include "wall_bridge.hpp"
#include "held_steer_sleep.hpp"
#include "solver_journal.hpp"
#include "ordered_spool.hpp"
#include "state_path_profile.hpp"
#include "gc_profile.hpp"
#pragma GCC visibility pop
#include <compiler/enable-ue4-macros.h>

namespace M7NoDrive {
namespace {
using namespace stratadrive::can;
using Json = TSharedPtr<FJsonObject>;
uint64 StepNs() {return FParse::Param(FCommandLine::Get(), TEXT("StrataM7Wall5ms")) ? 5000000 : 10000000;}
uint32 EnduranceFrames() {
  uint32 Value=0;FParse::Value(FCommandLine::Get(),TEXT("StrataM10EnduranceFrames="),Value);
  return Value;
}
constexpr uint64 Age = 30000000;
constexpr uint64 Skew = 10000000;
constexpr uint64 LogicalOrigin = 1000000000;
struct WallIngressEntry {
  uint64 At=0,Observed=0,Enable=0;
  stratadrive::m7_native::SharedPacket Actual[3]{},Permission{};
  bool Accepted=false;
};
struct StreamingTrace {
  using Spool=stratadrive::evidence::OrderedSpool;
  using Solver=stratadrive::m7_native::SolverJournal<65536>::Entry;
  Spool Receipt,Settlement,Ingress,Work;
  uint64 FirstTicket=0,LastTicket=0,LastFrame=0;
  explicit StreamingTrace(const std::string& dir):Receipt(dir+"/receipt"),Settlement(dir+"/settlement"),
      Ingress(dir+"/ingress",0600,sizeof(WallIngressEntry)),Work(dir+"/solver",0600,sizeof(Solver)) {}
  bool Healthy() const {return Receipt.ok() && Settlement.ok() && Ingress.ok() && Work.ok();}
  bool Finish(){const bool a=Receipt.finish(),b=Settlement.finish(),c=Ingress.finish(),d=Work.finish();return a && b && c && d;}
  const TCHAR* AppendWork(uint64 Frame,uint64 Ticket,const M7SolverTrace& Trace) {
    if(!Frame || !Ticket || Trace.abi!=2 || Trace.count>320)return TEXT("wall_solver_trace_format");
    if(FirstTicket && Frame!=LastFrame+1)return TEXT("wall_solver_frame_gap");
    if(FirstTicket && Ticket!=LastTicket+1)return TEXT("wall_solver_ticket_gap");
    if(!FirstTicket)FirstTicket=Ticket;
    LastTicket=Ticket;LastFrame=Frame;
    Solver Entry{Frame,Ticket,Trace};return Work.append(&Entry,sizeof(Entry))?nullptr:TEXT("wall_solver_spool_write");
  }
  template<typename T> static bool Pod(const Spool& File,uint64 Index,T& Value) {
    std::string Data;
    if(!File.read(Index,Data) || Data.size()!=sizeof(T))return false;
    FMemory::Memcpy(&Value,Data.data(),sizeof(T));return true;
  }
  static Json ReadJson(const Spool& File,uint64 Index){
    std::string Data;Json Value;
    if(File.read(Index,Data))FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(FString(UTF8_TO_TCHAR(Data.c_str()))),Value);
    return Value;
  }
};
struct LeadFixture {
  TWeakObjectPtr<ACarlaWheeledVehicle> Actor;
  uint64 First = 0, Last = 0, InitialMillimetresPerSecond = 0, FinalMillimetresPerSecond = 0;
};
struct State {
  TWeakObjectPtr<ACarlaWheeledVehicle> Actor;
  TWeakObjectPtr<UM7NoDriveMovement> Movement;
  TWeakObjectPtr<AWalkerController> FixtureWalker;
  uint64 FixtureWalkerStart = 0, FixtureWalkerStopAfter = 0;
  FWalkerControl CrossingControl;
  LeadFixture FixtureLead;
  uint32 Session = 0;
  uint32 ActorId = 0;
  uint64 BaseFrame = 0, NextTicket = 0, Ticket = 0, Frame = 0, Begin = 0;
  uint64 PhysicsGeneration = 0;
  double SimBegin = 0;
  bool V1 = false, Native = false, Work = false, SampledActual = false;
  bool HostProtection = false;
  uint64 RetiredSource = 0, RetiredExpiry = 0;
  bool DiagnosticLoad = false;
  FVector DiagnosticForce = FVector::ZeroVector;
  std::unique_ptr<stratadrive::m7_native::SolverJournal<65536>> Journal;
  bool AwaitSettlement = false;
  double TotalMotorWork = 0;
  std::unique_ptr<stratadrive::m7_native::Admission> NativeGate;
  uint32 Application = 0;
  bool Wall = false;
  const stratadrive::m7_native::WallSignal* Signal = nullptr;
  uint64 WallProof = 0, WallExpiry = 0, AppliedWall = 0;
  bool WallProtection = false, Pumping = false;
  stratadrive::m7_native::WallBridge* Bridge = nullptr;
  stratadrive::m7_native::SharedReader<stratadrive::m7_native::SharedProof> ProofReader;
  stratadrive::m7_native::SharedWriter<stratadrive::m7_native::SharedReceipt> ReceiptWriter;
  stratadrive::m7_native::SharedProof AppliedProof;
  stratadrive::m7_native::RouteWallBridge* RouteBridge = nullptr;
  stratadrive::m7_native::SharedWriter<stratadrive::m7_native::PhysicalRoutePose> PoseWriter;
  stratadrive::m7_native::RemoteWallBridge* RemoteBridge = nullptr;
  stratadrive::m7_native::WallRuntimeBridge* RuntimeBridge = nullptr;
  stratadrive::m7_native::SharedWriter<stratadrive::m7_native::WallApplied> AppliedWriter;
  stratadrive::m7_native::ClockWallBridge* ClockBridge=nullptr;
  unsigned ClockCount=0, StageClockCount=0;
  uint64 OriginalExpiry=0;
  stratadrive::clock_bridge::DeadlineLedger Deadlines{};
  unsigned CapGeneration=0;
  void SnapshotClock() {if(ClockBridge) ClockCount=ClockBridge->history.snapshot();}
  bool Bounds(uint64 host,stratadrive::clock_bridge::Range& r) const {
    if(ClockBridge) return ClockBridge->history.bounds(host,ClockCount,r);
    if(!RemoteBridge || !RemoteBridge->valid(host)) return false;
    r.low=RemoteBridge->earliest(host); r.high=r.low+RemoteBridge->width(); return true;
  }
  bool Valid(uint64 host,uint64 span=0) const {
    if(!ClockBridge) return RemoteBridge->valid(host);
    stratadrive::clock_bridge::Range r;
    return ClockBridge->history.interval(host,host+span,ClockCount,r);
  }
  uint64 FirstHost(uint64 nx) const {
    return ClockBridge?ClockBridge->history.first_host(nx,ClockCount):RemoteBridge->first_host(nx);
  }
  uint64 Deadline(uint64 nx,uint64 now,bool effective=false) {
    if(!ClockBridge) return RemoteBridge->first_host(nx);
    const auto entry=Deadlines.resolve(nx,now,ClockBridge->history,ClockCount);
    if(effective) CapGeneration=entry.generation;
    return entry.host;
  }
  uint64 ReceiverNow(uint64 t,uint64 observed,uint64 span) {
    stratadrive::clock_bridge::Range r,end;
    if(!Bounds(t,r)) return 0;
    uint64 growth=0;
    if(ClockBridge) {
      if(!Bounds(t+span,end)) return 0;
      if(end.high>r.high+span) growth=end.high-r.high-span;
    }
    return NativeGate->received_clock(r.low,r.high,observed,growth);
  }
  bool IndependentGrid = false;
  uint64 SkippedReleases = 0;
  uint64 RemoteGridPhase = 0;
  stratadrive::m7_native::SharedReader<stratadrive::m7_native::WallBrakeSample> BrakeReader;
  bool RemotePhaseKnown = false;
  uint64 ContainedCount=0, ContainedAt=0, ContainedProof=0, ContainedExpiry=0, ContainedTicket=0;
  uint64 FirstDuePump=0, FirstDueObserved=0, SelectedPump=0, AdmissionWall=0, StagedWall=0;
  // Rows belong to the upcoming physical receipt, including one that selects Host protection.
  // Join observed to the original Outputs sequence and expiries offline, without re-decoding here.
  struct GateCheck {
    uint64 observed=0, first=0, last=0, generation=0, attempts=0;
    const char* phase=nullptr;
    char reason[80]{};
  };
  bool TraceGates=false;
  GateCheck Checks[128]{};
  unsigned CheckCount=0, CheckOverflow=0;
  void RecordCheck(const char* phase,uint64 observed,uint64 at,const char* reason) {
    if(!TraceGates)return;
    if(CheckCount) {
      auto& prev=Checks[CheckCount-1];
      if(prev.observed==observed && prev.generation==ClockCount && !std::strcmp(prev.phase,phase) &&
         !std::strcmp(prev.reason,reason)) {prev.last=at;++prev.attempts;return;}
    }
    if(CheckCount==128 || std::strlen(reason)>=sizeof(Checks[0].reason)){++CheckOverflow;return;}
    auto& row=Checks[CheckCount++];
    row.observed=observed;row.first=row.last=at;row.generation=ClockCount;row.attempts=1;row.phase=phase;
    std::strcpy(row.reason,reason);
  }
  bool TraceSupply=false;
  bool CompactWallReceipt=false;
  uint64 PublishedFrame=0, PublishedAt=0;
  struct ReceiptTiming {
    uint64 Proof=0, Work=0, EncodeBegin=0, EncodeEnd=0, Queued=0, Bytes=0;
  } PreviousReceipt;
  uint64 NextDue = 0, WallFrames = 0, WallLimit = 0, GapUntil = 0, WallNormal=0, WallProtected=0;
  uint64 TerminalHoldFrames = 0;
  bool CloseAfterHold = false;
  bool OperatingCommandHandover = false;
  bool ActiveCommandHandover = false;
  uint64 RpcBegin=0,MaxRpc=0,LastPump=0,MaxPumpGap=0;
  double WheelBegin = 0;
  FString WallWait;
  TArray<Json> WallReceipts, WallSettlements;
  std::unique_ptr<StreamingTrace> Spool;
  std::unique_ptr<WallIngressEntry[]> WallIngress;
  uint64 IngressCount=0,IngressCapacity=4096;
  stratadrive::m7_native::Input IngressProof;
  bool ProfilePath=false;
  bool ProfileGc=false;
  stratadrive::m7_native::GcProfile Gc;
  bool PurgeSlice=false;
  bool RecoveryPreview=false;
  stratadrive::m7_native::PurgeProfile Purge;
  int32 GcParallel=-1;
  double GcPeriod=0;
  bool StructuredState=false;
  bool ReferenceSolverMeans=false;
  uint64 DirectRequests=0,TextFallbackRequests=0;
  uint64 PathCount=0,PathCapacity=0;
  stratadrive::m7_native::OwnerPath ActivePath;
  stratadrive::m7_native::OwnerStamp PumpExit;
  std::unique_ptr<stratadrive::m7_native::OwnerPath[]> Paths;
  using InterFrameRow = std::array<stratadrive::m7_native::OwnerStamp, static_cast<unsigned>(InterFramePhase::Count)>;
  std::unique_ptr<InterFrameRow[]> InterFrames;
  bool InterFrameOpen=false;
  void CloseSignal() {if(Signal){munmap(const_cast<stratadrive::m7_native::WallSignal*>(Signal),ClockBridge?sizeof(*ClockBridge):RouteBridge?sizeof(*RouteBridge):RemoteBridge?sizeof(*RemoteBridge):RuntimeBridge?sizeof(*RuntimeBridge):Bridge?sizeof(*Bridge):sizeof(*Signal));Signal=nullptr;Bridge=nullptr;RuntimeBridge=nullptr;RemoteBridge=nullptr;RouteBridge=nullptr;ClockBridge=nullptr;ClockCount=StageClockCount=0;OriginalExpiry=0;Deadlines={};CapGeneration=0;}}
  ~State() {CloseSignal();}
  FM7WheelEffort Effort, LastEffort;
  bool ProtectionEffort = false, LastProtection = false, KeptSteerSleep = false;
  bool Locked = false, Staged = false, Queued = false, InFlight = false, Latched = false;
  FString Reason;
  FString Run;
  TMap<FString, uint64> Denied;
  Json Receipt, Pending;
  // Diagnostic admission ranges; the selected server profile adds a separate model gate.
  std::unique_ptr<SteeringReceiver> Steering;
  std::unique_ptr<BrakeReceiver> Brake;
  std::unique_ptr<DriveReceiver> Drive;
};
State S;
FDelegateHandle GcBeginHandle,GcTrimHandle,GcEndHandle;
FDelegateHandle InterFrameBeginHandle,InterFrameEndHandle;
void StopInterFrameProfile() {
  if(InterFrameBeginHandle.IsValid())FCoreDelegates::OnBeginFrame.Remove(InterFrameBeginHandle);
  if(InterFrameEndHandle.IsValid())FCoreDelegates::OnEndFrame.Remove(InterFrameEndHandle);
  InterFrameBeginHandle.Reset();InterFrameEndHandle.Reset();
  S.InterFrameOpen=false;
}
void StartInterFrameProfile() {
  StopInterFrameProfile();
  if(!S.InterFrames)return;
  InterFrameBeginHandle=FCoreDelegates::OnBeginFrame.AddLambda([] {MarkInterFrame(InterFramePhase::EngineBeginFrame);});
  InterFrameEndHandle=FCoreDelegates::OnEndFrame.AddLambda([] {MarkInterFrame(InterFramePhase::EngineEndFrame);});
}
void StopGcProfile() {
  if(GcBeginHandle.IsValid())FCoreUObjectDelegates::GetPreGarbageCollectDelegate().Remove(GcBeginHandle);
  if(GcEndHandle.IsValid())FCoreUObjectDelegates::GetPostGarbageCollect().Remove(GcEndHandle);
  if(GcTrimHandle.IsValid())FCoreDelegates::GetMemoryTrimDelegate().Remove(GcTrimHandle);
  GcBeginHandle.Reset();GcTrimHandle.Reset();GcEndHandle.Reset();
}
void StartGcProfile() {
  StopGcProfile();S.Gc={};S.Purge={};
  if(!S.ProfileGc)return;
  GcBeginHandle=FCoreUObjectDelegates::GetPreGarbageCollectDelegate().AddLambda([] {
    if(!S.Bridge || S.WallFrames>=S.WallLimit)return;
    if(!IsInGameThread()){++S.Gc.errors;return;}
    S.Gc.begin(stratadrive::m7_native::owner_stamp(),S.Frame);
  });
  GcEndHandle=FCoreUObjectDelegates::GetPostGarbageCollect().AddLambda([] {
    if(!S.Gc.active)return;
    if(!IsInGameThread()){++S.Gc.errors;return;}
    S.Gc.end(stratadrive::m7_native::owner_stamp());
    if(S.PurgeSlice)S.Purge.collection_end(IsIncrementalPurgePending());
  });
  GcTrimHandle=FCoreDelegates::GetMemoryTrimDelegate().AddLambda([] {
    if(!S.Gc.active)return;
    if(!IsInGameThread()){++S.Gc.errors;return;}
    S.Gc.trim(stratadrive::m7_native::owner_stamp());
  });
}
using PathPhase = stratadrive::m7_native::OwnerPhase;

uint64 WallNow() {timespec T{};return clock_gettime(CLOCK_MONOTONIC,&T)==0?uint64(T.tv_sec)*1000000000+uint64(T.tv_nsec):0;}
FString Dec(uint64 V) { return FString::Printf(TEXT("%llu"), static_cast<unsigned long long>(V)); }
bool Text(const Json& J, const TCHAR* Key, FString& V) { return J->TryGetStringField(Key, V); }
bool Number(const Json& J, const TCHAR* Key, uint64& V)
{
  FString Value;
  if (!Text(J, Key, Value) || Value.IsEmpty() || Value.Len() > 20 ||
      (Value.Len() > 1 && Value[0] == '0')) return false;
  V = 0;
  for (TCHAR C : Value) {
    if (C < '0' || C > '9') return false;
    const uint64 Digit = C - '0';
    if (V > (MAX_uint64 - Digit) / 10) return false;
    V = V * 10 + Digit;
  }
  return true;
}
Json Object() { return MakeShared<FJsonObject>(); }
std::string Encode(const Json& J)
{
  FString Out;
  FJsonSerializer::Serialize(J.ToSharedRef(), TJsonWriterFactory<>::Create(&Out));
  return TCHAR_TO_UTF8(*Out);
}
std::string EncodeWallReceipt(const Json& J)
{
  if(!S.CompactWallReceipt)return Encode(J);
  FString Out;
  FJsonSerializer::Serialize(J.ToSharedRef(),
      TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Out));
  return TCHAR_TO_UTF8(*Out);
}
Json Response(bool Ok, const FString& Reason)
{
  auto R = Object();
  R->SetBoolField(TEXT("ok"), Ok);
  R->SetStringField(TEXT("model_step_ns"),Dec(StepNs()));
  R->SetStringField(TEXT("admission_profile"),S.SampledActual ? TEXT("sampled-actual-v1") : TEXT("whole-interval-v1"));
  R->SetStringField(TEXT("reason"), Reason);
  R->SetStringField(TEXT("schema"), TEXT("m7-nodrive-zero-probe-v1"));
  R->SetBoolField(TEXT("normal_driving_enabled"), false);
  R->SetBoolField(TEXT("interval_work_valid"), false);
  R->SetStringField(TEXT("effort_profile"), S.Wall ? TEXT("virtual-ev-v1-native-wall-experimental") : (S.Native ? TEXT("virtual-ev-v1-native-functional") : (S.V1 ? TEXT("virtual-ev-v1-diagnostic") : TEXT("zero-only"))));
  if (S.V1) {
    R->SetStringField(TEXT("model_id"), UTF8_TO_TCHAR(M7V1::Id));
    R->SetStringField(TEXT("model_sha256"), UTF8_TO_TCHAR(M7V1::Sha));
  }
  R->SetStringField(TEXT("frame"), Dec(FCarlaEngine::GetFrameCounter()));
  R->SetStringField(TEXT("session"), Dec(S.Session));
  R->SetStringField(TEXT("run"), S.Run);
  R->SetStringField(TEXT("actor"), Dec(S.ActorId));
  R->SetStringField(TEXT("clock_domain"), S.Native ? TEXT("m7-native-simulation-elapsed") : TEXT("m7-zero-probe-logical-frame"));
  R->SetBoolField(TEXT("locked"), S.Locked);
  R->SetBoolField(TEXT("latched"), S.Latched);
  R->SetStringField(TEXT("latched_reason"),S.Reason);
  R->SetBoolField(TEXT("staged"), S.Staged);
  R->SetBoolField(TEXT("in_flight"), S.InFlight || S.Queued);
  R->SetBoolField(TEXT("awaiting_ev_settlement"), S.AwaitSettlement);
  if(S.IndependentGrid){R->SetStringField(TEXT("wall_grid_skipped"),Dec(S.SkippedReleases));}
  if(S.Wall){R->SetStringField(TEXT("wall_frames"),Dec(S.WallFrames));R->SetStringField(TEXT("wall_wait"),S.WallWait);
    R->SetBoolField(TEXT("structured_state"),S.StructuredState);
    R->SetStringField(TEXT("wall_preview_reserve_ns"),Dec(stratadrive::m7_native::wall_preview_reserve(S.StructuredState,S.PurgeSlice,S.RecoveryPreview)));
    R->SetBoolField(TEXT("incremental_purge_slice"),S.PurgeSlice);
    R->SetBoolField(TEXT("recovery_preview"),S.RecoveryPreview);
    R->SetStringField(TEXT("structured_direct_requests"),Dec(S.DirectRequests));
    R->SetStringField(TEXT("structured_text_fallback_requests"),Dec(S.TextFallbackRequests));
    R->SetStringField(TEXT("native_clock_domain"),S.RemoteBridge?TEXT("NX_CLOCK_MONOTONIC_original_P05"):TEXT("host_CLOCK_MONOTONIC; separate_CARLA_model_time"));
    if(S.RemoteBridge && S.ContainedCount) {
      R->SetStringField(TEXT("prephysics_contained_count"),Dec(S.ContainedCount));
      R->SetStringField(TEXT("last_contained_at_ns"),Dec(S.ContainedAt));
      R->SetStringField(TEXT("last_contained_proof_host_ns"),Dec(S.ContainedProof));
      R->SetStringField(TEXT("last_contained_expiry_ns"),Dec(S.ContainedExpiry));
      R->SetStringField(TEXT("last_contained_ticket"),Dec(S.ContainedTicket));
    }
    R->SetStringField(TEXT("max_rpc_window_ns"),Dec(S.MaxRpc));R->SetStringField(TEXT("max_pump_gap_ns"),Dec(S.MaxPumpGap));
    R->SetStringField(TEXT("wall_ingress_count"),Dec(S.IngressCount));
    R->SetStringField(TEXT("wall_normal_intervals"),Dec(S.WallNormal));R->SetStringField(TEXT("wall_protected_intervals"),Dec(S.WallProtected));
    R->SetBoolField(TEXT("wall_terminal"),S.Signal && stratadrive::m7_native::wall_fault(S.Signal));}
  return R;
}
void Latch(const FString& Reason)
{
  S.Latched = true;
  S.Reason = Reason;
  S.Staged = S.Queued = S.InFlight = false;
  S.Pending.Reset();
  if (S.Movement.IsValid()) S.Movement->ClearInputs();
}
bool Settings(const UCarlaEpisode& Episode)
{
  const auto& E = Episode.GetSettings();
  return E.bSynchronousMode && E.FixedDeltaSeconds.IsSet() &&
    E.FixedDeltaSeconds.GetValue() == double(StepNs())/1e9 && E.bSubstepping &&
    E.MaxSubstepDeltaTime > 0 && E.MaxSubstepDeltaTime * E.MaxSubsteps >= double(StepNs())/1e9;
}
uint64 Now(const UCarlaEpisode& Episode) {
  return S.Native ? static_cast<uint64>(std::llround(Episode.GetElapsedGameTime()*1e9)) :
    LogicalOrigin + (FCarlaEngine::GetFrameCounter() - S.BaseFrame) * StepNs();
}
Json Physics()
{
  Json P;
  if (S.Movement.IsValid()) {
    if(S.StructuredState)P=M10StructuredJson::Compatible(S.Movement->DescribePhysicsObject());
    else FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(S.Movement->DescribePhysics()), P);
  }
  return P.IsValid() ? P : Object();
}
bool ReadPacket(const TSharedPtr<FJsonValue>& Value, stratadrive::m7_native::Packet& Out)
{
  if (!Value.IsValid()) return false;
  if (Value->Type == EJson::Null) { Out.reset(); return true; }
  FString Hex;
  if (!Value->TryGetString(Hex) || Hex.IsEmpty() || Hex.Len()%2 || Hex.Len()>1024) return false;
  stratadrive::remote::OwnerPacket P;
  P.size = Hex.Len()/2;
  auto Nibble = [](TCHAR C) { return C>='0' && C<='9' ? C-'0' : (C>='a' && C<='f' ? C-'a'+10 : -1); };
  for (unsigned I=0; I<P.size; ++I) {
    const int A=Nibble(Hex[2*I]), B=Nibble(Hex[2*I+1]);
    if (A<0 || B<0) return false;
    P.bytes[I]=static_cast<uint8>(A*16+B);
  }
  Out=P; return true;
}
template<std::size_t N>
bool ReadPackets(const Json& J, const TCHAR* Key, std::array<stratadrive::m7_native::Packet,N>& Out)
{
  const TArray<TSharedPtr<FJsonValue>>* Values=nullptr;
  if (!J->TryGetArrayField(Key, Values) || Values->Num()!=N) return false;
  for (unsigned I=0; I<N; ++I) if (!ReadPacket((*Values)[I],Out[I])) return false;
  return true;
}
bool ReadNative(const Json& J, stratadrive::m7_native::Input& Out)
{
  uint64 Service, Credit, Release, Observed, Enable;
  if (!Number(J,TEXT("observed_ns"),Observed) || !Number(J,TEXT("enable_ns"),Enable) ||
      !J->TryGetBoolField(TEXT("normal"),Out.normal) || !Number(J,TEXT("service_mask"),Service) ||
      !Number(J,TEXT("credit_mask"),Credit) || !Number(J,TEXT("release_mask"),Release) ||
      Service>255 || Credit>255 || Release>255 || !J->HasField(TEXT("permission"))) return false;
  Out.observed=Observed; Out.enable=Enable;
  Out.service_mask=Service; Out.credit_mask=Credit; Out.release_mask=Release;
  if (J->HasField(TEXT("protection_since_ns")) || J->HasField(TEXT("protection_selected_mask"))) {
    uint64 Since, Selected;
    if (!Number(J,TEXT("protection_since_ns"),Since) || !Number(J,TEXT("protection_selected_mask"),Selected) || Selected>255) return false;
    Out.protection_since=Since; Out.protection_selected_mask=Selected;
  }
  if (J->HasField(TEXT("stop_requests")) || J->HasField(TEXT("stop_results"))) {
    if (!ReadPackets(J,TEXT("stop_requests"),Out.stop_requests) || !ReadPackets(J,TEXT("stop_results"),Out.stop_results)) return false;
  }
  return ReadPackets(J,TEXT("actual"),Out.actual) && ReadPackets(J,TEXT("commands"),Out.commands) &&
    ReadPackets(J,TEXT("release"),Out.release) && ReadPackets(J,TEXT("credit"),Out.credit) &&
    ReadPacket(J->TryGetField(TEXT("permission")),Out.permission);
}
template <typename Frame>
bool ReadFrame(const Json& Request, const TCHAR* Role, Frame& Out, uint64 NowNs,
               uint64& Oldest)
{
  const Json* Item = nullptr;
  FString Payload;
  uint64 Id, Flags, Expiry;
  bool Fd;
  if (!Request->TryGetObjectField(Role, Item) ||
      !Number(*Item, TEXT("can_id"), Id) || Id > MAX_uint32 ||
      !Number(*Item, TEXT("fd_flags"), Flags) || Flags > 255 ||
      !(*Item)->TryGetBoolField(TEXT("is_fd"), Fd) ||
      !Text(*Item, TEXT("payload"), Payload) ||
      !Number(*Item, TEXT("oldest_ns"), Oldest) ||
      !Number(*Item, TEXT("exclusive_expiry_ns"), Expiry) ||
      Oldest > NowNs || NowNs + StepNs() - Oldest > Age || Expiry <= NowNs + StepNs() ||
      Payload.Len() != static_cast<int32>(Out.payload.size() * 2)) return false;
  Out.can_id = static_cast<uint32>(Id);
  Out.fd_flags = static_cast<uint8>(Flags);
  Out.is_fd = Fd;
  Out.payload_length = static_cast<uint8>(Out.payload.size());
  auto Nibble = [](TCHAR C) -> int {
    if (C >= '0' && C <= '9') return C - '0';
    if (C >= 'a' && C <= 'f') return C - 'a' + 10;
    return -1;
  };
  for (int I = 0; I != Payload.Len() / 2; ++I) {
    const int A = Nibble(Payload[I * 2]), B = Nibble(Payload[I * 2 + 1]);
    if (A < 0 || B < 0) return false;
    Out.payload[I] = static_cast<uint8>(A * 16 + B);
  }
  return true;
}
}

Json NativeProofJson(const stratadrive::m7_native::Input& Native, bool CompactHex=false) {
  using namespace stratadrive::m7_native;
  const auto PacketJson=[CompactHex](const Packet& P)->TSharedPtr<FJsonValue> {
    if(!P)return MakeShared<FJsonValueNull>();
    FString Hex;
    const TCHAR* Digits=TEXT("0123456789abcdef");
    if(CompactHex && P->size) {
      auto& Chars=Hex.GetCharArray();
      const auto Length=static_cast<int32>(P->size)*2;
      Chars.SetNumUninitialized(Length+1);
      for(int32 I=0;I<Length/2;++I) {
        Chars[2*I]=Digits[P->bytes[I]>>4];
        Chars[2*I+1]=Digits[P->bytes[I]&15];
      }
      Chars[Length]=0;
    } else {
      Hex.Reserve(int(P->size)*2);
      for(std::size_t I=0;I<P->size;++I){Hex.AppendChar(Digits[P->bytes[I]>>4]);Hex.AppendChar(Digits[P->bytes[I]&15]);}
    }
    return MakeShared<FJsonValueString>(Hex);
  };
  const auto Packets=[&](const auto& Values){TArray<TSharedPtr<FJsonValue>> Out;for(const auto& P:Values)Out.Add(PacketJson(P));return Out;};
  auto Proof=Object();Proof->SetStringField(TEXT("observed_ns"),Dec(Native.observed));Proof->SetStringField(TEXT("enable_ns"),Dec(Native.enable));
  Proof->SetBoolField(TEXT("normal"),Native.normal);Proof->SetStringField(TEXT("protection_since_ns"),Dec(Native.protection_since));
  Proof->SetStringField(TEXT("protection_selected_mask"),Dec(Native.protection_selected_mask));
  Proof->SetStringField(TEXT("service_mask"),Dec(Native.service_mask));Proof->SetStringField(TEXT("credit_mask"),Dec(Native.credit_mask));
  Proof->SetStringField(TEXT("release_mask"),Dec(Native.release_mask));
  Proof->SetArrayField(TEXT("actual"),Packets(Native.actual));Proof->SetArrayField(TEXT("commands"),Packets(Native.commands));
  if(Native.stop_requests[0]) {
    Proof->SetArrayField(TEXT("stop_requests"),Packets(Native.stop_requests));
    Proof->SetArrayField(TEXT("stop_results"),Packets(Native.stop_results));
  }
  Proof->SetArrayField(TEXT("release"),Packets(Native.release));Proof->SetArrayField(TEXT("credit"),Packets(Native.credit));
  Proof->SetField(TEXT("permission"),PacketJson(Native.permission));
  return Proof;
}
Json NativeHeader(uint64 Frame,uint64 Session,const FString& Run,const FString& OwnerKey) {
  auto RequestJson=Object();RequestJson->SetStringField(TEXT("op"),TEXT("stage_native"));RequestJson->SetStringField(TEXT("frame"),Dec(Frame));
  RequestJson->SetStringField(TEXT("session"),Dec(Session));RequestJson->SetStringField(TEXT("run"),Run);
  RequestJson->SetStringField(TEXT("owner_key"),OwnerKey);
  return RequestJson;
}
Json NativeRequest(const stratadrive::m7_native::Input& Native,uint64 Frame,uint64 Session,const FString& Run,const FString& OwnerKey) {
  auto RequestJson=NativeHeader(Frame,Session,Run,OwnerKey);
  RequestJson->SetObjectField(TEXT("native"),NativeProofJson(Native));
  return RequestJson;
}
uint64 InternalRequestBound(const stratadrive::m7_native::Input& Native,const FString& OwnerKey,const FString& Run) {
  using namespace stratadrive::m7_native;
  bool Canonical=OwnerKey.Len()==64 && Run.Len()==36;
  for(TCHAR C:OwnerKey)Canonical=Canonical && ((C>='0' && C<='9') || (C>='a' && C<='f'));
  for(TCHAR C:Run)Canonical=Canonical && ((C>='0' && C<='9') || (C>='a' && C<='f') || (C>='A' && C<='F') || C=='-');
  if(!Canonical)return MAX_uint64;
  // Fixed ASCII schema: 4096 conservatively covers keys, pretty whitespace,
  // <=20-digit sources/scope, booleans and owner key; packet text is counted.
  uint64 Bound=4096;
  auto Add=[&](const Packet& P){Bound+=P?2*P->size:4;};
  for(const auto& P:Native.actual)Add(P);
  for(const auto& P:Native.commands)Add(P);
  for(const auto& P:Native.release)Add(P);
  for(const auto& P:Native.credit)Add(P);
  if(Native.stop_requests[0]) {
    for(const auto& P:Native.stop_requests)Add(P);
    for(const auto& P:Native.stop_results)Add(P);
  }
  Add(Native.permission);
  return Bound;
}
Json StructuredSelfCheck() {
  using namespace stratadrive::m7_native;
  auto R=M10StructuredJson::SelfCheck(S.Movement->DescribePhysicsObject());
  const FString Key=FString::ChrN(64,'a'),Run=TEXT("01234567-89ab-cdef-0123-456789abcdef");
  Input N;N.observed=N.enable=N.protection_since=MAX_uint64;N.normal=true;
  N.protection_selected_mask=N.service_mask=N.credit_mask=N.release_mask=255;
  bool Budget=true,Roundtrip=true;unsigned Cases=0;
  for(unsigned Length:{0u,1u,64u,127u,128u,255u,256u,511u,512u}) {
    Packet P;if(Length){stratadrive::remote::OwnerPacket Value{};Value.size=Length;P=Value;}
    N.actual.fill(P);N.commands.fill(P);N.release.fill(P);N.credit.fill(P);N.permission=P;
    auto J=NativeRequest(N,MAX_uint64,MAX_uint64,Run,Key);
    const uint64 Bound=InternalRequestBound(N,Key,Run);
    Budget=Budget && Encode(J).size()<=Bound;
    Roundtrip=Roundtrip && M10StructuredJson::RoundTrip(J);++Cases;
  }
  const bool Fallback=InternalRequestBound(N,Key,Run)>16384 && InternalRequestBound(N,Key+TEXT("x"),Run)==MAX_uint64;
  R->SetNumberField(TEXT("internal_envelope_cases"),Cases);
  R->SetBoolField(TEXT("internal_envelope_bound"),Budget);
  R->SetBoolField(TEXT("internal_envelope_equal"),Roundtrip);
  R->SetBoolField(TEXT("oversize_noncanonical_fallback"),Fallback);
  R->SetBoolField(TEXT("ok"),R->GetBoolField(TEXT("ok")) && Budget && Roundtrip && Fallback);
  return R;
}

bool IsLocked() { return S.Locked; }

void MarkInterFrame(InterFramePhase Phase) {
  if(!S.InterFrameOpen || !S.InterFrames || !S.PathCount || !S.Bridge)return;
  auto& Stamp=S.InterFrames[S.PathCount-1][static_cast<unsigned>(Phase)];
  if(!Stamp.valid)Stamp=stratadrive::m7_native::owner_stamp();
  if(Phase==InterFramePhase::NextPump)S.InterFrameOpen=false;
}
bool RejectLegacyRpc(const char* Name)
{
  if (!S.Locked) return false;
  check(IsInGameThread());
  ++S.Denied.FindOrAdd(UTF8_TO_TCHAR(Name));
  return true;
}

static std::string RequestImpl(UCarlaEpisode& Episode, const std::string* Input, const Json& Direct, bool& Tick,
                               const stratadrive::m7_native::Input* SharedNormal=nullptr)
{
  check(IsInGameThread());
  Tick = false;
  const bool ZeroFlag = FParse::Param(FCommandLine::Get(), TEXT("StrataM7ZeroProbe"));
  const bool V1Flag = FParse::Param(FCommandLine::Get(), TEXT("StrataM7V1Probe"));
  const bool NativeFlag = FParse::Param(FCommandLine::Get(), TEXT("StrataM7NativeProbe"));
  const bool SampledActual = FParse::Param(FCommandLine::Get(), TEXT("StrataM9SampledActual"));
  if(SampledActual && (!NativeFlag || !FParse::Param(FCommandLine::Get(), TEXT("StrataM7SolverWork")) ||
      FParse::Param(FCommandLine::Get(), TEXT("StrataM7WallNative")) || StepNs()!=10000000))
    return Encode(Response(false,TEXT("sampled_actual_requires_functional_solver_work_10ms")));
  unsigned VehicleSubsteps = 0;
  for (unsigned Candidate : {20u, 40u, 80u, 160u, 320u, 640u}) {
    const FString Flag = FString::Printf(TEXT("StrataM7V1Substeps%u"), Candidate);
    if (FParse::Param(FCommandLine::Get(), *Flag)) {
      if (VehicleSubsteps) return Encode(Response(false, TEXT("ambiguous_numerical_profile")));
      VehicleSubsteps = Candidate;
    }
  }
  if (VehicleSubsteps && !V1Flag && !NativeFlag) return Encode(Response(false, TEXT("numerical_profile_requires_v1")));
  if (unsigned(ZeroFlag) + unsigned(V1Flag) + unsigned(NativeFlag) > 1) return Encode(Response(false, TEXT("ambiguous_profile")));
  if (!ZeroFlag && !V1Flag && !NativeFlag)
    return Encode(Response(false, TEXT("disabled")));
  if (NativeFlag && VehicleSubsteps != 320) return Encode(Response(false, TEXT("native_requires_vehicle320")));
  if (StepNs()==5000000 && (!NativeFlag || !FParse::Param(FCommandLine::Get(), TEXT("StrataM7WallNative")) || FParse::Param(FCommandLine::Get(), TEXT("StrataM7SensorFrame5"))))
    return Encode(Response(false,TEXT("wall5_requires_nonvideo_wall_native")));
  Json J;
  if(Input) {
    if (Input->size() > 16384 || Input->find('\0') != std::string::npos || !FJsonSerializer::Deserialize(
          TJsonReaderFactory<>::Create(UTF8_TO_TCHAR(Input->c_str())), J) || !J.IsValid())
      return Encode(Response(false, TEXT("malformed")));
  } else {
    if(!S.StructuredState || !S.Pumping || !S.Bridge || !Direct.IsValid())
      return Encode(Response(false,TEXT("internal_request_profile")));
    J=Direct;
  }
  FString Op;
  if (!Text(J, TEXT("op"), Op)) return Encode(Response(false, TEXT("operation")));
  if (Op == TEXT("wall_status")) return Encode(Response(true,TEXT("status_only")));
  if (Op == TEXT("describe")) {
    auto R = Response(true, TEXT("diagnostic_only"));
    R->SetStringField(TEXT("clock_domain"), NativeFlag ? TEXT("m7-native-simulation-elapsed; NOT wall") : TEXT("m7-zero-probe-logical-frame; NOT native wall"));
    R->SetStringField(TEXT("provenance"), NativeFlag ? TEXT("trusted local eight-role native owner; original CAN/P05 and owner-wire") : TEXT("synthetic CAN/P05 fixture only; NOT native eight-role authority"));
    R->SetObjectField(TEXT("physics"), Physics());
    auto Denied = Object();
    for (const auto& Item : S.Denied) Denied->SetStringField(Item.Key, Dec(Item.Value));
    R->SetObjectField(TEXT("denied_legacy_rpc"), Denied);
    if (S.Locked) R->SetStringField(TEXT("logical_begin_ns"), Dec(Now(Episode)));
    return Encode(R);
  }
  const FString Key = FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M7_OWNER_KEY"));
  FString Presented;
  if (Key.Len() < 32 || !Text(J, TEXT("owner_key"), Presented) || Presented != Key)
    return Encode(Response(false, TEXT("owner")));
  if (Op == TEXT("wall_closed_exit")) {
    uint64 Session;FString Run;
    if(FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M12_ENGINE_CLOSE"))!=TEXT("1") ||
       !S.Wall || !S.IndependentGrid || !S.Session || !S.WallLimit || S.WallFrames!=S.WallLimit ||
       S.AwaitSettlement || S.Locked || S.Signal || S.Actor.IsValid() || !S.Latched ||
       !Number(J,TEXT("session"),Session) || Session!=S.Session || !Text(J,TEXT("run"),Run) || Run!=S.Run)
      return Encode(Response(false,TEXT("remote_wall_close_incomplete")));
    // All evidence has been exported and the actor destroyed. The dedicated
    // editor process performs its final GC on the game thread before exiting.
    auto* Parallel=IConsoleManager::Get().FindConsoleVariable(TEXT("gc.AllowParallelGC"));
    if(!Parallel)return Encode(Response(false,TEXT("shutdown_gc_unavailable")));
    Parallel->Set(0,ECVF_SetByCode);
    if(Parallel->GetInt()!=0)return Encode(Response(false,TEXT("shutdown_gc_policy")));
    const FString Release=FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M12_CLOSE_GATE"));
    if(Release.IsEmpty())return Encode(Response(false,TEXT("shutdown_release_path_missing")));
    TWeakObjectPtr<UCarlaGameInstance> Instance(UCarlaStatics::GetGameInstance(&Episode));
    if(!Instance.IsValid())return Encode(Response(false,TEXT("shutdown_game_instance_missing")));
    // The final export and actor close have completed. Join and destroy
    // session-owned writers while the game thread and allocator are live.
    if(S.Spool && !S.Spool->Finish())return Encode(Response(false,TEXT("shutdown_stream_drain")));
    S.Spool.reset();
    S.Receipt.Reset();
    S.Pending.Reset();
    FTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateLambda([Release,Run,Instance](float) {
      FString CompletedRun;
      if(!FFileHelper::LoadFileToString(CompletedRun,*Release) || CompletedRun!=Run)return true;
      // The client has consumed the final RPC. Join the RPC and secondary
      // workers while the game instance still owns their world dependencies.
      if(auto* Game=Instance.Get())Game->GetCarlaEngine()->GetServer().Stop();
      RequestEngineExit(TEXT("Completed owned CARLA wall session after client exit"));
      return false;
    }),.02f);
    return Encode(Response(true,TEXT("closed_session_exit_armed")));
  }
  if (Op == TEXT("bind")) {
    uint64 Id, Application = 0;
    if (NativeFlag && (!Number(J, TEXT("application"), Application) || !Application || Application > MAX_uint32))
      return Encode(Response(false, TEXT("native_application")));
    if (S.Locked) return Encode(Response(false, TEXT("already_bound")));
    FString Model;
    if ((V1Flag || NativeFlag) && (!Text(J, TEXT("model_sha256"), Model) || Model != UTF8_TO_TCHAR(M7V1::Sha)))
      return Encode(Response(false, TEXT("model_identity")));
    if (!Settings(Episode) || !Number(J, TEXT("actor"), Id) || Id > MAX_uint32 ||
        S.Session == MAX_uint32) return Encode(Response(false, TEXT("init")));
    auto* CarlaActor = Episode.FindCarlaActor(static_cast<uint32>(Id));
    auto* Actor = CarlaActor ? Cast<ACarlaWheeledVehicle>(CarlaActor->GetActor()) : nullptr;
    auto* Movement = Actor ? Cast<UM7NoDriveMovement>(Actor->GetVehicleMovementComponent()) : nullptr;
    if (!Movement) return Encode(Response(false, TEXT("unsupported_actor")));
    const bool ImmediateWalker = FParse::Param(FCommandLine::Get(), TEXT("StrataM11WalkerFixture"));
    const bool Crossing = FParse::Param(FCommandLine::Get(), TEXT("StrataM14CrossingFixture"));
    const bool WalkerFixture = ImmediateWalker || Crossing;
    const bool TimingFields = J->HasField(TEXT("fixture_walker_start")) || J->HasField(TEXT("fixture_walker_mm_per_s"));
    const bool WalkerFields = TimingFields || J->HasField(TEXT("fixture_walker_actor")) ||
        J->HasField(TEXT("fixture_walker_stop_after"));
    uint64 WalkerId = 0, WalkerStart = 0, WalkerStop = 0, WalkerSpeed = 0;
    AWalkerController* WalkerController = nullptr;
    if (WalkerFixture || WalkerFields) {
      if (!WalkerFixture || (Crossing && ImmediateWalker) || !NativeFlag || StepNs() != 10000000 ||
          FParse::Param(FCommandLine::Get(), TEXT("StrataM7WallNative")) ||
          !Number(J, TEXT("fixture_walker_actor"), WalkerId) || WalkerId > MAX_uint32 || WalkerId == Id ||
          !Number(J, TEXT("fixture_walker_stop_after"), WalkerStop) ||
          (ImmediateWalker && (TimingFields || WalkerStop < 100 || WalkerStop > 1600)) ||
          (Crossing && (!Number(J, TEXT("fixture_walker_start"), WalkerStart) ||
              !Number(J, TEXT("fixture_walker_mm_per_s"), WalkerSpeed) ||
              WalkerStart != 2980 || WalkerStop != 3500 || WalkerSpeed != 1200)))
        return Encode(Response(false, TEXT("walker_fixture_binding")));
      auto* Fixture = Episode.FindCarlaActor(static_cast<uint32>(WalkerId));
      auto* Walker = Fixture ? Cast<APawn>(Fixture->GetActor()) : nullptr;
      WalkerController = Walker ? Cast<AWalkerController>(Walker->GetController()) : nullptr;
      if (!WalkerController) return Encode(Response(false, TEXT("walker_fixture_actor")));
    }
    const bool LowSpeedLead = FParse::Param(FCommandLine::Get(), TEXT("StrataM13LeadFixture"));
    const bool M14Lead = FParse::Param(FCommandLine::Get(), TEXT("StrataM14LeadFixture"));
    LeadFixture Lead;
    TSharedPtr<FJsonObject> LeadSolver;
    uint64 LeadId = 0;
    if (LowSpeedLead || M14Lead || J->HasField(TEXT("fixture_lead"))) {
      const TSharedPtr<FJsonObject>* Spec = nullptr;
      if (LowSpeedLead == M14Lead || WalkerFixture || !NativeFlag || StepNs() != 10000000 ||
          FParse::Param(FCommandLine::Get(), TEXT("StrataM7WallNative")) ||
          !J->TryGetObjectField(TEXT("fixture_lead"), Spec) || !Spec || !Spec->IsValid() ||
          !Number(*Spec, TEXT("actor"), LeadId) || !LeadId || LeadId > MAX_uint32 || LeadId == Id ||
          !Number(*Spec, TEXT("first_tick"), Lead.First) || Lead.First < 100 ||
          !Number(*Spec, TEXT("last_tick"), Lead.Last) || Lead.Last <= Lead.First ||
          Lead.Last > (M14Lead ? 6000U : 3000U) ||
          !Number(*Spec, TEXT("initial_mm_per_s"), Lead.InitialMillimetresPerSecond) ||
          Lead.InitialMillimetresPerSecond > (M14Lead ? 5555U : 2000U) ||
          !Number(*Spec, TEXT("final_mm_per_s"), Lead.FinalMillimetresPerSecond) ||
          Lead.FinalMillimetresPerSecond >= Lead.InitialMillimetresPerSecond)
        return Encode(Response(false, TEXT("lead_fixture_binding")));
      auto* Fixture = Episode.FindCarlaActor(static_cast<uint32>(LeadId));
      Lead.Actor = Fixture ? Cast<ACarlaWheeledVehicle>(Fixture->GetActor()) : nullptr;
      if (!Lead.Actor.IsValid()) return Encode(Response(false, TEXT("lead_fixture_actor")));
      if (M14Lead) {
        auto* Drive = Cast<UM7NoDriveMovement>(Lead.Actor->GetVehicleMovementComponent());
        LeadSolver = MakeShared<FJsonObject>();
        if (!Drive || !Drive->ConfigureLeadSolver(double(Lead.InitialMillimetresPerSecond) / 10., LeadSolver))
          return Encode(Response(false, TEXT("lead_fixture_solver")));
      }
    }
    S.FixtureWalker = WalkerController;
    S.FixtureWalkerStart = WalkerStart;
    S.FixtureWalkerStopAfter = WalkerStop;
    if (Crossing) {
      // Freeze the crossing direction at bind. No feedback from the driving ego.
      S.CrossingControl.Direction = Actor->GetActorRightVector();
      S.CrossingControl.Speed = float(WalkerSpeed) / 10.f; // UE cm/s
    }
    S.FixtureLead = Lead;
    S.Actor = Actor;
    S.ActorId = static_cast<uint32>(Id);
    S.Movement = Movement;
    S.V1 = V1Flag || NativeFlag;
    S.Native = NativeFlag;
    S.HostProtection=false;S.RetiredSource=S.RetiredExpiry=0;
    S.SampledActual = SampledActual;
    S.Wall = NativeFlag && FParse::Param(FCommandLine::Get(),TEXT("StrataM7WallNative"));
    S.IndependentGrid=S.Wall && FParse::Param(FCommandLine::Get(),TEXT("StrataM12AbsoluteGrid"));
    S.SkippedReleases=0;
    S.CloseSignal();S.WallProof=S.WallExpiry=S.AppliedWall=0;S.WallProtection=false;
    S.WallFrames=S.WallLimit=S.GapUntil=S.NextDue=S.WallNormal=S.WallProtected=0;S.WallReceipts.Empty(950);S.WallSettlements.Empty(950);
    const auto Endurance=EnduranceFrames();
    if(Endurance && ((Endurance!=6000 && Endurance!=60000) || !S.Wall || StepNs()!=5000000))
      return Encode(Response(false,TEXT("explicit_endurance_profile_required")));
    const bool RemoteWall=S.IndependentGrid && FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_CARLA_PLANT"))==TEXT("1");
    S.TraceSupply=RemoteWall && FParse::Param(FCommandLine::Get(),TEXT("StrataM12SupplyTiming"));
    S.TraceGates=RemoteWall && FParse::Param(FCommandLine::Get(),TEXT("StrataM12GateTrace"));
    S.CheckCount=S.CheckOverflow=0;
    S.PublishedFrame=S.PublishedAt=0;
    S.PreviousReceipt={};
    S.Spool.reset();
    const FString StreamDir=FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M12_EVIDENCE_DIR"));
    if(!StreamDir.IsEmpty()) {
      if(!RemoteWall || Endurance || StepNs()!=10000000)return Encode(Response(false,TEXT("remote_wall_stream_profile")));
      S.Spool.reset(new StreamingTrace(TCHAR_TO_UTF8(*StreamDir)));
      if(!S.Spool->Healthy())return Encode(Response(false,TEXT("remote_trace_open")));
    }
    S.CompactWallReceipt=RemoteWall && S.Spool && FParse::Param(FCommandLine::Get(),TEXT("StrataM12CompactWallReceipt"));
    S.ReferenceSolverMeans=RemoteWall && FParse::Param(FCommandLine::Get(),TEXT("StrataM12ReferenceSolverMeans"));
    S.StructuredState=RemoteWall || FParse::Param(FCommandLine::Get(),TEXT("StrataM10StructuredState"));
    if(S.StructuredState && !Endurance && !RemoteWall)return Encode(Response(false,TEXT("structured_state_requires_endurance")));
    S.DirectRequests=S.TextFallbackRequests=0;
    const bool EndurancePath=FParse::Param(FCommandLine::Get(),TEXT("StrataM10StatePathProfile"));
    uint32 RemotePathFrames=0;
    const bool RemotePath=FParse::Value(FCommandLine::Get(),TEXT("StrataM12StatePathFrames="),RemotePathFrames);
    if(EndurancePath && !Endurance)return Encode(Response(false,TEXT("state_path_requires_endurance")));
    if(RemotePath && (!RemoteWall || !S.Spool || RemotePathFrames==0 || RemotePathFrames>60000))
      return Encode(Response(false,TEXT("remote_state_path_profile")));
    S.ProfilePath=EndurancePath || RemotePath;
    S.ProfileGc=FParse::Param(FCommandLine::Get(),TEXT("StrataM10GcProfile"));
    if(S.ProfileGc && !EndurancePath)return Encode(Response(false,TEXT("gc_profile_requires_state_path")));
    S.PurgeSlice=FParse::Param(FCommandLine::Get(),TEXT("StrataM10PurgeSlice"));
    if(S.PurgeSlice && (!S.ProfileGc || !S.StructuredState || !GEngine))
      return Encode(Response(false,TEXT("purge_slice_requires_gc_profile_and_structured_state")));
    S.RecoveryPreview=FParse::Param(FCommandLine::Get(),TEXT("StrataM10RecoveryPreview"));
    if(S.RecoveryPreview && !S.PurgeSlice)
      return Encode(Response(false,TEXT("recovery_preview_requires_purge_slice")));
    if(S.ProfileGc) {
      auto* Parallel=IConsoleManager::Get().FindConsoleVariable(TEXT("gc.AllowParallelGC"));
      auto* Period=IConsoleManager::Get().FindConsoleVariable(TEXT("gc.TimeBetweenPurgingPendingKillObjects"));
      if(!Parallel || !Period)return Encode(Response(false,TEXT("gc_settings_unavailable")));
      S.GcParallel=Parallel->GetInt();S.GcPeriod=Period->GetFloat();
    }
    StartGcProfile();
    S.PathCount=0;S.PathCapacity=EndurancePath?Endurance:RemotePathFrames;S.ActivePath={};S.PumpExit={};
    S.Paths.reset(S.ProfilePath?new stratadrive::m7_native::OwnerPath[S.PathCapacity]{}:nullptr);
    S.InterFrameOpen=false;
    S.InterFrames.reset(RemotePath && FParse::Param(FCommandLine::Get(),TEXT("StrataM12InterFrame")) ?
      new State::InterFrameRow[S.PathCapacity]{}:nullptr);
    StartInterFrameProfile();
    S.IngressCapacity=Endurance?uint64(Endurance)*5+4096:4096;
    S.ProofReader={};S.ReceiptWriter={};S.WallWait.Empty();S.WallIngress.reset(S.Wall && !S.Spool?new WallIngressEntry[S.IngressCapacity]{}:nullptr);S.IngressCount=0;S.IngressProof={};
    S.Work = NativeFlag && FParse::Param(FCommandLine::Get(), TEXT("StrataM7SolverWork"));
    const bool Compact = FParse::Param(FCommandLine::Get(), TEXT("StrataM7CompactWork"));
    if(S.Wall && (!S.Work || !Compact))return Encode(Response(false,TEXT("wall_requires_compact_solver_work")));
    if (Compact && !S.Work) return Encode(Response(false, TEXT("compact_requires_native_work")));
    S.Journal.reset(Compact && !S.Spool ? new stratadrive::m7_native::SolverJournal<65536>(Endurance?Endurance:1024) : nullptr);
    if(Endurance) {S.WallReceipts.Reserve(Endurance);S.WallSettlements.Reserve(Endurance);}
    S.AwaitSettlement = false; S.TotalMotorWork = 0;
    S.Application = static_cast<uint32>(Application);
    S.NativeGate.reset(NativeFlag ? new stratadrive::m7_native::Admission(S.Application, Now(Episode),
      SampledActual ? stratadrive::m7_native::ClockPolicy::FunctionalSampledActual : stratadrive::m7_native::ClockPolicy::Functional) : nullptr);
    S.Effort = FM7WheelEffort(); S.LastEffort = FM7WheelEffort();
    S.ProtectionEffort = S.LastProtection = S.KeptSteerSleep = false;
    S.Locked = true; // Failure during conversion remains contained until close.
    S.Latched = S.Staged = S.Queued = S.InFlight = false;
    S.Receipt.Reset(); S.Pending.Reset();
    S.Denied.Reset();
    if (S.Run.IsEmpty()) S.Run = FGuid::NewGuid().ToString(EGuidFormats::DigitsWithHyphens);
    ++S.Session;
    S.BaseFrame = FCarlaEngine::GetFrameCounter();
    S.Steering.reset(new SteeringReceiver({SteeringFrameKind::Actual, -.3, .3}));
    S.Brake.reset(new BrakeReceiver({BrakeFrameKind::Actual, 0, 1500000}));
    S.Drive.reset(new DriveReceiver({DriveFrameKind::Actual, {-200, 300}, 100, 200}));
    if (!S.Steering->start_session(S.Session, LogicalOrigin) ||
        !S.Brake->start_session(S.Session, LogicalOrigin) ||
        !S.Drive->start_session(S.Session, LogicalOrigin) || !Movement->EnableZeroProbe(VehicleSubsteps)) {
      Latch(TEXT("nodrive_init")); return Encode(Response(false, S.Reason));
    }
    S.PhysicsGeneration = Movement->PhysicsGeneration();
    if (S.V1 && !Movement->ValidateV1()) {
      Latch(TEXT("model_geometry")); return Encode(Response(false, S.Reason));
    }
    if (RemoteWall && IsInGameThread()) {
      CollectGarbage(GARBAGE_COLLECTION_KEEPFLAGS, true);
      if (GEngine) GEngine->DelayGarbageCollection();
    }
    auto R = Response(true, S.V1 ? TEXT("bound_virtual_v1_diagnostic") : TEXT("bound_zero_only"));
    R->SetObjectField(TEXT("physics"), Physics());
    if (WalkerStop) R->SetStringField(TEXT("fixture_walker_stop_after"), Dec(WalkerStop));
    if (Crossing) {
      R->SetStringField(TEXT("fixture_walker_start"), Dec(WalkerStart));
      R->SetStringField(TEXT("fixture_walker_mm_per_s"), Dec(WalkerSpeed));
      R->SetStringField(TEXT("fixture_walker_actor"), Dec(WalkerId));
    }
    if (LeadSolver.IsValid()) R->SetObjectField(TEXT("fixture_lead_solver"), LeadSolver);
    if (LeadId) R->SetStringField(TEXT("fixture_lead_actor"), Dec(LeadId));
    R->SetBoolField(TEXT("protected_hold_history_valid"), S.LastProtection);
    R->SetBoolField(TEXT("compact_solver_work"), bool(S.Journal) || bool(S.Spool));
    if(RemoteWall)R->SetBoolField(TEXT("compact_wall_receipt"),S.CompactWallReceipt);
    R->SetNumberField(TEXT("endurance_frames"),Endurance);
    R->SetNumberField(TEXT("ingress_capacity"),S.IngressCapacity);
    R->SetStringField(TEXT("logical_begin_ns"), Dec(Now(Episode)));
    R->SetNumberField(TEXT("simulation_seconds"), Episode.GetElapsedGameTime());
    R->SetStringField(TEXT("application"), Dec(S.Application));
    return Encode(R);
  }
  uint64 Session;
  FString Run;
  if (!S.Locked || !Number(J, TEXT("session"), Session) || Session != S.Session ||
      !Text(J, TEXT("run"), Run) || Run != S.Run)
    return Encode(Response(false, TEXT("session")));
  if (Op == TEXT("wall_start")) {
    uint64 Initial,Limit;FString Path;
    if(!S.Wall || S.Signal || S.Receipt.IsValid() || !Number(J,TEXT("limit"),Limit) || Limit<1 ||
       (S.ProfilePath && Limit!=S.PathCapacity) ||
       (!S.Spool && (EnduranceFrames()?Limit!=EnduranceFrames():Limit>950)) || !Number(J,TEXT("initial"),Initial) ||
       !Text(J,TEXT("signal_path"),Path) || Initial>WallNow() || WallNow()-Initial>40000000)
      return Encode(Response(false,TEXT("wall_start_context")));
    const int Fd=open(TCHAR_TO_UTF8(*Path),O_RDWR|O_NOFOLLOW);
    struct stat Info{};
    if(Fd<0)return Encode(Response(false,TEXT("wall_signal_open")));
    const bool Remote=S.IndependentGrid && FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_CARLA_PLANT"))==TEXT("1");
    const bool Route=Remote && !FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M12_ROUTE")).IsEmpty();
    const bool Bounded=Remote && FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_BOUNDED_CLOCK"))==TEXT("1");
    const size_t MapSize=Bounded?sizeof(stratadrive::m7_native::ClockWallBridge):Route?sizeof(stratadrive::m7_native::RouteWallBridge):Remote?sizeof(stratadrive::m7_native::RemoteWallBridge):S.IndependentGrid?sizeof(stratadrive::m7_native::WallRuntimeBridge):sizeof(stratadrive::m7_native::WallBridge);
    if(fstat(Fd,&Info) || !S_ISREG(Info.st_mode) || Info.st_uid!=getuid() || Info.st_size!=static_cast<off_t>(MapSize)) {
      close(Fd);return Encode(Response(false,TEXT("wall_signal_file")));
    }
    void* M=mmap(nullptr,MapSize,PROT_READ|PROT_WRITE,MAP_SHARED,Fd,0);close(Fd);
    if(M==MAP_FAILED)return Encode(Response(false,TEXT("wall_signal_map")));
    S.Bridge=static_cast<stratadrive::m7_native::WallBridge*>(M);S.Signal=&S.Bridge->signal;
    if(S.IndependentGrid) {
      S.RuntimeBridge=static_cast<stratadrive::m7_native::WallRuntimeBridge*>(M);
      if(Bounded){S.ClockBridge=static_cast<stratadrive::m7_native::ClockWallBridge*>(M);S.SnapshotClock();}
      if(Route){S.RouteBridge=static_cast<stratadrive::m7_native::RouteWallBridge*>(M);S.PoseWriter={};}
      if(Remote)S.RemoteBridge=static_cast<stratadrive::m7_native::RemoteWallBridge*>(M);
      if(((Remote && !S.Valid(WallNow())) || (S.ClockBridge && S.ClockBridge->version!=1)) || S.RuntimeBridge->version!=2 || S.RuntimeBridge->bytes!=sizeof(*S.RuntimeBridge)){S.CloseSignal();return Encode(Response(false,TEXT("runtime_proof_abi")));}
      S.AppliedWriter={};S.BrakeReader={};
    }
    if(!stratadrive::m7_native::bridge_identity(*S.Bridge,S.Application,Initial,S.ActorId,Now(Episode),
       S.Session,S.PhysicsGeneration,TCHAR_TO_UTF8(*S.Run),StepNs())) {
      S.CloseSignal();return Encode(Response(false,TEXT("wall_signal_identity")));
    }
    S.WallLimit=Limit;S.NextDue=Initial+StepNs();S.RemotePhaseKnown=false;
    S.CloseAfterHold=S.RemoteBridge && S.IndependentGrid && StepNs()==10000000 &&
        FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M13_END_AT_HOLD"))==TEXT("1");
    S.OperatingCommandHandover=S.ClockBridge && StepNs()==10000000 &&
        FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M13_OPERATING"))==TEXT("1");
    const auto ActiveMode=FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M13_WALL_ACTIVE"));
    S.ActiveCommandHandover=ActiveMode==TEXT("classical") || ActiveMode==TEXT("learned");
    S.TerminalHoldFrames=0;
    S.ContainedCount=S.ContainedAt=S.ContainedProof=S.ContainedExpiry=S.ContainedTicket=0;
    S.FirstDuePump=S.FirstDueObserved=S.SelectedPump=S.AdmissionWall=S.StagedWall=0;
    S.MaxRpc=S.LastPump=S.MaxPumpGap=0;
    stratadrive::clock_bridge::Range InitialClock;
    if(Remote && !S.Bounds(Initial,InitialClock)){S.CloseSignal();return Encode(Response(false,TEXT("initial_clock_range")));}
    S.NativeGate.reset(new stratadrive::m7_native::Admission(S.Application,Remote?InitialClock.low:Initial,Remote?stratadrive::m7_native::ClockPolicy::RemoteMonotonic:stratadrive::m7_native::ClockPolicy::HostMonotonic,StepNs(),Remote?InitialClock.high-InitialClock.low:0));
    auto R=Response(true,TEXT("same_host_monotonic_new_init"));R->SetStringField(TEXT("wall_now_ns"),Dec(WallNow()));return Encode(R);
  }
  if(Op==TEXT("wall_gap")) {
    if(!S.Bridge || S.GapUntil)return Encode(Response(false,TEXT("wall_gap_context")));
    S.GapUntil=WallNow()+100000000;return Encode(Response(true,TEXT("withheld_physics_100ms_no_restamp")));
  }
  if(Op==TEXT("wall_ingress")) {
    uint64 Index;
    if(!S.Bridge || !Number(J,TEXT("index"),Index) || Index>=uint64(S.IngressCount))return Encode(Response(false,TEXT("wall_ingress_index")));
    WallIngressEntry Item;
    if(S.Spool && !StreamingTrace::Pod(S.Spool->Ingress,Index,Item))return Encode(Response(false,TEXT("stream_ingress_read")));
    const auto& Saved=S.Spool?Item:S.WallIngress[Index];
    auto Entry=Object();Entry->SetStringField(TEXT("at_ns"),Dec(Saved.At));Entry->SetStringField(TEXT("observed_ns"),Dec(Saved.Observed));
    Entry->SetStringField(TEXT("enable_ns"),Dec(Saved.Enable));Entry->SetBoolField(TEXT("accepted"),Saved.Accepted);
    const auto Hex=[](const stratadrive::m7_native::SharedPacket& P)->TSharedPtr<FJsonValue> {
      if(!P.size)return MakeShared<FJsonValueNull>();
      const TCHAR* Digits=TEXT("0123456789abcdef");FString Out;Out.Reserve(int(P.size)*2);
      for(uint64 I=0;I<P.size;++I){Out.AppendChar(Digits[P.bytes[I]>>4]);Out.AppendChar(Digits[P.bytes[I]&15]);}
      return MakeShared<FJsonValueString>(Out);
    };
    TArray<TSharedPtr<FJsonValue>> Actual;for(const auto& P:Saved.Actual)Actual.Add(Hex(P));
    Entry->SetArrayField(TEXT("actual"),Actual);Entry->SetField(TEXT("permission"),Hex(Saved.Permission));
    auto R=Response(true,TEXT("original_CAN_ingress"));R->SetObjectField(TEXT("ingress"),Entry);return Encode(R);
  }
  if(Op==TEXT("wall_gc_trace")) {
    if(!S.ProfileGc || !S.Bridge)return Encode(Response(false,TEXT("gc_profile_unavailable")));
    auto R=Response(true,TEXT("bounded_gc_profile"));auto Profile=Object();
    Profile->SetStringField(TEXT("errors"),Dec(S.Gc.errors));
    Profile->SetBoolField(TEXT("active"),S.Gc.active);
    Profile->SetNumberField(TEXT("parallel"),S.GcParallel);
    Profile->SetNumberField(TEXT("period_seconds"),S.GcPeriod);
    const auto Stamp=[](const stratadrive::m7_native::OwnerStamp& V)->Json {
      auto J=Object();J->SetStringField(TEXT("wall_ns"),Dec(V.wall));J->SetStringField(TEXT("cpu_ns"),Dec(V.cpu));
      J->SetStringField(TEXT("voluntary"),Dec(V.voluntary));J->SetStringField(TEXT("involuntary"),Dec(V.involuntary));
      J->SetStringField(TEXT("minor_faults"),Dec(V.minor_faults));J->SetStringField(TEXT("major_faults"),Dec(V.major_faults));
      J->SetStringField(TEXT("processor"),Dec(V.processor));J->SetStringField(TEXT("valid"),Dec(V.valid));return J;
    };
    TArray<TSharedPtr<FJsonValue>> Cycles;
    for(uint64 I=0;I<S.Gc.count;++I) {
      const auto& Value=S.Gc.cycles[I];auto Cycle=Object();
      Cycle->SetStringField(TEXT("completed_frame"),Dec(Value.completed_frame));
      Cycle->SetObjectField(TEXT("begin"),Stamp(Value.begin));Cycle->SetObjectField(TEXT("memory_trim"),Stamp(Value.memory_trim));
      Cycle->SetObjectField(TEXT("end"),Stamp(Value.end));
      Cycles.Add(MakeShared<FJsonValueObject>(Cycle));
    }
    Profile->SetArrayField(TEXT("cycles"),Cycles);
    auto Purge=Object();Purge->SetBoolField(TEXT("enabled"),S.PurgeSlice);
    Purge->SetStringField(TEXT("budget_ns"),Dec(stratadrive::m7_native::PurgeProfile::BudgetNs));
    Purge->SetStringField(TEXT("errors"),Dec(S.Purge.errors));
    TArray<TSharedPtr<FJsonValue>> Purges;
    for(uint64 I=0;I<S.Purge.count;++I) {
      const auto& V=S.Purge.cycles[I];auto Row=Object();
      Row->SetBoolField(TEXT("pending_at_collection_end"),V.pending_at_collection_end);
      Row->SetBoolField(TEXT("complete"),V.complete);
      Row->SetStringField(TEXT("first_frame"),Dec(V.first_frame));Row->SetStringField(TEXT("last_frame"),Dec(V.last_frame));
      Row->SetObjectField(TEXT("first"),Stamp(V.first));Row->SetObjectField(TEXT("last"),Stamp(V.last));
      auto Work=Object();Work->SetStringField(TEXT("count"),Dec(V.work.count));
      Work->SetStringField(TEXT("wall_ns"),Dec(V.work.wall));Work->SetStringField(TEXT("cpu_ns"),Dec(V.work.cpu));
      Work->SetStringField(TEXT("errors"),Dec(V.work.errors));
      Work->SetObjectField(TEXT("longest_begin"),Stamp(V.work.longest_begin));
      Work->SetObjectField(TEXT("longest_end"),Stamp(V.work.longest_end));
      Row->SetObjectField(TEXT("work"),Work);Purges.Add(MakeShared<FJsonValueObject>(Row));
    }
    Purge->SetArrayField(TEXT("cycles"),Purges);Profile->SetObjectField(TEXT("incremental_purge"),Purge);
    R->SetObjectField(TEXT("gc_profile"),Profile);return Encode(R);
  }
  if(Op==TEXT("wall_stream_finish")){
    if(!S.Spool || !S.Bridge || !__atomic_load_n(&S.Bridge->stop,__ATOMIC_ACQUIRE) || S.AwaitSettlement)
      return Encode(Response(false,TEXT("stream_finish_context")));
    bool DrainTerminalCamera=false;
    if(J->TryGetBoolField(TEXT("drain_terminal_camera"),DrainTerminalCamera) && DrainTerminalCamera) {
      if(!S.CloseAfterHold || S.TerminalHoldFrames!=100 || S.WallFrames!=S.WallLimit ||
         !FParse::Param(FCommandLine::Get(),TEXT("StrataM12CameraReadback")))
        return Encode(Response(false,TEXT("terminal_camera_drain_context")));
      // The final exposure can share the sealed physics frame. Submit and
      // retire its GPU readback while the remote sensor listeners are open.
      ENQUEUE_RENDER_COMMAND(StrataTerminalCameraDrain)([](FRHICommandListImmediate& Cmd) {
        Cmd.SubmitCommandsHint();
        Cmd.BlockUntilGPUIdle();
      });
      FlushRenderingCommands();
    }
    return Encode(Response(S.Spool->Finish(),TEXT("stream_drain")));
  }
  if(Op==TEXT("wall_trace")) {
    uint64 Index;
    if(!S.Bridge || !Number(J,TEXT("index"),Index) || Index>=S.WallFrames)return Encode(Response(false,TEXT("wall_trace_index")));
    const Json Receipt=S.Spool?StreamingTrace::ReadJson(S.Spool->Receipt,Index):S.WallReceipts[Index];
    if(!Receipt.IsValid())return Encode(Response(false,TEXT("stream_receipt_read")));
    if(Receipt->HasField(TEXT("rear_means_from_solver"))) {
      uint64 Frame=0,Ticket=0;
      StreamingTrace::Solver Saved;
      if(!S.Spool || !Number(Receipt,TEXT("frame"),Frame) || !Number(Receipt,TEXT("ticket"),Ticket) ||
         !StreamingTrace::Pod(S.Spool->Work,Index,Saved) || Saved.frame!=Frame || Saved.ticket!=Ticket ||
         Saved.trace.abi!=2 || (Saved.trace.sleeping ? Saved.trace.count!=0 : Saved.trace.count!=320))
        return Encode(Response(false,TEXT("stream_solver_identity")));
      TArray<TSharedPtr<FJsonValue>> Means;
      Means.Reserve(Saved.trace.count);
      for(unsigned I=0;I<Saved.trace.count;++I) {
        const auto& Step=Saved.trace.steps[I];
        Means.Add(MakeShared<FJsonValueNumber>((double(Step.after[2])+double(Step.after[3]))/2));
      }
      Receipt->GetObjectField(TEXT("solver_work"))->SetArrayField(TEXT("rear_mean_rad_s"),MoveTemp(Means));
      Receipt->RemoveField(TEXT("rear_means_from_solver"));
    }
    auto R=Response(true,TEXT("immutable_wall_receipt"));R->SetObjectField(TEXT("receipt"),Receipt);
    if(S.ProfilePath) {
      if(Index>=S.PathCount)return Encode(Response(false,TEXT("state_path_missing")));
      // Formatting occurs only when retained receipts are queried, after the
      // measured control interval. The live journal contains fixed-size POD.
      const auto& Saved=S.Paths[Index];auto Path=Object();
      const TCHAR* Names[]={TEXT("admitted"),TEXT("staged"),TEXT("before_tick"),TEXT("after_tick"),
        TEXT("acquired_begin"),TEXT("acquired_end"),TEXT("work_begin"),TEXT("work_end"),
        TEXT("publish_begin"),TEXT("publish_end"),TEXT("complete")};
      for(unsigned I=0;I<Saved.phases.size();++I) {
        auto Point=Object();Point->SetStringField(TEXT("wall_ns"),Dec(Saved.phases[I].wall));
        Point->SetStringField(TEXT("cpu_ns"),Dec(Saved.phases[I].cpu));Path->SetObjectField(Names[I],Point);
      }
      Path->SetStringField(TEXT("max_pump_gap_ns"),Dec(Saved.max_pump_gap));
      Path->SetStringField(TEXT("max_rpc_ns"),Dec(Saved.max_rpc));
      Path->SetStringField(TEXT("proof_observed_ns"),Dec(Saved.proof_observed));
      Path->SetStringField(TEXT("admission_attempts"),Dec(Saved.admission_attempts));
      const auto Stamp=[](const stratadrive::m7_native::OwnerStamp& V)->Json {
        auto J=Object();
        J->SetStringField(TEXT("wall_ns"),Dec(V.wall));J->SetStringField(TEXT("cpu_ns"),Dec(V.cpu));
        J->SetStringField(TEXT("voluntary"),Dec(V.voluntary));J->SetStringField(TEXT("involuntary"),Dec(V.involuntary));
        J->SetStringField(TEXT("minor_faults"),Dec(V.minor_faults));J->SetStringField(TEXT("major_faults"),Dec(V.major_faults));
        J->SetStringField(TEXT("processor"),Dec(V.processor));J->SetStringField(TEXT("valid"),Dec(V.valid));return J;
      };
      auto Scheduling=Object();for(unsigned I=0;I<Saved.scheduling.size();++I)
        Scheduling->SetObjectField(Names[I],Stamp(Saved.scheduling[I]));
      Path->SetObjectField(TEXT("scheduling"),Scheduling);
      if(S.InterFrames) {
        const TCHAR* PhaseNames[]={TEXT("snapshot_done"),TEXT("sensors_done"),TEXT("carla_post_tick_done"),
          TEXT("engine_end_frame"),TEXT("engine_begin_frame"),TEXT("carla_pre_tick"),TEXT("next_pump")};
        auto InterFrame=Object();
        for(unsigned I=0;I<S.InterFrames[Index].size();++I) {
          const auto& Phase=S.InterFrames[Index][I];
          if(Phase.valid)InterFrame->SetObjectField(PhaseNames[I],Stamp(Phase));
        }
        Path->SetObjectField(TEXT("interframe"),InterFrame);
      }
      const auto Aggregate=[&](const stratadrive::m7_native::WaitAggregate& V)->Json {
        auto J=Object();J->SetStringField(TEXT("count"),Dec(V.count));J->SetStringField(TEXT("wall_ns"),Dec(V.wall));
        J->SetStringField(TEXT("cpu_ns"),Dec(V.cpu));J->SetStringField(TEXT("voluntary"),Dec(V.voluntary));
        J->SetStringField(TEXT("involuntary"),Dec(V.involuntary));J->SetStringField(TEXT("minor_faults"),Dec(V.minor_faults));
        J->SetStringField(TEXT("major_faults"),Dec(V.major_faults));J->SetStringField(TEXT("errors"),Dec(V.errors));
        J->SetObjectField(TEXT("longest_begin"),Stamp(V.longest_begin));J->SetObjectField(TEXT("longest_end"),Stamp(V.longest_end));return J;
      };
      auto Wait=Object();auto Reasons=Object();
      const TCHAR* ReasonNames[]={TEXT("unavailable"),TEXT("proof_unreadable"),TEXT("settlement"),TEXT("stopped"),
        TEXT("invalid"),TEXT("not_due"),TEXT("gap"),TEXT("protection"),TEXT("ineligible"),TEXT("staging"),TEXT("ready")};
      for(unsigned I=0;I<Saved.wait.reasons.size();++I)Reasons->SetStringField(ReasonNames[I],Dec(Saved.wait.reasons[I]));
      Wait->SetObjectField(TEXT("reasons"),Reasons);Wait->SetObjectField(TEXT("active"),Aggregate(Saved.wait.active));
      Wait->SetObjectField(TEXT("idle"),Aggregate(Saved.wait.idle));Wait->SetObjectField(TEXT("outside"),Aggregate(Saved.wait.outside));
      Wait->SetStringField(TEXT("requested_sleep_ns"),Dec(Saved.wait.requested_sleep_ns));
      Wait->SetStringField(TEXT("reason_truncated"),Dec(Saved.wait.reason_truncated));
      Wait->SetStringField(TEXT("last_ineligible"),UTF8_TO_TCHAR(Saved.wait.last_ineligible.data()));
      Path->SetObjectField(TEXT("owner_wait"),Wait);
      // Diagnostic data is a sibling of the immutable original receipt. Never
      // mutate the cached object already exported to the scene consumer.
      R->SetObjectField(TEXT("state_path"),Path);
    }
    if(S.RuntimeBridge) {
      uint64 Frame;
      if(!Number(Receipt,TEXT("frame"),Frame))return Encode(Response(false,TEXT("wall_frame_identity")));
      const uint64 Durable=__atomic_load_n(&S.RuntimeBridge->durable_frame,__ATOMIC_ACQUIRE);
      R->SetBoolField(TEXT("storage_committed"),Durable && Frame<=Durable);
    }
    if(S.Spool) {
      const auto Ack=StreamingTrace::ReadJson(S.Spool->Settlement,Index);
      if(!Ack.IsValid())return Encode(Response(false,TEXT("stream_settlement_read")));
      R->SetObjectField(TEXT("settlement"),Ack);return Encode(R);
    }
    if(Index<uint64(S.WallSettlements.Num()))R->SetObjectField(TEXT("settlement"),S.WallSettlements[Index]);return Encode(R);
  }
  if (Op == TEXT("receipt")) {
    auto R = Response(true, TEXT("query_only"));
    if (S.Receipt.IsValid()) R->SetObjectField(TEXT("receipt"), S.Receipt);
    return Encode(R);
  }
  if (Op == TEXT("solver_trace")) {
    uint64 Ticket;
    if ((!S.Journal && !S.Spool) || !Number(J, TEXT("ticket"), Ticket)) return Encode(Response(false, TEXT("trace_ticket")));
    StreamingTrace::Solver Stored;
    const auto* Entry=S.Spool?(Ticket>=S.Spool->FirstTicket &&
        StreamingTrace::Pod(S.Spool->Work,Ticket-S.Spool->FirstTicket,Stored) && Stored.ticket==Ticket?&Stored:nullptr):S.Journal->find(Ticket);
    if (!Entry) return Encode(Response(false, TEXT("trace_missing")));
    Json Trace;
    FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(UM7NoDriveMovement::SolverTraceSteps(Entry->trace)), Trace);
    auto R = Response(true, TEXT("immutable_raw_solver_trace"));
    R->SetObjectField(TEXT("trace"), Trace);
    R->SetStringField(TEXT("ticket"), Dec(Entry->ticket));
    R->SetStringField(TEXT("trace_frame"), Dec(Entry->frame));
    R->SetStringField(TEXT("physics_generation"), Dec(S.PhysicsGeneration));
    return Encode(R);
  }
  if (Op == TEXT("geometry")) {
    if (!S.Movement.IsValid() || !S.Movement->HasNoDrive() ||
        S.Movement->PhysicsGeneration() != S.PhysicsGeneration)
      return Encode(Response(false, TEXT("geometry_generation")));
    Json Geometry;
    if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(
          S.Movement->DescribeGeometry()), Geometry) || !Geometry.IsValid())
      return Encode(Response(false, TEXT("geometry_unavailable")));
    auto R = Response(true, TEXT("read_only_rest_geometry"));
    R->SetNumberField(TEXT("simulation_seconds"), Episode.GetElapsedGameTime());
    R->SetObjectField(TEXT("geometry"), Geometry);
    return Encode(R);
  }
  if (Op == TEXT("pause")) {
    Latch(TEXT("paused_requires_close_and_new_init"));
    return Encode(Response(true, S.Reason));
  }
  if (Op == TEXT("reset")) {
    Latch(TEXT("reset_requires_close_and_new_init"));
    if (!S.Movement.IsValid()) return Encode(Response(false, TEXT("actor_missing")));
    S.Movement->ResetZeroProbe();
    auto R = Response(S.Movement->HasNoDrive(), S.Reason);
    R->SetObjectField(TEXT("physics"), Physics());
    return Encode(R);
  }
  if (Op == TEXT("close")) {
    Latch(TEXT("closed"));
    auto* Actor = Episode.FindCarlaActor(S.ActorId);
    if (Actor) {
      Actor->SetActorState(carla::rpc::ActorState::PendingKill);
      if (!Episode.DestroyActor(S.ActorId)) return Encode(Response(false, TEXT("destroy_failed")));
    }
    S.Actor.Reset(); S.Movement.Reset(); S.FixtureLead = {}; S.Locked = false;S.CloseSignal();
    StopInterFrameProfile();
    auto R = Response(true, TEXT("closed_actor_destroyed"));
    R->SetBoolField(TEXT("registry_actor_present"), Episode.FindCarlaActor(S.ActorId) != nullptr);
    return Encode(R);
  }
  if(Op==TEXT("structured_json_check")) {
    if(!S.StructuredState || !S.Locked || S.Bridge || S.InFlight || S.Staged || S.WallFrames || !S.Movement.IsValid())
      return Encode(Response(false,TEXT("structured_check_before_native_start_only")));
    return Encode(StructuredSelfCheck());
  }
  if (S.Latched) return Encode(Response(false, S.Reason));
  if (!Settings(Episode) || !S.Actor.IsValid() || !S.Movement.IsValid() ||
      !S.Movement->InputsAreZero() || S.Movement->PhysicsGeneration() != S.PhysicsGeneration) {
    Latch(TEXT("plant_changed")); return Encode(Response(false, S.Reason));
  }
  if(S.Bridge && !S.Pumping && (Op==TEXT("settle_work") || Op==TEXT("stage_native") || Op==TEXT("advance")))
    return Encode(Response(false,TEXT("wall_single_tick_owner")));
  if (Op == TEXT("settle_work")) {
    uint64 Ticket, Frame, End;
    double Total = 0, Balance = 0;
    FString Basis;
    if (!S.Work || !S.AwaitSettlement || !S.Receipt.IsValid() ||
        !Number(J,TEXT("ticket"),Ticket) || Ticket != S.Ticket ||
        !Number(J,TEXT("frame"),Frame) || Frame != S.Frame ||
        !Number(J,TEXT("end_ns"),End) || End != Now(Episode) ||
        !Text(J,TEXT("basis"),Basis) || Basis != TEXT("OBSERVED_SOLVER_WORK_SINGLE_EV") ||
        !J->TryGetNumberField(TEXT("total_mechanical_j"),Total) || !FMath::IsFinite(Total) ||
        !J->TryGetNumberField(TEXT("balance_j"),Balance) || !FMath::IsFinite(Balance) ||
        FMath::Abs(Total-S.TotalMotorWork) > 256*2.220446049250313e-16*(1+FMath::Abs(Total)+double(S.Ticket)) ||
        FMath::Abs(Balance) > .00072) {
      Latch(TEXT("ev_settlement_rejected")); return Encode(Response(false,S.Reason));
    }
    S.AwaitSettlement = false;
    auto R = Response(true,TEXT("ev_settlement_accepted"));
    R->SetStringField(TEXT("ticket"),Dec(S.Ticket));
    R->SetNumberField(TEXT("total_mechanical_j"),S.TotalMotorWork);
    return Encode(R);
  }
  if (Op == TEXT("reinitialize")) {
    uint64 Application, Barrier;
    const uint64 Current = Now(Episode);
    if (!S.Native || !S.NativeGate || !S.Work || S.Wall || S.SampledActual ||
        S.AwaitSettlement || S.Staged || S.Queued || S.InFlight ||
        !Number(J,TEXT("application"),Application) || Application > MAX_uint32 || Application <= S.Application ||
        !Number(J,TEXT("barrier_ns"),Barrier) || Current <= Barrier ||
        Current-Barrier < StepNs()-999 || Current-Barrier > StepNs()+999 ||
        !S.NativeGate->reinitialize(static_cast<uint32>(Application),Barrier))
      return Encode(Response(false,TEXT("reinit_protected_settled_barrier")));
    // Keep this actor, physics generation, ticket and cumulative solver work.
    // The next stage still requires the real eight-role new INIT/lease proof.
    S.Application = static_cast<uint32>(Application);
    auto R = Response(true,TEXT("higher_application_requires_new_init"));
    R->SetStringField(TEXT("application"),Dec(S.Application));
    R->SetStringField(TEXT("barrier_ns"),Dec(Barrier));
    return Encode(R);
  }
  if (Op == TEXT("stage_host_protection") || (S.HostProtection && Op == TEXT("advance"))) {
    const auto ProtectionKey=FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M12_PROTECT_KEY"));
    FString PresentedProtection;
    if(ProtectionKey.Len()!=64 || !Text(J,TEXT("protect_key"),PresentedProtection) ||
       PresentedProtection!=ProtectionKey)
      return Encode(Response(false,TEXT("host_protection_authority")));
  }
  if (Op == TEXT("stage_host_protection")) {
    uint64 Frame,Source,Application,PreviousSource,PreviousExpiry;
    double Angle=0,Pressure=0;
    const auto Begin=Now(Episode);
    if(!S.Native || !S.Work || S.Wall || S.SampledActual || S.AwaitSettlement || S.InFlight ||
       S.Staged || S.Queued || !S.Receipt.IsValid() || S.NextTicket==MAX_uint64 ||
       !Number(J,TEXT("frame"),Frame) || Frame!=FCarlaEngine::GetFrameCounter()+1 ||
       !Number(J,TEXT("application"),Application) || Application!=S.Application ||
       !Number(J,TEXT("sample_ns"),Source) || Source>Begin || Begin-Source>=1000000 ||
       !Number(J,TEXT("retired_source_ns"),PreviousSource) ||
       !Number(J,TEXT("retired_expiry_ns"),PreviousExpiry) ||
       !J->TryGetNumberField(TEXT("angle_rad"),Angle) || !FMath::IsFinite(Angle) ||
       !J->TryGetNumberField(TEXT("pressure_pa"),Pressure) || !FMath::IsFinite(Pressure))
      return Encode(Response(false,TEXT("host_protection_scope")));
    if (!S.HostProtection) {
      const Json *Prior=nullptr,*Native=nullptr,*Admitted=nullptr;
      uint64 Observed=0,Expiry=0;
      bool Normal=false;
      if(!S.NativeGate || !S.Receipt->TryGetObjectField(TEXT("original_actual"),Prior) ||
         !(*Prior)->TryGetObjectField(TEXT("native"),Native) ||
         !(*Prior)->TryGetObjectField(TEXT("admitted_actual"),Admitted) ||
         !(*Admitted)->TryGetBoolField(TEXT("normal"),Normal) || !Normal ||
         !Number(*Native,TEXT("observed_ns"),Observed) || Observed!=PreviousSource ||
         !Number(*Admitted,TEXT("exclusive_expiry_ns"),Expiry) || Expiry!=PreviousExpiry)
        return Encode(Response(false,TEXT("host_protection_requires_original_normal_receipt")));
      S.HostProtection=true;
      S.RetiredSource=Observed;S.RetiredExpiry=Expiry;
      S.NativeGate.reset();
    }
    if(PreviousSource!=S.RetiredSource || PreviousExpiry!=S.RetiredExpiry)
      return Encode(Response(false,TEXT("host_protection_retired_scope")));
    FM7WheelEffort Effort;
    if(!S.Movement->PrepareV1(Angle,0,Pressure,Effort)) {
      Latch(TEXT("host_protection_effort"));return Encode(Response(false,S.Reason));
    }
    S.Frame=Frame;S.Begin=Begin;S.SimBegin=Episode.GetElapsedGameTime();
    S.Ticket=++S.NextTicket;S.Effort=Effort;S.DiagnosticLoad=false;
    S.ProtectionEffort=Pressure>=1000000;
    S.Pending=Object();
    auto Applied=Object();
    Applied->SetBoolField(TEXT("empty_init"),false);
    Applied->SetBoolField(TEXT("normal"),false);
    Applied->SetBoolField(TEXT("protection"),true);
    Applied->SetNumberField(TEXT("angle_rad"),Angle);
    Applied->SetNumberField(TEXT("pressure_pa"),Pressure);
    Applied->SetNumberField(TEXT("torque_nm"),0);
    Applied->SetStringField(TEXT("oldest_actuator_ns"),Dec(Source));
    Applied->SetStringField(TEXT("retired_source_ns"),Dec(S.RetiredSource));
    Applied->SetStringField(TEXT("retired_expiry_ns"),Dec(S.RetiredExpiry));
    S.Pending->SetObjectField(TEXT("admitted_actual"),Applied);
    S.Staged=true;
    auto R=Response(true,TEXT("staged_local_protection_not_applied"));
    R->SetStringField(TEXT("ticket"),Dec(S.Ticket));return Encode(R);
  }
  if (Op == TEXT("stage_native")) {
    uint64 Frame;
    if (!S.Native || !S.NativeGate) return Encode(Response(false, TEXT("native_profile_required")));
    if (S.AwaitSettlement) { Latch(TEXT("ev_settlement_required")); return Encode(Response(false,S.Reason)); }
    if (S.Staged || S.Queued || S.InFlight) return Encode(Response(false, TEXT("pending")));
    bool Load = false;
    if (J->HasField(TEXT("diagnostic_load")) &&
        (!J->TryGetBoolField(TEXT("diagnostic_load"), Load) || !S.Work || S.Wall ||
         !FParse::Param(FCommandLine::Get(), TEXT("StrataM9ExternalLoad")))) {
      Latch(TEXT("diagnostic_load_profile")); return Encode(Response(false, S.Reason));
    }
    const Json* Proof = nullptr;
    stratadrive::m7_native::Input Parsed;
    const auto& Native=SharedNormal?*SharedNormal:Parsed;
    stratadrive::m7_native::Output Actual;
    if (!Number(J, TEXT("frame"), Frame) || Frame != FCarlaEngine::GetFrameCounter()+1 ||
        S.NextTicket == MAX_uint64 ||
        (SharedNormal ? (Input || !S.RemoteBridge || !S.Pumping || !SharedNormal->normal)
                      : (!J->TryGetObjectField(TEXT("native"), Proof) || !ReadNative(*Proof, Parsed)))) {
      Latch(TEXT("native_envelope")); return Encode(Response(false, S.Reason));
    }
    const uint64 Begin = Now(Episode);
    if(!S.Pumping)S.SnapshotClock();
    const uint64 WallAt=S.Wall?WallNow():Begin;
    if(S.RemoteBridge && !S.Valid(WallAt,StepNs()+stratadrive::m7_native::wall_preview_reserve(S.StructuredState,S.PurgeSlice,S.RecoveryPreview))){
      if(S.Pumping && Native.normal)S.RecordCheck("stage",Native.observed,WallAt,"remote_clock_expired");
      return Encode(Response(false,TEXT("remote_clock_expired")));
    }
    if(S.RemoteBridge && S.Pumping)S.AdmissionWall=WallAt;
    const uint64 AdmissionNow=S.RemoteBridge?S.ReceiverNow(WallAt,Native.observed,StepNs()+stratadrive::m7_native::wall_preview_reserve(S.StructuredState,S.PurgeSlice,S.RecoveryPreview)):WallAt;
    if(S.Wall && (!S.Signal || (stratadrive::m7_native::wall_fault(S.Signal) && !Native.protection_since))) {
      if(S.Pumping && Native.normal)S.RecordCheck("stage",Native.observed,WallAt,"wall_normal_closed");
      return Encode(Response(false,TEXT("wall_normal_closed")));
    }
    if(S.Pumping) {
      std::string Why;
      const bool eligible=S.NativeGate->eligible(Native,AdmissionNow,Actual,&Why,stratadrive::m7_native::wall_preview_reserve(S.StructuredState,S.PurgeSlice,S.RecoveryPreview));
      if(Native.normal)S.RecordCheck("stage",Native.observed,WallAt,eligible?"":Why.c_str());
      if(!eligible){S.WallWait=UTF8_TO_TCHAR(Why.c_str());return Encode(Response(false,S.WallWait));}
    }
    if (!S.NativeGate->accept(Native, AdmissionNow, Actual)) {
      Latch(UTF8_TO_TCHAR(S.NativeGate->error().c_str())); return Encode(Response(false, S.Reason));
    }
    FM7WheelEffort Effort;
    if (!Actual.empty && !S.Movement->PrepareV1(Actual.angle, Actual.torque, Actual.pressure, Effort)) {
      Latch(TEXT("native_model_range_or_geometry")); return Encode(Response(false, S.Reason));
    }
    S.WallProof=Native.observed;S.WallExpiry=Actual.empty?AdmissionNow+StepNs()+4000001:std::min<uint64>(Actual.exclusive_expiry,Actual.oldest_actuator+Age+1);
    if(S.RemoteBridge) {
      S.OriginalExpiry=S.WallExpiry;
      S.StageClockCount=S.ClockCount;
      S.WallProof=S.FirstHost(Native.observed);
      S.WallExpiry=S.Deadline(S.WallExpiry,WallAt,true);
      if(!Actual.empty) {
        Actual.oldest_actuator=S.FirstHost(Actual.oldest_actuator);
        Actual.oldest_dependency=S.FirstHost(Actual.oldest_dependency);
        Actual.exclusive_expiry=S.Deadline(Actual.exclusive_expiry,WallAt);
      }
    }
    S.WallProtection=Actual.protection;
    S.Frame = Frame; S.Begin = Begin; S.SimBegin = Episode.GetElapsedGameTime();
    S.Ticket = ++S.NextTicket; S.Effort = Effort; S.DiagnosticLoad = Load;
    S.ProtectionEffort = Actual.protection && Actual.torque == 0 && Actual.pressure >= 1000000;
    S.Pending = Object();
    if(Proof)S.Pending->SetObjectField(TEXT("native"), *Proof);
    auto Applied = Object();
    Applied->SetBoolField(TEXT("empty_init"), Actual.empty);
    Applied->SetBoolField(TEXT("normal"), Actual.normal);
    Applied->SetBoolField(TEXT("protection"), Actual.protection);
    Applied->SetBoolField(TEXT("normal_stop"), Actual.normal_stop);
    Applied->SetNumberField(TEXT("angle_rad"), Actual.angle);
    Applied->SetNumberField(TEXT("torque_nm"), Actual.torque);
    Applied->SetNumberField(TEXT("pressure_pa"), Actual.pressure);
    Applied->SetStringField(TEXT("oldest_actuator_ns"), Dec(Actual.oldest_actuator));
    Applied->SetStringField(TEXT("oldest_dependency_ns"), Dec(Actual.oldest_dependency));
    Applied->SetStringField(TEXT("exclusive_expiry_ns"), Dec(Actual.exclusive_expiry));
    Applied->SetStringField(TEXT("command_checked_through_ns"),Dec(S.SampledActual ? AdmissionNow : AdmissionNow+StepNs()));
    S.Pending->SetObjectField(TEXT("admitted_actual"), Applied);
    S.Staged = true;
    if(!Input && S.RemoteBridge && S.Pumping)return {}; // Internal caller observes S.Staged.
    auto R = Response(true, TEXT("staged_native_not_applied"));
    R->SetStringField(TEXT("ticket"), Dec(S.Ticket)); return Encode(R);
  }
  if (Op == TEXT("stage")) {
    if (S.Native) { Latch(TEXT("native_actual_only")); return Encode(Response(false, S.Reason)); }
    uint64 Frame;
    if (S.Staged || S.Queued || S.InFlight) return Encode(Response(false, TEXT("pending")));
    if (S.NextTicket == MAX_uint64) {
      Latch(TEXT("ticket_exhausted")); return Encode(Response(false, S.Reason));
    }
    if (!Number(J, TEXT("frame"), Frame) || Frame != FCarlaEngine::GetFrameCounter() + 1)
      return Encode(Response(false, TEXT("frame")));
    SteeringFrame Steering; BrakeFrame Brake; DriveFrame Drive;
    uint64 O[3];
    const uint64 Begin = Now(Episode);
    if (!ReadFrame(J, TEXT("steering"), Steering, Begin, O[0]) ||
        !ReadFrame(J, TEXT("brake"), Brake, Begin, O[1]) ||
        !ReadFrame(J, TEXT("drive"), Drive, Begin, O[2]) ||
        FMath::Max3(O[0], O[1], O[2]) - FMath::Min3(O[0], O[1], O[2]) > Skew)
      return Encode(Response(false, TEXT("envelope_or_coverage")));
    // Validate a candidate atomically; a rejected bundle cannot poison RX cursors.
    auto SR = *S.Steering; auto BR = *S.Brake; auto DR = *S.Drive;
    const auto A = SR.receive(Steering, Begin);
    const auto B = BR.receive(Brake, Begin);
    const auto C = DR.receive(Drive, Begin);
    const auto Accepted = ActuatorReceiveDecision::Accepted;
    auto SM = SR.current_sample(Begin); auto BM = BR.current_sample(Begin); auto DM = DR.current_sample(Begin);
    if (A.decision != Accepted || B.decision != Accepted || C.decision != Accepted ||
        !SM || !BM || !DM) return Encode(Response(false, TEXT("actual_receiver")));
    const uint64 Sources[3] = {SM->source_time_ns, BM->source_time_ns, DM->source_time_ns};
    for (unsigned I = 0; I != 3; ++I)
      if (Sources[I] < O[I] || Sources[I] > Begin || Begin + StepNs() - Sources[I] > Age)
        return Encode(Response(false, TEXT("source_coverage")));
    if (FMath::Max3(Sources[0], Sources[1], Sources[2]) -
        FMath::Min3(Sources[0], Sources[1], Sources[2]) > Skew)
      return Encode(Response(false, TEXT("source_skew")));
    FM7WheelEffort Effort;
    if (!S.V1 && (*SM->angle_rad != 0 || *BM->pressure_pa != 0 || *DM->torque_nm != 0))
      return Encode(Response(false, TEXT("calibration_unavailable_zero_only")));
    if (S.V1 && !S.Movement->PrepareV1(*SM->angle_rad, *DM->torque_nm, *BM->pressure_pa, Effort))
      return Encode(Response(false, TEXT("model_range_or_geometry")));
    // The immutable configs match; update only validated receiver state via copy construction.
    S.Steering.reset(new SteeringReceiver(SR));
    S.Brake.reset(new BrakeReceiver(BR));
    S.Drive.reset(new DriveReceiver(DR));
    S.Frame = Frame; S.Begin = Begin; S.SimBegin = Episode.GetElapsedGameTime();
    S.Ticket = ++S.NextTicket;
    S.Effort = Effort;
    S.Pending = Object();
    for (const TCHAR* Role : {TEXT("steering"), TEXT("brake"), TEXT("drive")})
      S.Pending->SetObjectField(Role, J->GetObjectField(Role));
    S.Staged = true;
    auto R = Response(true, TEXT("staged_not_applied"));
    R->SetStringField(TEXT("ticket"), Dec(S.Ticket));
    return Encode(R);
  }
  if (Op == TEXT("advance")) {
    uint64 Ticket;
    if (!S.Staged || S.Queued || S.InFlight || !Number(J, TEXT("ticket"), Ticket) || Ticket != S.Ticket)
      return Encode(Response(false, TEXT("ticket")));
    S.Queued = true;
    Tick = true;
    return Encode(Response(true, TEXT("queued_not_receipt")));
  }
  return Encode(Response(false, TEXT("operation")));
}

std::string Request(UCarlaEpisode& Episode, const std::string& Input, bool& Tick) {
  return RequestImpl(Episode,&Input,Json(),Tick);
}

void RpcWindow(bool Begin) {
  if(!S.Bridge)return;
  const uint64 Now=WallNow();
  if(Begin)S.RpcBegin=Now;
  else if(S.RpcBegin && Now>=S.RpcBegin) {
    S.MaxRpc=FMath::Max(S.MaxRpc,Now-S.RpcBegin);
    if(S.ProfilePath)S.ActivePath.max_rpc=FMath::Max<uint64>(S.ActivePath.max_rpc,Now-S.RpcBegin);
  }
}
static bool PumpWaiting(stratadrive::m7_native::PumpReason Why,const char* Detail=nullptr) {
  if(S.ProfilePath && S.Bridge)S.ActivePath.wait.reason(Why,Detail);
  return false;
}
// Terminal local authority. The native Plant owns the response model and UE
// owns the only physical writer. A lost network can never rearm this scope.
static bool StageWallBrake(UCarlaEpisode& Episode) {
  using namespace stratadrive::m7_native;
  __atomic_store_n(&S.Bridge->server_trip,1ULL,__ATOMIC_RELEASE);
  const uint64 At=WallNow();
  if(At<S.NextDue)return PumpWaiting(PumpReason::NotDue);
  WallBrakeSample Sample;
  if(!S.BrakeReader.read(S.RemoteBridge->brake,Sample) || !Sample.selected ||
     Sample.application!=S.Application || Sample.source<Sample.selected || Sample.source>At ||
     At-Sample.source>4000000)return PumpWaiting(PumpReason::Protection);
  FM7WheelEffort Effort;
  if(S.NextTicket==MAX_uint64 || !S.Movement.IsValid() ||
     !S.Movement->PrepareV1(Sample.angle,0,Sample.pressure,Effort)) {
    Latch(TEXT("local_brake_geometry"));return PumpWaiting(PumpReason::Invalid);
  }
  S.HostProtection=true;S.WallProtection=true;S.WallProof=Sample.source;
  S.WallExpiry=Sample.source+30000001;S.AppliedProof={};
  S.AppliedProof.observed=Sample.source;S.AppliedProof.protection_since=Sample.selected;
  S.AppliedProof.coils=Sample.coils;S.AppliedProof.coil_source=Sample.coil_source;
  S.Frame=FCarlaEngine::GetFrameCounter()+1;S.Begin=Now(Episode);S.SimBegin=Episode.GetElapsedGameTime();
  S.Ticket=++S.NextTicket;S.Effort=Effort;S.DiagnosticLoad=false;
  S.ProtectionEffort=Sample.pressure>=1000000;
  S.Pending=Object();
  auto A=Object();A->SetBoolField(TEXT("normal"),false);A->SetBoolField(TEXT("empty_init"),false);
  A->SetBoolField(TEXT("normal_stop"),false);A->SetBoolField(TEXT("protection"),true);
  A->SetNumberField(TEXT("torque_nm"),0);A->SetNumberField(TEXT("angle_rad"),Sample.angle);
  A->SetNumberField(TEXT("pressure_pa"),Sample.pressure);A->SetStringField(TEXT("oldest_actuator_ns"),Dec(Sample.source));
  A->SetStringField(TEXT("oldest_dependency_ns"),Dec(Sample.source));A->SetStringField(TEXT("exclusive_expiry_ns"),Dec(S.WallExpiry));
  S.Pending->SetObjectField(TEXT("admitted_actual"),A);
  S.Pending->SetStringField(TEXT("host_protection_selected_ns"),Dec(Sample.selected));
  S.Staged=S.Queued=true;return true;
}
static bool PumpWallReady(UCarlaEpisode& Episode) {
  using namespace stratadrive::m7_native;
  if(S.Bridge){const uint64 Now=WallNow();if(S.LastPump) {
    S.MaxPumpGap=FMath::Max(S.MaxPumpGap,Now-S.LastPump);
    if(S.ProfilePath)S.ActivePath.max_pump_gap=FMath::Max<uint64>(S.ActivePath.max_pump_gap,Now-S.LastPump);
  }S.LastPump=Now;}
  if(!S.Bridge || S.Latched || !S.Locked || S.InFlight || S.Staged || S.Queued)return PumpWaiting(PumpReason::Unavailable);
  S.SnapshotClock();
  SharedProof Shared;if(!S.ProofReader.read(S.Bridge->proof,Shared))return PumpWaiting(PumpReason::ProofUnreadable);
  if(S.RemoteBridge && !S.FirstDuePump && S.LastPump>=S.NextDue) {
    S.FirstDuePump=S.LastPump;
    S.FirstDueObserved=Shared.observed;
  }
  if(S.AwaitSettlement) {
    if(Shared.energy_end!=static_cast<uint64>(std::llround(Episode.GetElapsedGameTime()*1e9)))return PumpWaiting(PumpReason::Settlement);
    if(!FMath::IsFinite(Shared.total_mechanical) || !FMath::IsFinite(Shared.balance) ||
       FMath::Abs(Shared.total_mechanical-S.TotalMotorWork)>256*2.220446049250313e-16*(1+FMath::Abs(Shared.total_mechanical)+double(S.Ticket)) ||
       FMath::Abs(Shared.balance)>.00072) {Latch(TEXT("shared_ev_settlement_rejected"));return PumpWaiting(PumpReason::Invalid);}
    auto Ack=Object();Ack->SetStringField(TEXT("end_ns"),Dec(Shared.energy_end));Ack->SetStringField(TEXT("observed_ns"),Dec(Shared.observed));
    Ack->SetNumberField(TEXT("total_mechanical_j"),Shared.total_mechanical);Ack->SetNumberField(TEXT("balance_j"),Shared.balance);
    Ack->SetNumberField(TEXT("soc"),Shared.soc);Ack->SetNumberField(TEXT("chemical_j"),Shared.chemical);Ack->SetNumberField(TEXT("motor_loss_j"),Shared.motor_loss);
    Ack->SetNumberField(TEXT("auxiliary_j"),Shared.auxiliary);Ack->SetNumberField(TEXT("ohmic_j"),Shared.ohmic);
    Ack->SetNumberField(TEXT("capacitor_delta_j"),Shared.capacitor);Ack->SetNumberField(TEXT("circuit_loss_j"),Shared.circuit);
    if(S.Spool){const auto Data=Encode(Ack);if(!S.Spool->Settlement.append(Data.data(),Data.size())){Latch(TEXT("wall_settlement_stream_full"));return false;}}
    else S.WallSettlements.Add(Ack);
    S.AwaitSettlement=false;
  }
  if(__atomic_load_n(&S.Bridge->stop,__ATOMIC_ACQUIRE) || S.WallFrames>=S.WallLimit)return PumpWaiting(PumpReason::Stopped);
  if(S.RemoteBridge && (wall_fault(S.Signal) || __atomic_load_n(&S.Bridge->server_trip,__ATOMIC_ACQUIRE)))return StageWallBrake(Episode);
  Input Native;Output Actual;std::string Why;
  if(!restore(Shared,Native) || (S.RemoteBridge && !restore_remote_stop(Native))){Latch(TEXT("shared_proof_format"));return PumpWaiting(PumpReason::Invalid);}
  if(S.NativeGate->started()) {
    // Ingress is not conditional on a physics release, authority preview or
    // GapUntil. Counter/timeout validation must observe real delivered traffic.
    bool Changed=false;
    for(unsigned I=0;I<3;++I)Changed=Changed || !same(Native.actual[I],S.IngressProof.actual[I]);
    Changed=Changed || bool(Native.permission)!=bool(S.IngressProof.permission) ||
      (Native.permission && !same(Native.permission,S.IngressProof.permission));
    if(Changed) {
      if(!S.Spool && S.IngressCount>=S.IngressCapacity){Latch(TEXT("wall_ingress_full"));return PumpWaiting(PumpReason::Invalid);}
      const uint64 Received=WallNow();
      if(S.RemoteBridge && !S.Valid(Received,0)){
        if(Native.normal)S.RecordCheck("ingress",Native.observed,Received,"remote_clock_expired");
        return PumpWaiting(PumpReason::Ineligible,"remote_clock_expired");
      }
      const bool Accepted=S.NativeGate->ingest(Native,S.RemoteBridge?S.ReceiverNow(Received,Native.observed,0):Received);
      if(Native.normal)S.RecordCheck("ingress",Native.observed,Received,Accepted?"":S.NativeGate->error().c_str());
      // Preallocated POD journal: no JSON/hex work on the receive deadline.
      WallIngressEntry Row;auto& Entry=S.Spool?Row:S.WallIngress[S.IngressCount];++S.IngressCount;Entry.At=Received;Entry.Observed=Native.observed;
      Entry.Enable=Native.enable;Entry.Accepted=Accepted;
      for(unsigned I=0;I<3;++I)Entry.Actual[I]=Shared.actual[I];
      Entry.Permission=Shared.permission;S.IngressProof=Native;
      if(S.Spool && !S.Spool->Ingress.append(&Entry,sizeof Entry)){Latch(TEXT("wall_ingress_stream_full"));return false;}
      if(!Accepted){if(S.RemoteBridge && S.WallNormal)return StageWallBrake(Episode);Latch(UTF8_TO_TCHAR(S.NativeGate->error().c_str()));return PumpWaiting(PumpReason::Invalid);}
    }
  }
  // Ingress advances the canonical receiver clock to Received. A timestamp
  // sampled before ingest would make the preview poll backwards in time.
  const uint64 Now=WallNow();
  if(Now<S.NextDue)return PumpWaiting(PumpReason::NotDue);
  if(Now<S.GapUntil)return PumpWaiting(PumpReason::Gap);
  if((wall_fault(S.Signal) || __atomic_load_n(&S.Bridge->server_trip,__ATOMIC_ACQUIRE)) && !Native.protection_since){S.WallWait=TEXT("wall_normal_closed");return PumpWaiting(PumpReason::Protection);}
  if(S.RemoteBridge && !S.WallNormal && !Native.normal && Now-S.NextDue<2500000 &&
     Native.commands[0] && Native.commands[1] && Native.commands[2] && normal_grant_in_flight(Native.permission))return PumpWaiting(PumpReason::Ineligible,"await_first_normal_actual");
  // Eligibility does not consume a receiver or turn a rejected candidate into
  // a permission. The selected proof is checked again by the original gate.
  const auto reserve=stratadrive::m7_native::wall_preview_reserve(S.StructuredState,S.PurgeSlice,S.RecoveryPreview);
  if(S.RemoteBridge && !S.Valid(Now,StepNs()+reserve)) {
    if(Native.normal)S.RecordCheck("preview",Native.observed,Now,"remote_clock_expired");
    return PumpWaiting(PumpReason::Ineligible,"remote_clock_expired");
  }
  const bool command_handover=S.OperatingCommandHandover && S.WallNormal && Native.normal && S.AppliedProof.normal;
  const uint64 slot_cutoff=S.NextDue+StepNs();
  uint64 handover_cutoff=slot_cutoff;
  if(command_handover) {
    // Use the existing 25ms SIL wall-gap bound. A pending renewal cannot
    // carry earlier authority past its original, conservatively mapped expiry.
    constexpr uint64 max_wall_gap_ns=25000000;
    const uint64 prior_expiry=std::min<uint64>(S.WallExpiry,S.Deadline(S.OriginalExpiry,Now,true));
    handover_cutoff=std::min<uint64>(S.AppliedWall+max_wall_gap_ns,prior_expiry);
    if(Now>=handover_cutoff)return StageWallBrake(Episode);
  }
  const bool eligible=S.NativeGate->eligible(Native,S.RemoteBridge?S.ReceiverNow(Now,Native.observed,StepNs()+reserve):Now,Actual,&Why,reserve);
  if(Native.normal)S.RecordCheck("preview",Native.observed,Now,eligible?"":Why.c_str());
  if(!eligible){S.WallWait=UTF8_TO_TCHAR(Why.c_str());if(S.RemoteBridge && S.WallNormal) {
      // NextDue is the earliest release, not a guarantee of a new proof.
      // A narrow prospective command expiry can wait for a new cohort while
      // the prior authority is live. No tick is staged without full eligibility.
      const bool wait_for_command=command_handover && Why=="native_command_expiry_within_interval";
      const auto Cutoff=std::min<uint64>(wait_for_command?handover_cutoff:slot_cutoff,S.WallExpiry);
      if(Now>=Cutoff)return StageWallBrake(Episode);
    }
    return PumpWaiting(PumpReason::Ineligible,Why.c_str());}
  if(command_handover && S.ActiveCommandHandover &&
     wait_for_matching_parents(Actual,S.NextDue,Now,handover_cutoff,reserve))
    return PumpWaiting(PumpReason::Ineligible,"await_matching_command_parents");
  if(S.ProfilePath){S.ActivePath.mark(PathPhase::Admitted);S.ActivePath.proof_observed=Native.observed;++S.ActivePath.admission_attempts;}
  const FString OwnerKey=FPlatformMisc::GetEnvironmentVariable(TEXT("STRATADRIVE_M7_OWNER_KEY"));
  // Larger/noncanonical envelopes retain the original16384-byte parser gate.
  const bool DirectAllowed=S.StructuredState && InternalRequestBound(Native,OwnerKey,S.Run)<=16384;
  bool Tick=false;S.Pumping=true;
  const uint64 Frame=FCarlaEngine::GetFrameCounter()+1;
  if(DirectAllowed && S.RemoteBridge && Native.normal) {
    // restore() already validated every original packet extent. The shared
    // input still passes both admission checks and the final physical guard.
    ++S.DirectRequests;
    RequestImpl(Episode,nullptr,NativeHeader(Frame,S.Session,S.Run,OwnerKey),Tick,&Native);
  } else {
    const auto RequestJson=NativeRequest(Native,Frame,S.Session,S.Run,OwnerKey);
    if(DirectAllowed){++S.DirectRequests;RequestImpl(Episode,nullptr,RequestJson,Tick);}
    else {if(S.StructuredState)++S.TextFallbackRequests;Request(Episode,Encode(RequestJson),Tick);}
  }
  S.Pumping=false;
  if(S.ProfilePath)S.ActivePath.mark(PathPhase::Staged);
  if(!S.Staged)return PumpWaiting(PumpReason::Staging);
  if(S.RemoteBridge){S.SelectedPump=S.LastPump;S.StagedWall=WallNow();}
  S.AppliedProof=Shared;S.Queued=true;S.WallWait.Empty();
  if(S.ProfilePath)S.ActivePath.wait.reason(PumpReason::Ready);
  return true;
}

bool PumpWall(UCarlaEpisode& Episode) {
  using namespace stratadrive::m7_native;
  const bool Profile=S.ProfilePath && S.Bridge;
  OwnerStamp Begin{},End{};
  if(Profile) {
    MarkInterFrame(InterFramePhase::NextPump);
    Begin=owner_stamp();
    if(S.PumpExit.valid)S.ActivePath.wait.outside.add(S.PumpExit,Begin);
  }
  if(S.PurgeSlice && S.Bridge && S.WallFrames<S.WallLimit) {
    if(!IsInGameThread() || !GEngine){++S.Purge.errors;return false;}
    S.Purge.step(GFrameCounter,[]{return IsIncrementalPurgePending();},
      []{IncrementalPurgeGarbage(true,float(PurgeProfile::BudgetNs)/1e9f);},
      []{GEngine->DelayGarbageCollection();},[]{return owner_stamp();});
  } else if(S.RemoteBridge && S.Bridge && S.WallFrames<S.WallLimit && IsInGameThread() && GEngine) {
    // Defer UE4's periodic 61.1s stop-the-world pending-kill GC while the
    // single-vehicle bounded real-time horizon is active; normal GC resumes
    // immediately once S.WallFrames reaches S.WallLimit.
    GEngine->DelayGarbageCollection();
  }
  bool Ready=PumpWallReady(Episode);
  if(Profile){End=owner_stamp();S.ActivePath.wait.active.add(Begin,End);}
  // io_context.run_for returns immediately when its queue is empty. Without
  // an explicit idle wait the synchronous outer loop spins an entire CPU.
  // Opt-in host diagnostic only; never sleep after admitting a physical tick.
  static const bool Idle=FParse::Param(FCommandLine::Get(),TEXT("StrataM10IdleWait"));
  if(!Ready && Idle) {
    uint64 Delay=S.Bridge?50000:500000;
    const uint64 Now=WallNow();
    if(S.Bridge && S.NextDue>Now)Delay=FMath::Min(Delay,S.NextDue-Now);
    const timespec Request{0,static_cast<long>(Delay)};
    OwnerStamp SleepBegin{};
    if(Profile){SleepBegin=owner_stamp();S.ActivePath.wait.requested_sleep_ns+=Delay;}
    nanosleep(&Request,nullptr);
    // If this idle wait reached the release, sample the shared slot before
    // returning to the outer RPC pump. Recheck settlement and all authority.
    if(S.RemoteBridge && S.NextDue>Now && WallNow()>=S.NextDue)
      Ready=PumpWallReady(Episode);
    if(Profile){End=owner_stamp();S.ActivePath.wait.idle.add(SleepBegin,End);}
  }
  if(Profile)S.PumpExit=End;
  return Ready;
}

bool BeforeTick(UCarlaEpisode& Episode, uint64 Frame, float DeltaSeconds)
{
  if(S.ProfilePath)S.ActivePath.mark(PathPhase::BeforeTick);
  if (!S.Locked) return true;
  if (S.Latched || !S.Staged || !S.Queued || S.InFlight || S.Frame != Frame ||
      !Settings(Episode) || FMath::Abs(DeltaSeconds - float(double(StepNs())/1e9)) > 1e-8f ||
      !S.Movement.IsValid() || !S.Movement->InputsAreZero() ||
      S.Movement->PhysicsGeneration() != S.PhysicsGeneration ||
      FMath::Abs(Episode.GetElapsedGameTime() - S.SimBegin) > 1e-9) {
    Latch(TEXT("prephysics_guard")); return false;
  }
  if (S.FixtureWalkerStopAfter) {
    if (!S.FixtureWalker.IsValid()) { Latch(TEXT("walker_fixture_lost")); return false; }
    if (S.FixtureWalkerStart && Frame - S.BaseFrame == S.FixtureWalkerStart)
      S.FixtureWalker->ApplyWalkerControl(S.CrossingControl);
    if (Frame - S.BaseFrame == S.FixtureWalkerStopAfter)
      S.FixtureWalker->ApplyWalkerControl(FWalkerControl{});
  }
  if (S.FixtureLead.First) {
    auto* Lead = S.FixtureLead.Actor.Get();
    if (!Lead) { Latch(TEXT("lead_fixture_lost")); return false; }
    const auto Tick = Frame - S.BaseFrame;
    const auto& Script = S.FixtureLead;
    if (Script.First <= Tick && Tick <= Script.Last) {
      const double Fraction = double(Tick - Script.First) / double(Script.Last - Script.First);
      const double CentimetresPerSecond = FMath::Lerp(double(Script.InitialMillimetresPerSecond),
          double(Script.FinalMillimetresPerSecond), Fraction) / 10.;
      Lead->ActivateVelocityControl(FVector(CentimetresPerSecond, 0., 0.));
    }
  }
  if(S.Wall) {
    const uint64 Now=WallNow();
    S.SnapshotClock();
    if(S.ClockBridge && !S.HostProtection) S.WallExpiry=std::min<uint64>(S.WallExpiry,S.Deadline(S.OriginalExpiry,Now,true));
    if(!S.Signal || (S.RemoteBridge && !S.HostProtection && !S.Valid(Now,StepNs()+stratadrive::m7_native::wall_preview_reserve(S.StructuredState,S.PurgeSlice,S.RecoveryPreview))) || !Now || Now<S.WallProof || Now-S.WallProof>4000000 ||
       Now+StepNs()>=S.WallExpiry || ((stratadrive::m7_native::wall_fault(S.Signal) ||
       __atomic_load_n(&S.Bridge->server_trip,__ATOMIC_ACQUIRE)) && !S.WallProtection)) {
      if(S.RemoteBridge) {
        ++S.ContainedCount;S.ContainedAt=Now;S.ContainedProof=S.WallProof;
        S.ContainedExpiry=S.WallExpiry;S.ContainedTicket=S.Ticket;
      }
      S.Staged=S.Queued=false;S.Pending.Reset();S.Reason=TEXT("wall_prephysics_contained");return false;
    }
    S.AppliedWall=Now;
    if(S.RemoteBridge) {
      if(!S.Movement->RearSolverSpeed(S.WheelBegin)){Latch(TEXT("rear_solver_speed"));return false;}
    } else {
      const auto P=Physics();const auto& Wheels=P->GetArrayField(TEXT("wheels"));
      S.WheelBegin=(Wheels[2]->AsObject()->GetNumberField(TEXT("solver_omega_rad_s"))+Wheels[3]->AsObject()->GetNumberField(TEXT("solver_omega_rad_s")))/2;
    }
  }
  if (S.Journal && (S.Journal->full() || S.Journal->failed())) { Latch(TEXT("solver_journal_full")); return false; }
  if (!S.Movement->NumericalProfileMatches() || (S.V1 && !S.Movement->ValidateV1()) || !S.Movement->ApplyEffort(S.Effort)) {
    Latch(TEXT("effort_apply")); return false;
  }
  S.DiagnosticForce = FVector::ZeroVector;
  if (S.DiagnosticLoad) {
    auto* Root = S.Actor.IsValid() ? Cast<UPrimitiveComponent>(S.Actor->GetRootComponent()) : nullptr;
    if (!Root) { Latch(TEXT("diagnostic_load_actor")); return false; }
    const auto Forward = S.Actor->GetActorForwardVector();
    S.DiagnosticForce = FVector(Forward.X, Forward.Y, 0).GetSafeNormal() * 1800.0f;
    Root->AddForce(S.DiagnosticForce * 100.0f, NAME_None, false); // N to UE cm force units
  }
  S.Staged = S.Queued = false;
  S.KeptSteerSleep = S.Native && S.Work &&
    FParse::Param(FCommandLine::Get(), TEXT("StrataM7HeldSteerSleep")) &&
    stratadrive::m7_native::held_protection(S.LastProtection, S.ProtectionEffort,
      S.LastEffort.Steer, S.Effort.Steer, S.LastEffort.Drive, S.Effort.Drive,
      S.LastEffort.Brake, S.Effort.Brake);
  if (S.Work && !S.Movement->BeginSolverWork(S.KeptSteerSleep)) { Latch(TEXT("solver_observer_unavailable")); return false; }
  S.InFlight = true;
  return true;
}

void AfterTick(UCarlaEpisode& Episode, uint64 Frame, float DeltaSeconds)
{
  const uint64 PostPhysics=S.TraceSupply?WallNow():0;
  State::ReceiptTiming Timing;
  if(S.ProfilePath)S.ActivePath.mark(PathPhase::AfterTick);
  if (!S.Locked) return;
  if (!S.InFlight || Frame != S.Frame || !S.Movement.IsValid() ||
      !S.Movement->EffortMatches(S.Effort) || !S.Movement->NumericalProfileMatches() ||
      S.Movement->PhysicsGeneration() != S.PhysicsGeneration ||
      FMath::Abs(DeltaSeconds - float(double(StepNs())/1e9)) > 1e-8f ||
      FMath::Abs(Episode.GetElapsedGameTime() - S.SimBegin - double(StepNs())/1e9) > 1e-6) {
    Latch(TEXT("postphysics_ambiguous")); return;
  }
  auto R = Object();
  R->SetStringField(TEXT("session"), Dec(S.Session));
  R->SetStringField(TEXT("run"), S.Run);
  R->SetStringField(TEXT("actor"), Dec(S.ActorId));
  R->SetStringField(TEXT("physics_generation"), Dec(S.PhysicsGeneration));
  R->SetStringField(TEXT("clock_domain"), S.Native ? TEXT("m7-native-simulation-elapsed") : TEXT("m7-zero-probe-logical-frame"));
  R->SetStringField(TEXT("source_identity"), S.HostProtection ? TEXT("host-local-protective-actuator-response") :
                    (S.Native ? TEXT("native-eight-role-CAN-P05-Actual; authenticated-local-owner") : TEXT("synthetic-steering/brake/drive-CAN-P05-fixture; NOT native authority")));
  R->SetStringField(TEXT("ticket"), Dec(S.Ticket));
  R->SetStringField(TEXT("frame"), Dec(Frame));
  R->SetStringField(TEXT("logical_begin_ns"), Dec(S.Begin));
  R->SetStringField(TEXT("logical_end_ns"), Dec(S.Begin + StepNs()));
  R->SetStringField(TEXT("admission_profile"),S.SampledActual ? TEXT("sampled-actual-v1") : TEXT("whole-interval-v1"));
  R->SetStringField(TEXT("model_step_ns"),Dec(StepNs()));
  R->SetNumberField(TEXT("simulation_begin_seconds"), S.SimBegin);
  R->SetNumberField(TEXT("simulation_end_seconds"), Episode.GetElapsedGameTime());
  if(S.Wall) {
    R->SetStringField(TEXT("native_clock_domain"),S.RemoteBridge?TEXT("NX_CLOCK_MONOTONIC_original_P05"):TEXT("host_CLOCK_MONOTONIC; separate_CARLA_model_time"));
    if(S.RemoteBridge && !S.HostProtection) {
      stratadrive::clock_bridge::Range at;
      if(S.Bounds(S.AppliedWall,at)) {
        R->SetStringField(TEXT("nx_apply_earliest_ns"),Dec(at.low));
        R->SetStringField(TEXT("nx_apply_latest_ns"),Dec(at.high));
      }
      if(S.ClockBridge) {
        R->SetStringField(TEXT("clock_generation"),Dec(S.ClockCount));
        R->SetStringField(TEXT("clock_stage_generation"),Dec(S.StageClockCount));
        R->SetStringField(TEXT("original_nx_expiry"),Dec(S.OriginalExpiry));
        R->SetStringField(TEXT("clock_cap_generation"),Dec(S.CapGeneration));
        R->SetStringField(TEXT("clock_applied_cap_ns"),Dec(S.WallExpiry));
      }
    }
    if(S.RemoteBridge) {
      R->SetStringField(TEXT("wall_release_ns"),Dec(S.NextDue));
      if(S.TraceSupply) {
        R->SetStringField(TEXT("wall_postphysics_ns"),Dec(PostPhysics));
        // Publication completes after serialization of this receipt. Carry its
        // observation in the following receipt with the original frame identity.
        if(S.PublishedAt) {
          R->SetStringField(TEXT("previous_published_frame"),Dec(S.PublishedFrame));
          R->SetStringField(TEXT("previous_receipt_published_ns"),Dec(S.PublishedAt));
          const auto& Prior=S.PreviousReceipt;
          R->SetStringField(TEXT("previous_receipt_proof_ns"),Dec(Prior.Proof));
          R->SetStringField(TEXT("previous_receipt_work_ns"),Dec(Prior.Work));
          R->SetStringField(TEXT("previous_receipt_encode_begin_ns"),Dec(Prior.EncodeBegin));
          R->SetStringField(TEXT("previous_receipt_encode_end_ns"),Dec(Prior.EncodeEnd));
          R->SetStringField(TEXT("previous_receipt_queued_ns"),Dec(Prior.Queued));
          R->SetStringField(TEXT("previous_receipt_bytes"),Dec(Prior.Bytes));
        }
      }
      if(S.TraceGates) {
        TArray<TSharedPtr<FJsonValue>> checks;
        for(unsigned i=0;i<S.CheckCount;++i) {
          const auto& check=S.Checks[i];
          auto item=Object();
          item->SetStringField(TEXT("observed"),Dec(check.observed));
          item->SetStringField(TEXT("first"),Dec(check.first));
          item->SetStringField(TEXT("last"),Dec(check.last));
          item->SetStringField(TEXT("generation"),Dec(check.generation));
          item->SetNumberField(TEXT("attempts"),check.attempts);
          item->SetStringField(TEXT("phase"),UTF8_TO_TCHAR(check.phase));
          item->SetStringField(TEXT("reason"),UTF8_TO_TCHAR(check.reason));
          checks.Add(MakeShared<FJsonValueObject>(item));
        }
        R->SetArrayField(TEXT("normal_gate_checks"),checks);
        R->SetNumberField(TEXT("normal_gate_overflow"),S.CheckOverflow);
        S.CheckCount=S.CheckOverflow=0;
      }
      R->SetStringField(TEXT("wall_first_due_pump_ns"),Dec(S.FirstDuePump));
      R->SetStringField(TEXT("wall_first_due_observed_nx"),Dec(S.FirstDueObserved));
      if(!S.HostProtection) {
        R->SetStringField(TEXT("wall_selected_pump_ns"),Dec(S.SelectedPump));
        R->SetStringField(TEXT("wall_stage_admission_ns"),Dec(S.AdmissionWall));
        R->SetStringField(TEXT("wall_staged_ns"),Dec(S.StagedWall));
      }
      S.FirstDuePump=S.FirstDueObserved=0;
    }
    R->SetStringField(TEXT("wall_applied_ns"),Dec(S.AppliedWall));
    R->SetStringField(TEXT("wall_ingress_count"),Dec(S.IngressCount));
    R->SetBoolField(TEXT("wall_fault_after_physics"),stratadrive::m7_native::wall_fault(S.Signal));
  }
  if (S.Native) R->SetStringField(TEXT("application"), Dec(S.Application));
  // Bracket this NEW post-physics acquisition on the same host monotonic
  // clock as the runner. Cached receipt queries retain both original values.
  // Wall mode uses this original acquisition coordinate. Model/solver time
  // remains separate; querying a cached receipt never changes either clock.
  timespec SampleBegin{}, SampleEnd{};
  const bool BeginOk = clock_gettime(CLOCK_MONOTONIC, &SampleBegin) == 0;
  if(S.ProfilePath)S.ActivePath.acquisition(PathPhase::AcquiredBegin,uint64(SampleBegin.tv_sec)*1000000000+uint64(SampleBegin.tv_nsec));
  R->SetObjectField(TEXT("physics"), Physics());
  stratadrive::m7_native::PhysicalRoutePose RoutePose;
  if(S.RouteBridge) {
    const auto Transform=S.Actor->GetActorTransform();
    const auto Rear=Transform.TransformPosition(FVector(-138.86322021484376f,.0000076293945f,35.95409393310547f));
    RoutePose.frame=Frame;
    RoutePose.source_ns=uint64(SampleBegin.tv_sec)*1000000000+uint64(SampleBegin.tv_nsec);
    RoutePose.x_m=Rear.X*.01;RoutePose.y_m=-Rear.Y*.01;
    RoutePose.yaw_rad=-FMath::DegreesToRadians(Transform.Rotator().Yaw);
    R->SetNumberField(TEXT("rear_axle_x_m"),RoutePose.x_m);
    R->SetNumberField(TEXT("rear_axle_y_m"),RoutePose.y_m);
    R->SetNumberField(TEXT("rear_axle_yaw_rad"),RoutePose.yaw_rad);
  }
  const bool EndOk = clock_gettime(CLOCK_MONOTONIC, &SampleEnd) == 0;
  if(S.ProfilePath)S.ActivePath.acquisition(PathPhase::AcquiredEnd,uint64(SampleEnd.tv_sec)*1000000000+uint64(SampleEnd.tv_nsec));
  if (!BeginOk || !EndOk) { Latch(TEXT("acquisition_clock")); return; }
  R->SetStringField(TEXT("physics_acquisition_clock"), TEXT("host_CLOCK_MONOTONIC; diagnostic_not_CAN_mapping"));
  R->SetStringField(TEXT("physics_acquisition_begin_ns"), Dec(uint64(SampleBegin.tv_sec)*1000000000+uint64(SampleBegin.tv_nsec)));
  R->SetStringField(TEXT("physics_acquisition_end_ns"), Dec(uint64(SampleEnd.tv_sec)*1000000000+uint64(SampleEnd.tv_nsec)));
  // Encode the exact snapshot queued for this frame after applying effort.
  if(S.RemoteBridge && !S.HostProtection && S.AppliedProof.normal && !S.Pending->HasField(TEXT("native"))) {
    stratadrive::m7_native::Input Saved;
    if(!stratadrive::m7_native::restore(S.AppliedProof,Saved) || !stratadrive::m7_native::restore_remote_stop(Saved)) {
      Latch(TEXT("applied_proof_format"));return;
    }
    S.Pending->SetObjectField(TEXT("native"),NativeProofJson(Saved,S.CompactWallReceipt));
  }
  R->SetObjectField(TEXT("original_actual"), S.Pending);
  if(S.TraceSupply)Timing.Proof=WallNow();
  bool Zero = true;
  for (unsigned W = 0; W != 4; ++W)
    Zero = Zero && S.Effort.Drive[W] == 0 && S.Effort.Brake[W] == 0 && S.Effort.Steer[W] == 0;
  R->SetBoolField(TEXT("applied_zero_effort"), Zero);
  if (S.DiagnosticLoad) {
    TArray<TSharedPtr<FJsonValue>> Force;
    Force.Add(MakeShared<FJsonValueNumber>(S.DiagnosticForce.X));
    Force.Add(MakeShared<FJsonValueNumber>(S.DiagnosticForce.Y));
    Force.Add(MakeShared<FJsonValueNumber>(S.DiagnosticForce.Z));
    R->SetArrayField(TEXT("diagnostic_external_force_n"), Force);
  }
  R->SetBoolField(TEXT("protected_held_steer_sleep"), S.KeptSteerSleep);
  R->SetStringField(TEXT("effort_profile"), S.Wall ? TEXT("virtual-ev-v1-native-wall-experimental") : (S.Native ? TEXT("virtual-ev-v1-native-functional") : (S.V1 ? TEXT("virtual-ev-v1-diagnostic") : TEXT("zero-only"))));
  if (S.V1) {
    R->SetStringField(TEXT("model_id"), UTF8_TO_TCHAR(M7V1::Id));
    R->SetStringField(TEXT("model_sha256"), UTF8_TO_TCHAR(M7V1::Sha));
  }
  bool WorkValid = false;
  if (S.Work) {
    if(S.ProfilePath)S.ActivePath.mark(PathPhase::WorkBegin);
    Json Work;
    M7SolverTrace Saved{};
    if(S.StructuredState)Work=M10StructuredJson::Compatible(S.Movement->FinishSolverWorkObject(WorkValid,(S.Journal || S.Spool) ? &Saved : nullptr));
    else FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(S.Movement->FinishSolverWork(WorkValid, (S.Journal || S.Spool) ? &Saved : nullptr)), Work);
    if(WorkValid && S.Spool) {
      if(const TCHAR* Failure=S.Spool->AppendWork(Frame,S.Ticket,Saved)){Latch(Failure);return;}
    }
    if (WorkValid && S.Journal && !S.Journal->append(Frame, S.Ticket, Saved)) { Latch(TEXT("solver_journal_rejected")); return; }
    R->SetObjectField(TEXT("solver_work"), Work);
    if (WorkValid) {
      for (const auto& J : Work->GetArrayField(TEXT("motor_work_j"))) S.TotalMotorWork += J->AsNumber();
      S.AwaitSettlement = true;
      R->SetStringField(TEXT("work_end_ns"),Dec(Now(Episode)));
    }
    if(S.ProfilePath)S.ActivePath.mark(PathPhase::WorkEnd);
  }
  R->SetBoolField(TEXT("interval_work_valid"), WorkValid);
  if(S.TraceSupply)Timing.Work=WallNow();
  R->SetBoolField(TEXT("solver_substep_work_observed"), WorkValid);
  S.Movement->ClearInputs();
  if (!S.Movement->InputsAreZero()) { Latch(TEXT("clear_failed")); return; }
  R->SetBoolField(TEXT("inputs_cleared_after_physics"), true);
  S.Receipt = R;
  if(S.Bridge && WorkValid) {
    using namespace stratadrive::m7_native;
    SharedReceipt Completed;Completed.frame=Frame;Completed.begin=S.Begin;Completed.end=Now(Episode);
    Completed.applied=S.AppliedWall;Completed.acquired_begin=uint64(SampleBegin.tv_sec)*1000000000+uint64(SampleBegin.tv_nsec);
    Completed.acquired_end=uint64(SampleEnd.tv_sec)*1000000000+uint64(SampleEnd.tv_nsec);
    const auto Admitted=S.Pending->GetObjectField(TEXT("admitted_actual"));
    uint64 Oldest=0;Number(Admitted,TEXT("oldest_actuator_ns"),Oldest);Completed.oldest=Oldest?Oldest:S.AppliedWall;
    Completed.coil_source=S.AppliedProof.coil_source;Completed.coils=S.AppliedProof.coils;Completed.wheel_begin=S.WheelBegin;
    Completed.torque=Admitted->GetNumberField(TEXT("torque_nm"));Completed.dt=double(float(double(StepNs())/1e9)*(1.f/320.f));
    const auto Work=R->GetObjectField(TEXT("solver_work"));Completed.sleeping=uint64(Work->GetNumberField(TEXT("sleeping")));
    const auto& Means=Work->GetArrayField(TEXT("rear_mean_rad_s"));
    if((Completed.sleeping && Means.Num()!=0) || (!Completed.sleeping && Means.Num()!=320)){Latch(TEXT("shared_work_count"));return;}
    for(int I=0;I<Means.Num();++I)Completed.means[I]=Means[I]->AsNumber();
    const auto& Wheels=R->GetObjectField(TEXT("physics"))->GetArrayField(TEXT("wheels"));
    for(unsigned I=0;I<4;++I)Completed.omega[I]=Wheels[I]->AsObject()->GetNumberField(TEXT("solver_omega_rad_s"));
    R->SetStringField(TEXT("coil_source_ns"),Dec(Completed.coil_source));R->SetStringField(TEXT("coil_bits"),Dec(Completed.coils));
    const bool Expired=Completed.acquired_end>=S.WallExpiry;
    R->SetBoolField(TEXT("wall_authority_expired_during_physics"),Expired);
    if(Expired)__atomic_store_n(&S.Bridge->server_trip,1ULL,__ATOMIC_RELEASE);
    if(S.Spool) {
      // The raw, frame-bound solver record was queued before the physical receipt.
      // Keep the complete in-memory receipt visible to the other RPC readers.
      TSharedPtr<FJsonValue> MeansValue;
      if(S.ReferenceSolverMeans) {
        MeansValue=Work->Values.FindChecked(TEXT("rear_mean_rad_s"));
        Work->RemoveField(TEXT("rear_mean_rad_s"));
        R->SetBoolField(TEXT("rear_means_from_solver"),true);
      }
      if(S.TraceSupply)Timing.EncodeBegin=WallNow();
      const auto Data=EncodeWallReceipt(R);
      if(S.TraceSupply)Timing.EncodeEnd=WallNow();
      if(S.ReferenceSolverMeans) {
        Work->SetField(TEXT("rear_mean_rad_s"),MeansValue);
        R->RemoveField(TEXT("rear_means_from_solver"));
      }
      if(!S.Spool->Receipt.append(Data.data(),Data.size())){Latch(TEXT("wall_receipt_stream_full"));return;}
      if(S.TraceSupply) {
        Timing.Queued=WallNow();
        Timing.Bytes=Data.size();
      }
    }
    else S.WallReceipts.Add(R);
    // Make the checked physical snapshot available while recording/accounting
    // for the next release continues on the game thread. Applied and pose must
    // be visible first because the Host settles all three by the same frame.
    const auto Publish = [&] {
      if(S.ProfilePath)S.ActivePath.mark(PathPhase::PublishBegin);
      if(S.RuntimeBridge) {
        WallApplied Applied;Applied.frame=Frame;Applied.ticket=S.Ticket;Applied.application=S.Application;
        Applied.expiry=S.WallExpiry;Applied.proof=S.AppliedProof;
        Applied.angle=Admitted->GetNumberField(TEXT("angle_rad"));Applied.pressure=Admitted->GetNumberField(TEXT("pressure_pa"));
        S.AppliedWriter.publish(S.RuntimeBridge->applied,Applied);
      }
      if(S.RouteBridge)S.PoseWriter.publish(S.RouteBridge->pose,RoutePose);
      S.ReceiptWriter.publish(S.Bridge->receipt,Completed);
      if(S.TraceSupply) {S.PublishedAt=WallNow();S.PublishedFrame=Frame;S.PreviousReceipt=Timing;}
      if(S.ProfilePath)S.ActivePath.mark(PathPhase::PublishEnd);
    };
    if(S.OperatingCommandHandover)Publish();
    ++S.WallFrames;
    if(S.CloseAfterHold) {
      const auto& Vehicle = R->GetObjectField(TEXT("physics"));
      const bool wheel_hold = std::all_of(std::begin(Completed.omega),std::end(Completed.omega),
                                         [](double speed) { return std::abs(speed) <= .01; });
      const bool held = Admitted->GetBoolField(TEXT("normal_stop")) && !Expired && wheel_hold &&
          std::abs(Vehicle->GetNumberField(TEXT("body_forward_velocity_m_s"))) <= .01 &&
          std::abs(Completed.torque) <= 1 && Admitted->GetNumberField(TEXT("pressure_pa")) >= 100000 &&
          Completed.coil_source && (Completed.coils & 7) == 0;
      S.TerminalHoldFrames = held ? S.TerminalHoldFrames + 1 : 0;
      if(S.TerminalHoldFrames == 100) S.WallLimit = S.WallFrames;
    }
    S.WallNormal+=Admitted->GetBoolField(TEXT("normal"))?1:0;S.WallProtected+=Admitted->GetBoolField(TEXT("protection"))?1:0;if(S.IndependentGrid) {
      // Reserve one future release. A missed slot never causes a burst of physics ticks.
      const uint64 CompletedAt=WallNow();
      const uint64 PreviousPhase=S.RemotePhaseKnown?S.RemoteGridPhase:S.Signal->initial;
      uint64 Next=PreviousPhase+((CompletedAt-PreviousPhase)/StepNs()+1)*StepNs();
      S.SkippedReleases+=(Next-S.NextDue)/StepNs()-1;
      if(S.RemoteBridge && S.AppliedProof.release_mask==255 && S.AppliedProof.enable) {
        // Phase the future grid during precharge, after every INIT/Release ACK.
        // A long one-off delay can expire the 20 ms reset evidence in INIT.
        // Bound each adjustment and never advance an already scheduled slot.
        const uint64 EnableHost=S.FirstHost(S.AppliedProof.enable);
        stratadrive::clock_bridge::Range at;
        const uint64 Width=S.ClockBridge && S.Bounds(EnableHost,at)?at.high-at.low:S.RemoteBridge->width();
        const uint64 Target=(EnableHost+Width/2+500000)%StepNs();
        const uint64 Delta=(Target+StepNs()-Next%StepNs())%StepNs();
        Next+=std::min<uint64>(Delta,500000);
        S.RemoteGridPhase=Next%StepNs();
        S.RemotePhaseKnown=true;
      }
      S.NextDue=Next;
    } else S.NextDue=StepNs()==5000000?S.Signal->initial+(S.WallFrames+1)*StepNs():S.AppliedWall+StepNs();
    if(!S.OperatingCommandHandover)Publish();
    if(S.CloseAfterHold && S.TerminalHoldFrames == 100)
      __atomic_store_n(&S.Bridge->stop,Frame,__ATOMIC_RELEASE);
  }
  if (S.Work && !WorkValid) { Latch(TEXT("solver_work_incomplete")); return; }
  S.LastProtection = S.ProtectionEffort; S.LastEffort = S.Effort;
  S.Pending.Reset();
  S.InFlight = false;
  if(S.ProfilePath && S.Bridge && WorkValid) {
    S.ActivePath.mark(PathPhase::Complete);
    // Start the next outside-pump interval at this completed receipt; the
    // physical tick already has its own per-phase scheduling observations.
    S.PumpExit=S.ActivePath.scheduling[static_cast<unsigned>(PathPhase::Complete)];
    if(S.PathCount<S.PathCapacity) {
      S.Paths[S.PathCount++]=S.ActivePath;
      S.InterFrameOpen=bool(S.InterFrames);
    }
    S.ActivePath={};
  }
}

void Shutdown()
{
  check(IsInGameThread());
  StopGcProfile();
  StopInterFrameProfile();
  if (S.Locked) Latch(TEXT("engine_exit"));
  if (S.Spool) { S.Spool->Finish(); S.Spool.reset(); }
  S.CloseSignal();
  S.Actor.Reset(); S.Movement.Reset(); S.FixtureWalker.Reset(); S.FixtureLead = {};
  S.Receipt.Reset(); S.Pending.Reset();
  S.WallReceipts.Empty(); S.WallSettlements.Empty();
  S.Denied.Empty(); S.WallWait.Empty(); S.Reason.Empty(); S.Run.Empty();
  S.Journal.reset(); S.WallIngress.reset(); S.Paths.reset(); S.InterFrames.reset(); S.InterFrameOpen=false;
  S.NativeGate.reset(); S.Steering.reset(); S.Brake.reset(); S.Drive.reset();
}

void EndEpisode()
{
  StopGcProfile();
  StopInterFrameProfile();
  if (S.Locked) Latch(TEXT("episode_ended"));
  S.Actor.Reset(); S.Movement.Reset(); S.FixtureLead = {};
  // Keep the gate closed across unexpected episode changes; no automatic INIT.
}
}
