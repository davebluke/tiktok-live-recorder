import argparse
import sys
import os

# Ensure the script directory is in sys.path so we can import local modules
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

try:
    # Try importing directly first (if running from src)
    from tiktok import TikTok
except ImportError:
    try:
        # Try importing from src package (if running from root)
        from src.tiktok import TikTok
    except ImportError as e:
        print("[!] Error: Could not import 'TikTok' module.")
        print("    If you are missing dependencies, run: pip install -r requirements.txt")
        print(f"    Native Error: {e}")
        sys.exit(1)

# Import config loader
try:
    from utils.config_loader import load_config, normalize_corruption_sensitivity
except ImportError:
    try:
        from src.utils.config_loader import load_config, normalize_corruption_sensitivity
    except ImportError:
        # Fallback: return hardcoded defaults
        def load_config():
            return {
                "resolution_sensitivity": 70,
                "on_res_change_restart_after": 1,
                "corruption_sensitivity": 0.65,
            }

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

def main():
    parser = argparse.ArgumentParser(description="TikTok Live Recorder")
    
    parser.add_argument("-user", required=True, help="TikTok Username")
    parser.add_argument("-mode", default="manual", help="manual or automatic")
    parser.add_argument("-output", default="./downloads", help="Output directory")
    parser.add_argument("-ffmpeg", default="ffmpeg", help="Path to ffmpeg (optional)")
    parser.add_argument("-automatic_interval", type=float, default=5.0, help="Time between checks in minutes (default: 5)")
    parser.add_argument("-duration", type=int, default=None, help="Duration in seconds (not fully implemented yet)")
    parser.add_argument(
        "-telegram",
        action="store_true",
        default=False,
        help=(
            "Upload recorded video to Telegram after recording finishes. "
            "Requires configuring telegram.json with api_id, api_hash, and chat_id."
        ),
    )
    
    # --- Resolution change detection arguments ---
    parser.add_argument(
        "-resolution_sensitivity",
        type=int,
        default=None,
        help=(
            "Resolution change detection sensitivity (0-100). "
            "0 = disabled, 100 = ultra sensitive. "
            "Overrides the value in recorder_config.json. "
            "[Default: from config or 70]"
        ),
    )
    parser.add_argument(
        "-on_res_change_restart_after",
        type=float,
        default=None,
        help=(
            "Seconds to wait after closing current file before starting "
            "a new recording when resolution changes. "
            "Overrides the value in recorder_config.json. "
            "[Default: from config or 1]"
        ),
    )

    # --- Stream corruption / macroblock watchdog argument ---
    parser.add_argument(
        "-corruption_sensitivity",
        "--corruption-sensitivity",
        dest="corruption_sensitivity",
        type=str,
        default=None,
        help=(
            "Stream corruption & macroblock watchdog sensitivity: "
            "0 = disabled, 1-100 (or 0.01-1.0). "
            "Lower = lenient/conservative (e.g. 20 or 0.20), higher = stricter (e.g. 75 or 0.75). "
            "Overrides recorder_config.json. [Default: from config or 0.65]"
        ),
    )
    
    args = parser.parse_args()

    # Load global config
    config = load_config()

    # Resolve values: CLI > config > hardcoded default
    resolution_sensitivity = args.resolution_sensitivity if args.resolution_sensitivity is not None else config["resolution_sensitivity"]
    on_res_change_restart_after = args.on_res_change_restart_after if args.on_res_change_restart_after is not None else config["on_res_change_restart_after"]
    raw_corruption = args.corruption_sensitivity if args.corruption_sensitivity is not None else config.get("corruption_sensitivity", 0.65)

    # Validate sensitivity range
    if not (0 <= resolution_sensitivity <= 100):
        print(f"[!] Error: resolution_sensitivity must be 0-100, got {resolution_sensitivity}")
        sys.exit(1)

    # Validate restart delay
    if on_res_change_restart_after < 0:
        print(f"[!] Error: on_res_change_restart_after must be >= 0, got {on_res_change_restart_after}")
        sys.exit(1)

    # Normalize & validate corruption sensitivity
    try:
        corruption_sensitivity = normalize_corruption_sensitivity(raw_corruption)
    except ValueError as e:
        print(f"[!] Error: {e}")
        sys.exit(1)

    # Create the bot instance
    # The 'run' method in src/tiktok.py already handles the smart recording logic
    bot = TikTok(
        output=args.output,
        mode=args.mode,
        user=args.user,
        ffmpeg=args.ffmpeg,
        interval=args.automatic_interval,
        resolution_sensitivity=resolution_sensitivity,
        on_res_change_restart_after=on_res_change_restart_after,
        telegram_upload=args.telegram,
        corruption_sensitivity=corruption_sensitivity,
    )
    
    print(f"[*] Starting TikTok Recorder for {args.user} in {args.mode} mode...")
    print(f"[*] Resolution sensitivity: {resolution_sensitivity}/100" + (" (DISABLED)" if resolution_sensitivity == 0 else ""))
    print(f"[*] Restart delay after resolution change: {on_res_change_restart_after}s")
    print(f"[*] Corruption watchdog sensitivity: {corruption_sensitivity:.2f}" + (" (DISABLED)" if corruption_sensitivity == 0 else ""))
    if args.telegram:
        print(f"[*] Telegram upload: ENABLED")
    bot.run()

if __name__ == "__main__":
    main()