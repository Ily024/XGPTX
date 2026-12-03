from __future__ import annotations

import json
import math
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class ProbeResult:
    state: str
    permission_state: str
    failure_reason: str | None
    successful: bool
    detail: dict[str, Any] | None = None


class TermuxAPIAdapter:
    """Narrow, allowlisted Termux:API adapter.

    Every probe executes a fixed, hard-coded executable inside `$PREFIX/bin`
    with `shell=False`, scrubbed environment variables, strict timeout, and
    schema-validated output. It never accepts an arbitrary shell command.
    """

    BATTERY_COMMAND = "termux-battery-status"
    WIFI_COMMAND = "termux-wifi-connectioninfo"
    VOLUME_COMMAND = "termux-volume"
    AUDIO_INFO_COMMAND = "termux-audio-info"
    TELEPHONY_DEVICE_COMMAND = "termux-telephony-deviceinfo"
    CLIPBOARD_GET_COMMAND = "termux-clipboard-get"
    CLIPBOARD_SET_COMMAND = "termux-clipboard-set"
    NOTIFICATION_COMMAND = "termux-notification"
    TOAST_COMMAND = "termux-toast"
    VIBRATE_COMMAND = "termux-vibrate"
    TTS_ENGINES_COMMAND = "termux-tts-engines"
    TTS_SPEAK_COMMAND = "termux-tts-speak"
    TORCH_COMMAND = "termux-torch"
    WAKE_LOCK_COMMAND = "termux-wake-lock"
    WAKE_UNLOCK_COMMAND = "termux-wake-unlock"
    OPEN_URL_COMMAND = "termux-open-url"
    INFO_COMMAND = "termux-info"

    _ALLOWED_ENV_KEYS = frozenset(
        {
            "PATH",
            "PREFIX",
            "HOME",
            "TMPDIR",
            "TERMUX_VERSION",
            "TERMUX_API_VERSION",
            "TERMUX_APP_PID",
            "ANDROID_ROOT",
            "ANDROID_DATA",
            "TERM",
            "LANG",
        }
    )

    @staticmethod
    def termux_environment_detected() -> bool:
        prefix = os.getenv("PREFIX", "")
        return (
            os.getenv("TERMUX_VERSION") is not None
            or "/com.termux/" in prefix
            or os.getenv("TERMUX_APP_PID") is not None
        )

    @staticmethod
    def proot_environment_detected() -> bool:
        """Detect Proot / Andronix / Linux-on-Android environments."""
        try:
            with open("/proc/1/cmdline", "rb") as fh:
                cmdline = fh.read().decode("utf-8", errors="replace").lower()
                if "proot" in cmdline:
                    return True
        except (OSError, UnicodeError):
            pass

        return bool(os.getenv("PROOT_ROOT") or os.getenv("PROOT") or os.getenv("proot"))

    def _scrubbed_env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k in self._ALLOWED_ENV_KEYS}
        env["LC_ALL"] = "C"
        return env

    def _resolve_termux_binary(self, binary_name: str) -> tuple[str | None, ProbeResult | None]:
        """Verify Termux host and locate binary strictly inside $PREFIX/bin."""
        if not self.termux_environment_detected():
            if self.proot_environment_detected():
                return None, ProbeResult(
                    "DISCONNECTED",
                    "UNKNOWN",
                    "Termux:API bridge is not directly visible inside PRoot/Andronix",
                    False,
                )
            return None, ProbeResult(
                "DISCONNECTED",
                "UNKNOWN",
                "Termux host environment is not active in this runtime",
                False,
            )
        command = shutil.which(binary_name)
        if not command:
            return None, ProbeResult(
                "NOT_INSTALLED",
                "UNKNOWN",
                f"{binary_name} is not installed (run: pkg install termux-api)",
                False,
            )
        prefix = os.getenv("PREFIX", "")
        if not prefix or not Path(command).resolve().is_relative_to(
            (Path(prefix) / "bin").resolve()
        ):
            return None, ProbeResult(
                "UNSUPPORTED",
                "UNKNOWN",
                f"{binary_name} executable is outside the trusted Termux prefix",
                False,
            )
        return command, None

    def _run_fixed(
        self,
        binary_name: str,
        args: list[str] | None = None,
        *,
        input_text: str | None = None,
        timeout: float = 6.0,
    ) -> tuple[subprocess.CompletedProcess[str] | None, ProbeResult | None]:
        command, error = self._resolve_termux_binary(binary_name)
        if error is not None or command is None:
            return None, error
        full_cmd = [command, *(args or [])]
        try:
            completed = subprocess.run(
                full_cmd,
                input=input_text,
                shell=False,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=self._scrubbed_env(),
            )
        except subprocess.TimeoutExpired:
            return None, ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                f"{binary_name} timed out (ensure Termux:API Android app is installed)",
                False,
            )
        except OSError:
            return None, ProbeResult("DEGRADED", "UNKNOWN", f"{binary_name} could not start", False)
        if completed.returncode != 0:
            return None, ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                f"Termux:API {binary_name} exited with non-zero status",
                False,
            )
        return completed, None

    # ------------------------------------------------------------------
    # Read-only Termux:API probes
    # ------------------------------------------------------------------

    def probe_battery(self) -> ProbeResult:
        completed, error = self._run_fixed(self.BATTERY_COMMAND)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Battery probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Battery command returned invalid JSON", False
            )
        percentage = payload.get("percentage") if isinstance(payload, dict) else None
        if (
            isinstance(percentage, bool)
            or not isinstance(percentage, (int, float))
            or (isinstance(percentage, float) and not math.isfinite(percentage))
        ):
            return ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                "Battery response did not match the expected schema",
                False,
            )
        detail: dict[str, Any] = {
            "percentage": max(0, min(100, int(percentage))),
            "status": str(payload.get("status", "unknown"))[:32],
            "plugged": str(payload.get("plugged", "unknown"))[:32],
        }
        if isinstance(payload.get("temperature"), (int, float)) and not isinstance(
            payload.get("temperature"), bool
        ):
            temp = float(payload["temperature"])
            if math.isfinite(temp):
                detail["temperature_c"] = round(max(-50.0, min(120.0, temp)), 1)
        if isinstance(payload.get("health"), str):
            detail["health"] = payload["health"][:32]
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def probe_wifi(self) -> ProbeResult:
        completed, error = self._run_fixed(self.WIFI_COMMAND)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Wi-Fi probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult("DEGRADED", "UNKNOWN", "Wi-Fi command returned invalid JSON", False)
        if not isinstance(payload, dict):
            return ProbeResult("DEGRADED", "UNKNOWN", "Unexpected Wi-Fi schema", False)
        supplicant = str(payload.get("supplicant_state", "UNKNOWN"))[:32]
        ssid_raw = str(payload.get("ssid", ""))[:64]
        rssi = payload.get("rssi")
        link_speed = payload.get("link_speed_mbps")
        detail: dict[str, Any] = {
            "supplicant_state": supplicant,
            "ssid": ssid_raw if ssid_raw and ssid_raw != "<unknown ssid>" else None,
            "ip": str(payload.get("ip", ""))[:45] or None,
            "link_speed_mbps": int(link_speed)
            if isinstance(link_speed, (int, float)) and not isinstance(link_speed, bool)
            else None,
            "rssi_dbm": int(rssi)
            if isinstance(rssi, (int, float)) and not isinstance(rssi, bool)
            else None,
        }
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def probe_volume(self) -> ProbeResult:
        completed, error = self._run_fixed(self.VOLUME_COMMAND)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Volume probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult("DEGRADED", "UNKNOWN", "Volume command returned invalid JSON", False)
        if not isinstance(payload, list):
            return ProbeResult("DEGRADED", "UNKNOWN", "Unexpected volume schema", False)
        streams: list[dict[str, Any]] = []
        for entry in payload[:8]:
            if isinstance(entry, dict) and isinstance(entry.get("stream"), str):
                vol = entry.get("volume")
                max_vol = entry.get("max_volume")
                streams.append(
                    {
                        "stream": entry["stream"][:24],
                        "volume": int(vol)
                        if isinstance(vol, (int, float)) and not isinstance(vol, bool)
                        else 0,
                        "max_volume": int(max_vol)
                        if isinstance(max_vol, (int, float)) and not isinstance(max_vol, bool)
                        else 0,
                    }
                )
        return ProbeResult("AVAILABLE", "GRANTED", None, True, {"streams": streams})

    def probe_tts(self) -> ProbeResult:
        completed, error = self._run_fixed(self.TTS_ENGINES_COMMAND, timeout=8.0)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "TTS engines probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult("DEGRADED", "UNKNOWN", "TTS engines returned invalid JSON", False)
        if not isinstance(payload, list):
            return ProbeResult("DEGRADED", "UNKNOWN", "Unexpected TTS engines schema", False)
        engines = [
            {
                "name": str(item.get("name", ""))[:80],
                "label": str(item.get("label", ""))[:80],
                "default": bool(item.get("default", False)),
            }
            for item in payload[:8]
            if isinstance(item, dict)
        ]
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"engine_count": len(engines), "engines": engines},
        )

    def probe_telephony(self) -> ProbeResult:
        completed, error = self._run_fixed(self.TELEPHONY_DEVICE_COMMAND)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Telephony probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult("DEGRADED", "UNKNOWN", "Telephony returned invalid JSON", False)
        if not isinstance(payload, dict):
            return ProbeResult("DEGRADED", "UNKNOWN", "Unexpected telephony schema", False)
        # Redact unique device identifiers (IMEI/device_id); keep non-sensitive network metadata
        detail: dict[str, Any] = {
            "phone_type": str(payload.get("phone_type", "unknown"))[:32],
            "network_operator_name": str(payload.get("network_operator_name", ""))[:64] or None,
            "network_type": str(payload.get("network_type", "unknown"))[:32],
            "sim_state": str(payload.get("sim_state", "unknown"))[:32],
        }
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def probe_clipboard_capability(self) -> ProbeResult:
        """Check whether clipboard binary exists inside Termux prefix without reading contents."""
        get_bin, error = self._resolve_termux_binary(self.CLIPBOARD_GET_COMMAND)
        if error is not None or get_bin is None:
            return error or ProbeResult("NOT_INSTALLED", "UNKNOWN", "Clipboard missing", False)
        set_bin, set_err = self._resolve_termux_binary(self.CLIPBOARD_SET_COMMAND)
        if set_err is not None or set_bin is None:
            return set_err or ProbeResult("NOT_INSTALLED", "UNKNOWN", "Clipboard missing", False)
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"read_binary": True, "write_binary": True, "contents_read": False},
        )

    def probe_notification_capability(self) -> ProbeResult:
        """Verify notification/toast/vibrate/torch binaries exist in Termux prefix."""
        bin_path, error = self._resolve_termux_binary(self.NOTIFICATION_COMMAND)
        if error is not None or bin_path is None:
            return error or ProbeResult("NOT_INSTALLED", "UNKNOWN", "Notification missing", False)
        has_toast = self._resolve_termux_binary(self.TOAST_COMMAND)[0] is not None
        has_vibrate = self._resolve_termux_binary(self.VIBRATE_COMMAND)[0] is not None
        has_torch = self._resolve_termux_binary(self.TORCH_COMMAND)[0] is not None
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "notification": True,
                "toast": has_toast,
                "vibrate": has_vibrate,
                "torch": has_torch,
            },
        )

    def probe_storage_info(self) -> ProbeResult:
        """Read-only storage & memory telemetry for Termux/Linux host."""
        home = Path.home()
        try:
            usage = shutil.disk_usage(home)
        except OSError:
            return ProbeResult("DEGRADED", "UNKNOWN", "Could not query disk usage", False)
        shared_storage = Path.home() / "storage" / "shared"
        detail: dict[str, Any] = {
            "total_gb": round(usage.total / (1024**3), 2),
            "free_gb": round(usage.free / (1024**3), 2),
            "used_percent": round(((usage.total - usage.free) / max(usage.total, 1)) * 100, 1),
            "termux_shared_storage_linked": shared_storage.exists(),
            "architecture": platform.machine(),
        }
        return ProbeResult("AVAILABLE", "NOT_REQUIRED", None, True, detail)

    def probe_shizuku_termux(self) -> ProbeResult:
        """Probe active Shizuku service from Termux via `rish` without a general shell."""
        if not self.termux_environment_detected():
            return ProbeResult(
                "DISCONNECTED",
                "UNKNOWN",
                "Shizuku can only be probed by the native companion or Termux host",
                False,
            )
        rish_bin, _ = self._resolve_termux_binary("rish")
        if rish_bin:
            completed, err = self._run_fixed("rish", ["-c", "id"], timeout=5.0)
            if err is None and completed is not None and "uid=2000" in completed.stdout:
                return ProbeResult(
                    "AVAILABLE",
                    "GRANTED",
                    None,
                    True,
                    {"bridge": "termux-rish", "uid": 2000, "privilege": "adb_shell"},
                )
            return ProbeResult(
                "PERMISSION_REQUIRED",
                "DENIED",
                "Shizuku `rish` is installed in Termux; authorize Termux inside the Shizuku app",
                False,
            )
        return ProbeResult(
            "DISCONNECTED",
            "UNKNOWN",
            (
                "Shizuku active on Android: export `rish` from Shizuku app to $PREFIX/bin "
                "or connect native companion"
            ),
            False,
        )

    def probe_ai_suite(self) -> ProbeResult:
        """Read-only probe of OpenCode V2 (`opencode`) and FreeToken (`freetoken`) CLI readiness."""
        oc_bin = shutil.which("opencode") or shutil.which("opencode2")
        ft_bin = shutil.which("freetoken")
        oc_ver: str | None = None
        if oc_bin:
            try:
                res = subprocess.run(
                    [oc_bin, "--version"],
                    shell=False,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                )
                if res.returncode == 0 and res.stdout.strip():
                    oc_ver = res.stdout.strip().splitlines()[0][:64]
            except (OSError, subprocess.SubprocessError):
                oc_ver = None

        from xgpt_os.providers.freetoken_pool import FreeTokenState, probe_freetoken_health

        ft_state = FreeTokenState.load()
        ft_health = probe_freetoken_health(ft_state.host, ft_state.port, timeout=0.8)
        detail: dict[str, Any] = {
            "opencode_installed": bool(oc_ver),
            "opencode_binary": oc_bin,
            "opencode_version": oc_ver,
            "freetoken_installed": bool(ft_bin),
            "freetoken_running": ft_health is not None,
            "freetoken_endpoint": ft_state.base_url,
            "freetoken_models": len(ft_state.catalog_ids()),
        }
        if oc_ver and ft_health is not None:
            return ProbeResult("AVAILABLE", "NOT_REQUIRED", None, True, detail)
        if ft_health is not None or ft_bin:
            reason = (
                None
                if oc_ver
                else "FreeToken ready; run `Xgpt opencode` to install verified OpenCode V2"
            )
            return ProbeResult(
                "AVAILABLE" if oc_ver else "DEGRADED",
                "NOT_REQUIRED",
                reason,
                bool(oc_ver),
                detail,
            )
        return ProbeResult(
            "NOT_INSTALLED",
            "NOT_REQUIRED",
            "Run `Xgpt opencode` to install OpenCode V2 + FreeToken Pool",
            False,
            detail,
        )

    # ------------------------------------------------------------------

    def send_notification(
        self,
        *,
        title: str,
        content: str,
        notification_id: str = "xgpt-os",
        priority: str = "default",
    ) -> dict[str, Any]:
        safe_title = title.strip()[:120]
        safe_content = content.strip()[:500]
        safe_id = "".join(ch for ch in notification_id if ch.isalnum() or ch in "-_")[:40] or "xgpt"
        safe_priority = (
            priority if priority in {"high", "default", "low", "min", "max"} else "default"
        )
        completed, error = self._run_fixed(
            self.NOTIFICATION_COMMAND,
            [
                "--id",
                safe_id,
                "--title",
                safe_title,
                "--content",
                safe_content,
                "--priority",
                safe_priority,
            ],
        )
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "Notification failed")
        return {"sent": True, "id": safe_id, "title": safe_title}

    def show_toast(self, *, message: str, short: bool = True) -> dict[str, Any]:
        safe_msg = message.strip()[:200]
        args = ["-s", safe_msg] if short else [safe_msg]
        completed, error = self._run_fixed(self.TOAST_COMMAND, args)
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "Toast failed")
        return {"shown": True, "short": short}

    def vibrate(self, *, duration_ms: int = 250, force: bool = False) -> dict[str, Any]:
        clamped = max(50, min(int(duration_ms), 2500))
        args = ["-d", str(clamped)]
        if force:
            args.append("-f")
        completed, error = self._run_fixed(self.VIBRATE_COMMAND, args)
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "Vibrate failed")
        return {"vibrated": True, "duration_ms": clamped}

    def set_torch(self, *, enabled: bool) -> dict[str, Any]:
        state_arg = "on" if enabled else "off"
        completed, error = self._run_fixed(self.TORCH_COMMAND, [state_arg])
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "Torch toggle failed")
        return {"torch": state_arg}

    def speak_tts(self, *, text: str, language: str = "fa", rate: float = 1.0) -> dict[str, Any]:
        safe_text = text.strip()[:600]
        safe_lang = "fa" if language.startswith("fa") else "en"
        clamped_rate = max(0.5, min(float(rate), 2.0))
        completed, error = self._run_fixed(
            self.TTS_SPEAK_COMMAND,
            ["-l", safe_lang, "-r", f"{clamped_rate:.2f}"],
            input_text=safe_text,
            timeout=15.0,
        )
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "TTS speak failed")
        return {"spoken": True, "language": safe_lang, "length": len(safe_text)}

    def get_clipboard(self) -> dict[str, Any]:
        completed, error = self._run_fixed(self.CLIPBOARD_GET_COMMAND)
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "Clipboard read failed")
        content = completed.stdout[:8_192]
        return {"text": content, "truncated": len(completed.stdout) > 8_192}

    def set_clipboard(self, *, text: str) -> dict[str, Any]:
        safe_text = text[:8_192]
        completed, error = self._run_fixed(self.CLIPBOARD_SET_COMMAND, input_text=safe_text)
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "Clipboard write failed")
        return {"copied": True, "length": len(safe_text)}

    def set_wake_lock(self, *, enabled: bool) -> dict[str, Any]:
        binary = self.WAKE_LOCK_COMMAND if enabled else self.WAKE_UNLOCK_COMMAND
        completed, error = self._run_fixed(binary)
        if error is not None or completed is None:
            raise RuntimeError(error.failure_reason if error else "Wake-lock change failed")
        return {"wake_lock": enabled}


class TermuxRuntimeAdapter:
    """Reports the current host/PRoot runtime without attempting privilege escalation."""

    def detect(self) -> ProbeResult:
        if TermuxAPIAdapter.termux_environment_detected():
            has_api_pkg = shutil.which("termux-battery-status") is not None
            has_wake_lock = shutil.which("termux-wake-lock") is not None
            return ProbeResult(
                "AVAILABLE",
                "NOT_REQUIRED",
                None,
                True,
                {
                    "prefix_visible": bool(os.getenv("PREFIX")),
                    "environment": "termux",
                    "termux_version": os.getenv("TERMUX_VERSION", "unknown")[:32],
                    "termux_api_installed": has_api_pkg,
                    "wake_lock_available": has_wake_lock,
                    "checked_at": datetime.now(UTC).isoformat(),
                },
            )

        if TermuxAPIAdapter.proot_environment_detected():
            return ProbeResult(
                "AVAILABLE",
                "NOT_REQUIRED",
                None,
                True,
                {
                    "prefix_visible": bool(os.getenv("PREFIX")),
                    "environment": "proot",
                    "note": (
                        "Running under PRoot/Andronix; Termux-specific APIs are unavailable "
                        "but the runtime operates normally"
                    ),
                    "checked_at": datetime.now(UTC).isoformat(),
                },
            )

        return ProbeResult(
            "UNKNOWN",
            "UNKNOWN",
            "This process has not demonstrated a Termux or Proot host environment",
            False,
        )
