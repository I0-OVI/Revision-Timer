using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using QuizTimer.Core;

namespace QuizTimer.Win;

/// <summary>
/// Native Windows 10/11 borderless always-on-top floating countdown HUD.
/// Uses per-pixel alpha layered rendering (WS_EX_LAYERED + UpdateLayeredWindow) and
/// WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST for silky-smooth rounded dark card
/// aesthetics consistent with the macOS HUD and strict zero-focus-steal behavior.
/// </summary>
internal sealed class FloatingTimerForm : Form, ITimerHudSurface
{
    private const float LogicalCardWidth = 320f;
    private const float LogicalCardHeight = 152f;
    private const float LogicalShadowPad = 12f;
    private const float LogicalCornerRadius = 24f;
    private const float LogicalMargin = 20f;

    private const int InitialPresentBudget = 4;
    private const double RetryIntervalSeconds = 0.18;
    private const double CommitGraceSeconds = 0.25;
    private const double PendingProbeInterval = 0.08;
    private const double SteadyProbeInterval = 0.35;

    private readonly string _launchMode;
    private readonly bool _listenMode;
    private readonly Action? _onEnvironmentChanged;

    private string _title = TimerEngine.DefaultTitle;
    private string _formattedTime = "00:00";
    private string _endTimeText = "--:--";
    private double _progress = 1.0;

    private bool _expectedVisible;
    private bool _everConfirmedVisible;
    private int _presentAttempts;
    private int _presentAttemptBudget;
    private double _lastPresentTime;
    private double _lastProbeTime;
    private Point? _lastAutoPlacedOrigin;
    private HudVisibilityInfo _cachedVisibility;

    private bool _isHoveringCancel;
    private bool _isPressingCancel;
    private bool _isDragging;
    private Point _dragStartCursor;
    private Point _dragStartOrigin;
    private bool _mouseTrackingActive;

    private string _lastRenderedSignature = "";
    private RectangleF _cancelHitRectPx;

    public event Action? UserCancelRequested;

    public FloatingTimerForm(
        string launchMode,
        bool listenMode,
        Action? onEnvironmentChanged = null)
    {
        _launchMode = launchMode;
        _listenMode = listenMode;
        _onEnvironmentChanged = onEnvironmentChanged;

        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = false;
        TopMost = true;
        Text = "Quiz Timer";
        AccessibleName = "Quiz Timer floating timer";
        DoubleBuffered = false;

        Size initialSize = ComputeLayeredWindowPixelSize();
        Size = initialSize;
        Point initialOrigin = ComputeTopRightOrigin(initialSize);
        Location = initialOrigin;
        _lastAutoPlacedOrigin = initialOrigin;

        DesktopSessionInfo ds = Win32Native.ProbeDesktopSession();
        _cachedVisibility = new HudVisibilityInfo
        {
            Mode = "gui",
            LaunchMode = _launchMode,
            ListenMode = _listenMode,
            WindowServerAvailable = ds.Available,
            ScreenCount = ds.ScreenCount,
            ExpectedVisible = false,
            VisibilityState = ds.Available ? "hidden" : "window_server_unavailable",
            HudVisible = false,
            EverConfirmedVisible = false,
            Win32Visible = false,
            WindowHandle = 0,
            ScreenName = TargetScreen()?.DeviceName,
            WindowFrame = new HudWindowFrame(Location.X, Location.Y, Width, Height),
            PresentAttempts = 0,
            Error = ds.Reason,
        };

        SystemEvents.DisplaySettingsChanged += OnDisplaySettingsChanged;
        SystemEvents.PowerModeChanged += OnPowerModeChanged;

        // Force native handle creation without showing or activating.
        _ = Handle;
    }

    protected override bool ShowWithoutActivation => true;

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            cp.ExStyle |= Win32Native.WS_EX_LAYERED
                        | Win32Native.WS_EX_TOPMOST
                        | Win32Native.WS_EX_TOOLWINDOW
                        | Win32Native.WS_EX_NOACTIVATE;
            return cp;
        }
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == Win32Native.WM_MOUSEACTIVATE)
        {
            m.Result = (nint)Win32Native.MA_NOACTIVATE;
            return;
        }

        if (m.Msg == Win32Native.WM_MOUSELEAVE)
        {
            _mouseTrackingActive = false;
            if (_isHoveringCancel || _isPressingCancel)
            {
                _isHoveringCancel = false;
                _isPressingCancel = false;
                Cursor = Cursors.Default;
                if (_expectedVisible)
                {
                    RenderLayeredSurface(force: true);
                }
            }
            base.WndProc(ref m);
            return;
        }

        if (m.Msg == Win32Native.WM_DPICHANGED || m.Msg == Win32Native.WM_DISPLAYCHANGE)
        {
            base.WndProc(ref m);
            if (_expectedVisible)
            {
                RepositionIfOffscreenOrDpiChanged();
                RenderLayeredSurface(force: true);
            }
            return;
        }

        base.WndProc(ref m);
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        base.OnMouseMove(e);
        EnsureMouseLeaveTracking();

        if (_isDragging)
        {
            if (Win32Native.GetCursorPos(out Win32Native.POINT cur))
            {
                int newX = _dragStartOrigin.X + (cur.X - _dragStartCursor.X);
                int newY = _dragStartOrigin.Y + (cur.Y - _dragStartCursor.Y);
                Location = new Point(newX, newY);
                Win32Native.SetWindowPos(
                    Handle,
                    Win32Native.HWND_TOPMOST,
                    newX,
                    newY,
                    0,
                    0,
                    Win32Native.SWP_NOSIZE | Win32Native.SWP_NOZORDER | Win32Native.SWP_NOACTIVATE);
            }
            return;
        }

        bool overCancel = _cancelHitRectPx.Contains(e.Location);
        if (overCancel != _isHoveringCancel)
        {
            _isHoveringCancel = overCancel;
            Cursor = overCancel ? Cursors.Hand : Cursors.Default;
            if (_expectedVisible)
            {
                RenderLayeredSurface(force: true);
            }
        }
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        base.OnMouseDown(e);
        if (e.Button != MouseButtons.Left)
        {
            return;
        }

        if (_cancelHitRectPx.Contains(e.Location))
        {
            _isPressingCancel = true;
            Capture = true;
            if (_expectedVisible)
            {
                RenderLayeredSurface(force: true);
            }
            return;
        }

        if (Win32Native.GetCursorPos(out Win32Native.POINT cur))
        {
            _isDragging = true;
            _dragStartCursor = new Point(cur.X, cur.Y);
            _dragStartOrigin = Location;
            Capture = true;
        }
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        base.OnMouseUp(e);
        if (e.Button != MouseButtons.Left)
        {
            return;
        }

        if (_isPressingCancel)
        {
            bool triggerCancel = _cancelHitRectPx.Contains(e.Location);
            _isPressingCancel = false;
            Capture = false;
            if (_expectedVisible)
            {
                RenderLayeredSurface(force: true);
            }

            if (triggerCancel)
            {
                UserCancelRequested?.Invoke();
            }
            return;
        }

        if (_isDragging)
        {
            _isDragging = false;
            Capture = false;
        }
    }

    protected override void OnMouseCaptureChanged(EventArgs e)
    {
        base.OnMouseCaptureChanged(e);
        _isDragging = false;
        if (_isPressingCancel)
        {
            _isPressingCancel = false;
            if (_expectedVisible)
            {
                RenderLayeredSurface(force: true);
            }
        }
    }

    public void Show(TimerSnapshot snapshot, DateTimeOffset endTime, bool resetVisibilityTracking)
    {
        if (resetVisibilityTracking)
        {
            _everConfirmedVisible = false;
            _presentAttempts = 0;
        }

        Size targetSize = ComputeLayeredWindowPixelSize();
        Size = targetSize;

        if (!_expectedVisible || !IsWindowOnAnyWorkingArea())
        {
            Point origin = ComputeTopRightOrigin(targetSize);
            Location = origin;
            _lastAutoPlacedOrigin = origin;
        }

        UpdateModelFromSnapshot(snapshot, endTime);
        _expectedVisible = true;
        _presentAttemptBudget = Math.Max(_presentAttempts + 1, InitialPresentBudget);

        RenderLayeredSurface(force: true);
        PresentOnce(NowSeconds());
        _ = ProbeVisibility(NowSeconds());
    }

    public void Render(TimerSnapshot snapshot, DateTimeOffset endTime)
    {
        UpdateModelFromSnapshot(snapshot, endTime);
        if (_expectedVisible)
        {
            RenderLayeredSurface(force: false);
        }
    }

    public void Hide(bool resetConfirmedHistory)
    {
        _expectedVisible = false;
        _isDragging = false;
        _isHoveringCancel = false;
        _isPressingCancel = false;

        if (IsHandleCreated)
        {
            Win32Native.ShowWindow(Handle, Win32Native.SW_HIDE);
        }

        if (resetConfirmedHistory)
        {
            _everConfirmedVisible = false;
            _presentAttempts = 0;
            _presentAttemptBudget = 0;
        }

        DesktopSessionInfo ds = Win32Native.ProbeDesktopSession();
        bool win32Vis = IsHandleCreated && Win32Native.IsWindowVisible(Handle);
        _cachedVisibility = new HudVisibilityInfo
        {
            Mode = "gui",
            LaunchMode = _launchMode,
            ListenMode = _listenMode,
            WindowServerAvailable = ds.Available,
            ScreenCount = ds.ScreenCount,
            ExpectedVisible = false,
            VisibilityState = ds.Available ? "hidden" : "window_server_unavailable",
            HudVisible = false,
            EverConfirmedVisible = _everConfirmedVisible,
            Win32Visible = win32Vis,
            WindowHandle = IsHandleCreated ? Handle.ToInt64() : 0,
            ScreenName = TargetScreen()?.DeviceName,
            WindowFrame = ReadCurrentWindowFrame(),
            PresentAttempts = _presentAttempts,
            Error = ds.Reason,
        };
    }

    public (HudVisibilityInfo Report, bool Changed) VerifyVisibilityOnTick()
    {
        if (!_expectedVisible)
        {
            return (_cachedVisibility, false);
        }

        double now = NowSeconds();
        double interval = _cachedVisibility.HudVisible ? SteadyProbeInterval : PendingProbeInterval;
        if ((now - _lastProbeTime) < interval)
        {
            return (_cachedVisibility, false);
        }

        HudVisibilityInfo previous = _cachedVisibility;
        HudVisibilityInfo report = ProbeVisibility(now);

        if (!report.HudVisible &&
            report.WindowServerAvailable &&
            _presentAttempts < _presentAttemptBudget &&
            (now - _lastPresentTime) >= RetryIntervalSeconds)
        {
            if (!IsWindowOnAnyWorkingArea())
            {
                Size targetSize = ComputeLayeredWindowPixelSize();
                Point origin = ComputeTopRightOrigin(targetSize);
                Location = origin;
                _lastAutoPlacedOrigin = origin;
            }

            RenderLayeredSurface(force: true);
            PresentOnce(now);
            report = ProbeVisibility(now);
        }

        bool changed =
            report.HudVisible != previous.HudVisible ||
            report.VisibilityState != previous.VisibilityState ||
            report.WindowServerAvailable != previous.WindowServerAvailable ||
            report.Win32Visible != previous.Win32Visible ||
            report.EverConfirmedVisible != previous.EverConfirmedVisible ||
            report.Error != previous.Error;

        return (report, changed);
    }

    public HudVisibilityInfo CurrentVisibilityInfo() => _cachedVisibility;

    private void UpdateModelFromSnapshot(TimerSnapshot snapshot, DateTimeOffset endTime)
    {
        _title = snapshot.Title;
        _formattedTime = snapshot.FormattedTime;
        _progress = snapshot.Progress;
        _endTimeText = endTime.LocalDateTime.ToString("HH:mm");
    }

    private void PresentOnce(double now)
    {
        if (!IsHandleCreated)
        {
            _ = Handle;
        }

        Win32Native.ShowWindow(Handle, Win32Native.SW_SHOWNOACTIVATE);
        Win32Native.SetWindowPos(
            Handle,
            Win32Native.HWND_TOPMOST,
            Location.X,
            Location.Y,
            Width,
            Height,
            Win32Native.SWP_NOACTIVATE | Win32Native.SWP_SHOWWINDOW);
        _presentAttempts++;
        _lastPresentTime = now;
    }

    private HudVisibilityInfo ProbeVisibility(double now)
    {
        _lastProbeTime = now;
        DesktopSessionInfo ds = Win32Native.ProbeDesktopSession();
        nint hwnd = IsHandleCreated ? Handle : 0;
        bool win32Visible = hwnd != 0 && Win32Native.IsWindowVisible(hwnd);
        bool frameOnScreen = IsWindowOnAnyWorkingArea();
        bool withinGrace = (now - _lastPresentTime) < CommitGraceSeconds;
        bool retriesExhausted = _presentAttempts >= _presentAttemptBudget;

        HudVisibilityEvaluation eval = HudVisibilityEvaluator.Evaluate(
            isHeadless: false,
            desktopSessionAvailable: ds.Available,
            expectedVisible: _expectedVisible,
            formVisible: _expectedVisible && win32Visible,
            win32WindowVisible: win32Visible,
            frameOnScreen: frameOnScreen,
            windowHandle: hwnd,
            withinCommitGrace: withinGrace,
            retriesExhausted: retriesExhausted);

        if (eval.HudVisible)
        {
            _everConfirmedVisible = true;
        }

        var report = new HudVisibilityInfo
        {
            Mode = "gui",
            LaunchMode = _launchMode,
            ListenMode = _listenMode,
            WindowServerAvailable = ds.Available,
            ScreenCount = ds.ScreenCount,
            ExpectedVisible = _expectedVisible,
            VisibilityState = eval.VisibilityState,
            HudVisible = eval.HudVisible,
            EverConfirmedVisible = _everConfirmedVisible,
            Win32Visible = win32Visible,
            WindowHandle = hwnd.ToInt64(),
            ScreenName = CurrentScreen()?.DeviceName ?? TargetScreen()?.DeviceName,
            WindowFrame = ReadCurrentWindowFrame(),
            PresentAttempts = _presentAttempts,
            Error = ds.Reason ?? eval.Error,
        };
        _cachedVisibility = report;
        return report;
    }

    private void RenderLayeredSurface(bool force)
    {
        int quantizedProgress = (int)Math.Round(Math.Clamp(_progress, 0.0, 1.0) * 1000.0);
        string sig = $"{DeviceDpi}|{_title}|{_formattedTime}|{_endTimeText}|{quantizedProgress}|{_isHoveringCancel}|{_isPressingCancel}";
        if (!force && string.Equals(sig, _lastRenderedSignature, StringComparison.Ordinal))
        {
            return;
        }

        _lastRenderedSignature = sig;

        float scale = Math.Max(1.0f, DeviceDpi / 96.0f);
        Size pxSize = ComputeLayeredWindowPixelSize();
        if (Size != pxSize)
        {
            Size = pxSize;
        }

        using var bitmap = new Bitmap(pxSize.Width, pxSize.Height, PixelFormat.Format32bppPArgb);
        using (Graphics g = Graphics.FromImage(bitmap))
        {
            g.Clear(Color.Transparent);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;

            float pad = LogicalShadowPad * scale;
            float cardW = LogicalCardWidth * scale;
            float cardH = LogicalCardHeight * scale;
            float radius = LogicalCornerRadius * scale;
            var cardRect = new RectangleF(pad, pad, cardW, cardH);

            // Soft layered drop shadow matching macOS floating HUD elevation.
            for (int layer = 5; layer >= 1; layer--)
            {
                float spread = layer * 1.6f * scale;
                float yOff = layer * 0.9f * scale;
                int alpha = 10 + (6 - layer) * 6;
                var shadowRect = new RectangleF(
                    cardRect.X - spread * 0.6f,
                    cardRect.Y + yOff,
                    cardRect.Width + spread * 1.2f,
                    cardRect.Height + spread * 0.6f);
                using GraphicsPath shadowPath = CreateRoundedRectPath(shadowRect, radius + spread * 0.4f);
                using var shadowBrush = new SolidBrush(Color.FromArgb(alpha, 0, 0, 0));
                g.FillPath(shadowBrush, shadowPath);
            }

            // Dark translucent card surface + crisp subtle border.
            using GraphicsPath cardPath = CreateRoundedRectPath(cardRect, radius);
            using (var bgBrush = new SolidBrush(Color.FromArgb(242, 28, 28, 32)))
            {
                g.FillPath(bgBrush, cardPath);
            }

            using (var borderPen = new Pen(Color.FromArgb(46, 255, 255, 255), Math.Max(1f, 1.0f * scale)))
            {
                g.DrawPath(borderPen, cardPath);
            }

            // Left circular Apple-Timer-style orange progress ring (100x100 logical px at x=20, y=26).
            float ringSize = 100f * scale;
            var ringBox = new RectangleF(cardRect.X + 20f * scale, cardRect.Y + 26f * scale, ringSize, ringSize);
            DrawProgressRing(g, ringBox, scale);

            // Right column: title, tabular countdown, hoverable translucent Cancel pill.
            DrawTitle(g, new RectangleF(cardRect.X + 136f * scale, cardRect.Y + 20f * scale, 166f * scale, 22f * scale), scale);
            DrawCountdown(g, new RectangleF(cardRect.X + 134f * scale, cardRect.Y + 42f * scale, 170f * scale, 54f * scale), scale);

            _cancelHitRectPx = new RectangleF(cardRect.X + 136f * scale, cardRect.Y + 104f * scale, 84f * scale, 28f * scale);
            DrawCancelPill(g, _cancelHitRectPx, scale);
        }

        PushBitmapToLayeredWindow(bitmap);
    }

    private void DrawProgressRing(Graphics g, RectangleF ringBox, float scale)
    {
        float lineWidth = 7.5f * scale;
        float inset = lineWidth / 2f + 3f * scale;
        var arcRect = new RectangleF(
            ringBox.X + inset,
            ringBox.Y + inset,
            ringBox.Width - inset * 2f,
            ringBox.Height - inset * 2f);

        using (var trackPen = new Pen(Color.FromArgb(32, 255, 255, 255), lineWidth))
        {
            g.DrawEllipse(trackPen, arcRect);
        }

        double clamped = Math.Clamp(_progress, 0.0, 1.0);
        if (clamped > 0.0005)
        {
            using var orangePen = new Pen(Color.FromArgb(255, 255, 159, 10), lineWidth)
            {
                StartCap = LineCap.Round,
                EndCap = LineCap.Round,
            };

            if (clamped >= 0.9995)
            {
                g.DrawEllipse(orangePen, arcRect);
            }
            else
            {
                float sweepAngle = (float)(clamped * 360.0);
                g.DrawArc(orangePen, arcRect, -90f, sweepAngle);
            }
        }

        // Inner finish time (HH:mm) and "Ends" caption.
        using var timeFont = new Font("Segoe UI", 13f * scale, FontStyle.Regular, GraphicsUnit.Pixel);
        using var captionFont = new Font("Segoe UI", 10f * scale, FontStyle.Regular, GraphicsUnit.Pixel);
        using var timeBrush = new SolidBrush(Color.FromArgb(210, 235, 235, 245));
        using var captionBrush = new SolidBrush(Color.FromArgb(135, 235, 235, 245));
        using var centerFmt = new StringFormat
        {
            Alignment = StringAlignment.Center,
            LineAlignment = StringAlignment.Center,
            FormatFlags = StringFormatFlags.NoWrap,
        };

        var timeRect = new RectangleF(ringBox.X, ringBox.Y + ringBox.Height * 0.34f, ringBox.Width, 18f * scale);
        var captionRect = new RectangleF(ringBox.X, ringBox.Y + ringBox.Height * 0.54f, ringBox.Width, 15f * scale);
        g.DrawString(_endTimeText, timeFont, timeBrush, timeRect, centerFmt);
        g.DrawString("Ends", captionFont, captionBrush, captionRect, centerFmt);
    }

    private void DrawTitle(Graphics g, RectangleF rect, float scale)
    {
        using var font = new Font("Segoe UI", 13f * scale, FontStyle.Regular, GraphicsUnit.Pixel);
        using var brush = new SolidBrush(Color.FromArgb(185, 235, 235, 245));
        using var fmt = new StringFormat
        {
            Alignment = StringAlignment.Near,
            LineAlignment = StringAlignment.Center,
            Trimming = StringTrimming.EllipsisCharacter,
            FormatFlags = StringFormatFlags.NoWrap,
        };
        g.DrawString(_title, font, brush, rect, fmt);
    }

    private void DrawCountdown(Graphics g, RectangleF rect, float scale)
    {
        float fontPx = (_formattedTime.Length >= 6 ? 34f : 42f) * scale;
        using var font = new Font("Segoe UI Light", fontPx, FontStyle.Regular, GraphicsUnit.Pixel);
        using var brush = new SolidBrush(Color.FromArgb(255, 245, 245, 247));
        using var cellFmt = new StringFormat(StringFormat.GenericTypographic)
        {
            Alignment = StringAlignment.Center,
            LineAlignment = StringAlignment.Center,
            FormatFlags = StringFormatFlags.NoWrap,
        };

        // Render each digit in a fixed tabular cell so the countdown never jitters horizontally.
        float digitCellW = fontPx * 0.56f;
        float colonCellW = fontPx * 0.28f;
        float cursorX = rect.X;
        for (int i = 0; i < _formattedTime.Length; i++)
        {
            char ch = _formattedTime[i];
            float cellW = ch == ':' ? colonCellW : digitCellW;
            var cell = new RectangleF(cursorX, rect.Y, cellW, rect.Height);
            g.DrawString(ch.ToString(), font, brush, cell, cellFmt);
            cursorX += cellW;
        }
    }

    private void DrawCancelPill(Graphics g, RectangleF pillRect, float scale)
    {
        float pillRadius = 14f * scale;
        int fillAlpha = _isPressingCancel ? 78 : _isHoveringCancel ? 56 : 33;

        using GraphicsPath pillPath = CreateRoundedRectPath(pillRect, pillRadius);
        using (var fillBrush = new SolidBrush(Color.FromArgb(fillAlpha, 255, 255, 255)))
        {
            g.FillPath(fillBrush, pillPath);
        }

        using var font = new Font("Segoe UI", 13f * scale, FontStyle.Regular, GraphicsUnit.Pixel);
        using var textBrush = new SolidBrush(Color.FromArgb(245, 245, 245, 247));
        using var fmt = new StringFormat
        {
            Alignment = StringAlignment.Center,
            LineAlignment = StringAlignment.Center,
            FormatFlags = StringFormatFlags.NoWrap,
        };
        g.DrawString("Cancel", font, textBrush, pillRect, fmt);
    }

    private void PushBitmapToLayeredWindow(Bitmap bitmap)
    {
        if (!IsHandleCreated)
        {
            _ = Handle;
        }

        nint screenDc = Win32Native.GetDC(0);
        nint memDc = 0;
        nint hBitmap = 0;
        nint oldBitmap = 0;
        try
        {
            memDc = Win32Native.CreateCompatibleDC(screenDc);
            hBitmap = bitmap.GetHbitmap(Color.FromArgb(0));
            oldBitmap = Win32Native.SelectObject(memDc, hBitmap);

            var topPos = new Win32Native.POINT { X = Location.X, Y = Location.Y };
            var size = new Win32Native.SIZE { cx = bitmap.Width, cy = bitmap.Height };
            var srcPos = new Win32Native.POINT { X = 0, Y = 0 };
            var blend = new Win32Native.BLENDFUNCTION
            {
                BlendOp = Win32Native.AC_SRC_OVER,
                BlendFlags = 0,
                SourceConstantAlpha = 255,
                AlphaFormat = Win32Native.AC_SRC_ALPHA,
            };

            Win32Native.UpdateLayeredWindow(
                Handle,
                screenDc,
                ref topPos,
                ref size,
                memDc,
                ref srcPos,
                0,
                ref blend,
                Win32Native.ULW_ALPHA);
        }
        finally
        {
            if (oldBitmap != 0 && memDc != 0)
            {
                Win32Native.SelectObject(memDc, oldBitmap);
            }
            if (hBitmap != 0)
            {
                Win32Native.DeleteObject(hBitmap);
            }
            if (memDc != 0)
            {
                Win32Native.DeleteDC(memDc);
            }
            if (screenDc != 0)
            {
                Win32Native.ReleaseDC(0, screenDc);
            }
        }
    }

    private static GraphicsPath CreateRoundedRectPath(RectangleF bounds, float radius)
    {
        float d = Math.Min(radius * 2f, Math.Min(bounds.Width, bounds.Height));
        var path = new GraphicsPath();
        path.AddArc(bounds.X, bounds.Y, d, d, 180, 90);
        path.AddArc(bounds.Right - d, bounds.Y, d, d, 270, 90);
        path.AddArc(bounds.Right - d, bounds.Bottom - d, d, d, 0, 90);
        path.AddArc(bounds.X, bounds.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    private void EnsureMouseLeaveTracking()
    {
        if (_mouseTrackingActive || !IsHandleCreated)
        {
            return;
        }

        var tme = new Win32Native.TRACKMOUSEEVENT
        {
            cbSize = (uint)Marshal.SizeOf<Win32Native.TRACKMOUSEEVENT>(),
            dwFlags = Win32Native.TME_LEAVE,
            hwndTrack = Handle,
            dwHoverTime = 0,
        };
        if (Win32Native.TrackMouseEvent(ref tme))
        {
            _mouseTrackingActive = true;
        }
    }

    private Size ComputeLayeredWindowPixelSize()
    {
        float scale = Math.Max(1.0f, DeviceDpi / 96.0f);
        int w = (int)Math.Ceiling((LogicalCardWidth + LogicalShadowPad * 2f) * scale);
        int h = (int)Math.Ceiling((LogicalCardHeight + LogicalShadowPad * 2f) * scale);
        return new Size(w, h);
    }

    private Point ComputeTopRightOrigin(Size layeredSize)
    {
        float scale = Math.Max(1.0f, DeviceDpi / 96.0f);
        int pad = (int)Math.Round(LogicalShadowPad * scale);
        int cardW = layeredSize.Width - pad * 2;
        int cardH = layeredSize.Height - pad * 2;

        Screen? screen = TargetScreen();
        Rectangle work = screen?.WorkingArea ?? new Rectangle(0, 0, 1440, 900);
        HudRect cardRect = ScreenSelection.TopRightFrameTopLeftOrigin(
            cardW,
            cardH,
            new HudRect(work.X, work.Y, work.Width, work.Height),
            LogicalMargin * scale);

        return new Point((int)Math.Round(cardRect.X) - pad, (int)Math.Round(cardRect.Y) - pad);
    }

    private bool IsWindowOnAnyWorkingArea()
    {
        Screen[] screens = Screen.AllScreens;
        if (screens.Length == 0)
        {
            return false;
        }

        HudWindowFrame frame = ReadCurrentWindowFrame();
        var workingAreas = new HudRect[screens.Length];
        for (int i = 0; i < screens.Length; i++)
        {
            Rectangle w = screens[i].WorkingArea;
            workingAreas[i] = new HudRect(w.X, w.Y, w.Width, w.Height);
        }

        return ScreenSelection.IsFrameVisibleOnAnyScreen(
            new HudRect(frame.X, frame.Y, frame.Width, frame.Height),
            workingAreas);
    }

    private HudWindowFrame ReadCurrentWindowFrame()
    {
        if (IsHandleCreated && Win32Native.GetWindowRect(Handle, out Win32Native.RECT r))
        {
            return new HudWindowFrame(r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top);
        }

        return new HudWindowFrame(Location.X, Location.Y, Width, Height);
    }

    private Screen? CurrentScreen()
    {
        try
        {
            return Screen.FromPoint(new Point(Location.X + Width / 2, Location.Y + Height / 2));
        }
        catch
        {
            return Screen.PrimaryScreen;
        }
    }

    private static Screen? TargetScreen()
    {
        Screen[] screens = Screen.AllScreens;
        if (screens.Length == 0)
        {
            return null;
        }

        HudPoint cursor = Win32Native.GetCursorPos(out Win32Native.POINT pt)
            ? new HudPoint(pt.X, pt.Y)
            : new HudPoint(0, 0);

        var bounds = new HudRect[screens.Length];
        int? primaryIdx = null;
        for (int i = 0; i < screens.Length; i++)
        {
            Rectangle b = screens[i].Bounds;
            bounds[i] = new HudRect(b.X, b.Y, b.Width, b.Height);
            if (screens[i].Primary)
            {
                primaryIdx = i;
            }
        }

        int? idx = ScreenSelection.SelectIndex(cursor, bounds, primaryIdx);
        return idx.HasValue ? screens[idx.Value] : screens[0];
    }

    private void RepositionIfOffscreenOrDpiChanged()
    {
        Size targetSize = ComputeLayeredWindowPixelSize();
        Size = targetSize;
        if (!IsWindowOnAnyWorkingArea())
        {
            Point origin = ComputeTopRightOrigin(targetSize);
            Location = origin;
            _lastAutoPlacedOrigin = origin;
        }

        PresentOnce(NowSeconds());
    }

    private void OnDisplaySettingsChanged(object? sender, EventArgs e)
    {
        if (!IsHandleCreated || IsDisposed)
        {
            return;
        }

        try
        {
            BeginInvoke(() =>
            {
                if (!IsDisposed && _expectedVisible)
                {
                    RepositionIfOffscreenOrDpiChanged();
                    RenderLayeredSurface(force: true);
                    _onEnvironmentChanged?.Invoke();
                }
            });
        }
        catch (ObjectDisposedException)
        {
        }
        catch (InvalidOperationException)
        {
        }
    }

    private void OnPowerModeChanged(object? sender, PowerModeChangedEventArgs e)
    {
        if (e.Mode != PowerModes.Resume || !IsHandleCreated || IsDisposed)
        {
            return;
        }

        try
        {
            BeginInvoke(() =>
            {
                if (!IsDisposed && _expectedVisible)
                {
                    RepositionIfOffscreenOrDpiChanged();
                    RenderLayeredSurface(force: true);
                    _onEnvironmentChanged?.Invoke();
                }
            });
        }
        catch (ObjectDisposedException)
        {
        }
        catch (InvalidOperationException)
        {
        }
    }

    private static double NowSeconds() => Environment.TickCount64 / 1000.0;

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            SystemEvents.DisplaySettingsChanged -= OnDisplaySettingsChanged;
            SystemEvents.PowerModeChanged -= OnPowerModeChanged;
        }

        base.Dispose(disposing);
    }
}
