using UnityEngine;

#if DEVELOPMENT_BUILD || UNITY_EDITOR
using System;
using System.Collections;
using System.Collections.Generic;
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
    private static readonly Encoding Utf8 = new UTF8Encoding(false, true);

    private TcpListener listener;
    private string token;
    private bool quitRequested;
    private readonly byte[] readBuffer = new byte[16384];
    private readonly List<Client> clients = new List<Client>();
    private readonly Queue<ErrorEvent> errors = new Queue<ErrorEvent>();
    private readonly Dictionary<string, Func<ActionParameters, ActionResult>> actions =
        new Dictionary<string, Func<ActionParameters, ActionResult>>();

    private sealed class Client
    {
        public TcpClient Socket;
        public bool Failed;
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
    private sealed class Request
    {
        public string id;
        public string token;
        public string method;
        public ActionParameters @params;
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
    private sealed class ErrorDump
    {
        public ErrorEvent[] errors;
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

        token = Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_TOKEN") ?? "";
        if (string.IsNullOrEmpty(token))
        {
            Debug.LogWarning("OpenPlaytest adapter requires a non-empty OPENPLAYTEST_ADAPTER_TOKEN.");
            return;
        }
        string portOverride = Environment.GetEnvironmentVariable("OPENPLAYTEST_ADAPTER_PORT");
        int port = int.TryParse(portOverride, out int parsedPort) && parsedPort >= 1 && parsedPort <= 65535
            ? parsedPort
            : Port;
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
            client.Socket.Close();
        clients.Clear();
        listener?.Stop();
        listener = null;
    }

    private void Update()
    {
        if (listener == null)
            return;
        while (clients.Count < MaxClients && listener.Pending())
        {
            TcpClient socket = listener.AcceptTcpClient();
            socket.NoDelay = true;
            socket.SendTimeout = 100;
            clients.Add(new Client { Socket = socket });
        }
        for (int index = clients.Count - 1; index >= 0; --index)
        {
            Client client = clients[index];
            if (!Poll(client))
            {
                client.Socket.Close();
                clients.RemoveAt(index);
            }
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

    private bool Poll(Client client)
    {
        if (client.Failed)
            return false;
        try
        {
            NetworkStream stream = client.Socket.GetStream();
            if (!stream.DataAvailable)
                return !client.Socket.Client.Poll(0, SelectMode.SelectRead);
            int count = stream.Read(readBuffer, 0, readBuffer.Length);
            for (int index = 0; index < count; ++index)
            {
                byte current = readBuffer[index];
                if (current != '\n')
                {
                    if (client.Line.Count >= MaxLine - 1)
                        return false;
                    client.Line.Add(current);
                    continue;
                }
                string line = Utf8.GetString(client.Line.ToArray());
                client.Line.Clear();
                StartCoroutine(Respond(client, line));
                if (quitRequested)
                    break;
            }
            return count > 0;
        }
        catch (System.IO.IOException) { return false; }
        catch (SocketException) { return false; }
        catch (DecoderFallbackException) { return false; }
    }

    private IEnumerator Respond(Client client, string line)
    {
        Request request = null;
        try { request = JsonUtility.FromJson<Request>(line); }
        catch (ArgumentException) { }
        // Poll and this coroutine run on Unity's main thread. Read the rendered
        // viewport only after cameras and overlay UI have finished rendering.
        if (request != null && request.method == "capture_frame" &&
            !string.IsNullOrEmpty(token) && string.Equals(token, request.token, StringComparison.Ordinal) &&
            !Application.isBatchMode)
            yield return new WaitForEndOfFrame();
        if (listener == null || !clients.Contains(client))
            yield break;
        try
        {
            byte[] response = Utf8.GetBytes(Dispatch(line));
            client.Socket.GetStream().Write(response, 0, response.Length);
        }
        catch (System.IO.IOException) { client.Failed = true; }
        catch (SocketException) { client.Failed = true; }
        catch (ObjectDisposedException) { client.Failed = true; }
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

    private string Dispatch(string line)
    {
        Request request;
        try { request = JsonUtility.FromJson<Request>(line); }
        catch (ArgumentException) { return Reply(null, null, "Invalid JSON request"); }
        if (request == null || request.id == null || string.IsNullOrEmpty(request.method))
            return Reply(null, null, "Invalid request");
        if (string.IsNullOrEmpty(token) || !string.Equals(token, request.token, StringComparison.Ordinal))
            return Reply(request.id, null, "Invalid token");
        try
        {
            var parameters = new ActionParameters();
            if (request.@params != null)
                parameters = request.@params;
            string result = RunMethod(request.method, parameters);
            if (result == null)
                return Reply(request.id, null, "Unknown method");
            string response = Reply(request.id, result);
            return Utf8.GetByteCount(response) <= MaxLine
                ? response
                : Reply(request.id, null, "Result too large");
        }
        catch (Exception exception)
        {
            return Reply(request.id, null, exception.GetType().Name + ": " + exception.Message);
        }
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
                var dump = new UiDump();
                foreach (Canvas canvas in FindObjectsOfType<Canvas>())
                    if (canvas.isRootCanvas)
                        Collect(canvas.transform, Mathf.Clamp(parameters.max_depth, 0, 32),
                                dump.elements);
                return JsonUtility.ToJson(dump);
            case "invoke_action":
                return JsonUtility.ToJson(InvokeAction(parameters));
            case "drain_errors":
                var pending = new ErrorDump { errors = errors.ToArray() };
                string payload = JsonUtility.ToJson(pending);
                errors.Clear();
                return payload;
            case "get_frame_stats":
                return JsonUtility.ToJson(new FrameStats
                {
                    ts = Now(),
                    width = Screen.width,
                    height = Screen.height,
                    fps = FramesPerSecond,
                });
            case "capture_frame":
                return JsonUtility.ToJson(CaptureFrame(parameters));
            case "set_time_scale":
                if (float.IsNaN(parameters.scale) || float.IsInfinity(parameters.scale))
                    throw new ArgumentException("Expected a finite scale");
                Time.timeScale = Mathf.Clamp(parameters.scale, 0.1f, 10f);
                return JsonUtility.ToJson(new TimeScaleResult { scale = Time.timeScale });
            case "reload_or_relogin":
                SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex);
                return JsonUtility.ToJson(new ActionResult { ok = true, detail = "Reloaded active scene" });
            case "shutdown":
                quitRequested = true;
                return "{\"ok\":true}";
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
        Texture2D source = null;
        Texture2D resized = null;
        try
        {
            source = ScreenCapture.CaptureScreenshotAsTexture();
            if (source == null)
                throw new InvalidOperationException("Viewport capture unavailable");
            int width = Mathf.Min(source.width, Mathf.Clamp(parameters.max_width, 1, 960));
            int height = Mathf.Max(1, Mathf.RoundToInt(source.height * (float)width / source.width));
            Texture2D image = source;
            if (width != source.width)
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

    private void RecordLog(string message, string stack, LogType type)
    {
        if (type != LogType.Error && type != LogType.Exception && type != LogType.Assert)
            return;
        if (errors.Count == MaxErrors)
            errors.Dequeue();
        errors.Enqueue(new ErrorEvent
        {
            ts = Now(), source = "client", level = "ERROR",
            message = message, stack = stack, raw_line = message,
        });
    }
#endif
}
