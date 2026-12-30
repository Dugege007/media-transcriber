// Private, short-lived Windows media session reader. No active-window fallback.
// The input pipe is owned by one recorder. No window list or artwork leaves the process.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using Windows.Media.Control;

internal static class Player {
    [DllImport("kernel32.dll")]
    static extern uint SetErrorMode(uint mode);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true)]
    static extern int GetApplicationUserModelId(IntPtr handle, ref uint size, StringBuilder id);

    internal sealed class Request {
        public string action { get; set; }
        public int pid { get; set; }
        public long birth { get; set; }
        public long position { get; set; }
    }

    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static GlobalSystemMediaTransportControlsSessionManager manager;
    static GlobalSystemMediaTransportControlsSession session;
    static string identity;
    static Process target;
    static volatile bool mediaChanged;
    static bool sought, played;
    static long goal;

    delegate bool WindowVisit(IntPtr window, IntPtr data);
    [DllImport("user32.dll")] static extern bool EnumWindows(WindowVisit callback, IntPtr data);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    static bool AmbiguousTarget() {
        // Windows exposes the publisher's app ID, not the session owner's PID.
        // A second process of the same application could own the only session.
        var peers = Process.GetProcessesByName(target.ProcessName);
        try {
            if (peers.Length != 1 || peers[0].Id != target.Id) return true;
        } finally {
            foreach (var process in peers) process.Dispose();
        }
        int count = 0;
        bool done = EnumWindows((window, _) => {
            int pid;
            GetWindowThreadProcessId(window, out pid);
            if (pid == target.Id && IsWindowVisible(window))
                ++count;
            return count < 2;
        }, IntPtr.Zero);
        return !done || count > 1;
    }

    static void Main() {
        // Restrict error handling to this helper, never change the desktop's settings.
        SetErrorMode(0x0001 | 0x0002 | 0x8000);
        try {
            Console.InputEncoding = new UTF8Encoding(false);
            Console.OutputEncoding = new UTF8Encoding(false);
            Serve();
        } catch (Exception) {
            try { Console.WriteLine("{\"error\":\"unavailable\"}"); } catch (Exception) {}
        } finally {
            if (target != null) target.Dispose();
        }
    }

    static void Serve() {
        string line;
        Clocks clocks = null;
        while ((line = Console.ReadLine()) != null) {
            var q = Json.Deserialize<Request>(line);
            if (target == null) target = Process.GetProcessById(q.pid);
            if (q.pid != target.Id || target.HasExited || target.StartTime.ToFileTimeUtc() != q.birth) {
                Console.WriteLine("{\"error\":\"expired\"}");
                return;
            }
            object result;
            if (q.action == "select" && clocks == null && manager == null) {
                clocks = new Clocks(q.pid);
                result = clocks.Select();
            } else if (clocks != null) {
                if (q.action != "clock") return;
                result = clocks.Read();
            } else {
                result = Observe(q);
            }
            Console.WriteLine(Json.Serialize(result));
        }
    }

    static string AppId() {
        uint size=512;
        var value = new StringBuilder((int)size);
        if (GetApplicationUserModelId(target.Handle, ref size, value) == 0 && value.Length > 0)
            return value.ToString();
        return target.MainModule.FileName;
    }

    static object Observe(Request q) {
        if (manager == null)
            manager = GlobalSystemMediaTransportControlsSessionManager.RequestAsync().AsTask().GetAwaiter().GetResult();
        string app = AppId();
        var matches = manager.GetSessions().Where(s =>
            String.Equals(s.SourceAppUserModelId, app, StringComparison.OrdinalIgnoreCase)).ToList();
        if (matches.Count != 1 || AmbiguousTarget())
            return new { error = matches.Count == 0 ? "missing" : "ambiguous" };
        var item = matches[0];
        if (session != null && !Object.ReferenceEquals(session,item)) return new {error="changed"};
        var media = item.TryGetMediaPropertiesAsync().AsTask().GetAwaiter().GetResult();
        var clock = item.GetTimelineProperties();
        var playback = item.GetPlaybackInfo();
        var controls = playback.Controls;
        var title = (media.Title ?? "").Trim();
        var token = Json.Serialize(new object[] {app, title, media.Artist, media.AlbumTitle, media.TrackNumber,
            media.Subtitle, clock.StartTime.Ticks, clock.EndTime.Ticks});
        if (mediaChanged || String.IsNullOrEmpty(title) || identity != null && identity != token)
            return new {error="changed"};
        if (session == null) {
            if (q.action != "read") return new {error="expired"};
            session = item;
            identity = token;
            // A fresh metadata event can also be a different episode with the same title.
            session.MediaPropertiesChanged += (s,e) => { mediaChanged = true; };
        }
        if (q.action == "seek" || q.action == "play") {
            // The only transport operations available are one seek while
            // paused and one subsequent play, after reading back the target.
            var age = DateTimeOffset.UtcNow - clock.LastUpdatedTime;
            bool valid = playback.PlaybackStatus == GlobalSystemMediaTransportControlsSessionPlaybackStatus.Paused
                && age.TotalSeconds >= -1 && age.TotalSeconds <= 5 && !target.HasExited && !mediaChanged;
            if (valid && q.action == "seek" && !sought && controls.IsPlaybackPositionEnabled
                    && controls.IsPlayEnabled && q.position >= 0 && q.position < 604800000) {
                goal = checked(clock.StartTime.Ticks + q.position * 10000);
                if (goal >= clock.MinSeekTime.Ticks && goal <= clock.MaxSeekTime.Ticks
                        && goal < clock.EndTime.Ticks && !mediaChanged) {
                    sought = true;
                    return new {accepted=item.TryChangePlaybackPositionAsync(goal).AsTask().GetAwaiter().GetResult()};
                }
            }
            if (valid && q.action == "play" && sought && !played && controls.IsPlayEnabled
                    && Math.Abs(clock.Position.Ticks-goal) <= 5000000 && !mediaChanged) {
                played = true;
                return new {accepted=item.TryPlayAsync().AsTask().GetAwaiter().GetResult()};
            }
            return new {error="denied"};
        }
        if (q.action != "read") return new {error="denied"};
        return new {
            title = title.Substring(0, Math.Min(120, title.Length)),
            start = clock.StartTime.Ticks / 10000, end = clock.EndTime.Ticks / 10000,
            position = clock.Position.Ticks / 10000, updated = clock.LastUpdatedTime.ToUnixTimeMilliseconds(),
            min = clock.MinSeekTime.Ticks / 10000, max = clock.MaxSeekTime.Ticks / 10000,
            rate = playback.PlaybackRate, state = playback.PlaybackStatus.ToString(),
            seek = controls.IsPlaybackPositionEnabled, play = controls.IsPlayEnabled, pause = controls.IsPauseEnabled
        };
    }
}
