using UnrealBuildTool;

public class OpenPlaytestAdapter : ModuleRules
{
    public OpenPlaytestAdapter(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "Json" });
        PrivateDependencyModuleNames.AddRange(new[]
        {
            "Sockets", "Networking", "JsonUtilities", "Slate", "SlateCore", "UMG"
        });
    }
}
