using System;
using Newtonsoft.Json;

namespace TikTokRecorderGui.Models
{
    /// <summary>
    /// Represents the status of a TikTok Live Recorder instance.
    /// Maps to the JSON structure in .tiktok_status/*.json files.
    /// </summary>
    public class RecorderStatus
    {
        [JsonProperty("username")]
        public string Username { get; set; }

        [JsonProperty("state")]
        public string State { get; set; }

        [JsonProperty("pid")]
        public int Pid { get; set; }

        [JsonProperty("started_at")]
        public DateTime StartedAt { get; set; }

        [JsonProperty("last_heartbeat")]
        public DateTime LastHeartbeat { get; set; }

        [JsonProperty("current_file")]
        public string CurrentFile { get; set; }

        [JsonProperty("file_size_mb")]
        public double FileSizeMb { get; set; }

        [JsonProperty("output_path")]
        public string OutputPath { get; set; }

        [JsonProperty("resolution")]
        public string Resolution { get; set; }

        [JsonProperty("last_online")]
        public DateTime? LastOnline { get; set; }

        [JsonProperty("telegram_enabled")]
        public bool TelegramEnabled { get; set; }

        [JsonProperty("telegram_status")]
        public string TelegramStatus { get; set; }

        [JsonProperty("telegram_pending")]
        public int TelegramPending { get; set; }

        [JsonProperty("telegram_current_file")]
        public string TelegramCurrentFile { get; set; }

        [JsonProperty("telegram_current_file_mb")]
        public double TelegramCurrentFileMb { get; set; }

        [JsonProperty("telegram_progress_pct")]
        public int TelegramProgressPct { get; set; }

        [JsonProperty("telegram_uploaded_count")]
        public int TelegramUploadedCount { get; set; }

        [JsonProperty("telegram_uploaded_mb")]
        public double TelegramUploadedMb { get; set; }

        [JsonProperty("telegram_last_upload")]
        public DateTime? TelegramLastUpload { get; set; }

        // Computed properties (added by StatusService)
        [JsonIgnore]
        public bool IsStale { get; set; }

        [JsonIgnore]
        public int AgeSeconds { get; set; }

        /// <summary>
        /// Gets a display-friendly state with color hint.
        /// </summary>
        [JsonIgnore]
        public string StateDisplay
        {
            get
            {
                if (IsStale) return "STALE";
                return State ?? "UNKNOWN";
            }
        }

        /// <summary>
        /// Gets duration since started as a friendly string.
        /// </summary>
        [JsonIgnore]
        public string UptimeDisplay
        {
            get
            {
                var uptime = DateTime.Now - StartedAt;
                if (uptime.TotalDays >= 1)
                    return $"{(int)uptime.TotalDays}d {uptime.Hours}h";
                if (uptime.TotalHours >= 1)
                    return $"{(int)uptime.TotalHours}h {uptime.Minutes}m";
                return $"{(int)uptime.TotalMinutes}m";
            }
        }

        /// <summary>
        /// Gets file size as formatted string.
        /// </summary>
        [JsonIgnore]
        public string FileSizeDisplay => FileSizeMb > 0 ? $"{FileSizeMb:F2} MB" : "-";

        /// <summary>
        /// Gets last heartbeat as relative time.
        /// </summary>
        [JsonIgnore]
        public string LastHeartbeatDisplay
        {
            get
            {
                var ago = DateTime.Now - LastHeartbeat;
                if (ago.TotalSeconds < 60)
                    return $"{(int)ago.TotalSeconds}s ago";
                if (ago.TotalMinutes < 60)
                    return $"{(int)ago.TotalMinutes}m ago";
                return $"{(int)ago.TotalHours}h ago";
            }
        }

        /// <summary>
        /// Gets last online time as relative duration (e.g., "1d 2h 5m ago").
        /// Returns "Never" if no online time has been recorded.
        /// </summary>
        [JsonIgnore]
        public string LastOnlineDisplay
        {
            get
            {
                if (!LastOnline.HasValue)
                    return "Never";

                var ago = DateTime.Now - LastOnline.Value;

                if (ago.TotalSeconds < 60)
                    return $"{(int)ago.TotalSeconds}s ago";
                if (ago.TotalMinutes < 60)
                    return $"{(int)ago.TotalMinutes}m ago";
                if (ago.TotalHours < 24)
                    return $"{(int)ago.TotalHours}h {ago.Minutes}m ago";

                int days = (int)ago.TotalDays;
                int hours = ago.Hours;
                int minutes = ago.Minutes;
                return $"{days}d {hours}h {minutes}m ago";
            }
        }

        /// <summary>
        /// Gets Telegram upload status display text.
        /// </summary>
        [JsonIgnore]
        public string TelegramStatusDisplay
        {
            get
            {
                if (IsStale) return "STALE";
                if (!TelegramEnabled) return "DISABLED";
                return string.IsNullOrEmpty(TelegramStatus) ? "IDLE" : TelegramStatus;
            }
        }

        /// <summary>
        /// Gets the current uploading file size display string.
        /// </summary>
        [JsonIgnore]
        public string TelegramCurrentFileSizeDisplay =>
            (TelegramStatus == "UPLOADING" && TelegramCurrentFileMb > 0)
                ? (TelegramCurrentFileMb < 1.0 ? $"{TelegramCurrentFileMb:F2} MB" : $"{TelegramCurrentFileMb:F1} MB")
                : "-";

        /// <summary>
        /// Gets progress percentage display string.
        /// </summary>
        [JsonIgnore]
        public string TelegramProgressDisplay =>
            TelegramStatus == "UPLOADING" ? $"{TelegramProgressPct}%" : (TelegramPending > 0 ? "In Queue" : "-");

        /// <summary>
        /// Gets uploaded count and MB summary display.
        /// </summary>
        [JsonIgnore]
        public string TelegramUploadedDisplay =>
            TelegramUploadedCount > 0 ? $"{TelegramUploadedCount} ({TelegramUploadedMb:F1} MB)" : "-";

        /// <summary>
        /// Gets last upload time as relative duration.
        /// </summary>
        [JsonIgnore]
        public string TelegramLastUploadDisplay
        {
            get
            {
                if (!TelegramLastUpload.HasValue)
                    return "Never";

                var ago = DateTime.Now - TelegramLastUpload.Value;
                if (ago.TotalSeconds < 60)
                    return $"{(int)ago.TotalSeconds}s ago";
                if (ago.TotalMinutes < 60)
                    return $"{(int)ago.TotalMinutes}m ago";
                if (ago.TotalHours < 24)
                    return $"{(int)ago.TotalHours}h ago";
                return $"{(int)ago.TotalDays}d ago";
            }
        }
    }
}
