import subprocess
import re
import io
import json
import os
import sys
import time
import threading
from collections import deque
from datetime import datetime

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

# Windows keyboard detection
try:
    import msvcrt
    HAS_MSVCRT = True
except ImportError:
    HAS_MSVCRT = False

from utils.video_management import VideoManagement

# Import config loader for sensitivity mapping
try:
    from utils.config_loader import get_resolution_params, normalize_corruption_sensitivity
except ImportError:
    try:
        from src.utils.config_loader import get_resolution_params, normalize_corruption_sensitivity
    except ImportError:
        # Fallback: inline mapping if config_loader not available
        def get_resolution_params(sensitivity):
            if sensitivity <= 0:
                return None
            if sensitivity <= 25:
                return (10, 4)
            elif sensitivity <= 50:
                return (6, 3)
            elif sensitivity <= 75:
                return (4, 2)
            elif sensitivity <= 89:
                return (2, 2)
            else:
                return (2, 1)

        def normalize_corruption_sensitivity(value):
            if isinstance(value, bool):
                raise ValueError(f"corruption_sensitivity must be 0.0-1.0 (or 1-100), got {value}")
            if isinstance(value, str):
                s = value.strip()
                val = float(s)
                if val < 0.0 or val > 100.0:
                    raise ValueError(f"corruption_sensitivity must be 0.0-1.0 (or 1-100), got {value}")
                if val == 0.0:
                    return 0.0
                if "." not in s and "e" not in s.lower():
                    return round(val / 100.0, 4)
                return round(val / 100.0, 4) if val > 1.0 else round(val, 4)
            if isinstance(value, int):
                if value < 0 or value > 100:
                    raise ValueError(f"corruption_sensitivity must be 0.0-1.0 (or 1-100), got {value}")
                return 0.0 if value == 0 else round(value / 100.0, 4)
            val = float(value)
            if val < 0.0 or val > 100.0:
                raise ValueError(f"corruption_sensitivity must be 0.0-1.0 (or 1-100), got {value}")
            if val == 0.0:
                return 0.0
            return round(val / 100.0, 4) if val > 1.0 else round(val, 4)

# Regex to catch resolution from FFprobe JSON output (fallback) and FFmpeg input stream header
RESOLUTION_PATTERN = re.compile(r'"width"\s*:\s*(\d+).*?"height"\s*:\s*(\d+)', re.DOTALL)
FFMPEG_INPUT_RES_PATTERN = re.compile(
    r"Stream #0:\d+.*?Video:\s*(?!rawvideo\b)\S+.*?,\s*(\d{2,5})x(\d{2,5})\b"
)

# Tier 1: Regex matching FFmpeg decoder/demuxer bitstream corruption warnings
BITSTREAM_CORRUPTION_PATTERN = re.compile(
    r"(error while decoding MB|concealing \d+ DC|corrupt decoded frame|"
    r"Reference \d+ >= \d+|Invalid NAL unit|PPS id out of range|"
    r"non-existing PPS|missing picture in access unit|"
    r"cabac decode of qscale diff failed|bytestream overread|slice mismatch)",
    re.IGNORECASE,
)

PROBE_WIDTH = 64
PROBE_HEIGHT = 64
PROBE_FRAME_BYTES = PROBE_WIDTH * PROBE_HEIGHT * 3

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _crop_active_region(f):
    """
    Strip solid black/uniform letterbox & pillarbox bars (common in TikTok PK battles
    and 16:9-in-9:16 streams) so sharp letterbox edges do not look like slice tears.
    """
    h, w, _ = f.shape
    row_lum = np.mean(f, axis=(1, 2))
    row_std = np.std(f, axis=(1, 2))
    r0, r1 = 0, h
    while r0 < h - 20 and row_lum[r0] < 14.0 and row_std[r0] < 9.0:
        r0 += 1
    while r1 > r0 + 20 and row_lum[r1 - 1] < 14.0 and row_std[r1 - 1] < 9.0:
        r1 -= 1
    # Guard 1-pixel anti-aliased transition row at letterbox borders
    if r0 > 0 and (r1 - r0) > 22:
        r0 += 1
    if r1 < h and (r1 - r0) > 22:
        r1 -= 1

    sub = f[r0:r1, :, :]
    col_lum = np.mean(sub, axis=(0, 2))
    col_std = np.std(sub, axis=(0, 2))
    c0, c1 = 0, w
    while c0 < w - 20 and col_lum[c0] < 14.0 and col_std[c0] < 9.0:
        c0 += 1
    while c1 > c0 + 20 and col_lum[c1 - 1] < 14.0 and col_std[c1 - 1] < 9.0:
        c1 -= 1
    if c0 > 0 and (c1 - c0) > 22:
        c0 += 1
    if c1 < w and (c1 - c0) > 22:
        c1 -= 1

    return f[r0:r1, c0:c1, :]


def compute_visual_corruption_score(frame_rgb):
    """
    Compute visual macroblock/rainbow corruption metrics on a 64x64x3 RGB frame.
    Immune to letterbox bars, 2-way/4-way PK split dividers, and normal saturated/LED lighting.

    Args:
        frame_rgb: Raw bytes (12288 bytes) or numpy uint8 array of shape (64, 64, 3).

    Returns:
        (corruption_index, neon_score, slice_score, block_score) each in [0.0, 1.0].
    """
    if not HAS_NUMPY:
        return (0.0, 0.0, 0.0, 0.0)

    if isinstance(frame_rgb, (bytes, bytearray, memoryview)):
        arr = np.frombuffer(frame_rgb, dtype=np.uint8).reshape((PROBE_HEIGHT, PROBE_WIDTH, 3))
    else:
        arr = np.asarray(frame_rgb, dtype=np.uint8).reshape((PROBE_HEIGHT, PROBE_WIDTH, 3))

    f_full = arr.astype(np.float32)
    f = _crop_active_region(f_full)
    r, g, b = f[:, :, 0], f[:, :, 1], f[:, :, 2]

    # Metric A: Horizontal Slice Boundary Discontinuity (slice_score)
    row_diffs = np.mean(np.abs(f[1:, :, :] - f[:-1, :, :]), axis=(1, 2))
    n_rd = len(row_diffs)
    if n_rd >= 12:
        # Ignore top 2 row jumps so 2-way/4-way PK split-screen dividers do not false-trigger
        sorted_rd = np.sort(row_diffs)
        multi_slice_band = float(np.mean(sorted_rd[-8:-2]))
        band_ratio = multi_slice_band / (float(np.median(row_diffs)) + 6.0)
        slice_bands = float(np.clip((band_ratio - 2.6) / 3.4, 0.0, 1.0))

        grid4 = np.zeros(n_rd, dtype=bool)
        grid4[3::4] = True
        grid8 = np.zeros(n_rd, dtype=bool)
        grid8[7::8] = True
        p_ratios = [1.0]
        if np.any(grid4) and np.any(~grid4):
            p_ratios.append(float(np.percentile(row_diffs[grid4], 60)) / (float(np.median(row_diffs[~grid4])) + 5.0))
        if np.sum(grid8) >= 3 and np.any(~grid8):
            p_ratios.append(float(np.percentile(row_diffs[grid8], 60)) / (float(np.median(row_diffs[~grid8])) + 5.0))
        periodic_ratio = max(p_ratios)
        slice_periodic = float(np.clip((periodic_ratio - 1.35) / 1.65, 0.0, 1.0))
        slice_score = max(slice_periodic, slice_bands)
    else:
        slice_score = 0.0

    # Metric C: 2D Macroblock Grid Edge Ratio (block_score)
    dx = np.mean(np.abs(f[:, 1:, :] - f[:, :-1, :]), axis=(0, 2))
    dy = row_diffs
    if len(dx) >= 12 and len(dy) >= 12:
        gx4 = np.zeros(len(dx), dtype=bool)
        gx4[3::4] = True
        gy4 = np.zeros(len(dy), dtype=bool)
        gy4[3::4] = True
        rx = float(np.percentile(dx[gx4], 65)) / (float(np.median(dx[~gx4])) + 4.0)
        ry = float(np.percentile(dy[gy4], 65)) / (float(np.median(dy[~gy4])) + 4.0)
        min_r = min(rx, ry)
        max_r = max(rx, ry)
        block_ratio = (0.6 * min_r + 0.4 * max_r) if min_r > 1.08 else min_r
        block_score = float(np.clip((block_ratio - 1.22) / 1.55, 0.0, 1.0))
    else:
        block_score = 0.0

    # Metric B: True YUV Chroma Plane Corruption (neon_score)
    # Uninitialized YUV (0,0,0) -> RGB(0, ~135, 0); clipped YUV -> digital green / magenta blocks.
    yuv_zero_green = (r < 18.0) & (b < 18.0) & (g > 118.0)
    neon_green = ((r < 28.0) & (b < 28.0) & (g > 185.0)) | yuv_zero_green
    neon_magenta = (r > 205.0) & (g < 25.0) & (b > 205.0)

    yuv_zero_frac = float(np.mean(yuv_zero_green))
    green_frac = float(np.mean(neon_green))
    magenta_frac = float(np.mean(neon_magenta))

    if green_frac >= 0.025 and magenta_frac >= 0.025:
        neon_raw = (green_frac + magenta_frac) * 5.5
    elif yuv_zero_frac >= 0.35:
        neon_raw = 0.65 + (yuv_zero_frac - 0.35) * 1.1
    else:
        single_frac = max(green_frac, magenta_frac)
        structural_gate = 0.15 + 0.85 * max(slice_score, block_score)
        neon_raw = single_frac * 2.8 * structural_gate
        if single_frac < 0.03:
            neon_raw *= 0.25
    neon_score = float(np.clip(neon_raw, 0.0, 1.0))

    structural = (0.55 * slice_score) + (0.45 * block_score)
    corruption_index = (0.45 * neon_score) + (0.35 * slice_score) + (0.20 * block_score)
    if neon_score > 0.25 and structural > 0.25:
        corruption_index += 0.25 * min(neon_score, structural)
    if yuv_zero_frac >= 0.45:
        corruption_index = max(corruption_index, min(0.92, 0.75 + (yuv_zero_frac - 0.45) * 0.4))
    if slice_score >= 0.70 and block_score >= 0.60:
        corruption_index = max(corruption_index, structural)

    corruption_index = float(np.clip(corruption_index, 0.0, 1.0))
    return (corruption_index, float(neon_score), float(slice_score), float(block_score))


class StreamCorruptionWatchdog:
    """
    Two-tier stream corruption watchdog:
      - Tier 1: FFmpeg stderr bitstream error sliding-window rate & multi-second persistence tracker.
      - Tier 2: Lightweight 64x64 keyframe visual macroblock/YUV corruption probe.
    """

    def __init__(self, sensitivity=0.65, error_window_seconds=10.0,
                  warmup_seconds=10.0, required_consecutive_visual=None):
        self.sensitivity = normalize_corruption_sensitivity(sensitivity)
        self.enabled = self.sensitivity > 0.0
        self.error_window_seconds = float(error_window_seconds)
        self.warmup_seconds = float(warmup_seconds)
        if required_consecutive_visual is None:
            self.required_consecutive_visual = max(2, int(round(6.0 - (4.0 * self.sensitivity))))
        else:
            self.required_consecutive_visual = max(1, int(required_consecutive_visual))

        self.max_allowed_errors = max(3, int(round(65 * (1.15 - self.sensitivity))))
        self.min_error_seconds = max(2, int(round(5.0 - (3.0 * self.sensitivity))))
        self.visual_threshold = round(0.90 - (self.sensitivity * 0.50), 4)

        self.start_time = time.monotonic()
        self.error_timestamps = deque()
        self.consecutive_visual_hits = 0
        self._last_frame_bytes = None

        self._lock = threading.Lock()
        self.corruption_detected = threading.Event()
        self.trigger_reason = None
        self.trigger_score = 0.0
        self.trigger_threshold = 0.0

    def _trip(self, reason, score, threshold):
        """Record trigger once and signal listeners."""
        if self.corruption_detected.is_set():
            return
        self.trigger_reason = reason
        self.trigger_score = score
        self.trigger_threshold = threshold
        self.corruption_detected.set()
        print(
            f"\n[WATCHDOG] Stream corruption detected "
            f"(Score: {score:.2f} >= Threshold: {threshold:.2f}). "
            f"Splitting session... [{reason}]"
        )

    def feed_stderr_line(self, line):
        """Tier 1: Check an FFmpeg stderr line against bitstream corruption patterns."""
        if not self.enabled or self.corruption_detected.is_set():
            return False
        if not BITSTREAM_CORRUPTION_PATTERN.search(line):
            return False

        now = time.monotonic()
        with self._lock:
            if self.corruption_detected.is_set():
                return True
            self.error_timestamps.append(now)
            cutoff = now - self.error_window_seconds
            while self.error_timestamps and self.error_timestamps[0] < cutoff:
                self.error_timestamps.popleft()

            count = len(self.error_timestamps)
            distinct_seconds = len({int(ts) for ts in self.error_timestamps})
            error_rate_score = min(1.0, count / self.max_allowed_errors)
            if count >= self.max_allowed_errors and distinct_seconds >= self.min_error_seconds:
                self._trip(
                    f"Tier 1 Bitstream: {count}/{self.max_allowed_errors} errors across {distinct_seconds}s in {self.error_window_seconds:.0f}s",
                    error_rate_score,
                    1.0,
                )
                return True
        return False

    def feed_frame(self, frame_bytes):
        """Tier 2: Score a 64x64x3 RGB24 keyframe and trigger after N consecutive distinct hits."""
        if not self.enabled or not HAS_NUMPY or self.corruption_detected.is_set():
            return False

        now = time.monotonic()
        if (now - self.start_time) < self.warmup_seconds:
            return False

        raw = bytes(frame_bytes)
        with self._lock:
            if self._last_frame_bytes is not None and raw == self._last_frame_bytes:
                return False
            self._last_frame_bytes = raw

        score, neon_s, slice_s, block_s = compute_visual_corruption_score(raw)
        with self._lock:
            if self.corruption_detected.is_set():
                return True
            if score >= self.visual_threshold:
                self.consecutive_visual_hits += 1
                print(
                    f"[WATCHDOG] Visual anomaly {self.consecutive_visual_hits}/{self.required_consecutive_visual} "
                    f"(Score: {score:.2f} >= {self.visual_threshold:.2f} | "
                    f"neon={neon_s:.2f}, slice={slice_s:.2f}, block={block_s:.2f})"
                )
                if self.consecutive_visual_hits >= self.required_consecutive_visual:
                    self._trip(
                        f"Tier 2 Visual: neon={neon_s:.2f}, slice={slice_s:.2f}, block={block_s:.2f}",
                        score,
                        self.visual_threshold,
                    )
                    return True
            else:
                self.consecutive_visual_hits = 0
        return False

    def is_corrupted(self):
        return self.corruption_detected.is_set()


def _gracefully_stop_ffmpeg(process):
    """Send 'q' to FFmpeg stdin and wait up to 5s for container finalization."""
    if process is None or process.poll() is not None:
        return
    try:
        if process.stdin:
            process.stdin.write(b"q")
            process.stdin.flush()
        process.wait(timeout=5)
    except (IOError, OSError, ValueError, subprocess.TimeoutExpired):
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def _read_exact(stream, num_bytes):
    """Read exactly num_bytes from a binary stream, returning None on EOF."""
    chunks = []
    remaining = num_bytes
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


class ResolutionMonitor:
    """
    Monitors a stream URL for resolution changes using ffprobe.
    Runs in a separate thread and sets a flag when resolution changes.
    """

    def __init__(self, stream_url, ffprobe_path="ffprobe", poll_interval=3,
                 stability_threshold=2, status_manager=None):
        self.stream_url = stream_url
        self.ffprobe_path = ffprobe_path
        self.poll_interval = poll_interval
        self.stability_threshold = stability_threshold
        self.status_manager = status_manager

        self._lock = threading.Lock()
        self.current_resolution = None
        self.resolution_changed = threading.Event()
        self.new_resolution = None
        self.stop_event = threading.Event()
        self._thread = None

        # Stability tracking
        self.pending_resolution = None
        self.consistency_count = 0

    def set_initial_resolution(self, width, height):
        """
        Seed the baseline resolution from FFmpeg's opened input stream header so
        the monitor matches the exact container dimensions without startup race conditions.
        """
        if not width or not height or width <= 0 or height <= 0:
            return
        with self._lock:
            if self.current_resolution is None:
                self.current_resolution = (int(width), int(height))
                print(f"[*] Recording Resolution: {width}x{height}")
                if self.status_manager:
                    try:
                        self.status_manager.update_resolution(f"{width}x{height}")
                    except Exception:
                        pass

    def get_stream_resolution(self):
        """
        Uses ffprobe to get the current resolution of the stream.
        Returns tuple (width, height) with positive dimensions, or None if failed.
        """
        cmd = [
            self.ffprobe_path,
            "-v", "error",
            "-rw_timeout", "10000000",
            "-analyzeduration", "5000000",
            "-probesize", "2000000",
            "-user_agent", BROWSER_USER_AGENT,
            "-referer", "https://www.tiktok.com/",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "json",
            self.stream_url,
        ]

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=15,
                encoding="utf-8",
                errors="replace"
            )

            if result.returncode == 0 and result.stdout:
                try:
                    data = json.loads(result.stdout)
                    streams = data.get("streams") or []
                    if streams:
                        width = int(streams[0].get("width") or 0)
                        height = int(streams[0].get("height") or 0)
                        if width > 0 and height > 0:
                            return (width, height)
                except Exception:
                    match = RESOLUTION_PATTERN.search(result.stdout)
                    if match:
                        width = int(match.group(1))
                        height = int(match.group(2))
                        if width > 0 and height > 0:
                            return (width, height)
        except subprocess.TimeoutExpired:
            pass
        except Exception:
            pass

        return None

    def _monitor_loop(self):
        """
        Main monitoring loop that runs in a thread.
        Polls the stream resolution and checks for changes.
        """
        display_counter = 0
        display_interval = max(1, 60 // max(1, int(self.poll_interval)))

        # Brief initial wait so FFmpeg's own input header usually seeds current_resolution first
        if self.stop_event.wait(timeout=min(2.0, float(self.poll_interval))):
            return

        while not self.stop_event.is_set():
            resolution = self.get_stream_resolution()

            if resolution:
                with self._lock:
                    cur_res = self.current_resolution
                    if cur_res is None:
                        self.current_resolution = resolution
                        cur_res = resolution
                        print(f"[*] Recording Resolution: {resolution[0]}x{resolution[1]}")
                        if self.status_manager:
                            try:
                                self.status_manager.update_resolution(f"{resolution[0]}x{resolution[1]}")
                            except Exception:
                                pass
                        self.stop_event.wait(timeout=self.poll_interval)
                        continue

                if resolution != cur_res:
                    if resolution == self.pending_resolution:
                        self.consistency_count += 1
                    else:
                        self.pending_resolution = resolution
                        self.consistency_count = 1

                    if self.consistency_count < self.stability_threshold:
                        print(
                            f"[*] Verifying resolution change: "
                            f"{cur_res[0]}x{cur_res[1]} -> {resolution[0]}x{resolution[1]} "
                            f"({self.consistency_count}/{self.stability_threshold})..."
                        )

                    if self.consistency_count >= self.stability_threshold:
                        self.new_resolution = resolution
                        print(
                            f"\n[!] Resolution Change Confirmed: "
                            f"{cur_res[0]}x{cur_res[1]} -> {resolution[0]}x{resolution[1]}"
                        )
                        if self.status_manager:
                            try:
                                self.status_manager.update_resolution(f"{resolution[0]}x{resolution[1]}")
                            except Exception:
                                pass
                        self.resolution_changed.set()
                        return
                else:
                    self.pending_resolution = None
                    self.consistency_count = 0

                    display_counter += 1
                    if display_counter >= display_interval:
                        print(f"[*] Current Resolution: {resolution[0]}x{resolution[1]} (Stable)")
                        display_counter = 0

            self.stop_event.wait(timeout=self.poll_interval)

    def start(self):
        """Start the resolution monitoring thread."""
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()

    def stop(self):
        """Stop the resolution monitoring thread."""
        self.stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)

    def has_changed(self):
        """Check if resolution has changed."""
        return self.resolution_changed.is_set()


def extract_video_frame(video_path: str, output_jpg_path: str, ffmpeg_path: str = "ffmpeg", offset_seconds: float = 1.5) -> bool:
    """
    Extract a single frame from video at offset_seconds (1-2s into video).
    Returns True if successfully created and non-empty.
    """
    temp_jpg = output_jpg_path + ".tmp.jpg"
    cmd = [
        ffmpeg_path, "-y",
        "-ss", str(offset_seconds),
        "-i", video_path,
        "-vframes", "1",
        "-q:v", "2",
        "-f", "image2",
        temp_jpg
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=10)
        if res.returncode == 0 and os.path.exists(temp_jpg) and os.path.getsize(temp_jpg) > 500:
            if os.path.exists(output_jpg_path):
                try:
                    os.remove(output_jpg_path)
                except Exception:
                    pass
            os.rename(temp_jpg, output_jpg_path)
            return True
    except Exception:
        pass
    finally:
        if os.path.exists(temp_jpg):
            try:
                os.remove(temp_jpg)
            except Exception:
                pass
    return False


def start_live_screenshot_worker(recording_file: str, screenshot_path: str, ffmpeg_path: str = "ffmpeg"):
    """
    Spawns a background thread to take a screenshot after 1 second of recording starting,
    with reasonable retry intervals in case of buffering/keyframe delay.
    """
    stop_event = threading.Event()

    def _worker():
        delays = [1.0, 1.5, 2.5, 3.0]
        for delay in delays:
            if stop_event.is_set():
                break
            time.sleep(delay)
            if stop_event.is_set():
                break
            if os.path.exists(recording_file) and os.path.getsize(recording_file) > 1000:
                if extract_video_frame(recording_file, screenshot_path, ffmpeg_path=ffmpeg_path, offset_seconds=1.5):
                    print(f"[*] [Screenshot] Captured video screenshot: {os.path.basename(screenshot_path)}")
                    return
        if not os.path.exists(screenshot_path) and os.path.exists(recording_file) and os.path.getsize(recording_file) > 1000:
            if extract_video_frame(recording_file, screenshot_path, ffmpeg_path=ffmpeg_path, offset_seconds=1.0):
                print(f"[*] [Screenshot] Captured video screenshot: {os.path.basename(screenshot_path)}")

    thread = threading.Thread(target=_worker, daemon=True, name="LiveVideoScreenshotWorker")
    thread.start()
    return stop_event, thread


def record_stream(stream_url, output_file, ffmpeg_path="ffmpeg", status_manager=None,
                  resolution_sensitivity=70, corruption_sensitivity=0.65):
    """
    Records the stream and restarts if resolution changes or stream corruption is detected.
    Returns: 'FINISHED', 'RESTART', 'RESTART_CORRUPTION', 'ERROR', 'MANUAL_STOP', or 'STOP_AND_EXIT'
    """
    print(f"[*] [SmartRecorder] Starting: {os.path.basename(output_file)}")
    print(f"[*] [Controls] Press 'q' to stop & choose action | Press 'x' to stop & exit session immediately")

    # Determine if resolution monitoring is enabled
    res_params = get_resolution_params(resolution_sensitivity)
    monitor_enabled = res_params is not None
    monitor = None

    if monitor_enabled:
        poll_interval, stability_threshold = res_params
        print(f"[*] [SmartRecorder] Resolution monitor: sensitivity={resolution_sensitivity}, poll={poll_interval}s, threshold={stability_threshold}")

        if ffmpeg_path.endswith("ffmpeg") or ffmpeg_path.endswith("ffmpeg.exe"):
            ffprobe_path = ffmpeg_path.replace("ffmpeg", "ffprobe")
        else:
            ffprobe_path = "ffprobe"

        monitor = ResolutionMonitor(
            stream_url, ffprobe_path=ffprobe_path,
            poll_interval=poll_interval, stability_threshold=stability_threshold,
            status_manager=status_manager,
        )
        monitor.start()
    else:
        print(f"[*] [SmartRecorder] Resolution monitoring DISABLED (sensitivity=0)")

    # Initialize stream corruption watchdog (Tier 1 stderr + Tier 2 keyframe probe)
    norm_corruption = normalize_corruption_sensitivity(corruption_sensitivity)
    watchdog = StreamCorruptionWatchdog(sensitivity=norm_corruption) if norm_corruption > 0.0 else None
    if watchdog:
        tier2_state = f"active, {watchdog.required_consecutive_visual} hits" if HAS_NUMPY else "disabled (numpy missing)"
        print(
            f"[*] [SmartRecorder] Corruption watchdog: sensitivity={watchdog.sensitivity:.2f}, "
            f"tier1_max_err={watchdog.max_allowed_errors}/10s (>={watchdog.min_error_seconds}s), "
            f"tier2_threshold={watchdog.visual_threshold:.2f} ({tier2_state})"
        )
    else:
        print("[*] [SmartRecorder] Corruption watchdog DISABLED (sensitivity=0.0)")

    # Build FFmpeg command (attach lightweight passthrough keyframe probe only when Tier 2 is active)
    use_visual_pipe = bool(watchdog and HAS_NUMPY)
    if use_visual_pipe:
        cmd = [
            ffmpeg_path, "-y", "-loglevel", "info",
            "-rw_timeout", "10000000",  # 10 second read/write timeout
            "-skip_frame", "nokey",     # Decode only keyframes for secondary probe (<1% CPU)
            "-i", stream_url,
            "-map", "0:v:0?", "-map", "0:a:0?",
            "-c", "copy",
            output_file,
            "-map", "0:v:0?",
            "-vf", "select='isnan(prev_selected_t)+gte(t-prev_selected_t,3)',scale=64:64",
            "-fps_mode", "passthrough",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "pipe:1",
        ]
    else:
        cmd = [
            ffmpeg_path, "-y", "-loglevel", "info",
            "-rw_timeout", "10000000",  # 10 second read/write timeout
            "-i", stream_url,
            "-c", "copy",
            output_file,
        ]

    print(f"[*] [SmartRecorder] Stream URL: {stream_url[:100]}...")

    process = None
    try:
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except Exception as e:
        print(f"[!] FFmpeg launch failed: {e}")
        if monitor:
            monitor.stop()
        return "ERROR"

    # Derive linked screenshot path (matches final video filename)
    if output_file.endswith("_flv.mp4"):
        screenshot_path = output_file.replace("_flv.mp4", ".jpg")
    else:
        screenshot_path = os.path.splitext(output_file)[0] + ".jpg"

    shot_stop_event, shot_thread = start_live_screenshot_worker(
        output_file, screenshot_path, ffmpeg_path=ffmpeg_path
    )

    def convert_and_return(status):
        """Helper to convert FLV to MP4 before returning status."""
        shot_stop_event.set()
        if os.path.exists(output_file) and os.path.getsize(output_file) > 0:
            VideoManagement.convert_flv_to_mp4(output_file, ffmpeg_path=ffmpeg_path)
            final_mp4 = output_file.replace("_flv.mp4", ".mp4")
            if os.path.exists(final_mp4) and not os.path.exists(screenshot_path):
                if not extract_video_frame(final_mp4, screenshot_path, ffmpeg_path=ffmpeg_path, offset_seconds=1.0):
                    extract_video_frame(final_mp4, screenshot_path, ffmpeg_path=ffmpeg_path, offset_seconds=0.2)
        else:
            print(f"[!] Output file empty or missing: {output_file}")
        return status

    BOLD = "\033[1m"
    RESET = "\033[0m"

    def format_ffmpeg_line(line):
        """Format FFmpeg progress line with MB size and alternating bold."""
        size_match = re.search(r'size=\s*(\d+)\s*(kB|KiB)', line, re.IGNORECASE)
        if size_match:
            size_value = int(size_match.group(1))
            mb_value = size_value / 1024
            line = re.sub(r'size=\s*\d+\s*(kB|KiB)', f'size={mb_value:.2f}MB', line, flags=re.IGNORECASE)

        parts = re.findall(r'(\w+)=\s*([^\s]+)', line)
        if parts:
            formatted_parts = []
            for i, (key, value) in enumerate(parts):
                if i % 2 == 0:
                    formatted_parts.append(f"{BOLD}{key}={value}{RESET}")
                else:
                    formatted_parts.append(f"{key}={value}")
            return "[FFmpeg] " + "  ".join(formatted_parts)

        return f"[FFmpeg] {line}"

    stderr_recent = deque(maxlen=30)

    def read_stderr():
        in_output_section = False
        initial_res_detected = False
        try:
            err_stream = io.TextIOWrapper(
                process.stderr, encoding="utf-8", errors="replace", newline=None
            )
            for line in err_stream:
                line = line.strip()
                if not line:
                    continue
                stderr_recent.append(line)

                if line.startswith("Output #"):
                    in_output_section = True
                elif not in_output_section and not initial_res_detected:
                    res_match = FFMPEG_INPUT_RES_PATTERN.search(line)
                    if res_match:
                        w, h = int(res_match.group(1)), int(res_match.group(2))
                        if w > 0 and h > 0:
                            initial_res_detected = True
                            if monitor:
                                monitor.set_initial_resolution(w, h)
                            elif status_manager:
                                try:
                                    status_manager.update_resolution(f"{w}x{h}")
                                except Exception:
                                    pass

                if watchdog:
                    watchdog.feed_stderr_line(line)
                if "time=" in line:
                    print(format_ffmpeg_line(line))
                elif "error" in line.lower():
                    print(f"[FFmpeg] {line[:150]}")
        except Exception:
            pass

    stderr_thread = threading.Thread(target=read_stderr, daemon=True)
    stderr_thread.start()

    def read_stdout():
        try:
            if use_visual_pipe:
                while True:
                    frame_bytes = _read_exact(process.stdout, PROBE_FRAME_BYTES)
                    if frame_bytes is None:
                        break
                    if watchdog:
                        watchdog.feed_frame(frame_bytes)
            else:
                while process.stdout.read(4096):
                    pass
        except Exception:
            pass

    stdout_thread = threading.Thread(target=read_stdout, daemon=True)
    stdout_thread.start()

    try:
        while True:
            if watchdog and watchdog.is_corrupted():
                print("[!] Restarting session due to stream corruption...")
                if monitor:
                    monitor.stop()
                _gracefully_stop_ffmpeg(process)
                return convert_and_return("RESTART_CORRUPTION")

            if monitor and monitor.has_changed():
                print("[!] Restarting session due to resolution change...")
                _gracefully_stop_ffmpeg(process)
                if monitor:
                    monitor.stop()
                return convert_and_return("RESTART")

            exit_code = process.poll()
            if exit_code is not None:
                if monitor:
                    monitor.stop()
                if watchdog and watchdog.is_corrupted():
                    return convert_and_return("RESTART_CORRUPTION")
                if exit_code == 0:
                    return convert_and_return("FINISHED")
                else:
                    stderr_thread.join(timeout=1)
                    if stderr_recent:
                        tail = " | ".join(list(stderr_recent)[-5:])
                        print(f"[!] FFmpeg stderr: {tail[:500]}")
                    return convert_and_return("FINISHED")

            if HAS_MSVCRT and msvcrt.kbhit():
                key = msvcrt.getch()
                if key in (b'q', b'Q'):
                    print("\n[*] 'q' pressed - Gracefully stopping recording...")
                    if monitor:
                        monitor.stop()
                    _gracefully_stop_ffmpeg(process)
                    return convert_and_return("MANUAL_STOP")
                elif key in (b'x', b'X'):
                    print("\n[*] 'x' pressed - Gracefully stopping recording and terminating session...")
                    if monitor:
                        monitor.stop()
                    _gracefully_stop_ffmpeg(process)
                    return convert_and_return("STOP_AND_EXIT")

            if status_manager:
                try:
                    if os.path.exists(output_file):
                        file_size_mb = os.path.getsize(output_file) / (1024 * 1024)
                        status_manager.update_recording_progress(file_size_mb)
                    else:
                        status_manager.heartbeat()
                except Exception:
                    pass

            time.sleep(0.5)

    except KeyboardInterrupt:
        print(f"\n[*] Gracefully stopping recording (CTRL+C received)...")
        if monitor:
            monitor.stop()
        _gracefully_stop_ffmpeg(process)
        return convert_and_return("STOP_AND_EXIT")

    except Exception as e:
        print(f"[!] Recorder Error: {e}")
        if monitor:
            monitor.stop()
        if process:
            try:
                process.terminate()
            except Exception:
                process.kill()
        return "ERROR"

    return "FINISHED"
