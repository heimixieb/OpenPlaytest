#include "OpenPlaytestAdapter.h"

#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, OpenPlaytestAdapter)

#if !UE_BUILD_SHIPPING

#include "Blueprint/SlateBlueprintLibrary.h"
#include "Blueprint/UserWidget.h"
#include "Blueprint/WidgetBlueprintLibrary.h"
#include "Blueprint/WidgetLayoutLibrary.h"
#include "Components/Button.h"
#include "Components/CheckBox.h"
#include "Components/EditableText.h"
#include "Components/EditableTextBox.h"
#include "Components/NamedSlotInterface.h"
#include "Components/PanelWidget.h"
#include "Components/ScrollBox.h"
#include "Components/TextBlock.h"
#include "Components/WidgetSwitcher.h"
#include "Containers/StringConv.h"
#include "Containers/Ticker.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/World.h"
#include "Engine/GameViewportClient.h"
#include "GameFramework/WorldSettings.h"
#include "ImageUtils.h"
#include "Misc/Base64.h"
#include "UnrealClient.h"
#include "GameFramework/Pawn.h"
#include "HAL/PlatformMemory.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformProcess.h"
#include "IPAddress.h"
#include "Kismet/GameplayStatics.h"
#include "Kismet/KismetSystemLibrary.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"
#include "Misc/OutputDeviceRedirector.h"
#include "Misc/Parse.h"
#include "Misc/ScopeLock.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "SocketSubsystem.h"
#include "SocketTypes.h"
#include "Sockets.h"

#include <initializer_list>

namespace
{
constexpr int32 DefaultPort = 19731;
constexpr int32 DefaultDepth = 6;
constexpr int32 MaxLineBytes = 4 * 1024 * 1024;
constexpr int32 MaxClients = 8;
constexpr int32 MaxLogEvents = 256;
constexpr double IdleTimeout = 10.0;

using FJsonValues = TArray<TSharedPtr<FJsonValue>>;

double UnixTime()
{
    const FDateTime Now = FDateTime::UtcNow();
    return static_cast<double>(Now.ToUnixTimestamp()) + Now.GetMillisecond() / 1000.0;
}

double FrameRate()
{
    const double Delta = FApp::GetDeltaTime();
    return Delta > 0.0 ? 1.0 / Delta : 0.0;
}

FJsonValues Numbers(std::initializer_list<double> Values)
{
    FJsonValues Result;
    for (const double Value : Values)
    {
        Result.Add(MakeShared<FJsonValueNumber>(Value));
    }
    return Result;
}

bool TokensMatch(const FString& Expected, const FString& Received)
{
    const FTCHARToUTF8 ExpectedBytes(*Expected, Expected.Len());
    const FTCHARToUTF8 ReceivedBytes(*Received, Received.Len());
    // Do the same work for every candidate with the same configured token.
    volatile uint32 Difference = ExpectedBytes.Length() ^ ReceivedBytes.Length();
    for (int32 Index = 0; Index < ExpectedBytes.Length(); ++Index)
    {
        const uint8 Byte = Index < ReceivedBytes.Length() ? ReceivedBytes.Get()[Index] : 0;
        Difference = Difference | (static_cast<uint8>(ExpectedBytes.Get()[Index]) ^ Byte);
    }
    return Difference == 0;
}

class FAdapterLog final : public FOutputDevice
{
public:
    virtual bool CanBeUsedOnAnyThread() const override { return true; }

    virtual void Serialize(const TCHAR* Message, ELogVerbosity::Type Verbosity, const FName& Category) override
    {
        const auto Level = Verbosity & ELogVerbosity::VerbosityMask;
        if (Level != ELogVerbosity::Warning && Level != ELogVerbosity::Error && Level != ELogVerbosity::Fatal)
        {
            return;
        }

        const FScopeLock Lock(&Mutex);
        if (Events.Num() == MaxLogEvents)
        {
            Events.RemoveAt(0);
        }
        const TSharedRef<FJsonObject> Event = MakeShared<FJsonObject>();
        Event->SetNumberField(TEXT("ts"), UnixTime());
        Event->SetStringField(TEXT("source"), TEXT("client"));
        Event->SetStringField(TEXT("level"), Level == ELogVerbosity::Warning ? TEXT("WARN") : TEXT("ERROR"));
        const FString Text = FString(Message).Left(2048);
        Event->SetStringField(TEXT("message"), Text);
        Event->SetStringField(TEXT("stack"), FString());
        Event->SetStringField(TEXT("raw_line"), Category.ToString() + TEXT(": ") + Text);
        Events.Add(MakeShared<FJsonValueObject>(Event));
    }

    FJsonValues Drain()
    {
        const FScopeLock Lock(&Mutex);
        FJsonValues Pending = MoveTemp(Events);
        Events.Reset();
        return Pending;
    }

private:
    FCriticalSection Mutex;
    FJsonValues Events;
};

void GetWidgetChildren(UWidget* Widget, TArray<UWidget*>& Children)
{
    if (const UUserWidget* UserWidget = Cast<UUserWidget>(Widget))
    {
        // GetRootWidget returns the root of this instance's UWidgetTree.
        if (UWidget* Root = UserWidget->GetRootWidget())
        {
            Children.Add(Root);
        }
    }
    if (const UPanelWidget* Panel = Cast<UPanelWidget>(Widget))
    {
        for (int32 Index = 0; Index < Panel->GetChildrenCount(); ++Index)
        {
            if (UWidget* Child = Panel->GetChildAt(Index))
            {
                Children.Add(Child);
            }
        }
    }
    // A user widget's named slots appear under its widget tree root.
    else if (!Widget->IsA<UUserWidget>())
    {
        if (const INamedSlotInterface* Slots = Cast<INamedSlotInterface>(Widget))
        {
            TArray<FName> Names;
            Slots->GetSlotNames(Names);
            for (const FName Name : Names)
            {
                if (UWidget* Child = Slots->GetContentForSlot(Name))
                {
                    Children.Add(Child);
                }
            }
        }
    }
}

const TCHAR* WidgetRole(const UWidget* Widget)
{
    if (Widget->IsA<UButton>()) { return TEXT("button"); }
    if (Widget->IsA<UCheckBox>()) { return TEXT("toggle"); }
    if (Widget->IsA<UTextBlock>()) { return TEXT("label"); }
    if (Widget->IsA<UEditableText>() || Widget->IsA<UEditableTextBox>()) { return TEXT("input"); }
    if (Widget->IsA<UScrollBox>()) { return TEXT("list"); }
    if (Widget->IsA<UPanelWidget>() || Widget->IsA<UUserWidget>()) { return TEXT("panel"); }
    return TEXT("unknown");
}

FString WidgetText(UWidget* Widget)
{
    if (const UTextBlock* Label = Cast<UTextBlock>(Widget))
    {
        return Label->GetText().ToString();
    }
    if (Widget->IsA<UButton>() || Widget->IsA<UCheckBox>())
    {
        TArray<UWidget*> Pending;
        GetWidgetChildren(Widget, Pending);
        for (int32 Index = 0; Index < Pending.Num(); ++Index)
        {
            UWidget* Child = Pending[Index];
            if (const UTextBlock* Label = Cast<UTextBlock>(Child))
            {
                return Label->GetText().ToString();
            }
            GetWidgetChildren(Child, Pending);
        }
    }
    return FString();
}

FJsonValues WidgetBounds(UObject* Context, const UWidget* Widget)
{
    const FGeometry& Geometry = Widget->GetCachedGeometry();
    const FVector2D Size = Geometry.GetLocalSize();
    const FVector2D Corners[] = {{0, 0}, {Size.X, 0}, {0, Size.Y}, Size};
    FVector2D Min(0, 0);
    FVector2D Max(0, 0);
    for (int32 Index = 0; Index < UE_ARRAY_COUNT(Corners); ++Index)
    {
        FVector2D Pixel = FVector2D::ZeroVector;
        FVector2D Viewport = FVector2D::ZeroVector;
        USlateBlueprintLibrary::LocalToViewport(Context, Geometry, Corners[Index], Pixel, Viewport);
        Min = Index == 0 ? Pixel : FVector2D(FMath::Min(Min.X, Pixel.X), FMath::Min(Min.Y, Pixel.Y));
        Max = Index == 0 ? Pixel : FVector2D(FMath::Max(Max.X, Pixel.X), FMath::Max(Max.Y, Pixel.Y));
    }
    return Numbers({FMath::FloorToDouble(Min.X), FMath::FloorToDouble(Min.Y),
        FMath::CeilToDouble(Max.X) - FMath::FloorToDouble(Min.X),
        FMath::CeilToDouble(Max.Y) - FMath::FloorToDouble(Min.Y)});
}

struct FWidgetVisit
{
    UWidget* Widget;
    bool bVisible;
    bool bEnabled;
};

FWidgetVisit VisitWidget(UWidget* Widget, bool bParentVisible, bool bParentEnabled)
{
    return {Widget, bParentVisible && Widget->IsVisible(), bParentEnabled && Widget->GetIsEnabled()};
}

FWidgetVisit VisitChild(UWidget* Child, const FWidgetVisit& Parent)
{
    const UWidgetSwitcher* Switcher = Cast<UWidgetSwitcher>(Parent.Widget);
    const bool bActive = !Switcher || Switcher->GetActiveWidget() == Child;
    return VisitWidget(Child, Parent.bVisible && bActive, Parent.bEnabled);
}

TArray<UUserWidget*> ViewportWidgets(UObject* Context)
{
    TArray<UUserWidget*> Roots;
    UWidgetBlueprintLibrary::GetAllWidgetsOfClass(Context, Roots, UUserWidget::StaticClass(), true);
    return Roots;
}

TSharedRef<FJsonObject> DescribeWidget(UObject* Context, const FWidgetVisit& Node, int32 Depth)
{
    UWidget* Widget = Node.Widget;
    const TSharedRef<FJsonObject> Element = MakeShared<FJsonObject>();
    Element->SetStringField(TEXT("id"), Widget->GetPathName());
    Element->SetStringField(TEXT("role"), WidgetRole(Widget));
    Element->SetStringField(TEXT("name"), Widget->GetName());
    Element->SetStringField(TEXT("text"), WidgetText(Widget));
    Element->SetBoolField(TEXT("visible"), Node.bVisible);
    Element->SetBoolField(TEXT("enabled"), Node.bEnabled);
    if (Widget->GetCachedWidget().IsValid())
    {
        Element->SetArrayField(TEXT("bounds"), WidgetBounds(Context, Widget));
    }
    else
    {
        Element->SetField(TEXT("bounds"), MakeShared<FJsonValueNull>());
    }

    FJsonValues Elements;
    if (Depth > 1)
    {
        TArray<UWidget*> Children;
        GetWidgetChildren(Widget, Children);
        for (UWidget* Child : Children)
        {
            Elements.Add(MakeShared<FJsonValueObject>(DescribeWidget(Context, VisitChild(Child, Node), Depth - 1)));
        }
    }
    Element->SetArrayField(TEXT("children"), MoveTemp(Elements));
    return Element;
}

FJsonValues DescribeUI(UObject* Context, const TArray<UUserWidget*>& Roots, int32 Depth)
{
    FJsonValues Elements;
    if (Depth > 0)
    {
        for (UUserWidget* Root : Roots)
        {
            Elements.Add(MakeShared<FJsonValueObject>(DescribeWidget(Context, VisitWidget(Root, true, true), Depth)));
        }
    }
    return Elements;
}

FOpenPlaytestActionResult ClickButton(UObject* Context, const FString& Target)
{
    TArray<FWidgetVisit> Pending;
    for (UUserWidget* Root : ViewportWidgets(Context))
    {
        Pending.Add(VisitWidget(Root, true, true));
    }
    while (!Pending.IsEmpty())
    {
        const FWidgetVisit Node = Pending.Pop();
        if (!Node.bVisible || !Node.bEnabled)
        {
            continue;
        }
        if (UButton* Button = Cast<UButton>(Node.Widget); Button &&
            Button->GetPathName().Equals(Target, ESearchCase::CaseSensitive))
        {
            Button->OnClicked.Broadcast();
            return {true, TEXT("Button clicked")};
        }
        TArray<UWidget*> Children;
        GetWidgetChildren(Node.Widget, Children);
        for (UWidget* Child : Children)
        {
            Pending.Add(VisitChild(Child, Node));
        }
    }
    return {false, TEXT("No visible, enabled button with that target_id")};
}

enum class EAfterReply { None, Reload, Shutdown };

struct FPeer
{
    FSocket* Socket;
    double LastActivity;
    TArray<uint8> Input;
    TArray<uint8> Output;
    int32 Scanned = 0;
    int32 Sent = 0;
    EAfterReply AfterReply = EAfterReply::None;
};

FString EncodeReply(const TSharedPtr<FJsonValue>& Id, const TSharedPtr<FJsonObject>& Result, const FString& Error)
{
    const TSharedRef<FJsonObject> Reply = MakeShared<FJsonObject>();
    Reply->SetField(TEXT("id"), Id.IsValid() ? Id : MakeShared<FJsonValueNull>());
    Reply->SetBoolField(TEXT("ok"), Error.IsEmpty());
    if (Error.IsEmpty())
    {
        Reply->SetObjectField(TEXT("result"), Result);
        Reply->SetField(TEXT("error"), MakeShared<FJsonValueNull>());
    }
    else
    {
        Reply->SetField(TEXT("result"), MakeShared<FJsonValueNull>());
        Reply->SetStringField(TEXT("error"), Error);
    }
    FString Line;
    const auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Line);
    FJsonSerializer::Serialize(Reply, Writer);
    Line.AppendChar(TEXT('\n'));
    return Line;
}
}

class FOpenPlaytestAdapterRuntime : public TSharedFromThis<FOpenPlaytestAdapterRuntime>
{
public:
    FOpenPlaytestAdapterRuntime(UOpenPlaytestAdapterSubsystem* InOwner, FString InToken)
        : Owner(InOwner), Token(MoveTemp(InToken))
    {
    }

    ~FOpenPlaytestAdapterRuntime()
    {
        Stop();
        for (const FPeer& Peer : Peers)
        {
            Sockets->DestroySocket(Peer.Socket);
        }
    }

    bool Start(int32 Port)
    {
        Sockets = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
        if (!Sockets)
        {
            return false;
        }
        const auto Address = Sockets->CreateInternetAddr(FNetworkProtocolTypes::IPv4);
        Address->SetIp(0x7F000001u);
        Address->SetPort(Port);
        Listener = Sockets->CreateSocket(NAME_Stream, TEXT("OpenPlaytestAdapter"), FNetworkProtocolTypes::IPv4);
        if (!Listener || !Listener->SetNonBlocking(true) ||
            !Listener->Bind(*Address) || !Listener->Listen(MaxClients))
        {
            Stop();
            return false;
        }
        if (GLog)
        {
            GLog->AddOutputDevice(&Log);
            bLogRegistered = true;
        }
        Ticker = FTSTicker::GetCoreTicker().AddTicker(
            FTickerDelegate::CreateSP(AsShared(), &FOpenPlaytestAdapterRuntime::Tick));
        return true;
    }

    void Stop()
    {
        if (Ticker.IsValid())
        {
            FTSTicker::RemoveTicker(Ticker);
            Ticker.Reset();
        }
        if (bLogRegistered && GLog)
        {
            GLog->RemoveOutputDevice(&Log);
        }
        bLogRegistered = false;
        if (Listener)
        {
            Sockets->DestroySocket(Listener);
            Listener = nullptr;
        }
    }

    TMap<FString, FOpenPlaytestActionHandler> Actions;

private:
    bool Tick(float)
    {
        check(IsInGameThread());
        const double Now = FPlatformTime::Seconds();
        bool bPending = false;
        while (Peers.Num() < MaxClients && Listener->HasPendingConnection(bPending) && bPending)
        {
            FSocket* Client = Listener->Accept(TEXT("OpenPlaytest RPC peer"));
            if (!Client)
            {
                break;
            }
            if (!Client->SetNonBlocking(true))
            {
                Sockets->DestroySocket(Client);
                break;
            }
            Peers.Add(FPeer{Client, Now});
        }

        for (int32 Index = Peers.Num() - 1; Index >= 0; --Index)
        {
            FPeer& Peer = Peers[Index];
            const bool bKeep = Now - Peer.LastActivity < IdleTimeout && PollPeer(Peer, Now);
            if (!Listener)
            {
                return false;
            }
            if (!bKeep)
            {
                const EAfterReply Command = Peer.AfterReply;
                Sockets->DestroySocket(Peer.Socket);
                Peers.RemoveAtSwap(Index);
                if (Command != EAfterReply::None)
                {
                    RunCommand(Command);
                    return Listener != nullptr;
                }
            }
        }
        return true;
    }

    bool PollPeer(FPeer& Peer, double Now)
    {
        if (Peer.Output.IsEmpty())
        {
            if (!ReadRequest(Peer, Now))
            {
                return false;
            }
            if (Peer.Output.IsEmpty())
            {
                return true;
            }
        }
        int32 Written = 0;
        if (!Peer.Socket->Send(Peer.Output.GetData() + Peer.Sent, Peer.Output.Num() - Peer.Sent, Written))
        {
            return Sockets->GetLastErrorCode() == SE_EWOULDBLOCK;
        }
        if (Written > 0)
        {
            Peer.LastActivity = Now;
            Peer.Sent += Written;
        }
        if (Peer.Sent == Peer.Output.Num())
        {
            Peer.Output.Reset();
            Peer.Sent = 0;
            return Peer.AfterReply == EAfterReply::None;
        }
        return true;
    }

    bool ReadRequest(FPeer& Peer, double Now)
    {
        if (Peer.Scanned == Peer.Input.Num())
        {
            if (!Peer.Socket->Wait(ESocketWaitConditions::WaitForRead, FTimespan::Zero()))
            {
                return true;
            }
            uint8 Buffer[16 * 1024];
            int32 Read = 0;
            if (!Peer.Socket->Recv(Buffer, sizeof(Buffer), Read))
            {
                return false;
            }
            if (Read <= 0)
            {
                return true;
            }
            Peer.LastActivity = Now;
            Peer.Input.Append(Buffer, Read);
        }

        while (Peer.Scanned < Peer.Input.Num() && Peer.Input[Peer.Scanned] != '\n')
        {
            ++Peer.Scanned;
        }
        if (Peer.Scanned >= MaxLineBytes)
        {
            return false;
        }
        if (Peer.Scanned < Peer.Input.Num())
        {
            const FUTF8ToTCHAR Decoded(reinterpret_cast<const ANSICHAR*>(Peer.Input.GetData()), Peer.Scanned);
            HandleRequest(FString(Decoded.Length(), Decoded.Get()), Peer);
            Peer.Input.RemoveAt(0, Peer.Scanned + 1);
            Peer.Scanned = 0;
        }
        return true;
    }

    void HandleRequest(const FString& Line, FPeer& Peer)
    {
        TSharedPtr<FJsonObject> Request;
        TSharedPtr<FJsonValue> Id;
        const TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
        FString Error;
        if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Line), Request) || !Request.IsValid())
        {
            Error = TEXT("Invalid JSON request");
        }
        else
        {
            Id = Request->TryGetField(TEXT("id"));
            FString SuppliedToken;
            FString Method;
            const TSharedPtr<FJsonObject>* Params = nullptr;
            if (!Id.IsValid() || (Id->Type != EJson::String &&
                (Id->Type != EJson::Number || FMath::FloorToDouble(Id->AsNumber()) != Id->AsNumber())))
            {
                Id.Reset();
                Error = TEXT("Invalid request ID");
            }
            else if (Token.IsEmpty() || !Request->TryGetStringField(TEXT("token"), SuppliedToken) ||
                !TokensMatch(Token, SuppliedToken))
            {
                Error = TEXT("Invalid token");
            }
            else if (!Request->TryGetStringField(TEXT("method"), Method) ||
                (Request->HasField(TEXT("params")) && !Request->TryGetObjectField(TEXT("params"), Params)))
            {
                Error = TEXT("Expected a method and parameter object");
            }
            else
            {
                const FJsonObject EmptyParams;
                Error = Dispatch(Method, Params ? *Params->Get() : EmptyParams, *Result, Peer.AfterReply);
            }
        }

        const FString Reply = EncodeReply(Id, Result, Error);
        const FTCHARToUTF8 Encoded(*Reply);
        if (Encoded.Length() <= MaxLineBytes)
        {
            Peer.Output.Append(reinterpret_cast<const uint8*>(Encoded.Get()), Encoded.Length());
        }
        else
        {
            const FString Fallback = EncodeReply(Id, nullptr, TEXT("Result too large"));
            const FTCHARToUTF8 FallbackBytes(*Fallback);
            if (FallbackBytes.Length() <= MaxLineBytes)
            {
                Peer.Output.Append(reinterpret_cast<const uint8*>(FallbackBytes.Get()), FallbackBytes.Length());
            }
            else
            {
                const FString ShortReply = EncodeReply(nullptr, nullptr, TEXT("Result too large"));
                const FTCHARToUTF8 ShortBytes(*ShortReply);
                Peer.Output.Append(reinterpret_cast<const uint8*>(ShortBytes.Get()), ShortBytes.Length());
            }
        }
    }

    FString Dispatch(const FString& Method, const FJsonObject& Params, FJsonObject& Result, EAfterReply& AfterReply)
    {
        UOpenPlaytestAdapterSubsystem* Context = Owner.Get();
        if (!Context)
        {
            return TEXT("Game instance unavailable");
        }
        UWorld* World = Context->GetWorld();
        if (Method.Equals(TEXT("ping"), ESearchCase::CaseSensitive))
        {
            Result.SetBoolField(TEXT("pong"), true);
            Result.SetStringField(TEXT("protocol_version"), TEXT("1.1"));
            Result.SetArrayField(TEXT("capabilities"), {
                MakeShared<FJsonValueString>(TEXT("get_state")),
                MakeShared<FJsonValueString>(TEXT("dump_ui")),
                MakeShared<FJsonValueString>(TEXT("invoke_action")),
                MakeShared<FJsonValueString>(TEXT("drain_errors")),
                MakeShared<FJsonValueString>(TEXT("get_frame_stats")),
                MakeShared<FJsonValueString>(TEXT("reload_or_relogin")),
                MakeShared<FJsonValueString>(TEXT("shutdown")),
                MakeShared<FJsonValueString>(TEXT("capture_frame")),
                MakeShared<FJsonValueString>(TEXT("set_time_scale")),
            });
            Result.SetNumberField(TEXT("pid"), FPlatformProcess::GetCurrentProcessId());
            Result.SetStringField(TEXT("engine"), TEXT("unreal5"));
            Result.SetNumberField(TEXT("ts"), UnixTime());
        }
        else if (Method.Equals(TEXT("get_state"), ESearchCase::CaseSensitive))
        {
            FillState(Context, World, Result);
        }
        else if (Method.Equals(TEXT("dump_ui"), ESearchCase::CaseSensitive))
        {
            double Depth = DefaultDepth;
            if (Params.HasField(TEXT("max_depth")) &&
                (!Params.TryGetNumberField(TEXT("max_depth"), Depth) || !FMath::IsFinite(Depth)))
            {
                return TEXT("Expected a numeric max_depth");
            }
            const auto Roots = World ? ViewportWidgets(Context) : TArray<UUserWidget*>();
            const int32 MaxDepth = static_cast<int32>(FMath::Clamp(Depth, 0.0, 128.0));
            Result.SetArrayField(TEXT("elements"), DescribeUI(Context, Roots, MaxDepth));
        }
        else if (Method.Equals(TEXT("invoke_action"), ESearchCase::CaseSensitive))
        {
            FString Action;
            Params.TryGetStringField(TEXT("action"), Action);
            const FOpenPlaytestActionHandler* Registered = Actions.Find(Action);
            FOpenPlaytestActionResult Outcome{false, FString::Printf(TEXT("Unknown action: %s"), *Action)};
            if (Registered && Registered->IsBound())
            {
                // The callback may replace or remove its registration.
                const FOpenPlaytestActionHandler Handler = *Registered;
                Outcome = Handler.Execute(Params);
            }
            else if (Action.Equals(TEXT("click"), ESearchCase::CaseSensitive) && World)
            {
                FString Target;
                Params.TryGetStringField(TEXT("target_id"), Target);
                Outcome = ClickButton(Context, Target);
            }
            Result.SetBoolField(TEXT("ok"), Outcome.bOk);
            Result.SetStringField(TEXT("detail"), Outcome.Detail);
        }
        else if (Method.Equals(TEXT("drain_errors"), ESearchCase::CaseSensitive))
        {
            Result.SetArrayField(TEXT("errors"), Log.Drain());
        }
        else if (Method.Equals(TEXT("get_frame_stats"), ESearchCase::CaseSensitive))
        {
            const FVector2D Size = World ? UWidgetLayoutLibrary::GetViewportSize(Context) : FVector2D::ZeroVector;
            Result.SetNumberField(TEXT("width"), Size.X);
            Result.SetNumberField(TEXT("height"), Size.Y);
            Result.SetNumberField(TEXT("fps"), FrameRate());
            Result.SetNumberField(TEXT("ts"), UnixTime());
        }
        else if (Method.Equals(TEXT("capture_frame"), ESearchCase::CaseSensitive))
        {
            return CaptureFrame(World, Params, Result);
        }
        else if (Method.Equals(TEXT("set_time_scale"), ESearchCase::CaseSensitive))
        {
            double Scale = 0.0;
            if (!Params.TryGetNumberField(TEXT("scale"), Scale) || !FMath::IsFinite(Scale))
            {
                return TEXT("Expected a finite scale");
            }
            AWorldSettings* WorldSettings = World ? World->GetWorldSettings() : nullptr;
            if (!WorldSettings)
            {
                return TEXT("World settings unavailable");
            }
            const float Applied = WorldSettings->SetTimeDilation(
                static_cast<float>(FMath::Clamp(Scale, 0.1, 10.0)));
            Result.SetBoolField(TEXT("ok"), true);
            Result.SetNumberField(TEXT("scale"), Applied);
        }
        else if (Method.Equals(TEXT("reload_or_relogin"), ESearchCase::CaseSensitive))
        {
            if (!World)
            {
                return TEXT("No map to reload");
            }
            AfterReply = EAfterReply::Reload;
            Result.SetBoolField(TEXT("ok"), true);
        }
        else if (Method.Equals(TEXT("shutdown"), ESearchCase::CaseSensitive))
        {
            AfterReply = EAfterReply::Shutdown;
            Result.SetBoolField(TEXT("ok"), true);
        }
        else
        {
            return FString::Printf(TEXT("Unknown method: %s"), *Method);
        }
        return FString();
    }

    static FString CaptureFrame(UWorld* World, const FJsonObject& Params, FJsonObject& Result)
    {
        check(IsInGameThread());
        double MaxWidth = 960.0;
        FString Format = TEXT("png");
        if ((Params.HasField(TEXT("max_width")) &&
             !Params.TryGetNumberField(TEXT("max_width"), MaxWidth)) ||
            !FMath::IsFinite(MaxWidth) || MaxWidth < 1.0 ||
            (Params.HasField(TEXT("format")) && !Params.TryGetStringField(TEXT("format"), Format)) ||
            Format != TEXT("png"))
        {
            return TEXT("Expected PNG format and a positive max_width");
        }
        UGameViewportClient* Client = World ? World->GetGameViewport() : nullptr;
        FViewport* Viewport = Client ? Client->Viewport : nullptr;
        if (!FApp::CanEverRender() || !Viewport)
        {
            return TEXT("Viewport capture unavailable");
        }
        const FIntPoint Size = Viewport->GetSizeXY();
        TArray<FColor> Pixels;
        if (Size.X <= 0 || Size.Y <= 0 || !Viewport->ReadPixels(Pixels) ||
            static_cast<int64>(Pixels.Num()) != static_cast<int64>(Size.X) * Size.Y)
        {
            return TEXT("Viewport capture unavailable");
        }
        const int32 Width = FMath::Min(Size.X, static_cast<int32>(FMath::Clamp(MaxWidth, 1.0, 960.0)));
        const int32 Height = FMath::Max(1, FMath::RoundToInt(static_cast<double>(Size.Y) * Width / Size.X));
        TArray<FColor> Resized;
        Resized.SetNumUninitialized(Width * Height);
        for (int32 Y = 0; Y < Height; ++Y)
        {
            for (int32 X = 0; X < Width; ++X)
            {
                FColor Pixel = Pixels[(static_cast<int64>(Y) * Size.Y / Height) * Size.X +
                                      static_cast<int64>(X) * Size.X / Width];
                Pixel.A = 255;
                Resized[Y * Width + X] = Pixel;
            }
        }
        TArray<uint8> Png;
        FImageUtils::CompressImageArray(Width, Height, Resized, Png);
        if (Png.IsEmpty())
        {
            return TEXT("PNG encoding failed");
        }
        Result.SetNumberField(TEXT("width"), Width);
        Result.SetNumberField(TEXT("height"), Height);
        Result.SetStringField(TEXT("format"), TEXT("png"));
        Result.SetStringField(TEXT("data_b64"), FBase64::Encode(Png));
        return FString();
    }

    static void FillState(UObject* Context, UWorld* World, FJsonObject& Result)
    {
        Result.SetNumberField(TEXT("ts"), UnixTime());
        Result.SetStringField(TEXT("scene"), World ? UGameplayStatics::GetCurrentLevelName(Context) : FString());
        if (const APawn* Pawn = World ? UGameplayStatics::GetPlayerPawn(Context, 0) : nullptr)
        {
            const FVector Position = Pawn->GetActorLocation();
            Result.SetArrayField(TEXT("position"), Numbers({Position.X, Position.Y, Position.Z}));
        }
        else
        {
            Result.SetField(TEXT("position"), MakeShared<FJsonValueNull>());
        }
        Result.SetNumberField(TEXT("fps"), FrameRate());
        Result.SetNumberField(TEXT("memory_mb"), FPlatformMemory::GetStats().UsedPhysical / 1048576.0);
        const auto Roots = World ? ViewportWidgets(Context) : TArray<UUserWidget*>();
        FJsonValues Panels;
        for (const UUserWidget* Root : Roots)
        {
            if (Root->IsVisible())
            {
                Panels.Add(MakeShared<FJsonValueString>(Root->GetPathName()));
            }
        }
        Result.SetArrayField(TEXT("active_panels"), MoveTemp(Panels));
        Result.SetArrayField(TEXT("ui_tree"), DescribeUI(Context, Roots, DefaultDepth));
        Result.SetObjectField(TEXT("extra"), MakeShared<FJsonObject>());
    }

    void RunCommand(EAfterReply Command)
    {
        UOpenPlaytestAdapterSubsystem* Context = Owner.Get();
        UWorld* World = Context ? Context->GetWorld() : nullptr;
        if (Command == EAfterReply::Reload && World)
        {
            const FString Map = UWorld::StripPIEPrefixFromPackageName(
                World->GetOutermost()->GetName(), World->StreamingLevelsPrefix);
            UGameplayStatics::OpenLevel(Context, FName(*Map));
        }
        else if (Command == EAfterReply::Shutdown)
        {
            if (APlayerController* Controller = World ? UGameplayStatics::GetPlayerController(Context, 0) : nullptr)
            {
                UKismetSystemLibrary::QuitGame(Context, Controller, EQuitPreference::Quit, false);
            }
            else
            {
                FPlatformMisc::RequestExit(false);
            }
        }
    }

    TWeakObjectPtr<UOpenPlaytestAdapterSubsystem> Owner;
    const FString Token;
    ISocketSubsystem* Sockets = nullptr;
    FSocket* Listener = nullptr;
    FTSTicker::FDelegateHandle Ticker;
    TArray<FPeer> Peers;
    FAdapterLog Log;
    bool bLogRegistered = false;
};

#endif // !UE_BUILD_SHIPPING

void UOpenPlaytestAdapterSubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
    Super::Initialize(Collection);
#if !UE_BUILD_SHIPPING
    if (FPlatformMisc::GetEnvironmentVariable(TEXT("OPENPLAYTEST_ADAPTER_ENABLED")) != TEXT("1") &&
        !FParse::Param(FCommandLine::Get(), TEXT("OpenPlaytestAdapter")))
    {
        return;
    }

    FString Token = FPlatformMisc::GetEnvironmentVariable(TEXT("OPENPLAYTEST_ADAPTER_TOKEN"));
    if (Token.IsEmpty())
    {
        UE_LOG(LogTemp, Warning, TEXT("OpenPlaytest adapter requires a non-empty OPENPLAYTEST_ADAPTER_TOKEN"));
        return;
    }
    int32 Port = DefaultPort;
    const FString PortOverride = FPlatformMisc::GetEnvironmentVariable(TEXT("OPENPLAYTEST_ADAPTER_PORT"));
    if (!PortOverride.IsEmpty() &&
        (!LexTryParseString(Port, *PortOverride) || Port < 1 || Port > 65535))
    {
        UE_LOG(LogTemp, Warning, TEXT("Invalid OPENPLAYTEST_ADAPTER_PORT"));
        return;
    }

    Runtime = MakeShared<FOpenPlaytestAdapterRuntime>(this, MoveTemp(Token));
    if (!Runtime->Start(Port))
    {
        UE_LOG(LogTemp, Warning, TEXT("OpenPlaytest adapter could not listen on 127.0.0.1:%d"), Port);
        Runtime.Reset();
    }
#endif
}

void UOpenPlaytestAdapterSubsystem::Deinitialize()
{
#if !UE_BUILD_SHIPPING
    if (Runtime)
    {
        Runtime->Stop();
        Runtime.Reset();
    }
#endif
    Super::Deinitialize();
}

void UOpenPlaytestAdapterSubsystem::RegisterAction(const FString& Name, FOpenPlaytestActionHandler Handler)
{
#if !UE_BUILD_SHIPPING
    check(IsInGameThread());
    if (Runtime && !Name.IsEmpty())
    {
        if (Handler.IsBound())
        {
            Runtime->Actions.Add(Name, MoveTemp(Handler));
        }
        else
        {
            Runtime->Actions.Remove(Name);
        }
    }
#endif
}
