using UnityEngine;

#if DEVELOPMENT_BUILD || UNITY_EDITOR
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using UnityEngine.EventSystems;
using UnityEngine.Profiling;
using UnityEngine.SceneManagement;
using UnityEngine.UI;
#endif

public sealed class OpenPlaytestAdapter : MonoBehaviour
{
#if DEVELOPMENT_BUILD || UNITY_EDITOR
    private const int Port = 19731;
    private const int MaxLine = 4 * 1024 * 1024;
    private const int MaxClients = 16;
    private const int MaxErrors = 256;
    private const int MaxUnauthenticated = 4;
    private const int PreAuthLine = 64 * 1024;
    private const long PreAuthMs = 3000;
    private const long IdleMs = 10000;
    private const int FrameBytes = 256 * 1024;
    private const int FrameRequests = 8;
    private const int MaxCaptureSide = 960;
    private const long MaxSourcePixels = 16L * 1024 * 1024;
    private const int MaxLogFieldBytes = 4096;
    private const int MaxLogBytes = 2 * 1024 * 1024;
    private const int LogBatchBytes = 512 * 1024;
    private const string OversizedReply =
        "{\"id\":null,\"ok\":false,\"error\":\"Response exceeds max message size\"}\n";
    private static readonly System.Diagnostics.Stopwatch Clock = System.Diagnostics.Stopwatch.StartNew();
    private static readonly Encoding Utf8 = new UTF8Encoding(false, true);

    private TcpListener listener;
    private byte[] token;
    private Client captureOwner;
    private bool quitRequested;
    private readonly List<Client> clients = new List<Client>();
    private readonly Queue<byte[]> errors = new Queue<byte[]>();
    private int errorBytes;
    private readonly Dictionary<string, Func<ActionParameters, ActionResult>> actions =
        new Dictionary<string, Func<ActionParameters, ActionResult>>();

    private sealed class Client
    {
        public TcpClient Socket;
        public long ConnectedMs;
        public long LastActivityMs;
        public long OutputStartedMs;
        public bool Authenticated;
        public Coroutine PendingCapture;
        public bool Failed;
        public bool QuitAfterReply;
        public byte[] Output;
        public int Sent;
        public readonly byte[] Input = new byte[16384];
        public int ReadOffset;
        public int ReadEnd;
        public readonly List<byte> Line = new List<byte>();
    }

    [Serializable]
    public sealed class ActionParameters
    {
        public int max_depth = 6;
        public int max_width = 960;
        public string format = "png";
        public float scale = float.NaN;
        public string action = "";
        public string target_id = "";
    }

    [Serializable]
    public sealed class ActionResult
    {
        public bool ok;
        public string detail;
    }

    [Serializable]
    private sealed class Ping
    {
        public bool pong = true;
        public string protocol_version = "1.1";
        public string[] capabilities =
        {
            "get_state", "dump_ui", "invoke_action", "drain_errors",
            "get_frame_stats", "reload_or_relogin", "shutdown",
            "capture_frame", "set_time_scale",
        };
        public int pid;
        public string engine = "unity";
        public double ts;
    }

    [Serializable]
    private sealed class State
    {
        public double ts;
        public string scene;
        public float fps;
        public double memory_mb;
        public string[] active_panels = Array.Empty<string>();
    }

    [Serializable]
    private sealed class FrameStats
    {
        public double ts;
        public int width, height;
        public float fps;
    }

    [Serializable]
    private sealed class CapturedFrame
    {
        public int width, height;
        public string format = "png";
        public string data_b64;
    }

    [Serializable]
    private sealed class TimeScaleResult
    {
        public bool ok = true;
        public float scale;
    }

    [Serializable]
    private sealed class Element
    {
        public string id, role, name, text;
        public bool visible, enabled;
        public int[] bounds;
        public List<Element> children = new List<Element>();
    }

    [Serializable]
    private sealed class UiDump
    {
        public List<Element> elements = new List<Element>();
    }

    [Serializable]
    private sealed class ErrorEvent
    {
        public double ts;
        public string source, level, message, stack, raw_line;
    }

    [Serializable]
    private sealed class JsonString
    {
        public string value;
    }

    private static double Now()
    {
        return DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;
    }

    private static float FramesPerSecond =>
        Time.unscaledDeltaTime > 0f ? 1f / Time.unscaledDeltaTime : 0f;

    private void OnEnable()
    {
        quitRequested = false;
        if (Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_ENABLED") != "1")
            return;

        string configuredToken = Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_TOKEN");
        if (string.IsNullOrEmpty(configuredToken))
        {
            Debug.LogWarning("OpenPlaytest adapter requires a non-empty OPENPLAYTEST_ADAPTER_TOKEN.");
            return;
        }
        token = Utf8.GetBytes(configuredToken);
        string portOverride = Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_PORT");
        int port = Port;
        if (!string.IsNullOrEmpty(portOverride) &&
            (!int.TryParse(portOverride.TrimStart('0'), NumberStyles.None, CultureInfo.InvariantCulture, out port) ||
             port < 1 || port > 65535))
        {
            Debug.LogError("Invalid OPENPLAYTEST_ADAPTER_PORT; expected a port from 1 to 65535.");
            return;
        }
        listener = new TcpListener(IPAddress.Loopback, port);
        try
        {
            listener.Start(MaxClients);
            Application.logMessageReceived += RecordLog;
        }
        catch (SocketException exception)
        {
            listener.Stop();
            listener = null;
            Debug.LogWarning("OpenPlaytest listener could not start: " + exception.Message);
        }
    }

    private void OnDisable()
    {
        Application.logMessageReceived -= RecordLog;
        foreach (Client client in clients)
            CloseClient(client);
        clients.Clear();
        captureOwner = null;
        listener?.Stop();
        listener = null;
    }

    private void Update()
    {
        TcpListener currentListener = listener;
        if (currentListener == null)
            return;

        long now = Clock.ElapsedMilliseconds;
        int unauthenticated = 0;
        for (int index = clients.Count - 1; index >= 0; --index)
        {
            Client client = clients[index];
            if (now - client.LastActivityMs >= IdleMs ||
                (!client.Authenticated && now - client.ConnectedMs >= PreAuthMs) ||
                (client.Output != null && now - client.OutputStartedMs >= IdleMs))
                RemoveClient(index);
            else if (!client.Authenticated)
                ++unauthenticated;
        }

        for (int attempt = 0; attempt < MaxClients && currentListener.Pending(); ++attempt)
        {
            TcpClient socket = currentListener.AcceptTcpClient();
            if (clients.Count >= MaxClients || unauthenticated >= MaxUnauthenticated)
            {
                socket.Close();
                continue;
            }
            socket.NoDelay = true;
            socket.Client.Blocking = false;
            clients.Add(new Client { Socket = socket, ConnectedMs = now, LastActivityMs = now });
            ++unauthenticated;
        }

        int bytes = FrameBytes;
        int requests = FrameRequests;
        long deadline = Clock.ElapsedTicks + System.Diagnostics.Stopwatch.Frequency / 500;
        for (int remaining = clients.Count; remaining > 0 && bytes > 0 && Clock.ElapsedTicks < deadline; --remaining)
        {
            Client client = clients[0];
            bool keep = Poll(client, ref bytes, ref requests);
            if (!isActiveAndEnabled || listener != currentListener)
                return;
            if (keep)
            {
                clients.RemoveAt(0);
                clients.Add(client);
            }
            else
                RemoveClient(0);

            if (quitRequested)
            {
#if UNITY_EDITOR
                UnityEditor.EditorApplication.isPlaying = false;
#else
                Application.Quit();
#endif
                return;
            }
        }
    }

    private void RemoveClient(int index)
    {
        CloseClient(clients[index]);
        clients.RemoveAt(index);
    }

    private void CloseClient(Client client)
    {
        if (client.PendingCapture != null)
            StopCoroutine(client.PendingCapture);
        if (captureOwner == client)
            captureOwner = null;
        client.Socket.Close();
    }

    private bool Poll(Client client, ref int bytes, ref int requests)
    {
        if (client.Failed)
            return false;
        if (client.PendingCapture != null)
            return true;

        Socket socket = client.Socket.Client;
        try
        {
            if (client.Output != null)
            {
                int count = Math.Min(Math.Min(bytes, 65536), client.Output.Length - client.Sent);
                int sent = socket.Send(client.Output, client.Sent, count, SocketFlags.None, out SocketError error);
                if (error != SocketError.Success)
                    return error == SocketError.WouldBlock;
                bytes -= sent;
                client.Sent += sent;
                if (sent > 0)
                    client.LastActivityMs = Clock.ElapsedMilliseconds;
                if (client.Sent == client.Output.Length)
                {
                    client.Output = null;
                    client.Sent = 0;
                    if (client.QuitAfterReply)
                        quitRequested = true;
                }
                return true;
            }

            if (requests <= 0)
                return true;

            int limit = client.Authenticated ? MaxLine : PreAuthLine;
            if (client.ReadOffset == client.ReadEnd)
            {
                int count = Math.Min(Math.Min(bytes, client.Input.Length), limit - client.Line.Count);
                int read = socket.Receive(client.Input, 0, count, SocketFlags.None, out SocketError error);
                if (error != SocketError.Success)
                    return error == SocketError.WouldBlock;
                if (read == 0)
                    return false;
                client.ReadOffset = 0;
                client.ReadEnd = read;
                client.LastActivityMs = Clock.ElapsedMilliseconds;
                bytes -= read;
            }

            while (client.ReadOffset < client.ReadEnd)
            {
                byte current = client.Input[client.ReadOffset++];
                if (current != '\n')
                {
                    client.Line.Add(current);
                    if (client.Line.Count >= limit)
                        return false;
                    continue;
                }

                string line = Utf8.GetString(client.Line.ToArray());
                client.Line.Clear();
                if (client.Line.Capacity > PreAuthLine)
                    client.Line.Capacity = 0;
                --requests;
                Respond(client, line);
                return true;
            }
            return true;
        }
        catch (SocketException) { return false; }
        catch (ObjectDisposedException) { return false; }
        catch (DecoderFallbackException) { return false; }
    }

    private static bool ConstantTimeEquals(byte[] expected, byte[] supplied)
    {
        int difference = expected.Length ^ supplied.Length;
        for (int index = 0; index < expected.Length; ++index)
            difference |= expected[index] ^ (index < supplied.Length ? supplied[index] : 0);
        return difference == 0;
    }

    private bool QueueReply(Client client, string id, string result, string error = null)
    {
        if (listener == null || !clients.Contains(client))
            return false;

        string response = Reply(id, result, error);
        if (Encoding.UTF8.GetByteCount(response) > MaxLine)
            response = OversizedReply;
        byte[] encoded = Encoding.UTF8.GetBytes(response);
        if (encoded.Length > MaxLine || client.Output != null)
        {
            client.Failed = true;
            return false;
        }
        client.Output = encoded;
        client.OutputStartedMs = Clock.ElapsedMilliseconds;
        return true;
    }

    private void Respond(Client client, string line)
    {
        string id = null;
        try
        {
            var fields = new WireJson(line).ReadFields("id", "token", "method", "params");
            string requestId = ReadString(fields, "id");
            if (requestId == null || Utf8.GetByteCount(requestId) > 128)
            {
                QueueReply(client, null, null, "Invalid request ID");
                return;
            }
            id = requestId;
            string suppliedToken = ReadString(fields, "token");
            if (suppliedToken == null || !ConstantTimeEquals(token, Utf8.GetBytes(suppliedToken)))
            {
                QueueReply(client, id, null, "Invalid token");
                return;
            }
            client.Authenticated = true;

            string method = ReadString(fields, "method");
            string rawParams = fields.TryGetValue("params", out string value) ? value : "{}";
            if (method == null || rawParams[0] != '{')
            {
                QueueReply(client, id, null, "Expected a method and parameter object");
                return;
            }
            var parameters = new ActionParameters();
            switch (method)
            {
                case "capture_frame":
                {
                    var args = new WireJson(rawParams).ReadFields("max_width", "format");
                    double width = ReadNumber(args, "max_width", 960);
                    if (width < 1 || Math.Floor(width) != width)
                        throw new ArgumentException("Expected a positive integer max_width");
                    parameters.max_width = (int)Math.Min(width, MaxCaptureSide);
                    if (args.ContainsKey("format"))
                        parameters.format = ReadString(args, "format");
                    if (parameters.format != "png")
                        throw new ArgumentException("Only PNG capture is supported");
                    if (captureOwner != null)
                    {
                        QueueReply(client, id, null, "Capture already in progress");
                        return;
                    }
                    if (Application.isBatchMode)
                        throw new InvalidOperationException("Viewport capture unavailable");
                    client.PendingCapture = StartCoroutine(RespondWithCapture(client, id, parameters));
                    captureOwner = client;
                    return;
                }
                case "dump_ui":
                    parameters.max_depth = (int)Math.Min(64, Math.Max(0,
                        ReadNumber(new WireJson(rawParams).ReadFields("max_depth"), "max_depth", 6)));
                    break;
                case "set_time_scale":
                    parameters.scale = (float)Math.Min(20, Math.Max(0.05,
                        ReadNumber(new WireJson(rawParams).ReadFields("scale"), "scale", double.NaN)));
                    break;
                case "invoke_action":
                    parameters = JsonUtility.FromJson<ActionParameters>(rawParams);
                    break;
                case "drain_errors":
                    DrainErrors(client, id);
                    return;
                case "shutdown":
                    client.QuitAfterReply = true;
                    QueueReply(client, id, "{\"ok\":true}");
                    return;
            }
            string result = RunMethod(method, parameters);
            QueueReply(client, id, result, result == null ? "Unknown method" : null);
        }
        catch (Exception exception)
        {
            QueueReply(client, id, null, exception.GetType().Name + ": " + exception.Message);
        }
    }

    private IEnumerator RespondWithCapture(Client client, string id, ActionParameters parameters)
    {
        yield return new WaitForEndOfFrame();
        if (listener == null || captureOwner != client || !clients.Contains(client))
            yield break;
        try
        {
            QueueReply(client, id, JsonUtility.ToJson(CaptureFrame(parameters)));
        }
        catch (Exception exception)
        {
            QueueReply(client, id, null, exception.GetType().Name + ": " + exception.Message);
        }
        finally
        {
            client.PendingCapture = null;
            if (captureOwner == client)
                captureOwner = null;
        }
    }

    private static string ReadString(Dictionary<string, string> fields, string key)
    {
        return fields.TryGetValue(key, out string raw) && raw[0] == '"'
            ? JsonUtility.FromJson<JsonString>("{\"value\":" + raw + "}").value
            : null;
    }

    private static double ReadNumber(Dictionary<string, string> fields, string key, double fallback)
    {
        double number = fallback;
        if ((!fields.TryGetValue(key, out string raw) ||
             double.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out number)) &&
            !double.IsNaN(number) && !double.IsInfinity(number))
            return number;
        throw new ArgumentException("Expected a finite numeric " + key);
    }

    // Preserve JSON value types before JsonUtility populates game-specific action fields.
    private sealed class WireJson
    {
        private readonly string text;
        private int offset;

        public WireJson(string text) { this.text = text; }

        public Dictionary<string, string> ReadFields(params string[] keys)
        {
            var fields = new Dictionary<string, string>(StringComparer.Ordinal);
            Require('{');
            if (!Take('}'))
            {
                do
                {
                    Space();
                    int keyStart = offset;
                    SkipString();
                    // Selected keys have at most nine ASCII characters. Each may use a six-character Unicode escape.
                    string key = null;
                    if (offset - keyStart <= 56)
                    {
                        string rawKey = text.Substring(keyStart, offset - keyStart);
                        key = JsonUtility.FromJson<JsonString>("{\"value\":" + rawKey + "}").value;
                    }
                    Require(':');
                    Space();
                    int start = offset;
                    SkipValue(0);
                    if (Array.IndexOf(keys, key) >= 0)
                        fields[key] = text.Substring(start, offset - start);
                } while (Take(','));
                Require('}');
            }
            Space();
            if (offset != text.Length)
                throw InvalidJson();
            return fields;
        }

        private void SkipValue(int depth)
        {
            Space();
            if (depth >= 128 || offset >= text.Length)
                throw InvalidJson();
            switch (text[offset])
            {
                case '"':
                    SkipString();
                    return;
                case '{':
                    ++offset;
                    if (Take('}')) return;
                    do
                    {
                        Space();
                        SkipString();
                        Require(':');
                        SkipValue(depth + 1);
                    } while (Take(','));
                    Require('}');
                    return;
                case '[':
                    ++offset;
                    if (Take(']')) return;
                    do { SkipValue(depth + 1); } while (Take(','));
                    Require(']');
                    return;
                case 't': Literal("true"); return;
                case 'f': Literal("false"); return;
                case 'n': Literal("null"); return;
                default:
                    SkipNumber();
                    return;
            }
        }

        private void SkipString()
        {
            if (!Consume('"'))
                throw InvalidJson();
            while (offset < text.Length)
            {
                char current = text[offset++];
                if (current == '"') return;
                if (current < ' ') throw InvalidJson();
                if (current != '\\') continue;
                if (offset >= text.Length) throw InvalidJson();
                char escape = text[offset++];
                if (escape == 'u')
                {
                    for (int i = 0; i < 4; ++i)
                    {
                        if (offset >= text.Length || !Uri.IsHexDigit(text[offset++]))
                            throw InvalidJson();
                    }
                }
                else if ("\"\\/bfnrt".IndexOf(escape) < 0)
                    throw InvalidJson();
            }
            throw InvalidJson();
        }

        private void SkipNumber()
        {
            Consume('-');
            if (!Consume('0')) Digits();
            if (Consume('.')) Digits();
            if (Consume('e') || Consume('E'))
            {
                if (!Consume('+')) Consume('-');
                Digits();
            }
        }

        private void Digits()
        {
            int start = offset;
            while (offset < text.Length && text[offset] >= '0' && text[offset] <= '9')
                ++offset;
            if (offset == start) throw InvalidJson();
        }

        private void Literal(string value)
        {
            if (text.Length - offset < value.Length ||
                string.CompareOrdinal(text, offset, value, 0, value.Length) != 0)
                throw InvalidJson();
            offset += value.Length;
        }

        private void Space()
        {
            while (offset < text.Length && " \t\r\n".IndexOf(text[offset]) >= 0)
                ++offset;
        }

        private bool Consume(char value)
        {
            if (offset >= text.Length || text[offset] != value) return false;
            ++offset;
            return true;
        }

        private bool Take(char value) { Space(); return Consume(value); }

        private void Require(char value)
        {
            if (!Take(value)) throw InvalidJson();
        }

        private static ArgumentException InvalidJson() => new ArgumentException("Invalid JSON request");
    }

    private static string Quote(string value)
    {
        if (value == null)
            return "null";
        const string prefix = "{\"value\":";
        string json = JsonUtility.ToJson(new JsonString { value = value });
        return json.Substring(prefix.Length, json.Length - prefix.Length - 1);
    }

    private static string Reply(string id, string result, string error = null)
    {
        return "{\"id\":" + Quote(id) + ",\"ok\":" + (error == null ? "true" : "false") +
               ",\"result\":" + (result ?? "null") + ",\"error\":" + Quote(error) + "}\n";
    }

    private string RunMethod(string method, ActionParameters parameters)
    {
        switch (method)
        {
            case "ping":
                using (var process = System.Diagnostics.Process.GetCurrentProcess())
                    return JsonUtility.ToJson(new Ping { ts = Now(), pid = process.Id });
            case "get_state":
                return JsonUtility.ToJson(new State
                {
                    ts = Now(),
                    scene = SceneManager.GetActiveScene().name,
                    fps = FramesPerSecond,
                    memory_mb = Profiler.GetTotalAllocatedMemoryLong() / 1048576.0,
                });
            case "dump_ui":
            {
                var dump = new UiDump();
                foreach (Canvas canvas in FindObjectsOfType<Canvas>())
                    if (canvas.isRootCanvas)
                        Collect(canvas.transform, parameters.max_depth, dump.elements);
                return JsonUtility.ToJson(dump);
            }
            case "invoke_action":
                return JsonUtility.ToJson(InvokeAction(parameters));
            case "get_frame_stats":
                return JsonUtility.ToJson(new FrameStats
                {
                    ts = Now(),
                    width = Screen.width,
                    height = Screen.height,
                    fps = FramesPerSecond,
                });
            case "set_time_scale":
                Time.timeScale = parameters.scale;
                return JsonUtility.ToJson(new TimeScaleResult { scale = Time.timeScale });
            case "reload_or_relogin":
                SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex);
                return JsonUtility.ToJson(new ActionResult { ok = true, detail = "Reloaded active scene" });
            default:
                return null;
        }
    }

    private static CapturedFrame CaptureFrame(ActionParameters parameters)
    {
        if (parameters.format != "png" || parameters.max_width < 1)
            throw new ArgumentException("Expected PNG format and a positive max_width");
        if (Application.isBatchMode || Screen.width <= 0 || Screen.height <= 0)
            throw new InvalidOperationException("Viewport capture unavailable");
        if ((long)Screen.width * Screen.height > MaxSourcePixels)
            throw new InvalidOperationException("Viewport exceeds capture pixel budget");
        Texture2D source = null;
        Texture2D resized = null;
        try
        {
            source = ScreenCapture.CaptureScreenshotAsTexture();
            if (source == null)
                throw new InvalidOperationException("Viewport capture unavailable");
            double factor = Math.Min(1, Math.Min((double)parameters.max_width / source.width,
                                                (double)MaxCaptureSide / source.height));
            int width = Math.Max(1, (int)Math.Floor(source.width * factor));
            int height = Math.Max(1, (int)Math.Floor(source.height * factor));
            Texture2D image = source;
            if (width != source.width || height != source.height)
            {
                resized = new Texture2D(width, height, TextureFormat.RGB24, false);
                Color32[] pixels = source.GetPixels32();
                var output = new Color32[width * height];
                for (int y = 0; y < height; ++y)
                    for (int x = 0; x < width; ++x)
                        output[y * width + x] = pixels[(y * source.height / height) * source.width +
                                                       x * source.width / width];
                resized.SetPixels32(output);
                resized.Apply();
                image = resized;
            }
            byte[] png = image.EncodeToPNG();
            if (png == null || png.Length == 0)
                throw new InvalidOperationException("PNG encoding failed");
            return new CapturedFrame
            {
                width = image.width, height = image.height,
                data_b64 = Convert.ToBase64String(png),
            };
        }
        finally
        {
            if (resized != null) Destroy(resized);
            if (source != null) Destroy(source);
        }
    }

    private static string Id(Transform node)
    {
        return node.parent == null
            ? node.gameObject.scene.name + "/" + node.name + "[" + node.GetSiblingIndex() + "]"
            : Id(node.parent) + "/" + node.name + "[" + node.GetSiblingIndex() + "]";
    }

    private static int[] Bounds(RectTransform rect)
    {
        var corners = new Vector3[4];
        rect.GetWorldCorners(corners);
        Canvas canvas = rect.GetComponentInParent<Canvas>(true);
        Camera camera = canvas.renderMode == RenderMode.ScreenSpaceOverlay
            ? null
            : canvas.worldCamera;
        Vector2 min = new Vector2(float.PositiveInfinity, float.PositiveInfinity);
        Vector2 max = new Vector2(float.NegativeInfinity, float.NegativeInfinity);
        foreach (Vector3 corner in corners)
        {
            Vector2 screen = RectTransformUtility.WorldToScreenPoint(camera, corner);
            min = Vector2.Min(min, screen);
            max = Vector2.Max(max, screen);
        }
        return new[] { Mathf.RoundToInt(min.x), Mathf.RoundToInt(Screen.height - max.y),
                       Mathf.RoundToInt(max.x - min.x), Mathf.RoundToInt(max.y - min.y) };
    }

    private static void Collect(Transform node, int depth, List<Element> output)
    {
        if (depth == 0)
            return;
        if (node is RectTransform rect)
        {
            var selectable = node.GetComponent<Selectable>();
            var label = node.GetComponent<Text>();
            string role = selectable is Button ? "button" :
                          selectable is Toggle ? "toggle" :
                          selectable is InputField ? "input" :
                          label != null ? "label" : "panel";
            var element = new Element
            {
                id = Id(node),
                role = role,
                name = node.name,
                text = label != null ? label.text : "",
                visible = node.gameObject.activeInHierarchy,
                enabled = selectable == null || selectable.IsInteractable(),
                bounds = Bounds(rect),
            };
            output.Add(element);
            output = element.children;
            --depth;
        }
        foreach (Transform child in node)
            Collect(child, depth, output);
    }

    public void RegisterAction(string name, Func<ActionParameters, ActionResult> callback)
    {
        actions[name] = callback;
    }

    private ActionResult InvokeAction(ActionParameters parameters)
    {
        if (parameters.action != null && actions.TryGetValue(parameters.action, out var action))
            return action(parameters);
        if (parameters.action == "click")
        {
            foreach (Button button in FindObjectsOfType<Button>())
            {
                if (Id(button.transform) == parameters.target_id &&
                    button.isActiveAndEnabled && button.IsInteractable())
                {
                    button.OnSubmit(new BaseEventData(EventSystem.current));
                    return new ActionResult { ok = true, detail = "Pressed " + button.name };
                }
            }
        }
        return new ActionResult { ok = false, detail = "Unsupported action or target" };
    }

    private static string BoundLogField(string value)
    {
        value = value ?? "";
        int end = Math.Min(value.Length, MaxLogFieldBytes);
        // Drop an incomplete surrogate pair when truncating a UTF-16 string.
        if (end > 0 && char.IsHighSurrogate(value[end - 1]))
            --end;
        byte[] bytes = Encoding.UTF8.GetBytes(value.Substring(0, end));
        if (bytes.Length <= MaxLogFieldBytes)
            return Utf8.GetString(bytes);
        end = MaxLogFieldBytes;
        while ((bytes[end] & 0xc0) == 0x80)
            --end;
        return Utf8.GetString(bytes, 0, end);
    }

    private void RecordLog(string message, string stack, LogType type)
    {
        if (type != LogType.Error && type != LogType.Exception && type != LogType.Assert)
            return;
        message = BoundLogField(message);
        byte[] entry = Utf8.GetBytes(JsonUtility.ToJson(new ErrorEvent
        {
            ts = Now(), source = "client", level = "ERROR",
            message = message, stack = BoundLogField(stack), raw_line = message,
        }));
        while (errors.Count >= MaxErrors || errorBytes + entry.Length + 1 > MaxLogBytes)
            errorBytes -= errors.Dequeue().Length + 1;
        errors.Enqueue(entry);
        errorBytes += entry.Length + 1;
    }

    private void DrainErrors(Client client, string id)
    {
        var payload = new StringBuilder("{\"errors\":[");
        int bytes = 0;
        int count = 0;
        foreach (byte[] entry in errors)
        {
            if (bytes + entry.Length + 1 > LogBatchBytes)
                break;
            if (count > 0)
                payload.Append(',');
            payload.Append(Utf8.GetString(entry));
            bytes += entry.Length + 1;
            ++count;
        }
        payload.Append("]}");
        string result = payload.ToString();
        if (Utf8.GetByteCount(Reply(id, result)) > MaxLine)
        {
            QueueReply(client, null, null, "Response exceeds max message size");
            return;
        }
        if (!QueueReply(client, id, result))
            return;
        for (int index = 0; index < count; ++index)
            errorBytes -= errors.Dequeue().Length + 1;
    }
#endif
}
