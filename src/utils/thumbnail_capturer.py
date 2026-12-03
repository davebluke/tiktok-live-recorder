"""
Thumbnail Capturer for TikTok Live Recorder.

This module captures a single frame from a live stream and saves it
as a JPEG image in the status directory. Used by the GUI to display
live thumbnails for recording models.
"""

import os
import subprocess
import threading
import time
from typing import Callable, Optional


# Default status directory (same as status_manager.py)
DEFAULT_STATUS_DIR = ".tiktok_status"
DEFAULT_CAPTURE_INTERVAL = 15

# Browser headers so TikTok CDN edges do not reject FFmpeg HTTP connections
FFMPEG_HTTP_HEADERS = (
    "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36\r\n"
    "Referer: https://www.tiktok.com/\r\n"
)


class ThumbnailCapturer:
    """
    Captures thumbnails from a live stream using FFmpeg.
    Runs in a background thread to avoid blocking the recorder.
    """
    
    def __init__(self, username: str, stream_url: str, 
                 ffmpeg_path: str = "ffmpeg",
                 status_dir: str = DEFAULT_STATUS_DIR,
                 capture_interval: int = DEFAULT_CAPTURE_INTERVAL,
                 stream_url_provider: Optional[Callable[[], Optional[str]]] = None):
        """
        Initialize the thumbnail capturer.
        
        Args:
            username: TikTok username (used for filename)
            stream_url: URL of the live stream
            ffmpeg_path: Path to ffmpeg executable
            status_dir: Directory to save thumbnails
            capture_interval: Seconds between captures (default 15)
            stream_url_provider: Optional callback to fetch a fresh stream URL if CDN token expires
        """
        self.username = username
        self.stream_url = stream_url
        self.ffmpeg_path = ffmpeg_path
        self.status_dir = status_dir
        self.capture_interval = max(5, int(capture_interval))
        self.stream_url_provider = stream_url_provider
        self.output_path = os.path.join(status_dir, f"{username}.jpg")
        
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._consecutive_failures = 0
        
        # Ensure status directory exists
        os.makedirs(status_dir, exist_ok=True)

    def _replace_atomic(self, temp_path: str) -> bool:
        """Atomically swap temp_path into self.output_path with retries for Windows readers."""
        for attempt in range(5):
            try:
                os.replace(temp_path, self.output_path)
                return True
            except PermissionError:
                if attempt < 4:
                    time.sleep(0.05)
            except OSError:
                if attempt < 4:
                    time.sleep(0.05)
                else:
                    raise
        return False
    
    def capture_once(self, is_first_try: bool = False, slow_probe: bool = False) -> bool:
        """
        Capture a single frame from the stream.
        
        Args:
            is_first_try: If True, use longer timeout for initial connection.
            slow_probe: If True, use larger analyze/probe buffers for difficult streams.
        
        Returns:
            True if capture succeeded, False otherwise.
        """
        current_url = self.stream_url
        if not current_url:
            return False

        # Use PID/thread-safe temp file to avoid partial writes
        temp_path = f"{self.output_path}.{os.getpid()}.tmp.jpg"
        
        process_timeout = 30 if (is_first_try or slow_probe) else 15
        network_timeout = "12000000"  # 12 second network timeout (microseconds)
        analyze_duration = "15000000" if slow_probe else "3000000"
        probe_size = "8000000" if slow_probe else "2000000"
        
        cmd = [
            self.ffmpeg_path,
            "-y",  # Overwrite output
            "-loglevel", "error",  # Suppress benign H.264 warnings
            "-headers", FFMPEG_HTTP_HEADERS,
            # Network handling options for TikTok streams
            "-reconnect", "1",
            "-reconnect_streamed", "1",
            "-reconnect_delay_max", "3",
            "-rw_timeout", network_timeout,
            "-analyzeduration", analyze_duration,
            "-probesize", probe_size,
            "-i", current_url,
            "-frames:v", "1",  # Capture 1 frame
            "-q:v", "2",  # High quality JPEG
            "-vf", "scale=-1:400",  # Fixed height 400, preserve aspect ratio
            "-f", "image2",  # Explicitly specify image output format
            temp_path
        ]
        
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=process_timeout,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            
            if result.returncode != 0:
                if result.stderr:
                    print(f"[!] [Thumbnail] FFmpeg failed with code {result.returncode}: {result.stderr[:200].strip()}")
                return False
            
            if os.path.exists(temp_path):
                file_size = os.path.getsize(temp_path)
                if file_size > 200:
                    if self._replace_atomic(temp_path):
                        print(f"[*] [Thumbnail] Captured: {self.username}.jpg ({file_size} bytes)")
                        return True
                else:
                    print(f"[!] [Thumbnail] File too small: {file_size} bytes")
            else:
                print(f"[!] [Thumbnail] Temp file not created")
                    
        except subprocess.TimeoutExpired:
            print(f"[!] [Thumbnail] Capture timed out for {self.username} (timeout={process_timeout}s)")
        except Exception as e:
            print(f"[!] [Thumbnail] Capture error for {self.username}: {e}")
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
        
        return False

    def _try_refresh_stream_url(self) -> bool:
        """Fetch a fresh signed stream URL if the current CDN token expired."""
        if not self.stream_url_provider:
            return False
        try:
            fresh_url = self.stream_url_provider()
            if fresh_url:
                self.stream_url = fresh_url
                print(f"[*] [Thumbnail] Refreshed stream URL for {self.username}")
                return True
        except Exception as e:
            print(f"[!] [Thumbnail] Stream URL refresh failed for {self.username}: {e}")
        return False
    
    def _capture_loop(self):
        """Background thread loop for periodic capture."""
        # Initial capture with fast probe, then slow-probe fallback if needed
        try:
            if not self.capture_once(is_first_try=True, slow_probe=False):
                if not self._stop_event.wait(timeout=2):
                    if not self.capture_once(is_first_try=True, slow_probe=True):
                        self._consecutive_failures = 1
        except Exception as e:
            print(f"[!] [Thumbnail] Initial capture exception for {self.username}: {e}")
        
        while not self._stop_event.is_set():
            try:
                if self._stop_event.wait(timeout=self.capture_interval):
                    break  # Stop signal received
                
                success = False
                try:
                    success = self.capture_once(is_first_try=False, slow_probe=False)
                except Exception as e:
                    print(f"[!] [Thumbnail] Periodic capture exception for {self.username}: {e}")

                if success:
                    self._consecutive_failures = 0
                else:
                    self._consecutive_failures += 1
                    # Retry with refreshed URL / slower probe if stream URL token expired or stream is slow
                    if not self._stop_event.is_set():
                        if self._consecutive_failures >= 2:
                            self._try_refresh_stream_url()
                        if self.capture_once(is_first_try=False, slow_probe=True):
                            self._consecutive_failures = 0
            except Exception as loop_err:
                print(f"[!] [Thumbnail] Loop error for {self.username}: {loop_err}")
                time.sleep(5)
    
    def start(self):
        """Start background thumbnail capture thread."""
        if self._thread is not None and self._thread.is_alive():
            return  # Already running

        # Remove stale thumbnail left over from an earlier broadcast (>60s old)
        try:
            if os.path.exists(self.output_path):
                age = time.time() - os.path.getmtime(self.output_path)
                if age > 60:
                    os.remove(self.output_path)
        except Exception:
            pass
        
        self._consecutive_failures = 0
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._capture_loop,
            daemon=True,
            name=f"ThumbnailCapturer-{self.username}",
        )
        self._thread.start()
        print(f"[*] [Thumbnail] Started capture thread for {self.username} (interval={self.capture_interval}s)")
    
    def stop(self):
        """Stop the background capture thread."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2)
        print(f"[*] [Thumbnail] Stopped capture thread for {self.username}")
    
    def cleanup(self):
        """Stop capturing and remove the thumbnail file."""
        self.stop()
        try:
            if os.path.exists(self.output_path):
                os.remove(self.output_path)
        except Exception:
            pass


def capture_thumbnail(stream_url: str, username: str, 
                      ffmpeg_path: str = "ffmpeg",
                      status_dir: str = DEFAULT_STATUS_DIR) -> bool:
    """
    Convenience function to capture a single thumbnail.
    
    Args:
        stream_url: URL of the live stream
        username: TikTok username (used for filename)
        ffmpeg_path: Path to ffmpeg executable
        status_dir: Directory to save thumbnail
        
    Returns:
        True if capture succeeded, False otherwise.
    """
    capturer = ThumbnailCapturer(username, stream_url, ffmpeg_path, status_dir)
    return capturer.capture_once()
