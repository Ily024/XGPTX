from __future__ import annotations

import json
import math
import os
import platform
import re
import shutil
import subprocess
import time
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
    LOCATION_COMMAND = "termux-location"
    CAMERA_COMMAND = "termux-camera-info"
    SENSOR_COMMAND = "termux-sensor"
    NOTIFICATION_LIST_COMMAND = "termux-notification-list"
    STORAGE_GET_COMMAND = "termux-storage-get"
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
    API_START_COMMAND = "termux-api-start"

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
            # Termux:API clients are shell scripts that launch `/system/bin/am`
            # through `app_process` to send their request broadcast. Without the
            # ART/runtime roots, `am` cannot start, no broadcast is sent, and the
            # command hangs until timeout — even though the Android app is fine.
            "ANDROID_ART_ROOT",
            "ANDROID_I18N_ROOT",
            "ANDROID_TZDATA_ROOT",
            "BOOTCLASSPATH",
            "DEX2OATBOOTCLASSPATH",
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
        """Detect Proot / Andronix / Linux-on-Android environments.

        `/proc/1/cmdline` is not readable in Termux or in proot-distro on
        Android 15, so the container environment markers are checked first.
        Inside `proot-distro login ubuntu` the process sees
        `container=proot-distro` and `PROOT_L2S_DIR=<rootfs>/.l2s` while
        `TERMUX_VERSION`, `PREFIX` and `PROOT_ROOT` are absent.
        """

        container = os.getenv("container", "").strip().lower()
        if container in {"proot-distro", "andronix"}:
            return True
        if os.getenv("PROOT_L2S_DIR"):
            return True
        if os.getenv("PROOT_ROOT"):
            return True
        for key, value in os.environ.items():
            if key.upper() == "PROOT" and value:
                return True
        try:
            with open("/proc/1/cmdline", "rb") as fh:
                cmdline = fh.read().decode("utf-8", errors="replace").lower()
                if "proot" in cmdline:
                    return True
        except (OSError, UnicodeError):
            pass
        return False

    @staticmethod
    def environment_classification() -> str:
        """Classify the *current* process: native Termux vs Ubuntu/PRoot.

        PRoot is checked first because it inherits parts of the Android
        environment but does not carry the same Android permissions as the
        native Termux app. Never infer this from the repository path alone.
        """

        if TermuxAPIAdapter.proot_environment_detected():
            return "UBUNTU_PROOT"
        if TermuxAPIAdapter.termux_environment_detected():
            return "NATIVE_TERMUX"
        if os.getenv("ANDROID_ROOT") or os.path.exists("/system/build.prop"):
            return "OTHER"
        return "UNKNOWN"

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

    def termux_api_start(self) -> bool:
        """Best-effort auto-start of the Termux:API app result server.

        ``termux-api-start`` is a fixed, allowlisted helper shipped by the
        Termux:API package; it starts the app's KeepAliveService so the CLI
        commands can reach it.
        """

        command, error = self._resolve_termux_binary(self.API_START_COMMAND)
        if error is not None or command is None:
            return False
        try:
            completed = subprocess.run(
                [command],
                shell=False,
                check=False,
                capture_output=True,
                text=True,
                timeout=10.0,
                env=self._scrubbed_env(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return completed.returncode == 0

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
            return None, ProbeResult(
                "DEGRADED", "UNKNOWN", f"{binary_name} could not start", False
            )
        if completed.returncode != 0:
            return None, ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                f"Termux:API {binary_name} exited with non-zero status",
                False,
            )
        return completed, None

    # ------------------------------------------------------------------
    # Accurate, fast, self-healing API probes
    # ------------------------------------------------------------------

    _app_installed_cache: bool | None = None
    # Blocked-command memory is keyed by "<prefix>:<command>". Measured on
    # device: one cold-start timeout on `termux-location` used to mark every
    # later Termux:API capability BLOCKED_BY_SYSTEM for 60s, so the dashboard
    # reported four working capabilities as broken without probing them.
    _api_blocked: dict[str, float] = {}
    _BLOCKED_RETRY_SECONDS = 60.0
    _BLOCKED_REASON = (
        "پل Termux:API پاسخ نداد؛ یا اندروید برنامه را در پس‌زمینه متوقف کرده، "
        "یا برچسب SELinux برنامهٔ CLI و اپ یکسان نیست. XGPT دادهٔ فقط‌خواندنی را "
        "به‌صورت خودکار از مسیر شیزوکو می‌خواند."
    )

    @classmethod
    def _blocked_result(cls, *, cached: bool = False) -> ProbeResult:
        detail: dict[str, Any] = {
            "remediation": "termux_api_bridge",
            "package": "com.termux.api",
            "diagnosis": "app_not_answering_or_battery_optimized",
            "fallback": "shizuku",
            "remediation_command": "termux-api-start",
            "remediation_steps": [
                "termux-api-start",
                "Exempt com.termux.api from battery optimization in Android settings",
                "Open the Termux:API app once so its result server is running",
                "Retry the capability check",
            ],
        }
        if cached:
            detail["cached"] = True
        return ProbeResult(
            "BLOCKED_BY_SYSTEM", "UNKNOWN", cls._BLOCKED_REASON, False, detail
        )

    @classmethod
    def clear_probe_cache(cls) -> None:
        """Force the next probe to run fresh (used by manual checks/remediation)."""

        cls._api_blocked.clear()

    @staticmethod
    def reap_stale_waiters() -> None:
        """Best-effort cleanup of orphaned `termux-api` waiters.

        A timed-out CLI probe can leave the result-waiting child reparented to
        init (we observed them accumulating). They are harmless but waste RAM,
        so the transition into the blocked state clears them once.
        """

        prefix = os.getenv("PREFIX", "")
        if not prefix:
            return
        binary = str(Path(prefix) / "libexec" / "termux-api")
        if not Path(binary).exists():
            return
        pkill = shutil.which("pkill")
        if pkill is None:
            return
        try:
            subprocess.run(
                [pkill, "-f", f"^{re.escape(binary)}$"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.SubprocessError):
            return

    @classmethod
    def termux_api_app_installed(cls) -> bool:
        """Detect the Termux:API *Android app* (not just the CLI package).

        The CLI binaries can be present while the companion app is missing or
        frozen; distinguishing the two is what turns a vague "disabled" into a
        precise, fixable diagnosis.
        """

        if cls._app_installed_cache is not None:
            return cls._app_installed_cache
        installed = False
        pm = shutil.which("pm")
        if pm:
            try:
                result = subprocess.run(
                    [pm, "list", "packages", "com.termux.api"],
                    capture_output=True,
                    text=True,
                    timeout=6,
                    check=False,
                )
                installed = "package:com.termux.api" in result.stdout
            except (OSError, subprocess.SubprocessError):
                installed = False
        cls._app_installed_cache = installed
        return installed

    def _run_api_probe(
        self,
        binary_name: str,
        args: list[str] | None = None,
        *,
        timeout: float = 5.0,
        retry_timeout: float = 10.0,
    ) -> tuple[subprocess.CompletedProcess[str] | None, ProbeResult | None]:
        """Run a Termux:API command with one bounded retry and precise diagnosis.

        A timeout means the app is installed but the result bridge did not
        answer. Two causes are common and indistinguishable from the CLI alone:
        Android froze the app (battery optimization), or the CLI and the app run
        under different SELinux app domains so the `connectto` check on the
        result socket fails (Android 11+ with mismatched targetSdk). The caller
        then falls back to the Shizuku shell for read-only telemetry.
        """

        cls = type(self)
        prefix = os.getenv("PREFIX", "")
        blocked_key = f"{prefix}:{binary_name}"
        if time.monotonic() < cls._api_blocked.get(blocked_key, 0.0):
            # Already proven blocked within the retry window: skip the extra
            # 5-15s socket wait so auto-checks/other probes stay fast. The key
            # is per command and per prefix, so one slow endpoint can never
            # fabricate failures for the others and tests never inherit a
            # stale production verdict.
            return None, cls._blocked_result(cached=True)
        completed, error = self._run_fixed(binary_name, args, timeout=timeout)
        if error is None:
            return completed, None
        if "timed out" not in (error.failure_reason or ""):
            return None, error
        if not self.termux_api_app_installed():
            return None, ProbeResult(
                "NOT_INSTALLED",
                "UNKNOWN",
                "اپلیکیشن Termux:API نصب نیست؛ ابتدا آن را نصب کنید.",
                False,
                {"remediation": "install_app", "package": "com.termux.api"},
            )
        # Self-heal: the app is installed but its result bridge did not answer
        # (commonly because the app was never opened or is battery-optimized).
        # Start the app service once and retry before reporting the block.
        if self.termux_api_start():
            time.sleep(0.5)
            completed, error = self._run_fixed(binary_name, args, timeout=retry_timeout)
            if error is None:
                return completed, None
        cls._api_blocked[blocked_key] = time.monotonic() + cls._BLOCKED_RETRY_SECONDS
        cls.reap_stale_waiters()
        return None, cls._blocked_result()

    # ------------------------------------------------------------------
    # Read-only Termux:API probes
    # ------------------------------------------------------------------

    def probe_battery(self) -> ProbeResult:
        completed, error = self._run_api_probe(self.BATTERY_COMMAND)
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
        completed, error = self._run_api_probe(self.WIFI_COMMAND)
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
        completed, error = self._run_api_probe(self.VOLUME_COMMAND)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Volume probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Volume command returned invalid JSON", False
            )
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
        completed, error = self._run_api_probe(
            self.TTS_ENGINES_COMMAND, timeout=6.0, retry_timeout=10.0
        )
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
        completed, error = self._run_api_probe(self.TELEPHONY_DEVICE_COMMAND)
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

    def probe_location(self) -> ProbeResult:
        """Verify the location endpoint without ever storing coordinates."""

        completed, error = self._run_api_probe(
            self.LOCATION_COMMAND,
            ["-p", "network", "-r", "once"],
            timeout=5.0,
            retry_timeout=8.0,
        )
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Location probe failed", False)
        combined = f"{completed.stdout} {completed.stderr}".lower()
        if any(word in combined for word in ("permission", "denied", "not granted")):
            return ProbeResult(
                "PERMISSION_REQUIRED",
                "DENIED",
                "اندروید مجوز مکان را به Termux:API نداده است",
                False,
                {"location_provider": "network"},
            )
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Location returned invalid JSON", False
            )
        if not isinstance(payload, dict) or not all(
            isinstance(payload.get(key), (int, float))
            for key in ("latitude", "longitude")
        ):
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Location response did not match the expected schema", False
            )
        # Coordinates are deliberately dropped: proof of access is enough here.
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"location_available": True, "location_provider": "network"},
        )

    def probe_camera(self) -> ProbeResult:
        completed, error = self._run_api_probe(self.CAMERA_COMMAND)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Camera probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult("DEGRADED", "UNKNOWN", "Camera returned invalid JSON", False)
        if not isinstance(payload, list):
            return ProbeResult("DEGRADED", "UNKNOWN", "Unexpected camera schema", False)
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"camera_available": bool(payload), "camera_count": len(payload[:16])},
        )

    def probe_sensors(self) -> ProbeResult:
        completed, error = self._run_api_probe(
            self.SENSOR_COMMAND, ["-l"], timeout=5.0, retry_timeout=8.0
        )
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Sensor probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult("DEGRADED", "UNKNOWN", "Sensor list returned invalid JSON", False)
        sensors = payload.get("sensors") if isinstance(payload, dict) else payload
        if not isinstance(sensors, list):
            return ProbeResult("DEGRADED", "UNKNOWN", "Unexpected sensor schema", False)
        return ProbeResult("AVAILABLE", "GRANTED", None, True, {"sensor_count": len(sensors[:256])})

    def probe_notifications(self) -> ProbeResult:
        completed, error = self._run_api_probe(self.NOTIFICATION_LIST_COMMAND)
        if error is not None or completed is None:
            return error or ProbeResult("DEGRADED", "UNKNOWN", "Notification probe failed", False)
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Notification list returned invalid JSON", False
            )
        if not isinstance(payload, list):
            return ProbeResult("DEGRADED", "UNKNOWN", "Unexpected notification schema", False)
        # Only the count is durable; notification bodies stay private to the phone.
        return ProbeResult("AVAILABLE", "GRANTED", None, True, {"notification_count": len(payload[:1000])})

    def probe_storage_api(self) -> ProbeResult:
        binary, error = self._resolve_termux_binary(self.STORAGE_GET_COMMAND)
        if error is not None or binary is None:
            return error or ProbeResult("NOT_INSTALLED", "UNKNOWN", "Storage API missing", False)
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"storage_api": True, "note": "Reading a file needs an explicit URI and approval"},
        )

    def probe_torch_capability(self) -> ProbeResult:
        binary, error = self._resolve_termux_binary(self.TORCH_COMMAND)
        if error is not None or binary is None:
            return error or ProbeResult("NOT_INSTALLED", "UNKNOWN", "Torch API missing", False)
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"torch": True, "note": "Toggling the torch requires explicit approval"},
        )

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

    # ------------------------------------------------------------------
    # Controlled, typed Termux:API actions (called ONLY via ExecutionGateway)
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

    def speak_tts(
        self, *, text: str, language: str = "fa", rate: float = 1.0
    ) -> dict[str, Any]:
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
        completed, error = self._run_fixed(
            self.CLIPBOARD_SET_COMMAND, input_text=safe_text
        )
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
                    "environment": "NATIVE_TERMUX",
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
                    "environment": "UBUNTU_PROOT",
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
