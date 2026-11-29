// Called on the authoritative game thread after settlement and before staging.
// The old signal remains tripped. A new signal and empty gate are usable only
// after independent native and plant checks on this same stationary actor.
static bool WaitForWallRejoin(const stratadrive::m7_native::SharedProof& proof) {
  using namespace stratadrive::m7_native;
  if (!S.Rejoin) return false;
  auto& x=*S.Rejoin;
  if (!__atomic_load_n(&x.request_ns,__ATOMIC_ACQUIRE)) return false;
  if (S.Application==43) {
    const auto committed=__atomic_load_n(&x.committed_ns,__ATOMIC_ACQUIRE);
    return !committed || proof.observed<committed;
  }
  if (S.Application!=42 || !S.WallProtection || !S.ProtectionEffort || !wall_fault(S.Signal) ||
      !S.Receipt.IsValid() || !S.NativeGate->started() || !S.NativeGate->error().empty() ||
      __atomic_load_n(&S.Bridge->server_trip,__ATOMIC_ACQUIRE) || proof.normal ||
      !proof.protection_since || proof.selected!=255 || proof.credit_mask || (proof.coils & 7))
    return false;
  const auto body=S.Receipt->GetObjectField(TEXT("physics"));
  if (!body->GetBoolField(TEXT("sleeping")) || body->GetNumberField(TEXT("body_forward_velocity_m_s"))!=0)
    return false;
  const auto& wheels=body->GetArrayField(TEXT("wheels"));
  if (wheels.Num()!=4) return false;
  for (const auto& wheel : wheels)
    if (!(FMath::Abs(wheel->AsObject()->GetNumberField(TEXT("solver_omega_rad_s")))<=.01)) return false;
  const uint64 now=WallNow();
  if (proof.observed>now || now-proof.observed>4000000 ||
      x.next.magic!=wall_signal_magic || x.next.application!=43 ||
      x.next.initial!=S.Signal->initial || wall_fault(&x.next)) return false;
  S.NativeGate.reset(new Admission(43,now,ClockPolicy::HostMonotonic,StepNs()));
  S.Application=43;
  S.IngressProof={};
  S.Signal=&x.next;
  __atomic_store_n(&x.barrier_ns,now,__ATOMIC_RELEASE);
  return true;
}
