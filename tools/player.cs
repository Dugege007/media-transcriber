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
        while ((line = Console.ReadLine()) != null) {
            var q = Json.Deserialize<Request>(line);
            if (target == null) target = Process.GetProcessById(q.pid);
            if (q.pid != target.Id || target.HasExited || target.StartTime.ToFileTimeUtc() != q.birth) {
                Console.WriteLine("{\"error\":\"expired\"}");
                return;
            }
            var result = Observe(q);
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
        if (matches.Count != 1) return new { error = matches.Count == 0 ? "missing" : "ambiguous" };
        var item = matches[0];
        if (session != null && !Object.ReferenceEquals(session,item)) return new {error="changed"};
        var media = item.TryGetMediaPropertiesAsync().AsTask().GetAwaiter().GetResult();
        var clock = item.GetTimelineProperties();
        var playback = item.GetPlaybackInfo();
        var controls = playback.Controls;
        var title = (media.Title ?? "").Trim();
        var token = Json.Serialize(new object[] {app, title, media.Artist, media.AlbumTitle, media.TrackNumber,
            media.Subtitle, clock.StartTime.Ticks, clock.EndTime.Ticks});
        if (String.IsNullOrEmpty(title) || identity != null && identity != token) return new {error="changed"};
        if (session == null) {
            if (q.action != "read") return new {error="expired"};
            session = item;
            identity = token;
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
