#pragma once

#include "CoreMinimal.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "OpenPlaytestAdapter.generated.h"

class FJsonObject;

struct FOpenPlaytestActionResult
{
    bool bOk = false;
    FString Detail;
};

DECLARE_DELEGATE_RetVal_OneParam(
    FOpenPlaytestActionResult, FOpenPlaytestActionHandler, const FJsonObject&);

#if !UE_BUILD_SHIPPING
class FOpenPlaytestAdapterRuntime;
#endif

UCLASS()
class OPENPLAYTESTADAPTER_API UOpenPlaytestAdapterSubsystem : public UGameInstanceSubsystem
{
    GENERATED_BODY()

public:
    virtual void Initialize(FSubsystemCollectionBase& Collection) override;
    virtual void Deinitialize() override;

    // Register on the game thread. An unbound delegate removes the action.
    void RegisterAction(const FString& Name, FOpenPlaytestActionHandler Handler);

private:
#if !UE_BUILD_SHIPPING
    TSharedPtr<FOpenPlaytestAdapterRuntime> Runtime;
#endif
};
