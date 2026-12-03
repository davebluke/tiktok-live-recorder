"""
Telegram Upload Worker module for TikTok Live Recorder.

Provides sequential, asynchronous background uploading of recorded video files
to Telegram via Telethon, with thread-safe queueing, real-time progress reporting,
and automatic status broadcasting to StatusManager / monitoring tools.
"""

import os
import queue
import threading
import time
from datetime import datetime
from typing import Optional

from utils.logger_manager import logger

try:
    from upload.telegram import Telegram
except ImportError:
    from src.upload.telegram import Telegram


class TelegramUploadWorker:
    """
    Background worker thread that manages a queue of video uploads to Telegram.
    Updates StatusManager so GUI and CLI dashboards reflect live upload progress and pending counts.
    """

    def __init__(self, telegram_client: Optional[Telegram] = None, status_manager=None, username: str = None):
        """
        Initialize the upload worker.
        
        Args:
            telegram_client: Initialized Telegram uploader instance (or None to create automatically)
            status_manager: StatusManager instance for broadcasting status
            username: Target TikTok username (for logging and tracking)
        """
        self.status_manager = status_manager
        self.username = username or (status_manager.username if status_manager else "unknown")
        
        # Telegram uploader instance
        if telegram_client is not None:
            self.telegram_client = telegram_client
        else:
            try:
                self.telegram_client = Telegram()
            except Exception as e:
                logger.error(f"[TelegramUploadWorker] Failed to initialize Telegram client: {e}")
                self.telegram_client = None

        self._queue = queue.Queue()
        self.is_uploading = False
        self.current_file = None
        self.current_file_mb = 0.0
        self.current_progress_pct = 0
        self.total_uploaded_count = 0
        self.total_uploaded_mb = 0.0
        self.last_upload_time = None
        self._stop_event = threading.Event()

        # Update initial state in status_manager
        if self.status_manager:
            self.status_manager.update_telegram_status(
                enabled=(self.telegram_client is not None),
                status="IDLE",
                pending=0,
                current_file="",
                current_file_mb=0.0,
                progress_pct=0
            )

        # Start worker thread
        self._thread = threading.Thread(
            target=self._worker_loop,
            daemon=True,
            name=f"TG-Worker-{self.username}"
        )
        self._thread.start()

    def enqueue(self, file_path: str, screenshot_path: Optional[str] = None) -> bool:
        """
        Enqueue a video file (and optional linked screenshot) for upload in background.
        
        Args:
            file_path: Absolute or relative path to the MP4 file
            screenshot_path: Optional path to the linked video screenshot (.jpg)
            
        Returns:
            True if enqueued successfully, False if file is invalid or client unavailable
        """
        if not self.telegram_client:
            print(f"[!] [Telegram] Upload client unavailable, cannot queue: {file_path}")
            return False

        if not os.path.exists(file_path):
            print(f"[!] [Telegram] File not found, skipping upload: {file_path}")
            return False

        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        if file_size_mb < 0.1:
            print(f"[!] [Telegram] File too small ({file_size_mb:.1f} MB), skipping upload")
            return False

        # If screenshot_path is not specified, auto-detect linked .jpg if present
        if screenshot_path is None or not os.path.exists(screenshot_path):
            candidate = os.path.splitext(file_path)[0] + ".jpg"
            if os.path.exists(candidate):
                screenshot_path = candidate
            else:
                screenshot_path = None

        self._queue.put((file_path, screenshot_path))
        pending = self._queue.unfinished_tasks
        
        # Broadcast pending count to status_manager
        if self.status_manager:
            self.status_manager.update_telegram_status(
                enabled=True,
                status="UPLOADING" if self.is_uploading else "QUEUED",
                pending=pending
            )

        if pending > 1:
            print(f"\n[*] [Telegram] Queued for upload: {os.path.basename(file_path)} ({file_size_mb:.1f} MB) [Queue size: {pending}]", flush=True)
        else:
            print(f"\n[*] [Telegram] Queued for upload: {os.path.basename(file_path)} ({file_size_mb:.1f} MB)", flush=True)
            
        return True

    def _worker_loop(self):
        """Sequential background loop reading from the upload queue."""
        while not self._stop_event.is_set():
            try:
                # 0.5s timeout to allow clean shutdown check
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue

            if isinstance(item, tuple):
                file_path, screenshot_path = item
            else:
                file_path, screenshot_path = item, None

            # Check if screenshot is available now if it wasn't at enqueue time
            if screenshot_path is None or not os.path.exists(screenshot_path):
                candidate = os.path.splitext(file_path)[0] + ".jpg"
                if os.path.exists(candidate):
                    screenshot_path = candidate

            filename = os.path.basename(file_path)
            file_size_mb = os.path.getsize(file_path) / (1024 * 1024) if os.path.exists(file_path) else 0.0
            
            self.is_uploading = True
            self.current_file = filename
            self.current_file_mb = file_size_mb
            self.current_progress_pct = 0
            pending = self._queue.unfinished_tasks

            # Update status: now actively uploading
            if self.status_manager:
                self.status_manager.update_telegram_status(
                    status="UPLOADING",
                    pending=pending,
                    current_file=filename,
                    current_file_mb=file_size_mb,
                    progress_pct=0
                )

            remaining_behind = pending - 1
            suffix = f" ({remaining_behind} more waiting in queue)" if remaining_behind > 0 else ""
            print(f"\n[*] [Telegram] Starting background upload: {filename} ({file_size_mb:.1f} MB){suffix}...", flush=True)

            # Progress hook callback
            def progress_hook(pct, current_bytes, total_bytes):
                self.current_progress_pct = pct
                if total_bytes and total_bytes > 0 and self.current_file_mb <= 0.0:
                    self.current_file_mb = total_bytes / (1024 * 1024)
                if self.status_manager:
                    self.status_manager.update_telegram_status(
                        progress_pct=pct,
                        current_file_mb=self.current_file_mb
                    )

            try:
                success = self.telegram_client.upload(
                    file_path,
                    screenshot_path=screenshot_path,
                    progress_hook=progress_hook
                )
                if success:
                    self.total_uploaded_count += 1
                    self.total_uploaded_mb += file_size_mb
                    self.last_upload_time = datetime.now().isoformat()
                    print(f"\n[*] [Telegram] Upload complete: {filename}", flush=True)

                    # Move uploaded screenshot to "old-screens" folder
                    if screenshot_path and os.path.exists(screenshot_path):
                        try:
                            import shutil
                            old_screens_dir = os.path.join(os.path.dirname(screenshot_path), "old-screens")
                            os.makedirs(old_screens_dir, exist_ok=True)
                            dest_shot = os.path.join(old_screens_dir, os.path.basename(screenshot_path))
                            if os.path.exists(dest_shot):
                                try:
                                    os.remove(dest_shot)
                                except Exception:
                                    pass
                            shutil.move(screenshot_path, dest_shot)
                            print(f"[*] [Telegram] Moved screenshot to: {dest_shot}", flush=True)
                        except Exception as mv_err:
                            logger.warning(f"Failed to move screenshot to old-screens: {mv_err}")
                    
                    if self.status_manager:
                        rem_pending = max(0, self._queue.unfinished_tasks - 1)
                        self.status_manager.update_telegram_status(
                            status="QUEUED" if rem_pending > 0 else "IDLE",
                            pending=rem_pending,
                            current_file="",
                            current_file_mb=0.0,
                            progress_pct=100,
                            uploaded_increment=True,
                            uploaded_mb=file_size_mb
                        )
                else:
                    print(f"\n[!] [Telegram] Upload failed for: {filename}", flush=True)
                    if self.status_manager:
                        rem_pending = max(0, self._queue.unfinished_tasks - 1)
                        self.status_manager.update_telegram_status(
                            status="ERROR" if rem_pending == 0 else "QUEUED",
                            pending=rem_pending,
                            current_file="",
                            current_file_mb=0.0
                        )
            except Exception as e:
                print(f"\n[!] [Telegram] Upload exception for {filename}: {e}", flush=True)
                if self.status_manager:
                    rem_pending = max(0, self._queue.unfinished_tasks - 1)
                    self.status_manager.update_telegram_status(
                        status="ERROR" if rem_pending == 0 else "QUEUED",
                        pending=rem_pending,
                        current_file="",
                        current_file_mb=0.0
                    )
            finally:
                self.is_uploading = False
                self.current_file = None
                self.current_file_mb = 0.0
                self.current_progress_pct = 0
                self._queue.task_done()

    def get_pending_count(self) -> int:
        """Returns the number of unfinished upload tasks."""
        return self._queue.unfinished_tasks

    def wait_pending(self, timeout: Optional[float] = None) -> bool:
        """
        Wait for all queued uploads to finish.
        Returns True if finished, False if timed out.
        """
        try:
            self._queue.join()
            return True
        except KeyboardInterrupt:
            raise
        except Exception:
            return False

    def stop(self):
        """Signal the worker to stop processing."""
        self._stop_event.set()
