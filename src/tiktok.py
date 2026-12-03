import os
import time
import logging
import requests
import re
from datetime import datetime
import threading
import queue
import colorama

# Windows keyboard detection
try:
    import msvcrt
    HAS_MSVCRT = True
except ImportError:
    HAS_MSVCRT = False

# Initialize colorama for Windows support
colorama.init()

# --- NEW IMPORT FOR RESOLUTION DETECTION ---
try:
    from src.smart_recorder import record_stream
except ImportError:
    # Fallback if running from root without package context
    from smart_recorder import record_stream

# --- STATUS MANAGER FOR MULTI-INSTANCE MONITORING ---
try:
    from src.utils.status_manager import StatusManager
except ImportError:
    try:
        from utils.status_manager import StatusManager
    except ImportError:
        # Fallback: create a dummy StatusManager if not available
        class StatusManager:
            def __init__(self, *args, **kwargs): pass
            def set_waiting(self): pass
            def set_recording(self, filename): pass
            def update_recording_progress(self, size): pass
            def update_resolution(self, resolution): pass
            def update_telegram_status(self, *args, **kwargs): pass
            def heartbeat(self): pass
            def set_stopped(self): pass

# --- THUMBNAIL CAPTURER FOR LIVE STREAM SNAPSHOTS ---
try:
    from src.utils.thumbnail_capturer import ThumbnailCapturer
except ImportError:
    try:
        from utils.thumbnail_capturer import ThumbnailCapturer
    except ImportError:
        # Fallback: create a dummy ThumbnailCapturer if not available
        class ThumbnailCapturer:
            def __init__(self, *args, **kwargs): pass
            def start(self): pass
            def stop(self): pass
            def cleanup(self): pass

# --- TELEGRAM UPLOADER AND WORKER FOR POST-RECORDING UPLOADS ---
try:
    from src.upload.telegram import Telegram as TelegramUploader
    from src.upload.telegram_worker import TelegramUploadWorker
except ImportError:
    try:
        from upload.telegram import Telegram as TelegramUploader
        from upload.telegram_worker import TelegramUploadWorker
    except ImportError:
        TelegramUploader = None
        TelegramUploadWorker = None

# -------------------------------------------

# ANSI Colors
GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

class TikTok:
    # TikRec API for signed requests (like original repo)
    TIKREC_API = "https://tikrec.com"
    BASE_URL = "https://www.tiktok.com"
    
    def __init__(self, output, mode, user, ffmpeg="ffmpeg", interval=5, update_check=True,
                 resolution_sensitivity=70, on_res_change_restart_after=1, telegram_upload=False,
                 corruption_sensitivity=0.65):
        self.output = output
        self.mode = mode
        self.user = user
        self.ffmpeg = ffmpeg
        self.interval = interval
        self.update_check = update_check
        
        # Resolution change detection settings
        self.resolution_sensitivity = resolution_sensitivity
        self.on_res_change_restart_after = on_res_change_restart_after
        self.corruption_sensitivity = corruption_sensitivity
        
        # Initialize status manager for multi-instance monitoring
        self.status_manager = StatusManager(user, output_path=self.output)

        # Telegram upload settings
        self.telegram_upload = telegram_upload
        self.telegram_worker = None
        if self.telegram_upload:
            if TelegramUploadWorker is not None:
                try:
                    self.telegram_worker = TelegramUploadWorker(
                        status_manager=self.status_manager,
                        username=self.user
                    )
                    if self.telegram_worker.telegram_client:
                        if not self.telegram_worker.telegram_client.is_authorized():
                            print(f"[*] [Telegram] Session not yet authorized. Authorizing now...")
                            self.telegram_worker.telegram_client.ensure_authorized()
                        print(f"[*] Telegram upload worker initialized and authorized successfully")
                    else:
                        print(f"[!] Failed to initialize Telegram client. Check telegram.json")
                except Exception as tg_err:
                    print(f"[!] Failed to initialize Telegram upload worker: {tg_err}")
                    self.telegram_worker = None
            else:
                print(f"[!] Telegram upload requested but telethon/worker is not available")
                print(f"[!] Install it with: pip install telethon")
        else:
            self.status_manager.update_telegram_status(enabled=False, status="DISABLED")
        
        # Thumbnail capturer (initialized when recording starts)
        self.thumbnail_capturer = None
        
        # Headers mimicking a real browser to avoid detection
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://www.tiktok.com/",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
        }
        
        # Ensure output directory exists
        if not os.path.exists(self.output):
            os.makedirs(self.output)

    def _get_tikrec_signed_url(self):
        """
        Gets a signed URL from TikRec API for reliable room_id retrieval.
        This approach is used by the original Michele0303 repo.
        """
        try:
            response = requests.get(
                f"{self.TIKREC_API}/tiktok/room/api/sign",
                params={"unique_id": self.user},
                headers=self.headers,
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                signed_path = data.get("signed_path")
                if signed_path:
                    return f"{self.BASE_URL}{signed_path}"
        except Exception as e:
            logging.error(f"TikRec API error: {e}")
        
        return None

    def get_room_id(self):
        """
        Retrieves the Room ID for the given user using TikRec signed URL.
        Falls back to direct HTML scraping if TikRec fails.
        Returns None if user is not found or not live.
        """
        # --- PRIMARY: Use TikRec API (like original repo) ---
        try:
            signed_url = self._get_tikrec_signed_url()
            
            if signed_url:
                response = requests.get(signed_url, headers=self.headers, timeout=10)
                content = response.text
                
                if content and "Please wait" not in content:
                    try:
                        data = response.json()
                        room_id = (data.get("data") or {}).get("user", {}).get("roomId")
                        if room_id:
                            print(f"[*] Room ID retrieved via TikRec API: {room_id}")
                            return room_id
                    except Exception as json_err:
                        logging.debug(f"TikRec JSON parse error: {json_err}")
        except Exception as e:
            logging.error(f"TikRec signed URL error: {e}")
        
        # --- FALLBACK: Direct HTML scraping ---
        try:
            print("[*] TikRec API unavailable, falling back to HTML scraping...")
            url = f"https://www.tiktok.com/@{self.user}/live"
            response = requests.get(url, headers=self.headers, allow_redirects=False, timeout=10)
            
            # If we get a redirect, the room might be offline or user doesn't exist
            if response.status_code == 302:
                return None

            content = response.text
            
            # Regex to find roomId in the HTML
            if "roomId" in content:
                room_id = re.search(r'"roomId":"(\d+)"', content)
                if room_id:
                    print(f"[*] Room ID retrieved via HTML scraping: {room_id.group(1)}")
                    return room_id.group(1)
            
            # Alternative regex pattern common in TikTok source
            room_id = re.search(r'room_id=(\d+)', content)
            if room_id:
                return room_id.group(1)

        except Exception as e:
            logging.error(f"Error retrieving Room ID: {e}")
            
        return None

    def get_stream_url(self, room_id):
        """
        Fetches the FLV stream URL using the Room ID.
        Uses live_core_sdk_data for highest quality stream selection (like original repo).
        """
        import json as json_module
        self._last_room_offline = False
        
        try:
            url = f"https://webcast.tiktok.com/webcast/room/info/?aid=1988&room_id={room_id}"
            response = requests.get(url, headers=self.headers, timeout=10).json()
            
            # Extract stream URL
            if "data" in response:
                data = response["data"]
                
                # Check live status (2 = Live, 4 = Finish/Offline)
                status = data.get("status")
                if status != 2:
                    self._last_room_offline = True
                    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    print(f"[!] {timestamp} - Stream status is {status}, not live (2)")
                    return None

                if "stream_url" not in data:
                    print("[!] No stream_url in API response")
                    return None
                    
                stream_info = data["stream_url"]
                
                # --- PRIORITY 1: Use live_core_sdk_data for highest quality (like original repo) ---
                try:
                    sdk_data_str = (
                        stream_info.get("live_core_sdk_data", {})
                        .get("pull_data", {})
                        .get("stream_data")
                    )
                    
                    if sdk_data_str:
                        sdk_data = json_module.loads(sdk_data_str).get("data", {})
                        
                        # Get quality levels
                        qualities = (
                            stream_info.get("live_core_sdk_data", {})
                            .get("pull_data", {})
                            .get("options", {})
                            .get("qualities", [])
                        )
                        
                        if qualities:
                            level_map = {q["sdk_key"]: q["level"] for q in qualities}
                            print(f"[*] SDK Qualities available: {list(level_map.keys())}")
                            
                            best_level = -1
                            best_flv = None
                            best_quality_name = None
                            
                            for sdk_key, entry in sdk_data.items():
                                level = level_map.get(sdk_key, -1)
                                stream_main = entry.get("main", {})
                                flv_url = stream_main.get("flv")
                                
                                if level > best_level and flv_url:
                                    best_level = level
                                    best_flv = flv_url
                                    best_quality_name = sdk_key
                            
                            if best_flv:
                                print(f"[*] Using SDK stream: {best_quality_name} (level {best_level})")
                                return best_flv
                            else:
                                print("[!] SDK stream data found but no FLV URL extracted")
                        else:
                            print("[!] No qualities found in SDK stream data")
                    else:
                        print("[*] No SDK stream data, falling back to legacy URLs...")
                        
                except Exception as sdk_error:
                    print(f"[!] SDK extraction failed: {sdk_error}, falling back to legacy URLs...")
                
                # --- PRIORITY 2: Fallback to legacy flv_pull_url (with quality preference) ---
                if "flv_pull_url" in stream_info:
                    flv_urls = stream_info["flv_pull_url"]
                    print(f"[*] Legacy qualities available: {list(flv_urls.keys())}")
                    
                    # Try quality levels in order of preference
                    for quality in ["FULL_HD1", "HD1", "ORIGIN", "SD2", "SD1"]:
                        if quality in flv_urls and flv_urls[quality]:
                            print(f"[*] Using legacy stream quality: {quality}")
                            return flv_urls[quality]
                    
                    # If no known quality, try the first available
                    if flv_urls:
                        first_key = list(flv_urls.keys())[0]
                        print(f"[*] Using fallback legacy stream: {first_key}")
                        return flv_urls[first_key]
                
                if "rtmp_pull_url" in stream_info:
                    print("[*] Using RTMP pull URL")
                    return stream_info["rtmp_pull_url"]
                    
                # Check for HLS as fallback
                if "hls_pull_url" in stream_info:
                    print("[*] Using HLS pull URL")
                    return stream_info["hls_pull_url"]
                    
                print(f"[!] No usable stream URL found. Available keys: {list(stream_info.keys())}")
                    
        except Exception as e:
            logging.error(f"Error retrieving Stream URL: {e}")
            
        return None

    def is_live(self):
        """
        Checks if the user is currently live.
        """
        room_id = self.get_room_id()
        if room_id:
            return room_id, True
        return None, False

    def _refresh_stream_url(self, room_id=None):
        """
        Re-fetch a fresh stream URL from TikTok to reset CDN edge state,
        forcing fresh SPS/PPS headers and a clean IDR keyframe.
        """
        if room_id:
            fresh_url = self.get_stream_url(room_id)
            if fresh_url:
                return fresh_url
        new_room_id = self.get_room_id()
        if new_room_id:
            return self.get_stream_url(new_room_id)
        return None

    def start_recording(self, stream_url, room_id=None):
        """
        Starts the recording process using the Smart Recorder.
        Monitors for resolution changes and stream corruption, restarting automatically.
        """
        current_date = datetime.now().strftime("%Y.%m.%d_%H-%M-%S")
        filename = f"v02__{self.user}_{current_date}.mp4"
        output_path = os.path.join(self.output, filename)
        part_counter = 1
        self.status_manager.set_recording(filename)

        print(f"\n[*] [TikTok] Recording started for {self.user}")
        print(f"[*] [TikTok] Output: {output_path}")

        # --- SMART RECORDING LOOP ---
        try:
            while True:
                # Use a temp filename while recording
                # e.g. user_date.mp4 -> user_date_flv.mp4
                if filename.endswith(".mp4"):
                    temp_filename = filename.replace(".mp4", "_flv.mp4")
                else:
                    temp_filename = f"{filename}_flv.mp4"
                
                temp_path = os.path.join(self.output, temp_filename)
                
                # Pass execution to the smart recorder module
                # status will be: "FINISHED", "RESTART", "RESTART_CORRUPTION", "ERROR", "MANUAL_STOP", or "STOP_AND_EXIT"
                status = record_stream(
                    stream_url, temp_path, self.ffmpeg, self.status_manager,
                    resolution_sensitivity=self.resolution_sensitivity,
                    corruption_sensitivity=self.corruption_sensitivity,
                )
                
                # The conversion already renamed the file (from _flv.mp4 to .mp4)
                # so the final path is without the _flv suffix
                final_path = temp_path.replace("_flv.mp4", ".mp4")
                if os.path.exists(final_path):
                    print(f"[*] [TikTok] Recording saved: {final_path}")
                    # Upload to Telegram if enabled
                    screenshot_path = os.path.splitext(final_path)[0] + ".jpg"
                    self._upload_to_telegram(final_path, screenshot_path if os.path.exists(screenshot_path) else None)

                if status in ("RESTART", "RESTART_CORRUPTION"):
                    part_counter += 1
                    timestamp = datetime.now().strftime("%H-%M-%S")
                    base_name = f"v02__{self.user}_{current_date}_{timestamp}_part{part_counter}.mp4"
                    filename = base_name
                    output_path = os.path.join(self.output, base_name)
                    self.status_manager.set_recording(filename)

                    if status == "RESTART_CORRUPTION":
                        print("[*] [TikTok] Re-fetching fresh stream URL after corruption detection...")
                        fresh_url = self._refresh_stream_url(room_id=room_id)
                        if not fresh_url:
                            print("[!] [TikTok] Stream is no longer live after corruption split.")
                            status = "FINISHED"
                            break
                        stream_url = fresh_url
                        if self.thumbnail_capturer:
                            self.thumbnail_capturer.stream_url = fresh_url
                        print(f"[*] [TikTok] Starting clean part {part_counter}: {filename}")
                        continue

                    # Resolution changed!
                    print(f"[*] [TikTok] Restarting recording session due to resolution change...")
                    # Wait before starting new segment (configurable)
                    restart_delay = self.on_res_change_restart_after
                    if restart_delay > 0:
                        print(f"[*] [TikTok] Waiting {restart_delay}s before starting new segment...")
                        time.sleep(restart_delay)

                    print("[*] [TikTok] Refreshing stream URL for updated resolution/quality...")
                    fresh_url = self._refresh_stream_url(room_id=room_id)
                    if fresh_url:
                        stream_url = fresh_url
                        if self.thumbnail_capturer:
                            self.thumbnail_capturer.stream_url = fresh_url
                    elif getattr(self, "_last_room_offline", False):
                        print("[!] [TikTok] Stream ended right as resolution changed.")
                        status = "FINISHED"
                        break
                    else:
                        print("[*] [TikTok] Keeping active stream URL after transient refresh check.")
                    print(f"[*] [TikTok] Starting new segment part {part_counter}: {filename}")
                    continue 
                
                elif status == "FINISHED":
                    print(f"[*] [TikTok] Stream ended naturally.")
                    break
                
                elif status == "MANUAL_STOP":
                    print(f"[*] [TikTok] Recording stopped by user.")
                    break

                elif status == "STOP_AND_EXIT":
                    print(f"[*] [TikTok] Recording stopped by user (Exit requested).")
                    break
                
                elif status == "ERROR":
                    print(f"[!] [TikTok] An error occurred while recording.")
                    break
                    
        except KeyboardInterrupt:
             # Just in case it bubbles up here
             return "STOP_AND_EXIT"
        
        # If we exit loop naturally or via non-manual stop logic (though loop handles most)
        if 'status' in locals() and status in ("MANUAL_STOP", "STOP_AND_EXIT"):
            return status
            
        return "FINISHED"
        # ----------------------------

    def _prompt_post_recording_action(self, timeout_seconds=10):
        """
        Interactive prompt when user stops recording with 'q' and telegram upload is enabled.
        Allows choosing between resuming search or exiting session after upload finishes.
        """
        if HAS_MSVCRT:
            while msvcrt.kbhit():
                try:
                    msvcrt.getch()
                except Exception:
                    break

        print("\n" + "=" * 62)
        print(f"[*] Recording saved & queued for Telegram upload!")
        print(f"[*] Target user: {self.user}")
        print("-" * 62)
        print("What would you like to do?")
        print("  [1] Upload and RESUME searching/recording as usual (default)")
        print("  [2] Upload and STOP session (exit after upload completes)")
        print("-" * 62)
        print(f"Enter choice [1/2] (Auto-resumes in {timeout_seconds}s if no input): ", end="", flush=True)

        choice = None
        if HAS_MSVCRT:
            start_time = time.time()
            while time.time() - start_time < timeout_seconds:
                if msvcrt.kbhit():
                    ch = msvcrt.getch()
                    try:
                        char = ch.decode("utf-8")
                    except Exception:
                        char = ""
                    if char in ("1", "2"):
                        choice = char
                        print(char)
                        break
                    elif char in ("\r", "\n"):
                        choice = "1"
                        print("1 (default)")
                        break
                time.sleep(0.1)
            if choice is None:
                print(f"\n[*] Timeout reached ({timeout_seconds}s) - defaulting to [1] Resume searching.")
                choice = "1"
        else:
            try:
                user_input = input()
                choice = "2" if user_input.strip() == "2" else "1"
            except Exception:
                choice = "1"

        print("=" * 62 + "\n")
        return choice

    def _upload_to_telegram(self, file_path, screenshot_path=None):
        """
        Enqueue a recorded file for background Telegram upload.
        Never blocks recording or resolution restarts.
        """
        if not self.telegram_upload or not self.telegram_worker:
            return
        self.telegram_worker.enqueue(file_path, screenshot_path=screenshot_path)

    def run(self):
        """
        Main loop handling the 'automatic' or 'manual' modes.
        """
        print(f"[*] Target User: {self.user}")
        print(f"[*] Mode: {self.mode}")
        
        while True:
            try:
                room_id = self.get_room_id()
                
                if room_id:
                    # Check if actually live via API
                    stream_url = self.get_stream_url(room_id)
                    
                    if stream_url:
                        print(f"[*] {GREEN}{self.user} is LIVE!{RESET} (Room ID: {room_id})")
                        # Update status to RECORDING before starting
                        current_date = datetime.now().strftime("%Y.%m.%d_%H-%M-%S")
                        self.status_manager.set_recording(f"v02__{self.user}_{current_date}.mp4")
                        
                        # Start thumbnail capture in background
                        try:
                            self.thumbnail_capturer = ThumbnailCapturer(
                                username=self.user,
                                stream_url=stream_url,
                                ffmpeg_path=self.ffmpeg,
                                status_dir=self.status_manager.status_dir,  # Use same dir as status files
                                capture_interval=15,  # Update every 15 seconds to match GUI refresh options
                                stream_url_provider=lambda rid=room_id: self._refresh_stream_url(room_id=rid),
                            )
                            self.thumbnail_capturer.start()
                        except Exception as thumb_err:
                            print(f"[!] Thumbnail capture init failed: {thumb_err}")
                        
                        status = self.start_recording(stream_url, room_id=room_id)
                        
                        # Stop thumbnail capture and remove stale snapshot when recording ends
                        if self.thumbnail_capturer:
                            self.thumbnail_capturer.cleanup()
                            self.thumbnail_capturer = None
                        
                        # Handle different end statuses
                        if status == "STOP_AND_EXIT":
                            print(f"\n[*] Stop and exit requested. Terminating session for {self.user}...")
                            self.status_manager.set_stopped()
                            break

                        elif status == "MANUAL_STOP":
                            if self.telegram_upload:
                                choice = self._prompt_post_recording_action()
                                if choice == "2":
                                    print(f"[*] Option [2] chosen: Stopping session for {self.user}.")
                                    self.status_manager.set_stopped()
                                    break
                                else:
                                    print(f"[*] Option [1] chosen: Resuming monitoring for {self.user} in 3 seconds...")
                                    time.sleep(3)
                                    continue
                            else:
                                print(f"[*] Manual stop detected. Resuming monitoring in 3 seconds...")
                                time.sleep(3)
                                continue
                        
                        elif status == "FINISHED":
                            # Stream ended naturally - check again soon
                            if self.mode == "automatic":
                                print(f"\n[*] {self.user} went offline. Waiting 30 seconds before checking again...")
                                time.sleep(30)
                                continue
                            else:
                                print(f"[*] Stream ended. Mode is manual, exiting.")
                                break
                        
                        elif status == "ERROR":
                            # Error occurred - wait a bit and retry
                            if self.mode == "automatic":
                                print(f"\n[!] Error occurred. Retrying in 30 seconds...")
                                time.sleep(30)
                                continue
                    else:
                        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        print(f"[*] {timestamp} - {RED}{self.user} is offline.{RESET} Next check in {self.interval:.0f} min...")
                        self.status_manager.set_waiting()
                else:
                    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    print(f"[*] {timestamp} - {RED}{self.user} is offline.{RESET} Next check in {self.interval:.0f} min...")
                    self.status_manager.set_waiting()

                if self.mode == "manual":
                    break
                
                # Wait before checking again (Automatic mode)
                # Use a loop with heartbeats instead of one long sleep
                # to keep the status file fresh for the monitor
                wait_seconds = int(self.interval * 60)
                heartbeat_interval = 30  # Update status every 30 seconds
                try:
                    for _ in range(0, wait_seconds, heartbeat_interval):
                        time.sleep(min(heartbeat_interval, wait_seconds))
                        self.status_manager.heartbeat()
                except KeyboardInterrupt:
                    # If CTRL+C during sleep
                    print("\n[*] Stopped by user during wait.")
                    self.status_manager.set_stopped()
                    break

            except KeyboardInterrupt:
                print("\n[*] Stopped by user.")
                self.status_manager.set_stopped()
                break
            except Exception as e:
                print(f"\n[!] Unexpected Error: {e}")
                time.sleep(10)

        # Drain any remaining Telegram uploads before complete exit
        if self.telegram_upload and self.telegram_worker:
            pending = self.telegram_worker.get_pending_count()
            if pending > 0:
                print(f"\n[*] [Telegram] Waiting for {pending} active/queued upload(s) to finish before shutdown...")
                print(f"[*] (Press CTRL+C again to force quit without uploading)")
                try:
                    self.telegram_worker.wait_pending()
                    print(f"[*] [Telegram] All pending uploads completed successfully.")
                except KeyboardInterrupt:
                    print(f"\n[*] [Telegram] Shutdown forced by user, remaining uploads skipped.")

        self.status_manager.set_stopped()