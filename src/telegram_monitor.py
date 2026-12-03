#!/usr/bin/env python3
"""
TikTok Live Recorder - Telegram Upload Monitor Dashboard

This script provides a real-time dashboard for monitoring Telegram upload queues
and progress across multiple TikTok live recorder instances running concurrently.

Usage:
    python telegram_monitor.py [--path M:\] [--status-dir .tiktok_status] [--refresh 2]
    python telegram_monitor.py --upload-folder M:\records\archive

The dashboard displays:
    - Username being monitored
    - Telegram upload status (UPLOADING, QUEUED, IDLE, DISABLED)
    - Number of pending uploads in queue
    - Currently uploading video filename and progress percentage
    - Total uploaded video count and size
    - Time of last successful upload
    - Free disk space on target recording drive
"""

import os
import sys
import time
import shutil
import argparse
from datetime import datetime
from typing import Optional, List, Dict

# Reconfigure stdout/stderr to UTF-8 on Windows to prevent cp1252 charmap encoding errors
if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Try to import rich for terminal dashboard output
try:
    from rich.console import Console
    from rich.table import Table
    from rich.live import Live
    from rich.panel import Panel
    from rich.text import Text
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

# Add src directory to path for imports
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

try:
    from utils.status_manager import get_all_statuses, DEFAULT_STATUS_DIR
except ImportError:
    from src.utils.status_manager import get_all_statuses, DEFAULT_STATUS_DIR

try:
    from upload.telegram_worker import TelegramUploadWorker
except ImportError:
    try:
        from src.upload.telegram_worker import TelegramUploadWorker
    except ImportError:
        TelegramUploadWorker = None


def format_duration_ago(iso_str: Optional[str]) -> str:
    """Format an ISO datetime string into a relative time display (e.g., '2m ago')."""
    if not iso_str:
        return "Never"
    try:
        dt = datetime.fromisoformat(iso_str)
        delta = datetime.now() - dt
        total_seconds = delta.total_seconds()
        if total_seconds < 0:
            return "Just now"
        if total_seconds < 60:
            return f"{int(total_seconds)}s ago"
        elif total_seconds < 3600:
            return f"{int(total_seconds // 60)}m ago"
        elif total_seconds < 86400:
            hours = int(total_seconds // 3600)
            minutes = int((total_seconds % 3600) // 60)
            return f"{hours}h {minutes}m ago"
        else:
            days = int(total_seconds // 86400)
            return f"{days}d ago"
    except Exception:
        return "Unknown"


def get_disk_space_info(path: Optional[str], statuses: List[dict]) -> tuple:
    """Get disk free space info for specified path or auto-detected path."""
    target_path = path

    # If no path specified, try to find one from active statuses
    if not target_path and statuses:
        for status in statuses:
            out_path = status.get("output_path")
            if out_path:
                target_path = out_path
                break

    if not target_path:
        target_path = os.getcwd()

    try:
        if os.path.exists(target_path):
            total, used, free = shutil.disk_usage(target_path)
            drive_letter = os.path.splitdrive(os.path.abspath(target_path))[0] or target_path[:2]
            return drive_letter, free / (1024**3), total / (1024**3)
    except Exception:
        pass

    return "C:", 0.0, 0.0


def create_progress_bar(pct: int, width: int = 12) -> str:
    """Creates a compact ASCII progress bar safe for all Windows consoles."""
    pct = max(0, min(100, pct))
    filled = int(width * (pct / 100))
    bar = "=" * filled + "-" * (width - filled)
    return f"[{bar}] {pct}%"


def is_queue_active(status: dict) -> bool:
    """Returns True if the queue is currently active (uploading or pending items)."""
    tg_status = status.get("telegram_status", "IDLE")
    pending = status.get("telegram_pending", 0)
    is_stale = status.get("is_stale", False)
    
    # If the process is dead (stale > 5 mins) and not heartbeating, it's not active
    if is_stale and status.get("age_seconds", 0) > 300:
        return False

    return (tg_status in ("UPLOADING", "QUEUED")) or (pending > 0)


def filter_statuses_by_hours(statuses: List[dict], hours: Optional[float]) -> List[dict]:
    """
    Filter statuses based on queue activity window in hours:
    - hours is None: returns all statuses (unfiltered).
    - hours == 0: returns only currently active queues (UPLOADING, QUEUED, or pending > 0).
    - hours > 0: returns queues active now OR with upload/recorder activity within the last N hours.
    """
    if hours is None:
        return statuses

    now = datetime.now()
    max_seconds = hours * 3600.0
    filtered = []

    for s in statuses:
        # Currently active queues are ALWAYS included
        if is_queue_active(s):
            filtered.append(s)
            continue

        # If hours == 0, strictly currently active only
        if hours <= 0:
            continue

        # Check last upload timestamp
        last_up_iso = s.get("telegram_last_upload")
        if last_up_iso:
            try:
                dt_up = datetime.fromisoformat(last_up_iso)
                age_up = (now - dt_up).total_seconds()
                if 0 <= age_up <= max_seconds:
                    filtered.append(s)
                    continue
            except Exception:
                pass

        # Check if actively recording with telegram enabled
        if s.get("telegram_enabled", False):
            state = s.get("state", "")
            age_sec = s.get("age_seconds", 999999)
            if state == "RECORDING" and not s.get("is_stale", False):
                filtered.append(s)
                continue

            # Uploaded count > 0 and activity within window
            if s.get("telegram_uploaded_count", 0) > 0 and age_sec <= max_seconds:
                filtered.append(s)
                continue

    return filtered


def get_filter_label(hours: Optional[float]) -> str:
    """Format human-readable filter badge."""
    if hours is None:
        return "All History"
    elif hours == 0:
        return "Active Queue Only"
    elif hours == int(hours):
        return f"Active / Last {int(hours)}h"
    else:
        return f"Active / Last {hours:.1f}h"


def format_upload_file_size(tg_status: str, size_mb: float) -> str:
    """Format the current uploading file size in MB."""
    if tg_status == "UPLOADING" and size_mb and size_mb > 0:
        if size_mb < 1.0:
            return f"{size_mb:.2f} MB"
        return f"{size_mb:.1f} MB"
    return "-"


def generate_rich_table(statuses: List[dict], check_path: Optional[str], hours: Optional[float] = None) -> Panel:
    """Generates a styled Rich dashboard panel for Telegram uploads."""
    filter_label = get_filter_label(hours)
    table = Table(
        title=f"Telegram Upload Monitor [{filter_label}]",
        title_style="bold cyan",
        header_style="bold magenta",
        border_style="blue",
        show_lines=True
    )

    table.add_column("Username", style="bold white", min_width=12, max_width=18)
    table.add_column("TG Status", justify="center", width=10)
    table.add_column("Pending", justify="center", style="bold cyan", width=7)
    table.add_column("Current Uploading File", style="white", min_width=18, ratio=2)
    table.add_column("Current Upload File Size", justify="right", min_width=11, max_width=24)
    table.add_column("Progress", justify="center", width=17)
    table.add_column("Uploaded", justify="right", min_width=14, max_width=17)
    table.add_column("Last Upload", justify="center", width=11)
    table.add_column("PID", justify="right", style="dim", width=6)

    active_uploaders = 0
    total_pending = 0
    total_uploaded_files = 0
    total_uploaded_mb = 0.0

    if not statuses:
        table.add_row(
            "-",
            Text("NO QUEUE", style="dim"),
            Text("-", style="dim"),
            f"No queues matching filter ({filter_label})",
            Text("-", style="dim"),
            Text("-", style="dim"),
            "-",
            "-",
            "-"
        )
    else:
        for s in statuses:
            # Check staleness
            is_stale = s.get("is_stale", False)
            username = s.get("username", "unknown")
            pid = str(s.get("pid", "-"))
            
            tg_enabled = s.get("telegram_enabled", False)
            tg_status = s.get("telegram_status", "IDLE")
            pending = s.get("telegram_pending", 0)
            cur_file = s.get("telegram_current_file") or "-"
            cur_file_mb = s.get("telegram_current_file_mb") or 0.0
            progress_pct = s.get("telegram_progress_pct", 0)
            uploaded_count = s.get("telegram_uploaded_count", 0)
            uploaded_mb = s.get("telegram_uploaded_mb", 0.0)
            last_upload = s.get("telegram_last_upload")

            total_pending += pending
            total_uploaded_files += uploaded_count
            total_uploaded_mb += uploaded_mb

            if tg_status == "UPLOADING":
                active_uploaders += 1

            # Format status badge
            if is_stale:
                status_text = Text("STALE", style="dim")
            elif not tg_enabled:
                status_text = Text("DISABLED", style="dim gray")
            elif tg_status == "UPLOADING":
                status_text = Text("UPLOADING", style="bold green")
            elif tg_status == "QUEUED":
                status_text = Text("QUEUED", style="bold cyan")
            elif tg_status == "ERROR":
                status_text = Text("ERROR", style="bold red")
            else:
                status_text = Text("IDLE", style="dim white")

            # Pending badge
            if pending > 0:
                pending_text = Text(f" {pending} ", style="bold white on dodger_blue1")
            else:
                pending_text = Text("-", style="dim")

            # Current upload file size display
            cur_size_str = format_upload_file_size(tg_status, cur_file_mb)
            if cur_size_str != "-":
                cur_size_text = Text(cur_size_str, style="bold cyan")
            else:
                cur_size_text = Text("-", style="dim")

            # Progress display
            if tg_status == "UPLOADING":
                bar = create_progress_bar(progress_pct, width=10)
                progress_text = Text(bar, style="bold green")
            elif pending > 0:
                progress_text = Text("In Queue", style="cyan")
            else:
                progress_text = Text("-", style="dim")

            # Uploaded stats
            if uploaded_count > 0:
                uploaded_text = f"{uploaded_count} ({uploaded_mb:.1f} MB)"
            else:
                uploaded_text = "-"

            last_up_text = format_duration_ago(last_upload)

            table.add_row(
                username,
                status_text,
                pending_text,
                os.path.basename(cur_file) if cur_file != "-" else "-",
                cur_size_text,
                progress_text,
                uploaded_text,
                last_up_text,
                pid
            )

    # Disk space info
    drive_letter, free_gb, total_gb = get_disk_space_info(check_path, statuses)
    drive_color = "red" if free_gb < 10 else ("yellow" if free_gb < 50 else "green")
    
    footer_text = (
        f"[bold white]Instances:[/bold white] {len(statuses)}  |  "
        f"[bold white]Active Uploads:[/bold white] [green]{active_uploaders}[/green]  |  "
        f"[bold white]Pending in Queue:[/bold white] [cyan]{total_pending}[/cyan]  |  "
        f"[bold white]Total Uploaded:[/bold white] {total_uploaded_files} ({total_uploaded_mb:.1f} MB)  |  "
        f"Disk [bold]{drive_letter}[/bold] Free: [{drive_color}]{free_gb:.1f} GB[/{drive_color}] / {total_gb:.0f} GB"
    )

    return Panel.fit(
        table,
        subtitle=footer_text,
        subtitle_align="left",
        border_style="blue"
    )


def print_plain_table(statuses: List[dict], check_path: Optional[str], hours: Optional[float] = None):
    """Fallback plain text rendering for terminals without rich."""
    filter_label = get_filter_label(hours)
    os.system("cls" if os.name == "nt" else "clear")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"=====================================================================================================================")
    print(f"  TikTok Live Recorder - Telegram Upload Monitor [{filter_label}] [{now_str}]")
    print(f"=====================================================================================================================")
    print(f"{'Username':<16} {'Status':<11} {'Pending':<8} {'Current File':<28} {'Current Upload File Size':<25} {'Progress':<10} {'Uploaded':<14} {'Last Upload':<12} {'PID':<6}")
    print(f"{'-'*16} {'-'*11} {'-'*8} {'-'*28} {'-'*25} {'-'*10} {'-'*14} {'-'*12} {'-'*6}")

    total_pending = 0
    total_uploaded = 0
    total_mb = 0.0

    if not statuses:
        print(f"  No Telegram upload queues found matching filter ({filter_label}).")
    else:
        for s in statuses:
            username = s.get("username", "unknown")[:15]
            tg_status = s.get("telegram_status", "IDLE")
            pending = s.get("telegram_pending", 0)
            cur_file = os.path.basename(s.get("telegram_current_file") or "-")[:26]
            cur_size_str = format_upload_file_size(tg_status, s.get("telegram_current_file_mb") or 0.0)
            progress_pct = f"{s.get('telegram_progress_pct', 0)}%" if tg_status == "UPLOADING" else "-"
            uploaded_count = s.get("telegram_uploaded_count", 0)
            uploaded_mb = s.get("telegram_uploaded_mb", 0.0)
            uploaded_str = f"{uploaded_count} ({uploaded_mb:.1f}M)" if uploaded_count > 0 else "-"
            last_upload = format_duration_ago(s.get("telegram_last_upload"))
            pid = str(s.get("pid", "-"))

            total_pending += pending
            total_uploaded += uploaded_count
            total_mb += uploaded_mb

            print(f"{username:<16} {tg_status:<11} {pending:<8} {cur_file:<28} {cur_size_str:<25} {progress_pct:<10} {uploaded_str:<14} {last_upload:<12} {pid:<6}")

    print(f"---------------------------------------------------------------------------------------------------------------------")
    drive_letter, free_gb, total_gb = get_disk_space_info(check_path, statuses)
    print(f"Total Pending: {total_pending} | Uploaded: {total_uploaded} files ({total_mb:.1f} MB) | Disk {drive_letter} Free: {free_gb:.1f} GB / {total_gb:.0f} GB")
    print(f"Press Ctrl+C to exit...\n")


def scan_and_upload_folder(folder_path: str, destination_channel: Optional[str] = None):
    """
    Scans a folder for MP4 videos and uploads them sequentially using TelegramUploadWorker.
    """
    if not TelegramUploadWorker:
        print("[!] Error: TelegramUploadWorker could not be imported.")
        return

    if not os.path.isdir(folder_path):
        print(f"[!] Error: Directory not found: {folder_path}")
        return

    print(f"[*] Scanning {folder_path} for MP4 recordings...")
    mp4_files = []
    for root, _, files in os.walk(folder_path):
        for f in files:
            if f.endswith(".mp4") and not f.endswith("_flv.mp4"):
                mp4_files.append(os.path.join(root, f))

    if not mp4_files:
        print(f"[*] No MP4 recordings found in {folder_path}")
        return

    # Sort files chronologically
    mp4_files.sort(key=lambda p: os.path.getmtime(p))
    print(f"[*] Found {len(mp4_files)} video file(s). Initializing TelegramUploadWorker...")

    worker = TelegramUploadWorker(username="FolderUploader")
    if not worker.telegram_client:
        print("[!] Failed to initialize Telegram client. Please check telegram.json")
        return

    print(f"[*] Enqueueing {len(mp4_files)} files to Telegram queue...")
    for file_path in mp4_files:
        worker.enqueue(file_path)

    print(f"[*] Processing uploads in background... Press Ctrl+C to stop.")
    try:
        worker.wait_pending()
        print(f"\n[*] All {len(mp4_files)} files uploaded successfully!")
    except KeyboardInterrupt:
        print(f"\n[*] Upload process interrupted by user.")


def main():
    parser = argparse.ArgumentParser(description="TikTok Live Recorder - Telegram Upload Monitor")
    parser.add_argument(
        "--status-dir", "-d",
        default=DEFAULT_STATUS_DIR,
        help=f"Status directory to monitor (default: {DEFAULT_STATUS_DIR})"
    )
    parser.add_argument(
        "--t", "-t", "--time", "--hours",
        dest="hours",
        type=float,
        nargs="?",
        const=0.0,
        default=None,
        help="Filter queues by activity window in hours: 0 = currently active queue only; N = active now or in the last N hours"
    )
    parser.add_argument(
        "--refresh", "-r",
        type=float,
        default=2.0,
        help="Refresh interval in seconds (default: 2)"
    )
    parser.add_argument(
        "--path",
        default=None,
        help="Path to check for free disk space (default: auto-detected from active recordings)"
    )
    parser.add_argument(
        "--plain", "-p",
        action="store_true",
        help="Force plain text mode (no rich formatting)"
    )
    parser.add_argument(
        "--once", "-1",
        action="store_true",
        help="Print dashboard once and exit"
    )
    parser.add_argument(
        "--upload-folder", "-u",
        default=None,
        help="Optional: scan folder and upload all MP4 recordings using TelegramUploadWorker"
    )

    args = parser.parse_args()

    # If folder upload mode requested
    if args.upload_folder:
        scan_and_upload_folder(args.upload_folder)
        return

    # Once mode: print single table and exit
    if args.once:
        all_statuses = get_all_statuses(args.status_dir)
        statuses = filter_statuses_by_hours(all_statuses, args.hours)
        if HAS_RICH and not args.plain:
            console = Console(safe_box=True)
            console.print(generate_rich_table(statuses, args.path, args.hours))
        else:
            print_plain_table(statuses, args.path, args.hours)
        return

    # Dashboard monitor loop
    if HAS_RICH and not args.plain:
        console = Console(safe_box=True)
        try:
            while True:
                all_statuses = get_all_statuses(args.status_dir)
                statuses = filter_statuses_by_hours(all_statuses, args.hours)
                panel = generate_rich_table(statuses, args.path, args.hours)
                os.system("cls" if os.name == "nt" else "clear")
                console.print(panel)
                time.sleep(args.refresh)
        except (KeyboardInterrupt, SystemExit):
            pass
        print("\nExiting Telegram Upload Monitor...")
    else:
        try:
            while True:
                all_statuses = get_all_statuses(args.status_dir)
                statuses = filter_statuses_by_hours(all_statuses, args.hours)
                print_plain_table(statuses, args.path, args.hours)
                time.sleep(args.refresh)
        except KeyboardInterrupt:
            print("\nExiting Telegram Upload Monitor...")


if __name__ == "__main__":
    main()
