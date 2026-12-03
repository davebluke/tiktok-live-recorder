"""
Status Manager for TikTok Live Recorder Multi-Instance Monitoring.

This module provides a thread-safe status file manager that enables
multiple recorder instances to broadcast their state to a central
monitoring dashboard.

Status files are JSON files stored in .tiktok_status/ directory,
one per running instance (named {username}.json).
"""

import os
import json
import time
import atexit
import threading
from datetime import datetime
from typing import Optional


# Default status directory (relative to working directory)
DEFAULT_STATUS_DIR = ".tiktok_status"


class StatusManager:
    """
    Manages status file for a single recorder instance.
    
    Thread-safe operations for writing status updates to a JSON file.
    Automatically cleans up status file on exit.
    """
    
    # Status states
    STATE_STARTING = "STARTING"
    STATE_WAITING = "WAITING"
    STATE_RECORDING = "RECORDING"
    STATE_STOPPED = "STOPPED"
    
    def __init__(self, username: str, output_path: str = None, status_dir: str = DEFAULT_STATUS_DIR):
        """
        Initialize the StatusManager for a specific user.
        
        Args:
            username: TikTok username being monitored/recorded
            output_path: Path where recordings are saved
            status_dir: Directory to store status files
        """
        self.username = username
        self.output_path = output_path
        self.status_dir = status_dir
        self.status_file = os.path.join(status_dir, f"{username}.json")
        self.pid = os.getpid()
        self.started_at = datetime.now().isoformat()
        self.current_file: Optional[str] = None
        self.file_size_mb: float = 0.0
        self.resolution: Optional[str] = None
        self.last_online: Optional[str] = None
        self.telegram_enabled: bool = False
        self.telegram_status: str = "IDLE"
        self.telegram_pending: int = 0
        self.telegram_current_file: Optional[str] = None
        self.telegram_current_file_mb: float = 0.0
        self.telegram_progress_pct: int = 0
        self.telegram_uploaded_count: int = 0
        self.telegram_uploaded_mb: float = 0.0
        self.telegram_last_upload: Optional[str] = None
        self._lock = threading.Lock()
        self._state = self.STATE_STARTING
        
        # Ensure status directory exists
        os.makedirs(status_dir, exist_ok=True)
        
        # Register cleanup on exit
        atexit.register(self._cleanup)
        
        # Write initial status
        self._write_status()
    
    def _write_status(self) -> None:
        """Write current status to the JSON file (thread-safe)."""
        with self._lock:
            status_data = {
                "username": self.username,
                "state": self._state,
                "pid": self.pid,
                "started_at": self.started_at,
                "last_heartbeat": datetime.now().isoformat(),
                "current_file": self.current_file,
                "file_size_mb": round(self.file_size_mb, 2),
                "output_path": self.output_path,
                "resolution": self.resolution,
                "last_online": self.last_online,
                "telegram_enabled": self.telegram_enabled,
                "telegram_status": self.telegram_status,
                "telegram_pending": self.telegram_pending,
                "telegram_current_file": self.telegram_current_file,
                "telegram_current_file_mb": round(self.telegram_current_file_mb, 2),
                "telegram_progress_pct": self.telegram_progress_pct,
                "telegram_uploaded_count": self.telegram_uploaded_count,
                "telegram_uploaded_mb": round(self.telegram_uploaded_mb, 2),
                "telegram_last_upload": self.telegram_last_upload
            }
            
            # Retry mechanism for Windows file locking issues
            max_retries = 3
            retry_delay = 0.05  # 50ms
            
            for attempt in range(max_retries):
                try:
                    # Write atomically using temp file + rename
                    temp_file = self.status_file + ".tmp"
                    with open(temp_file, "w", encoding="utf-8") as f:
                        json.dump(status_data, f, indent=2)
                    
                    # Atomic rename (works on Windows with same drive)
                    if os.path.exists(self.status_file):
                        os.remove(self.status_file)
                    os.rename(temp_file, self.status_file)
                    return  # Success, exit the function
                    
                except PermissionError:
                    # File is locked by another process (e.g., status reader)
                    if attempt < max_retries - 1:
                        time.sleep(retry_delay)
                    # On last attempt, silently skip (non-critical update)
                    
                except Exception as e:
                    # Non-critical - log but don't crash
                    print(f"[StatusManager] Warning: Could not write status: {e}")
                    break  # Don't retry on other errors
    
    def set_state(self, state: str) -> None:
        """
        Update the current state.
        
        Args:
            state: One of STATE_STARTING, STATE_WAITING, STATE_RECORDING, STATE_STOPPED
        """
        self._state = state
        self._write_status()
    
    def set_waiting(self) -> None:
        """Set state to WAITING (user offline)."""
        self.current_file = None
        self.file_size_mb = 0.0
        self.resolution = None
        self.set_state(self.STATE_WAITING)
    
    def set_recording(self, filename: str) -> None:
        """
        Set state to RECORDING.
        
        Args:
            filename: Name of the file being recorded
        """
        self.current_file = filename
        self.file_size_mb = 0.0
        self.last_online = datetime.now().isoformat()  # Track when model is online
        self.set_state(self.STATE_RECORDING)
    
    def update_recording_progress(self, file_size_mb: float) -> None:
        """
        Update recording progress (file size).
        Also updates last_online so it reflects the most recent online time.
        
        Args:
            file_size_mb: Current file size in megabytes
        """
        self.file_size_mb = file_size_mb
        self.last_online = datetime.now().isoformat()  # Keep updating while online
        self._write_status()
    
    def heartbeat(self) -> None:
        """Update the heartbeat timestamp without changing state."""
        self._write_status()
    
    def update_resolution(self, resolution: str) -> None:
        """
        Update the current recording resolution.
        
        Args:
            resolution: Resolution string (e.g., "1080x1920")
        """
        self.resolution = resolution
        self._write_status()
    
    def set_live_detected(self) -> None:
        """
        Update last_online timestamp when user is detected as live.
        This is called on initial live detection; last_online is also
        updated during recording progress updates.
        """
        self.last_online = datetime.now().isoformat()
        self._write_status()
    
    def update_telegram_status(self, enabled: bool = None, status: str = None,
                               pending: int = None, current_file: str = None,
                               current_file_mb: float = None,
                               progress_pct: int = None, uploaded_increment: bool = False,
                               uploaded_mb: float = 0.0) -> None:
        """
        Update Telegram upload status fields in the status file.
        """
        with self._lock:
            if enabled is not None:
                self.telegram_enabled = enabled
            if status is not None:
                self.telegram_status = status
            if pending is not None:
                self.telegram_pending = max(0, pending)
            if current_file is not None:
                self.telegram_current_file = current_file
            if current_file_mb is not None:
                self.telegram_current_file_mb = max(0.0, float(current_file_mb))
            if progress_pct is not None:
                self.telegram_progress_pct = progress_pct
            if uploaded_increment:
                self.telegram_uploaded_count += 1
                self.telegram_uploaded_mb += uploaded_mb
                self.telegram_last_upload = datetime.now().isoformat()
        self._write_status()
    
    def set_stopped(self) -> None:
        """Set state to STOPPED (clean shutdown)."""
        self.current_file = None
        self.resolution = None
        self.set_state(self.STATE_STOPPED)
    
    def _cleanup(self) -> None:
        """Remove status file on exit."""
        try:
            if os.path.exists(self.status_file):
                os.remove(self.status_file)
        except Exception:
            pass  # Best effort cleanup


def get_all_statuses(status_dir: str = DEFAULT_STATUS_DIR) -> list:
    """
    Read all status files from the status directory.
    
    Args:
        status_dir: Directory containing status files
        
    Returns:
        List of status dictionaries, sorted by username
    """
    statuses = []
    
    if not os.path.exists(status_dir):
        return statuses
    
    for filename in os.listdir(status_dir):
        if filename.endswith(".json") and not filename.endswith(".tmp"):
            filepath = os.path.join(status_dir, filename)
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    status = json.load(f)
                    
                    # Check for stale status (no heartbeat in 60 seconds)
                    last_heartbeat = datetime.fromisoformat(status.get("last_heartbeat", ""))
                    age_seconds = (datetime.now() - last_heartbeat).total_seconds()
                    status["is_stale"] = age_seconds > 60
                    status["age_seconds"] = round(age_seconds)

                    # Backfill current uploading file size from disk for older running instances
                    if (
                        status.get("telegram_status") == "UPLOADING"
                        and (status.get("telegram_current_file_mb") or 0.0) <= 0.0
                        and status.get("telegram_current_file")
                    ):
                        cur_tg_file = status["telegram_current_file"]
                        candidates = [cur_tg_file]
                        out_dir = status.get("output_path")
                        if out_dir:
                            candidates.append(os.path.join(out_dir, os.path.basename(cur_tg_file)))
                        for cand in candidates:
                            if cand and os.path.isfile(cand):
                                try:
                                    status["telegram_current_file_mb"] = round(
                                        os.path.getsize(cand) / (1024 * 1024), 2
                                    )
                                    break
                                except Exception:
                                    pass
                    
                    statuses.append(status)
            except Exception:
                # Skip corrupted or locked files
                pass
    
    # Sort by username
    statuses.sort(key=lambda x: x.get("username", ""))
    return statuses
