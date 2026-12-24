// Copyright (c) 2026 Onyekwere Ezekiel
// Proprietary software. All Rights Reserved.

using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Windows.Forms;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        if (args.Length != 2 ||
            !long.TryParse(args[0], out var parentValue) ||
            !IsVideoId(args[1]))
        {
            return;
        }

        var parent = new IntPtr(parentValue);
        if (!NativeMethods.IsWindow(parent))
        {
            return;
        }

        ApplicationConfiguration.Initialize();
        Application.Run(new YoutubePlayerHost(parent, args[1]));
    }

    private static bool IsVideoId(string value) =>
        value.Length == 11 && value.All(character =>
            char.IsAsciiLetterOrDigit(character) || character is '-' or '_');
}

internal sealed class YoutubePlayerHost : Form
{
    private readonly IntPtr _parent;
    private readonly string _videoId;
    private readonly System.Windows.Forms.Timer _resizeTimer;
    private readonly System.Windows.Forms.Timer _surfaceClickTimer;
    private readonly SurfaceMessageFilter _surfaceMessageFilter;
    private WebView2? _webView;
    private bool _initializationFailed;
    private bool _captureInProgress;
    private bool _suppressNextSurfaceRelease;
    private IntPtr _lastClickWindow;
    private Point _lastClickPosition;
    private long _lastClickTime;

    public YoutubePlayerHost(IntPtr parent, string videoId)
    {
        _parent = parent;
        _videoId = videoId;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;

        _resizeTimer = new System.Windows.Forms.Timer { Interval = 100 };
        _resizeTimer.Tick += (_, _) => ResizeToParent();
        _surfaceClickTimer = new System.Windows.Forms.Timer
        {
            Interval = SystemInformation.DoubleClickTime,
        };
        _surfaceClickTimer.Tick += (_, _) =>
        {
            _surfaceClickTimer.Stop();
            PostSurfaceToggle();
        };
        _surfaceMessageFilter = new SurfaceMessageFilter(this);
        Application.AddMessageFilter(_surfaceMessageFilter);
        Load += async (_, _) => await InitializeWebViewAsync();
        FormClosed += (_, _) =>
        {
            _resizeTimer.Stop();
            _surfaceClickTimer.Stop();
            Application.RemoveMessageFilter(_surfaceMessageFilter);
        };
    }

    protected override CreateParams CreateParams
    {
        get
        {
            var parameters = base.CreateParams;
            parameters.Style &= ~NativeMethods.WsPopup;
            parameters.Style |= NativeMethods.WsChild
                | NativeMethods.WsClipSiblings
                | NativeMethods.WsClipChildren;
            parameters.Parent = _parent;
            return parameters;
        }
    }

    private async Task InitializeWebViewAsync()
    {
        try
        {
            _webView = new WebView2 { Dock = DockStyle.Fill };
            Controls.Add(_webView);
            var environment = await CoreWebView2Environment.CreateAsync(
                browserExecutableFolder: null,
                userDataFolder: null,
                options: new CoreWebView2EnvironmentOptions(
                    "--autoplay-policy=no-user-gesture-required"
                )
            );
            await _webView.EnsureCoreWebView2Async(environment);
            var core = _webView.CoreWebView2;
            core.SetVirtualHostNameToFolderMapping(
                "kielplay.local",
                AppContext.BaseDirectory,
                CoreWebView2HostResourceAccessKind.Allow
            );
            core.WebMessageReceived += (_, eventArgs) =>
            {
                Console.WriteLine(eventArgs.WebMessageAsJson);
                Console.Out.Flush();
            };
            _webView.NavigationCompleted += (_, eventArgs) =>
            {
                if (!eventArgs.IsSuccess)
                {
                    SendHostError(
                        $"Player page navigation failed ({eventArgs.WebErrorStatus})."
                    );
                }
                else
                {
                    SendHostPageLoaded();
                }
            };
            _ = ReadCommandsAsync(core);
            _webView.Source = new Uri(
                $"https://kielplay.local/youtube-player.html?v={_videoId}"
            );
            ResizeToParent();
            _resizeTimer.Start();
        }
        catch (Exception exception)
        {
            _initializationFailed = true;
            SendHostError("The embedded YouTube player couldn't initialize.");
            Controls.Clear();
            Controls.Add(new Label
            {
                Dock = DockStyle.Fill,
                TextAlign = System.Drawing.ContentAlignment.MiddleCenter,
                ForeColor = System.Drawing.Color.White,
                BackColor = System.Drawing.Color.FromArgb(9, 9, 11),
                Text = $"YouTube couldn't load in the embedded player.\r\n{exception.Message}",
            });
            ResizeToParent();
            _resizeTimer.Start();
        }
    }

    private async Task ReadCommandsAsync(CoreWebView2 core)
    {
        string? line;
        try
        {
            while ((line = await Console.In.ReadLineAsync()) is not null)
            {
                try
                {
                    using var document = JsonDocument.Parse(line);
                    var root = document.RootElement;
                    if (!root.TryGetProperty("action", out var actionValue))
                    {
                        continue;
                    }

                    var action = actionValue.GetString();
                    if (action == "capture")
                    {
                        if (!IsDisposed && IsHandleCreated)
                        {
                            BeginInvoke(() => _ = CapturePreviewAsync(core));
                        }
                        continue;
                    }
                    if (action is not (
                        "toggle" or "play" or "pause" or "seek" or "zoom"
                        or "volume"
                    ))
                    {
                        continue;
                    }

                    var command = root.GetRawText();
                    if (!IsDisposed && IsHandleCreated)
                    {
                        BeginInvoke(() =>
                            core.PostWebMessageAsJson(command)
                        );
                    }
                }
                catch (JsonException)
                {
                    SendHostError("The embedded player received an invalid command.");
                }
            }
        }
        catch (IOException)
        {
            if (!_initializationFailed && !IsDisposed)
            {
                SendHostError("The embedded player command channel closed.");
            }
        }
    }

    private async Task CapturePreviewAsync(CoreWebView2 core)
    {
        if (_captureInProgress || IsDisposed)
        {
            return;
        }

        _captureInProgress = true;
        try
        {
            using var captured = new MemoryStream();
            await core.CapturePreviewAsync(
                CoreWebView2CapturePreviewImageFormat.Jpeg,
                captured
            );
            captured.Position = 0;
            using var source = new Bitmap(captured);
            using var preview = new Bitmap(128, 72);
            using (var graphics = Graphics.FromImage(preview))
            {
                graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                graphics.DrawImage(source, 0, 0, 128, 72);
            }

            using var output = new MemoryStream();
            preview.Save(output, ImageFormat.Jpeg);
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                type = "frame",
                data = Convert.ToBase64String(output.ToArray()),
            }));
            Console.Out.Flush();
        }
        catch (Exception exception) when (
            exception is ArgumentException or COMException
            or ExternalException or IOException or InvalidOperationException
        )
        {
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                type = "preview_error",
                message = exception.Message,
            }));
            Console.Out.Flush();
        }
        finally
        {
            _captureInProgress = false;
        }
    }

    private bool IsWebViewWindow(IntPtr window)
    {
        if (_webView is null || !_webView.IsHandleCreated)
        {
            return false;
        }
        var webViewHandle = _webView.Handle;
        return window == webViewHandle
            || NativeMethods.IsChild(webViewHandle, window);
    }

    private void HandleSurfaceRelease(Message message)
    {
        if (_suppressNextSurfaceRelease)
        {
            _suppressNextSurfaceRelease = false;
            return;
        }

        var packedPosition = unchecked((int)message.LParam.ToInt64());
        var position = new Point(
            unchecked((short)(packedPosition & 0xFFFF)),
            unchecked((short)((packedPosition >> 16) & 0xFFFF))
        );
        var now = Environment.TickCount64;
        var doubleClickSize = SystemInformation.DoubleClickSize;
        if (_surfaceClickTimer.Enabled
            && message.HWnd == _lastClickWindow
            && now - _lastClickTime <= SystemInformation.DoubleClickTime
            && Math.Abs(position.X - _lastClickPosition.X)
                <= doubleClickSize.Width
            && Math.Abs(position.Y - _lastClickPosition.Y)
                <= doubleClickSize.Height)
        {
            _surfaceClickTimer.Stop();
            SendFullscreenGesture();
            return;
        }

        if (_surfaceClickTimer.Enabled)
        {
            _surfaceClickTimer.Stop();
            PostSurfaceToggle();
        }

        _lastClickWindow = message.HWnd;
        _lastClickPosition = position;
        _lastClickTime = now;
        _surfaceClickTimer.Start();
    }

    private void HandleSurfaceDoubleClick()
    {
        _surfaceClickTimer.Stop();
        _suppressNextSurfaceRelease = true;
        SendFullscreenGesture();
    }

    private void PostSurfaceToggle()
    {
        var core = _webView?.CoreWebView2;
        if (core is null)
        {
            return;
        }
        try
        {
            core.PostWebMessageAsJson("""{"action":"surface_toggle"}""");
        }
        catch (COMException exception)
        {
            SendHostError(
                $"The embedded player couldn't toggle playback: {exception.Message}"
            );
        }
    }

    private static void SendFullscreenGesture()
    {
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            type = "gesture",
            action = "fullscreen",
        }));
        Console.Out.Flush();
    }

    private sealed class SurfaceMessageFilter : IMessageFilter
    {
        private const int WmLButtonUp = 0x0202;
        private const int WmLButtonDoubleClick = 0x0203;
        private readonly YoutubePlayerHost _host;

        public SurfaceMessageFilter(YoutubePlayerHost host)
        {
            _host = host;
        }

        public bool PreFilterMessage(ref Message message)
        {
            if (!_host.IsWebViewWindow(message.HWnd))
            {
                return false;
            }
            if (message.Msg == WmLButtonDoubleClick)
            {
                _host.HandleSurfaceDoubleClick();
                return true;
            }
            if (message.Msg == WmLButtonUp)
            {
                _host.HandleSurfaceRelease(message);
                return true;
            }
            return false;
        }
    }

    private static void SendHostError(string message)
    {
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            type = "error",
            message,
        }));
        Console.Out.Flush();
    }

    private static void SendHostPageLoaded()
    {
        Console.WriteLine(JsonSerializer.Serialize(new { type = "page_loaded" }));
        Console.Out.Flush();
    }

    private void ResizeToParent()
    {
        if (!NativeMethods.IsWindow(_parent))
        {
            Close();
            return;
        }

        if (!NativeMethods.GetClientRect(_parent, out var bounds))
        {
            Close();
            return;
        }

        NativeMethods.SetWindowPos(
            Handle,
            IntPtr.Zero,
            0,
            0,
            bounds.Right - bounds.Left,
            bounds.Bottom - bounds.Top,
            NativeMethods.SwpNoZOrder
                | NativeMethods.SwpNoActivate
                | NativeMethods.SwpShowWindow
        );
    }
}

internal static class NativeMethods
{
    internal const int WsChild = 0x40000000;
    internal const int WsPopup = unchecked((int)0x80000000);
    internal const int WsClipSiblings = 0x04000000;
    internal const int WsClipChildren = 0x02000000;
    internal const uint SwpNoZOrder = 0x0004;
    internal const uint SwpNoActivate = 0x0010;
    internal const uint SwpShowWindow = 0x0040;

    [StructLayout(LayoutKind.Sequential)]
    internal struct Rect
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    internal static extern bool IsWindow(IntPtr window);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    internal static extern bool GetClientRect(IntPtr window, out Rect rect);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    internal static extern bool IsChild(IntPtr parent, IntPtr window);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    internal static extern bool SetWindowPos(
        IntPtr window,
        IntPtr insertAfter,
        int x,
        int y,
        int width,
        int height,
        uint flags
    );
}
