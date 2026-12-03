"""
Config Loader for TikTok Live Recorder

Loads global defaults from recorder_config.json and provides
utility functions for mapping sensitivity values to resolution
monitor parameters.

Priority: CLI argument > config file > hardcoded default
"""

import os
import json

# Hardcoded defaults (used when config file is missing or malformed)
DEFAULT_RESOLUTION_SENSITIVITY = 70
DEFAULT_ON_RES_CHANGE_RESTART_AFTER = 1  # seconds
DEFAULT_CORRUPTION_SENSITIVITY = 0.65

# Path to config file (next to main.py in src/)
_CONFIG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CONFIG_PATH = os.path.join(_CONFIG_DIR, "recorder_config.json")


def normalize_corruption_sensitivity(value):
    """
    Normalize corruption sensitivity to a float in [0.0, 1.0].

    Accepts:
        - 0 / 0.0 / "0" -> 0.0 (Disabled)
        - int in [1, 100] or integer string "1".."100" -> divided by 100.0 (e.g., 1 -> 0.01, 25 -> 0.25)
        - float in (0.0, 1.0] or decimal string "0.01".."1.0" -> kept as-is (e.g., 0.25 -> 0.25, 1.0 -> 1.0)
        - float in (1.0, 100.0] -> divided by 100.0 (e.g., 65.0 -> 0.65)
    Raises ValueError if out of [0.0, 100.0] or boolean.
    """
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
        if value == 0:
            return 0.0
        return round(value / 100.0, 4)

    val = float(value)
    if val < 0.0 or val > 100.0:
        raise ValueError(f"corruption_sensitivity must be 0.0-1.0 (or 1-100), got {value}")
    if val == 0.0:
        return 0.0
    if val > 1.0:
        return round(val / 100.0, 4)
    return round(val, 4)


def load_config():
    """
    Load configuration from recorder_config.json.
    Returns a dict with resolved values (config file values or hardcoded defaults).
    """
    config = {
        "resolution_sensitivity": DEFAULT_RESOLUTION_SENSITIVITY,
        "on_res_change_restart_after": DEFAULT_ON_RES_CHANGE_RESTART_AFTER,
        "corruption_sensitivity": DEFAULT_CORRUPTION_SENSITIVITY,
    }

    if os.path.exists(_CONFIG_PATH):
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
                file_config = json.load(f)

            # Override defaults with config file values (if valid)
            if "resolution_sensitivity" in file_config:
                val = file_config["resolution_sensitivity"]
                if isinstance(val, (int, float)) and 0 <= val <= 100:
                    config["resolution_sensitivity"] = int(val)
                else:
                    print(f"[!] Config: resolution_sensitivity must be 0-100, got {val}. Using default {DEFAULT_RESOLUTION_SENSITIVITY}.")

            if "on_res_change_restart_after" in file_config:
                val = file_config["on_res_change_restart_after"]
                if isinstance(val, (int, float)) and val >= 0:
                    config["on_res_change_restart_after"] = float(val)
                else:
                    print(f"[!] Config: on_res_change_restart_after must be >= 0, got {val}. Using default {DEFAULT_ON_RES_CHANGE_RESTART_AFTER}s.")

            if "corruption_sensitivity" in file_config:
                val = file_config["corruption_sensitivity"]
                if isinstance(val, (int, float)) and not isinstance(val, bool) and 0 <= val <= 100:
                    config["corruption_sensitivity"] = normalize_corruption_sensitivity(val)
                else:
                    print(f"[!] Config: corruption_sensitivity must be 0.0-1.0 or 1-100, got {val}. Using default {DEFAULT_CORRUPTION_SENSITIVITY}.")

        except json.JSONDecodeError as e:
            print(f"[!] Config: Failed to parse {_CONFIG_PATH}: {e}. Using defaults.")
        except Exception as e:
            print(f"[!] Config: Error reading {_CONFIG_PATH}: {e}. Using defaults.")
    else:
        print(f"[*] Config: No recorder_config.json found at {_CONFIG_PATH}. Using defaults.")

    return config


def get_resolution_params(sensitivity):
    """
    Convert a sensitivity value (0-100) into ResolutionMonitor parameters.

    Returns:
        None if sensitivity == 0 (disabled)
        (poll_interval, stability_threshold) tuple otherwise

    Sensitivity mapping:
        0       -> Disabled (no monitoring at all)
        1-25    -> Low:         poll=10s, threshold=4 (~30-40s confirmation; ignores brief camera/pause flickers)
        26-50   -> Medium-Low:  poll=6s,  threshold=3 (~12-18s confirmation; balanced stability)
        51-75   -> Medium-High: poll=4s,  threshold=2 (~4-8s confirmation; responsive)
        76-89   -> High:        poll=2s,  threshold=2 (~2-4s confirmation; fast while avoiding single-blip splits)
        90-100  -> Ultra:       poll=2s,  threshold=1 (~2s instant split on first reading)
    """
    if sensitivity <= 0:
        return None  # Disabled

    if sensitivity <= 25:
        return (10, 4)
    elif sensitivity <= 50:
        return (6, 3)
    elif sensitivity <= 75:
        return (4, 2)
    elif sensitivity <= 89:
        return (2, 2)
    else:  # 90-100
        return (2, 1)


def resolve_value(cli_value, config_value, default_value):
    """
    Resolve a parameter value with priority: CLI > config > default.
    Returns the CLI value if provided (not None), otherwise config value,
    otherwise the hardcoded default.
    """
    if cli_value is not None:
        return cli_value
    if config_value is not None:
        return config_value
    return default_value
