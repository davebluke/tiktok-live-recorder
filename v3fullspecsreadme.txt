====================================================================================================
               TIKTOK LIVE RECORDER - VERSION 3.0 COMPLETE SPECIFICATION & USER MANUAL
====================================================================================================
File: v3fullspecsreadme.txt
Updated: October 2026
Applies to: TikTok Live Recorder Fork v3.0 (Python CLI, Background Upload Worker & WinForms GUI)
====================================================================================================

TABLE OF CONTENTS
----------------------------------------------------------------------------------------------------
1. ARCHITECTURE OVERVIEW & NEW FEATURES
2. COMMAND LINE ARGUMENTS & FULL SPECIFICATION (main.py)
3. RESOLUTION CHANGE DETECTION & AUTO-SEGMENTATION
4. TELEGRAM UPLOAD WORKER & MULTI-INSTANCE CONCURRENCY
5. STATUS TELEMETRY SYSTEM (.tiktok_status)
6. TELEGRAM MONITOR CLI (telegram_monitor.py & --t FILTER)
7. RECORDER STATUS MONITOR CLI (monitor.py)
8. WINFORMS GUI MONITOR (TikTokRecorderGui.exe)
9. CONFIGURATION FILES REFERENCE
10. PRODUCTION COMMAND RECIPES & EXAMPLES

====================================================================================================
1. ARCHITECTURE OVERVIEW & NEW FEATURES
====================================================================================================

Version 3.0 provides an enterprise-grade multi-instance recording and background uploading pipeline
for TikTok Live streams. Key capabilities include:

1. Asynchronous Telegram Upload Worker:
   - Dedicated background FIFO upload queue for every recording instance.
   - Recording and reconnection loops NEVER block while large video files upload.
   - In-memory Telethon StringSession eliminates SQLite "database is locked" errors across 50+
     simultaneous recorder processes.

2. Smart Resolution Change Auto-Restart:
   - Real-time stream monitoring via FFprobe background thread.
   - Configurable sensitivity (0-100) and seamless segmentation.
   - Automatic FLV-to-MP4 remuxing, segment upload queueing, and stream reconnection without data loss.

3. Interactive Manual Stop & Automatic Recovery:
   - Pressing 'q' or 'Q' during live recording gracefully finalizes the MP4 file, enqueues it for
     Telegram upload, and in "automatic" mode immediately resumes monitoring for the model's next live.

4. Multi-Instance Telemetry & Monitoring Tools:
   - Atomic per-user status JSON logging in .tiktok_status/.
   - CLI Telegram Upload Monitor (telegram_monitor.py) with time window filtering (--t 0, --t 2, --t 4).
   - WinForms C# GUI (TikTokRecorderGui) with dark theme, dedicated Telegram Uploads tab, and a blue
     pending uploads badge on live model snapshot cards.


====================================================================================================
2. COMMAND LINE ARGUMENTS & FULL SPECIFICATION (main.py)
====================================================================================================

USAGE:
    python main.py -user <username> [OPTIONS]

ARGUMENTS TABLE:
----------------------------------------------------------------------------------------------------
Argument                        Type     Default      Description
----------------------------------------------------------------------------------------------------
-user                           str      (Required)   TikTok username of the model (without '@').
-mode                           str      manual       Operating mode:
                                                      * 'automatic': Monitors 24/7. When model goes
                                                        live, records immediately. When live ends,
                                                        resumes periodic checking.
                                                      * 'manual': Checks once. If live, records until
                                                        stream ends or 'q' is pressed, then exits.
-output                         str      ./downloads  Target directory where MP4 recordings are saved.
-ffmpeg                         str      ffmpeg       Path to the ffmpeg executable (or ffmpeg.exe).
-automatic_interval             float    5.0          Wait time (in minutes) between checks when model
                                                      is offline in 'automatic' mode.
-duration                       int      None         Optional max recording duration in seconds.
-telegram                       flag     False        Enables automatic background upload to Telegram
                                                      after recording completes or segments split.
-resolution_sensitivity         int      70           Resolution change sensitivity (0 - 100).
                                                      * 0 = Disabled
                                                      * 1-25 = Low sensitivity
                                                      * 26-50 = Medium sensitivity
                                                      * 51-75 = High sensitivity (Default: 70)
                                                      * 76-100 = Ultra sensitivity
                                                      Overrides recorder_config.json setting.
-on_res_change_restart_after    float    1.0          Cooldown delay (in seconds) between closing the
                                                      current segment and opening the new segment when
                                                      resolution changes. Overrides config setting.
----------------------------------------------------------------------------------------------------

KEYBOARD CONTROLS DURING RECORDING:
----------------------------------------------------------------------------------------------------
Key                     Action
----------------------------------------------------------------------------------------------------
q / Q                   Graceful stop: Sends 'q' to FFmpeg, finalizes current recording into MP4,
                        enqueues it for Telegram upload, and resumes checking if in automatic mode.
Ctrl + C                Interrupt: Gracefully finalizes current segment, enqueues upload, and shuts
                        down the recorder process.
----------------------------------------------------------------------------------------------------


====================================================================================================
3. RESOLUTION CHANGE DETECTION & AUTO-SEGMENTATION
====================================================================================================

During TikTok live streams, models frequently alter stream quality, orientation, or hardware setups,
causing resolution changes (e.g. 720x1280 -> 1080x1920). Without smart handling, FFmpeg will freeze,
corrupt timestamps, or drop frames.

HOW RESOLUTION CHANGE MONITORING WORKS:
1. FFprobe Thread: A lightweight background thread monitors the stream URL at intervals determined
   by the sensitivity level.
2. Stability Threshold: To avoid false positives caused by transient network glitches, the monitor
   requires a specific number of consistent readings before confirming a change.
3. Graceful Split: Once confirmed:
   a. 'q' is sent to the active FFmpeg process.
   b. FFmpeg finalizes the active FLV segment.
   c. The segment is converted into a standard playable MP4 file.
   d. The completed MP4 is enqueued into TelegramUploadWorker for upload.
   e. The recorder pauses for `on_res_change_restart_after` seconds.
   f. A new segment file is created (e.g., v02__user_2026.10.11_00-15-30.mp4) and recording resumes.

SENSITIVITY MAPPING TABLE:
----------------------------------------------------------------------------------------------------
Sensitivity Range   Poll Interval    Stability Count   Behavior Description
----------------------------------------------------------------------------------------------------
0                   None (Disabled)  None              Resolution monitoring completely disabled.
1 - 25              10 seconds       5 readings        Slow & conservative; ignores quick fluctuations.
26 - 50             7 seconds        4 readings        Balanced; suitable for unstable connections.
51 - 75             4 seconds        2 readings        Default (70); responds within 8s to genuine changes.
76 - 100            2 seconds        1 reading         Ultra fast; triggers on the first detected change.
----------------------------------------------------------------------------------------------------

CONFIGURATION PRIORITY:
    CLI Argument (-resolution_sensitivity)
      -> recorder_config.json ("resolution_sensitivity")
        -> Built-in Default (70)


====================================================================================================
4. TELEGRAM UPLOAD WORKER & MULTI-INSTANCE CONCURRENCY
====================================================================================================

OVERVIEW:
When -telegram is specified, TikTok Live Recorder activates TelegramUploadWorker.
The worker handles all uploads in the background so stream recording is never interrupted.

MULTI-INSTANCE CONCURRENCY (StringSession Architecture):
Traditional Telethon clients store session state in a local SQLite file (e.g., session.session).
When running 20 to 70 concurrent model recorders, simultaneous SQLite accesses cause
"sqlite3.OperationalError: database is locked" crashes.

Version 3.0 resolves this using StringSession:
- telegram.json stores a pre-authenticated `session_string`.
- TelegramUploadWorker initializes Telethon in memory using `StringSession(session_string)`.
- No SQLite database file is created or locked on disk.
- Unlimited recorder processes can upload to the same channel simultaneously.

QUEUE MECHANISM:
- FIFO queue: Each recorder maintains a thread-safe Queue for its video segments.
- Real-time progress callback: Telethon upload chunks report percentage to StatusManager.
- Status broadcasts: Status file reflects current upload state (UPLOADING, QUEUED, IDLE).
- Graceful shutdown: On process exit, the worker flushes remaining queue items via wait_pending().

TELEGRAM CONFIGURATION FILE (telegram.json):
Location: src/telegram.json
Structure:
{
  "api_id": 1234567,
  "api_hash": "0123456789abcdef0123456789abcdef",
  "chat_id": "-1001234567890",
  "session_string": "1BJWap1wBu7...[long base64 string]..."
}


====================================================================================================
5. STATUS TELEMETRY SYSTEM (.tiktok_status)
====================================================================================================

Each recorder process maintains a dedicated JSON status file under:
    src/.tiktok_status/<username>.json

TELEMETRY FIELDS IN STATUS JSON:
----------------------------------------------------------------------------------------------------
Field                       Type       Description
----------------------------------------------------------------------------------------------------
username                    string     TikTok handle of the tracked model.
state                       string     Current recorder state: RECORDING, WAITING, STOPPED.
pid                         int        Operating system Process ID.
started_at                  ISO str    Timestamp when recorder process was started.
last_heartbeat              ISO str    Timestamp of last live heartbeat (refreshed every ~5s).
current_file                string     Name of the file currently being recorded (or null).
file_size_mb                float      Current size of recording file in Megabytes.
output_path                 string     Target directory for video recordings.
resolution                  string     Current video resolution (e.g., "1080x1920").
last_online                 ISO str    Timestamp when the model was last detected online.
telegram_enabled            bool       True if -telegram argument is active.
telegram_status             string     Upload status: UPLOADING, QUEUED, IDLE, COMPLETED, ERROR.
telegram_pending            int        Number of video files currently waiting in the upload queue.
telegram_current_file       string     Full path of the video currently being transmitted.
telegram_progress_pct       int        Upload completion percentage (0 - 100%).
telegram_uploaded_count     int        Total count of videos uploaded during this session.
telegram_uploaded_mb        float      Total Megabytes uploaded to Telegram during this session.
telegram_last_upload        ISO str    Timestamp when the last successful upload finished.
----------------------------------------------------------------------------------------------------


====================================================================================================
6. TELEGRAM MONITOR CLI (telegram_monitor.py & --t FILTER)
====================================================================================================

telegram_monitor.py is a real-time terminal dashboard dedicated to Telegram upload queues.
It supports both rich ANSI terminal interfaces and plain-text fallback mode.

CLI ARGUMENTS TABLE:
----------------------------------------------------------------------------------------------------
Argument             Alias       Default          Description
----------------------------------------------------------------------------------------------------
--t [HOURS]          -t, --time  None             Activity filter window in hours:
                                                  * --t 0 : ONLY currently active queue (uploading
                                                            or pending items > 0). Hides idle entries.
                                                  * --t 2 : Active now OR active in the last 2 hours.
                                                  * --t 4 : Active now OR active in the last 4 hours.
                                                  * (omitted): Shows all history (unfiltered).
--path PATH                      Auto-detected    Drive path to check free disk space (e.g. M:\).
--status-dir DIR     -d          .tiktok_status   Path to status directory.
--refresh SECONDS    -r          2.0              Dashboard auto-refresh rate in seconds.
--once               -1          False            Print dashboard snapshot once and immediately exit.
--plain              -p          False            Force plain-text ASCII table (no rich/curses).
--upload-folder DIR  -u          None             Scans folder for historical MP4s and uploads them
                                                  sequentially via TelegramUploadWorker.
----------------------------------------------------------------------------------------------------

HOW THE --t FILTER WORKS:
1. When --t 0 is set:
   - Evaluates all status files in .tiktok_status.
   - Ignores all models whose queue is IDLE or whose pending count is 0.
   - Displays ONLY models actively uploading or waiting in queue.
   - If no uploads are active, prints: "No Telegram upload queues found matching filter (Active Queue Only)."

2. When --t N is set (e.g. --t 2 or --t 4):
   - Displays currently active queues.
   - PLUS models whose `telegram_last_upload` was within the last N hours.
   - PLUS models actively recording right now with Telegram enabled.
   - PLUS models that uploaded videos within the last N hours.
   - Hides models that have been idle or offline for longer than N hours.

EXAMPLE COMMANDS:
    python telegram_monitor.py --t 0 --path M:\
    python telegram_monitor.py --t 2 --path M:\
    python telegram_monitor.py --t 4 --path M:\
    python telegram_monitor.py --t 0 --once
    python telegram_monitor.py --upload-folder M:\records\archive


====================================================================================================
7. RECORDER STATUS MONITOR CLI (monitor.py)
====================================================================================================

monitor.py provides full operational status across all recorder instances (recording status,
resolutions, uptime, and disk capacity).

CLI ARGUMENTS TABLE:
----------------------------------------------------------------------------------------------------
Argument             Alias       Default          Description
----------------------------------------------------------------------------------------------------
--path PATH                      Auto-detected    Drive path for checking disk capacity (e.g. M:\).
--status-dir DIR     -d          .tiktok_status   Status directory to read.
--refresh SECONDS    -r          2.0              Refresh interval in seconds.
--plain              -p          False            Plain-text rendering.
----------------------------------------------------------------------------------------------------

EXAMPLE COMMANDS:
    python monitor.py --path M:\
    python monitor.py --plain --refresh 5


====================================================================================================
8. WINFORMS GUI MONITOR (TikTokRecorderGui.exe)
====================================================================================================

TikTokRecorderGui is a native Windows Forms C# application targeting .NET Framework 4.0.

GUI FEATURES:
1. Tab 1 - "📊 Status Dashboard":
   - Grid displaying all active/waiting recorder processes.
   - Real-time columns: Username, State, Last Online, Resolution, File Size, Current File, Uptime,
     Heartbeat, Output Path.
   - Color-coded states: Green (RECORDING), Orange (WAITING), Gray (STOPPED).

2. Tab 2 - "📺 Live Models":
   - Responsive cards showing TikTok live profile pictures / thumbnails.
   - Viewer count, stream title, and live/recording status pills.
   - Blue Pending Uploads Badge:
     * Located at top-right of the thumbnail card (#0088CC Telegram Blue).
     * Bold white text showing count of pending uploads.
     * Hidden automatically when pending uploads = 0.
     * Hover tooltip shows: "X pending Telegram upload(s)".
   - "Remember 'Only show recording models'" option: Checkbox state persists across app launches.
   - Thumbnail Size Presets:
     * Small: 150 x 190 px
     * Medium: 200 x 250 px (Default)
     * Large: 280 x 350 px
     * Extra Large: 360 x 450 px
     * Preserves exact aspect ratio (~4:5) across all cards.

3. Tab 3 - "✈️ Telegram Uploads":
   - Dedicated table for Telegram upload queue tracking.
   - Columns: Username, Upload Status, Pending, Current Upload, Progress, Uploaded, Last Upload, PID.
   - Color-coded: Green (UPLOADING), Cyan (In Queue), Orange (QUEUED), Red (ERROR).
   - "Only show active or queued uploads" filter checkbox.
   - Free disk space indicator and refresh countdown in footer.

4. Settings Form ("⚙️ Settings"):
   - Configurable Status Directory path.
   - Refresh interval (seconds).
   - Default tab on launch (Status Dashboard, Live Models, or Telegram Uploads).
   - Card thumbnail size selector.
   - Persisted in gui_settings.json.


====================================================================================================
9. CONFIGURATION FILES REFERENCE
====================================================================================================

1. recorder_config.json (Global Recording Settings):
Location: src/recorder_config.json
Default contents:
{
  "resolution_sensitivity": 70,
  "on_res_change_restart_after": 1
}

2. telegram.json (Telegram Credentials & Session):
Location: src/telegram.json
Required fields:
{
  "api_id": 1234567,
  "api_hash": "abcdef0123456789abcdef0123456789",
  "chat_id": "-1001234567890",
  "session_string": "..."
}

3. gui_settings.json (GUI User Preferences):
Location: Next to TikTokRecorderGui.exe
Auto-generated fields:
{
  "status_directory": "C:\\path\\to\\.tiktok_status",
  "refresh_interval": 5,
  "default_tab": 0,
  "show_recording_only": false,
  "thumbnail_size_index": 1
}


====================================================================================================
10. PRODUCTION COMMAND RECIPES & EXAMPLES
====================================================================================================

RECIPE 1: Record a single model 24/7 with automatic Telegram upload & default resolution handling:
    python main.py -user username123 -mode automatic -output M:\records -telegram

RECIPE 2: Record with high resolution sensitivity and 2-second reconnect delay:
    python main.py -user username123 -mode automatic -output M:\records -telegram -resolution_sensitivity 80 -on_res_change_restart_after 2

RECIPE 3: Record without resolution monitoring (traditional single file behavior):
    python main.py -user username123 -mode automatic -output M:\records -telegram -resolution_sensitivity 0

RECIPE 4: Monitor Telegram queue for ONLY currently active uploads:
    python telegram_monitor.py --t 0 --path M:\

RECIPE 5: Monitor Telegram queue for uploads active within the last 2 hours:
    python telegram_monitor.py --t 2 --path M:\

RECIPE 6: Monitor Telegram queue for uploads active within the last 4 hours:
    python telegram_monitor.py --t 4 --path M:\

RECIPE 7: Single snapshot check of active uploads in plain text:
    python telegram_monitor.py --t 0 --once --plain --path M:\

RECIPE 8: Batch upload an entire directory of past recordings to Telegram:
    python telegram_monitor.py --upload-folder M:\records\archive

====================================================================================================
End of Documentation
====================================================================================================
