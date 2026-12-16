// StrataDrive experimental CARLA extension. Not a normal-driving backend.
#pragma once

#include "WheeledVehicleMovementComponent4W.h"
#include "M7NoDriveMovement.generated.h"

struct M7SolverTrace; class FJsonObject;

struct FM7WheelEffort {
  double Drive[4] = {}, Brake[4] = {}, Steer[4] = {};
};

UCLASS()
class CARLA_API UM7NoDriveMovement : public UWheeledVehicleMovementComponent4W
{
  GENERATED_BODY()
public:
  bool ConfigureLeadSolver(double SpeedCmPerSecond, TSharedPtr<FJsonObject>& Result);
  bool EnableZeroProbe(unsigned VehicleSubsteps = 0);
  bool IsZeroProbe() const { return bZeroProbe; }
  bool HasNoDrive() const;
  bool InputsAreZero() const;
  bool RearSolverSpeed(double& Mean) const;
  uint64 PhysicsGeneration() const { return Generation; }
  void ClearInputs();
  void ResetZeroProbe();
  FString DescribePhysics() const;
  TSharedPtr<FJsonObject> DescribePhysicsObject() const;
  FString DescribeGeometry();
  bool ValidateV1() const;
  bool PrepareV1(double Angle, double Torque, double Pressure, FM7WheelEffort& Out) const;
  bool ApplyEffort(const FM7WheelEffort& Effort);
  bool EffortMatches(const FM7WheelEffort& Effort) const;
  bool NumericalProfileMatches() const;
  bool BeginSolverWork(bool KeepProtectedSteerSleep = false);
  FString FinishSolverWork(bool& Valid, M7SolverTrace* Saved = nullptr);
  TSharedPtr<FJsonObject> FinishSolverWorkObject(bool& Valid, M7SolverTrace* Saved = nullptr);
  static FString SolverTraceSteps(const M7SolverTrace& Trace);
  virtual void GenerateTireForces(UVehicleWheel* Wheel, const FTireShaderInput& Input, FTireShaderOutput& Output) override;
protected:
  virtual void SetupVehicleDrive(physx::PxVehicleWheelsSimData* Data) override;
  virtual void UpdateSimulation(float DeltaTime) override;
private:
  bool bZeroProbe = false;
  uint64 Generation = 0;
  unsigned DiagnosticSubsteps = 0;
  struct FTireObservation {
    unsigned Wheel;
    float Omega, Slip, Load, Torque, LongForce;
  };
  TArray<FTireObservation> TireObservations;
};
