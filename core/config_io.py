\
from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Optional


APP_DIR = Path.home() / ".config" / "meshcore_lan_gui"
DEFAULT_CONFIG_PATH = APP_DIR / "config.json"
DEFAULT_DB_PATH = APP_DIR / "messages.sqlite"


@dataclass
class AppConfig:
    host: str = "192.168.1.100"
    port: int = 5000
    db_path: str = str(DEFAULT_DB_PATH)
    # UI state
    selected_chat: str = "channel:0"  # "channel:<idx>" or "dm:<pubkey>"
    # -------- Device settings (persisted; applied when you click Apply) --------
    # Radio
    radio_freq_mhz: float = 868.0
    radio_bw_khz: float = 250.0
    radio_sf: int = 9
    radio_cr: int = 5
    tx_power_dbm: int = 14

    # Identity/security
    device_pin: int = 0  # 0 means unset
    device_name: str = ""

    # Advertising/location
    advert_share_location: bool = False
    advert_lat: float = 0.0
    advert_lon: float = 0.0

    # Telemetry modes
    telemetry_base_mode: int = 1  # 0=DENY, 1=contact.flags, 2=ALLOW ALL
    telemetry_loc_mode: int = 1   # 0=DENY, 1=contact.flags, 2=ALLOW ALL

    # Channels: list of {"idx": int, "name": str, "secret_hex": str}
    channels: list[dict] = None  # type: ignore[assignment]

    # Local key management (NOT automatically pushed to device)
    local_privkey_hex: str = ""  # 128 hex chars (64 bytes)
    local_pubkey_hex: str = ""   # 64 hex chars (32 bytes)

    def __post_init__(self) -> None:
        if self.channels is None:
            self.channels = [
                {"idx": 0, "name": "Public", "secret_hex": ""},
                {"idx": 1, "name": "Channel 1", "secret_hex": ""},
                {"idx": 2, "name": "Channel 2", "secret_hex": ""},
                {"idx": 3, "name": "Channel 3", "secret_hex": ""},
            ]


def ensure_app_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)


def load_config(path: Optional[str] = None) -> AppConfig:
    ensure_app_dir()
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    if not p.exists():
        return AppConfig()
    data = json.loads(p.read_text(encoding="utf-8"))
    cfg = AppConfig()
    for k, v in data.items():
        if hasattr(cfg, k):
            setattr(cfg, k, v)
    return cfg


def save_config(cfg: AppConfig, path: Optional[str] = None) -> None:
    ensure_app_dir()
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    p.write_text(json.dumps(asdict(cfg), indent=2, sort_keys=True), encoding="utf-8")


def merge_self_info_into_config(cfg: AppConfig, self_info: Dict[str, Any]) -> None:
    """
    Best-effort: update config defaults from device-reported state.
    """
    try:
        # Radio
        if "radio_freq" in self_info:
            cfg.radio_freq_mhz = float(self_info.get("radio_freq", cfg.radio_freq_mhz))
        if "radio_bw" in self_info:
            cfg.radio_bw_khz = float(self_info.get("radio_bw", cfg.radio_bw_khz))
        if "radio_sf" in self_info:
            cfg.radio_sf = int(self_info.get("radio_sf", cfg.radio_sf))
        if "radio_cr" in self_info:
            cfg.radio_cr = int(self_info.get("radio_cr", cfg.radio_cr))
        if "tx_power_dbm" in self_info:
            cfg.tx_power_dbm = int(self_info.get("tx_power_dbm", cfg.tx_power_dbm))

        cfg.advert_share_location = bool(self_info.get("advert_loc_policy", 0))
        cfg.advert_lat = float(self_info.get("adv_lat", 0.0))
        cfg.advert_lon = float(self_info.get("adv_lon", 0.0))
        tmode = int(self_info.get("telemetry_modes", 0))
        cfg.telemetry_base_mode = tmode & 0b11
        cfg.telemetry_loc_mode = (tmode >> 2) & 0b11
        if not cfg.device_name:
            for key in ("radio_id", "device_id", "adv_name", "name"):
                val = self_info.get(key)
                if val:
                    cfg.device_name = str(val).strip()
                    break
    except Exception:
        # Keep config as-is if firmware returns unexpected types
        pass
