from __future__ import annotations

import os
import re
import shlex
import shutil
import stat
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from xgpt_os.device.termux import ProbeResult, TermuxAPIAdapter

TERMUX_PACKAGE = "com.termux"
SHIZUKU_PACKAGE = "moe.shizuku.privileged.api"
APP_PROCESS = "/system/bin/app_process"
SHIZUKU_SHELL_LOADER = "rikka.shizuku.shell.ShizukuShellLoader"
# The standalone XGPT capsule must survive Doze as well: it is only a view on
# the same loopback runtime, and a frozen WebView looks like a crash.
CAPSULE_PACKAGE = "com.xgpt.os"
DOZE_PACKAGES = (
    TERMUX_PACKAGE,
    "com.termux.api",
    SHIZUKU_PACKAGE,
    CAPSULE_PACKAGE,
)
_ALLOWED_ENV_KEYS = frozenset(
    {
        "PATH",
        "PREFIX",
        "HOME",
        "TMPDIR",
        "TERMUX_VERSION",
        "TERMUX_APP_PID",
        "ANDROID_ROOT",
        "ANDROID_DATA",
        "ANDROID_STORAGE",
        # ART/runtime roots are required by `/system/bin/app_process` on
        # recent Android releases; without them rish exits silently.
        "ANDROID_ART_ROOT",
        "ANDROID_I18N_ROOT",
        "ANDROID_TZDATA_ROOT",
        "BOOTCLASSPATH",
        "DEX2OATBOOTCLASSPATH",
        "SYSTEMSERVERCLASSPATH",
        "EXTERNAL_STORAGE",
        "ASEC_MOUNTPOINT",
        "LANG",
        "RISH_APPLICATION_ID",
    }
)


@dataclass(frozen=True, slots=True)
class RishResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class BridgeDiagnosis:
    """Distinct, independently verified Shizuku/Termux capability facts.

    These flags are deliberately *not* collapsed into a single boolean: the
    Shizuku app being installed is not a connection, and a working native
    Termux bridge is not a working Ubuntu/PRoot bridge.
    """

    environment: str
    shizuku_installed: bool
    rish_executable_found: bool
    dex_accessible: bool
    dex_writability_misdetected: bool
    rish_session_connected: bool
    android_shell_identity_verified: bool
    shizuku_service_running: bool
    native_termux_bridge_available: bool
    proot_bridge_available: bool
    host_side_bridge_available: bool
    device_read_capabilities: bool
    device_mutation_capabilities: bool
    uid: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ShizukuRishAdapter:
    """Narrow Shizuku bridge built on the official `rish` helper.

    `rish` runs a fixed `app_process` launcher and executes the supplied command
    as Android's `shell` UID (2000) after the user authorizes Shizuku. This
    adapter never exposes raw command execution to the API or the model; it
    only offers four audited operations: probing the bridge, reading fixed
    diagnostic telemetry (`dumpsys`/`cmd`), opening a local dashboard URL, and
    maintaining the Termux Doze allowlist.
    """

    def __init__(self, rish_path: str | None = None):
        self._rish_path = rish_path

    @staticmethod
    def _candidate_paths() -> list[str]:
        home = Path.home()
        return [
            os.getenv("XGPT_RISH", ""),
            os.getenv("RISH", ""),
            shutil.which("rish") or "",
            str(home / "rish"),
            str(home / ".local" / "bin" / "rish"),
            str(Path(os.getenv("PREFIX", "")) / "bin" / "rish")
            if os.getenv("PREFIX")
            else "",
        ]

    def rish_path(self) -> str | None:
        if self._rish_path:
            return self._rish_path if os.access(self._rish_path, os.X_OK) else None
        for candidate in self._candidate_paths():
            if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        return None

    @staticmethod
    def _environment() -> dict[str, str]:
        env = {key: value for key, value in os.environ.items() if key in _ALLOWED_ENV_KEYS}
        # `setdefault` preserves an explicitly empty value, which makes the
        # official rish launcher exit before even contacting Shizuku. Treat an
        # empty value as unset and fall back to the Termux application id.
        env["RISH_APPLICATION_ID"] = os.getenv("RISH_APPLICATION_ID") or TERMUX_PACKAGE
        env["LC_ALL"] = "C"
        return env

    def _dex_path(self) -> str | None:
        """Locate the DEX the official rish launcher actually uses.

        The launcher resolves `$BASEDIR/rish_shizuku.dex`, i.e. the DEX next to
        the rish executable, not `~/rish_shizuku.dex` by default. Both locations
        are checked so diagnostics never confuse an unused DEX copy with the
        one that is loaded.
        """

        candidates: list[str] = []
        rish = self.rish_path()
        if rish:
            candidates.append(str(Path(rish).with_name("rish_shizuku.dex")))
        candidates.extend(
            (
                str(Path.home() / "rish_shizuku.dex"),
                str(Path(os.getenv("PREFIX", "")) / "bin" / "rish_shizuku.dex")
                if os.getenv("PREFIX")
                else "",
            )
        )
        for candidate in candidates:
            if candidate and os.path.isfile(candidate):
                return candidate
        return None

    @staticmethod
    def _dex_writability_misdetected(dex: str, environment: str) -> bool:
        """PRoot maps the process to uid 0, so `[ -w dex ]` lies.

        The official rish launcher then tries `chmod 400` on an already
        read-only DEX and aborts in PRoot before contacting Shizuku. Detect
        that exact false positive without changing file permissions.
        """

        if environment != "UBUNTU_PROOT":
            return False
        try:
            mode = stat.S_IMODE(os.stat(dex).st_mode)
        except OSError:
            return False
        return bool(os.access(dex, os.W_OK)) and not bool(mode & 0o222)

    def _run(self, command: str, *, timeout: float = 12.0) -> RishResult:
        rish = self.rish_path()
        if rish is None:
            raise FileNotFoundError("rish is not installed")
        environment = TermuxAPIAdapter.environment_classification()
        dex = self._dex_path()
        if (
            environment == "UBUNTU_PROOT"
            and dex
            and self._dex_writability_misdetected(dex, environment)
            and os.path.isfile(APP_PROCESS)
        ):
            # Same fixed Shizuku shell loader, invoked without the launcher's
            # PRoot-incompatible writability check. Only the adapter's fixed,
            # allowlisted commands ever reach this call.
            argv = [
                APP_PROCESS,
                f"-Djava.class.path={dex}",
                "/system/bin",
                "--nice-name=rish",
                SHIZUKU_SHELL_LOADER,
                "-c",
                command,
            ]
        else:
            argv = [rish, "-c", command]
        completed = subprocess.run(
            argv,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=self._environment(),
        )
        return RishResult(
            returncode=completed.returncode,
            stdout=completed.stdout.strip(),
            stderr=completed.stderr.strip(),
        )

    def probe(self) -> ProbeResult:
        rish = self.rish_path()
        if rish is None:
            return ProbeResult(
                "NOT_INSTALLED",
                "UNKNOWN",
                "rish is missing; copy the official rish + rish_shizuku.dex from Shizuku",
                False,
            )
        try:
            result = self._run("id", timeout=12.0)
            combined = f"{result.stdout}\n{result.stderr}".strip()
            if result.returncode == 0 and not combined:
                # Shizuku's user-service startup occasionally loses the first
                # command's output; retry once before reporting a false negative.
                time.sleep(0.35)
                result = self._run("id", timeout=12.0)
                combined = f"{result.stdout}\n{result.stderr}".strip()
        except subprocess.TimeoutExpired:
            return ProbeResult(
                "BLOCKED_BY_SYSTEM",
                "UNKNOWN",
                "پل شیزوکو در ۱۲ ثانیه پاسخ نداد؛ سرور شیزوکو خاموش است یا باتری آن محدود شده است.",
                False,
                {
                    "remediation": "shizuku_server_or_battery",
                    "remediation_command": (
                        "اپلیکیشن Shizuku → بی‌باتری و بدون محدودیت بهینه‌سازی؛ "
                        "سپس سرور شیزوکو را روشن کرده و تلاش دوباره کنید."
                    ),
                    "packages": [TERMUX_PACKAGE, "moe.shizuku.privileged.api"],
                },
            )
        except OSError as error:
            return ProbeResult(
                "DISCONNECTED",
                "UNKNOWN",
                f"rish could not start ({error.__class__.__name__})",
                False,
            )
        if result.returncode == 0 and "uid=2000" in combined:
            match = re.search(r"uid=(\d+)\(([^)]+)\)", combined)
            uid = match.group(0) if match else "uid=2000(shell)"
            return ProbeResult(
                "AVAILABLE",
                "GRANTED",
                None,
                True,
                {
                    "bridge": "rish",
                    "rish": rish,
                    "uid": uid,
                    "environment": TermuxAPIAdapter.environment_classification(),
                    "detail": "Android shell bridge is authorized via Shizuku",
                },
            )
        if "RISH_APPLICATION_ID" in combined:
            return ProbeResult(
                "NOT_CONFIGURED",
                "UNKNOWN",
                "Set RISH_APPLICATION_ID=com.termux or copy rish into $PREFIX/bin",
                False,
            )
        reason = (result.stderr or result.stdout or "Shizuku is not running").splitlines()[0]
        lowered = reason.lower()
        if "permission denial" in lowered or "has not requested" in lowered or (
            "not authorized" in lowered
        ):
            return ProbeResult(
                "NOT_CONFIGURED",
                "UNKNOWN",
                "ریشهٔ دسترسی shell به Termux به شیزوکو مربوط نیست؛ در اپلیکیشن "
                "Shizuku درخواست لازم را تأیید کنید.",
                False,
                {
                    "remediation": "shizuku_authorization",
                    "packages": [TERMUX_PACKAGE, "moe.shizuku.privileged.api"],
                    "raw": reason[:240],
                },
            )
        if "not running" in lowered or "not started" in lowered:
            # The most common and most actionable case: Shizuku is installed but
            # its server is off, so `rish` answers "Server is not running". The
            # owner cannot fix that from the dashboard; name the exact step.
            return ProbeResult(
                "DISCONNECTED",
                "UNKNOWN",
                "سرور شیزوکو در حال اجرا نیست؛ اپ Shizuku را یک‌بار باز کنید و "
                "«Start» را بزنید، سپس دوباره آزمایش کنید.",
                False,
                {
                    "remediation": "shizuku_server",
                    "raw": reason[:240],
                    "packages": ["moe.shizuku.privileged.api"],
                    "steps": [
                        "اپ Shizuku را باز کنید",
                        "دکمهٔ Start را بزنید",
                        "در XGPT دوباره «آزمایش قابلیت‌ها» را اجرا کنید",
                    ],
                },
            )
        if "battery optimization" in lowered or "request timeout" in lowered:
            return ProbeResult(
                "BLOCKED_BY_SYSTEM",
                "UNKNOWN",
                "شیزوکو نصب است اما سرور آن در حال اجرا نیست؛ اپ شیزوکو را باز کنید و Start را بزنید و محدودیت باتری را بردارید.",
                False,
                {
                    "remediation": "shizuku_server_or_battery",
                    "remediation_command": (
                        "اپلیکیشن Shizuku → Exempt from battery optimization; "
                        "سپس سرور شیزوکو را روشن کرده و تلاش دوباره کنید."
                    ),
                    "packages": [TERMUX_PACKAGE, "moe.shizuku.privileged.api"],
                    "command": (
                        "adb shell dumpsys deviceidle whitelist "
                        "+com.termux +moe.shizuku.privileged.api"
                    ),
                    "raw": reason[:240],
                },
            )
        return ProbeResult("DISCONNECTED", "UNKNOWN", reason[:240], False)

    def _shizuku_installed(self) -> bool:
        """Read-only check of the Shizuku app package via the host `pm` tool."""

        pm = shutil.which("pm")
        if not pm:
            return False
        try:
            completed = subprocess.run(
                [pm, "path", SHIZUKU_PACKAGE],
                check=False,
                capture_output=True,
                text=True,
                timeout=6.0,
                env=self._environment(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return completed.returncode == 0 and "package:" in completed.stdout

    def diagnose_bridge(self, *, probe_result: ProbeResult | None = None) -> BridgeDiagnosis:
        """Return separate, evidence-backed capability facts for the bridge.

        A supplied ``probe_result`` lets callers reuse an existing connection
        test instead of running another privileged command. The host-side
        bridge is intentionally reported as unavailable: no uncontrolled shell
        service is created, and mutations remain exclusive to typed actions
        behind ExecutionGateway with operation-bound approval.
        """

        result = probe_result if probe_result is not None else self.probe()
        environment = TermuxAPIAdapter.environment_classification()
        detail = result.detail or {}
        observed_environment = detail.get("environment")
        # A PASS observed in native Termux is never silently re-labelled as a
        # PRoot PASS (or vice versa). Re-test in the environment being reported.
        same_environment = not observed_environment or observed_environment == environment
        rish = self.rish_path()
        dex = self._dex_path()
        uid = detail.get("uid") if result.successful and same_environment else None
        if not isinstance(uid, str) or not uid.startswith("uid="):
            uid = None
        connected = bool(result.successful and same_environment and uid == "uid=2000(shell)")
        installed = self._shizuku_installed()
        return BridgeDiagnosis(
            environment=environment,
            shizuku_installed=installed,
            rish_executable_found=rish is not None,
            dex_accessible=dex is not None,
            dex_writability_misdetected=bool(
                dex and self._dex_writability_misdetected(dex, environment)
            ),
            rish_session_connected=connected,
            android_shell_identity_verified=connected,
            shizuku_service_running=connected,
            native_termux_bridge_available=environment == "NATIVE_TERMUX" and connected,
            proot_bridge_available=environment == "UBUNTU_PROOT" and connected,
            host_side_bridge_available=False,
            device_read_capabilities=connected,
            device_mutation_capabilities=False,
            uid=uid,
        )

    # ------------------------------------------------------------------
    # Read-only telemetry through the privileged shell.
    #
    # Android 11+ denies the Termux:API result socket when the CLI and the
    # Android app run under different SELinux app domains (Termux is
    # `untrusted_app_25`, Termux:API targets SDK 28 → `untrusted_app_27`
    # with extra categories). The UID is shared, but the cross-domain
    # `connectto` check fails, so the app answers and then cannot return the
    # result. These fixed `dumpsys`/`cmd` probes keep read-only telemetry
    # available through the Shizuku shell instead (uid 2000).
    # ------------------------------------------------------------------

    READ_ONLY_COMMANDS: dict[str, str] = {
        "termux_api.battery.read": "dumpsys battery",
        "termux_api.wifi.read": "cmd wifi status",
        "termux_api.audio.read": "cmd media_session volume --get --stream 3",
        "termux_api.telephony.read": "dumpsys telephony.registry",
    }

    _BATTERY_STATUS = {
        1: "UNKNOWN",
        2: "CHARGING",
        3: "DISCHARGING",
        4: "NOT_CHARGING",
        5: "FULL",
    }
    _BATTERY_HEALTH = {
        1: "UNKNOWN",
        2: "GOOD",
        3: "OVERHEAT",
        4: "DEAD",
        5: "OVER_VOLTAGE",
        6: "UNSPECIFIED_FAILURE",
        7: "COLD",
    }

    def probe_readonly(self, capability_id: str) -> ProbeResult | None:
        """Return sanitized read-only telemetry via Shizuku, or None if unsupported.

        Only fixed diagnostic commands from `READ_ONLY_COMMANDS` are executed;
        parsers reduce the output to small, non-identifying fields (network
        operator, registration state, signal level, volume). Raw output is
        never returned, logged, or stored.
        """

        command = self.READ_ONLY_COMMANDS.get(capability_id)
        if command is None:
            return None
        text, error = self._run_readonly(command)
        if error is not None:
            return error
        parser = {
            "termux_api.battery.read": self._parse_battery,
            "termux_api.wifi.read": self._parse_wifi,
            "termux_api.audio.read": self._parse_volume,
            "termux_api.telephony.read": self._parse_telephony,
        }[capability_id]
        return parser(text or "")

    def _run_readonly(self, command: str) -> tuple[str | None, ProbeResult | None]:
        if self.rish_path() is None:
            return None, ProbeResult(
                "NOT_INSTALLED",
                "UNKNOWN",
                "rish is missing; copy rish + rish_shizuku.dex from Shizuku",
                False,
            )
        try:
            result = self._run(command, timeout=20.0)
        except subprocess.TimeoutExpired:
            return None, ProbeResult(
                "BLOCKED_BY_SYSTEM",
                "UNKNOWN",
                "پل شیزوکو در ۲۰ ثانیه پاسخ نداد؛ سرور شیزوکو خاموش است یا باتری آن محدود شده است.",
                False,
                {
                    "remediation": "shizuku_server_or_battery",
                    "remediation_command": (
                        "اپلیکیشن Shizuku → Exempt from battery optimization; "
                        "سپس سرور شیزوکو را روشن کرده و تلاش دوباره کنید."
                    ),
                    "packages": [TERMUX_PACKAGE, "moe.shizuku.privileged.api"],
                },
            )
        except OSError as error:
            return None, ProbeResult(
                "DISCONNECTED",
                "UNKNOWN",
                f"rish could not start ({error.__class__.__name__})",
                False,
            )
        text = "\n".join(
            part
            for part in (
                (result.stdout or "").strip(),
                (result.stderr or "").strip(),
            )
            if part
        )
        if result.returncode == 0 and text:
            return text, None
        reason = (result.stderr or result.stdout or "Shizuku").strip().splitlines()
        first = reason[0][:200] if reason else "Shizuku did not answer"
        lowered = first.lower()
        if "permission denial" in lowered or "has not requested" in lowered or (
            "not authorized" in lowered
        ):
            return None, ProbeResult(
                "NOT_CONFIGURED",
                "UNKNOWN",
                "ریشهٔ دسترسی shell به Termux به شیزوکو مربوط نیست؛ در اپلیکیشن "
                "Shizuku درخواست لازم را تأیید کنید.",
                False,
                {"remediation": "shizuku_authorization", "packages": [TERMUX_PACKAGE, "moe.shizuku.privileged.api"]},
            )
        state = (
            "BLOCKED_BY_SYSTEM"
            if ("timeout" in lowered or "battery" in lowered)
            else "DISCONNECTED"
        )
        return None, ProbeResult(
            state,
            "UNKNOWN",
            "پل شیزوکو پاسخ نداد؛ سرور Shizuku خاموش است یا اندروید اتصال را "
            "در پس‌زمینه محدود کرده است. اپ Shizuku را باز کنید، Start را بزنید و "
            "محدودیت باتری Termux و Shizuku را بردارید.",
            False,
            {
                "remediation": "shizuku_server_or_battery",
                "remediation_command": (
                    "اپلیکیشن Shizuku → Exempt from battery optimization; "
                    "سپس سرور شیزوکو را روشن کرده و تلاش دوباره کنید."
                ),
                "packages": [TERMUX_PACKAGE, "moe.shizuku.privileged.api"],
                "raw": first[:200],
            },
        )

    @staticmethod
    def _first(pattern: str, text: str) -> str | None:
        match = re.search(pattern, text, re.MULTILINE)
        return match.group(1) if match else None

    @classmethod
    def _int(cls, pattern: str, text: str) -> int | None:
        raw = cls._first(pattern, text)
        try:
            return int(raw) if raw is not None else None
        except ValueError:
            return None

    def _parse_battery(self, text: str) -> ProbeResult:
        level = self._int(r"^\s*level:\s*(\d+)", text)
        if level is None:
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Battery output did not match the expected schema", False
            )
        scale = self._int(r"^\s*scale:\s*(\d+)", text) or 100
        percentage = max(0, min(100, round(level * 100 / scale))) if scale > 0 else level
        plugged = "UNPLUGGED"
        for key, label in (("AC", "AC"), ("USB", "USB"), ("Wireless", "WIRELESS"), ("Dock", "DOCK")):
            if re.search(rf"^\s*{key} powered:\s*true", text, re.MULTILINE):
                plugged = label
                break
        detail: dict[str, Any] = {
            "percentage": percentage,
            "status": self._BATTERY_STATUS.get(
                self._int(r"^\s*status:\s*(\d+)", text) or 0, "UNKNOWN"
            ),
            "plugged": plugged,
        }
        temperature = self._int(r"^\s*temperature:\s*(\d+)", text)
        if temperature is not None and 0 <= temperature <= 1200:
            detail["temperature_c"] = round(temperature / 10.0, 1)
        health = self._BATTERY_HEALTH.get(self._int(r"^\s*health:\s*(\d+)", text) or 0)
        if health:
            detail["health"] = health
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def _parse_wifi(self, text: str) -> ProbeResult:
        if re.search(r"Wifi is (disabled|off)", text, re.IGNORECASE):
            return ProbeResult(
                "AVAILABLE",
                "GRANTED",
                None,
                True,
                {
                    "enabled": False,
                    "supplicant_state": "DISABLED",
                    "ssid": None,
                    "ip": None,
                    "link_speed_mbps": None,
                    "rssi_dbm": None,
                },
            )
        if not re.search(r"Wifi is enabled", text, re.IGNORECASE):
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Wi-Fi output did not match the expected schema", False
            )
        ssid = (self._first(r"\bSSID:\s*([^,\n]+)", text) or "").strip()
        if not ssid or ssid.startswith("0x") or ssid == "<unknown ssid>":
            ssid = ""
        ip = self._first(r"IP address:\s*/?([0-9a-fA-F:.]+)", text)
        detail: dict[str, Any] = {
            "enabled": True,
            "supplicant_state": (
                self._first(r"Supplicant state:\s*([A-Z_]+)", text) or "UNKNOWN"
            )[:32],
            "ssid": ssid[:64] or None,
            "ip": ip[:45] if ip else None,
            "link_speed_mbps": self._int(r"Link speed:\s*(\d+)", text),
            "rssi_dbm": self._int(r"RSSI:\s*(-?\d+)", text),
        }
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def _parse_volume(self, text: str) -> ProbeResult:
        match = re.search(r"volume is (\d+) in range \[(\d+)\.\.(\d+)\]", text)
        if not match:
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Volume output did not match the expected schema", False
            )
        volume, minimum, maximum = (int(match.group(index)) for index in (1, 2, 3))
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "streams": [
                    {"stream": "STREAM_MUSIC", "volume": volume, "max_volume": maximum}
                ],
                "min_volume": minimum,
            },
        )

    def _parse_telephony(self, text: str) -> ProbeResult:
        operator = self._first(r"mOperatorAlphaLong=([^,}]*)", text)
        voice = self._first(r"mVoiceRegState=\d+\(([A-Z_]+)\)", text)
        data = self._first(r"mDataRegState=\d+\(([A-Z_]+)\)", text)
        if voice is None and operator is None:
            return ProbeResult(
                "DEGRADED", "UNKNOWN", "Telephony output did not match the expected schema", False
            )
        roaming = self._first(r"roamingType=([A-Z_]+)", text)
        detail: dict[str, Any] = {
            "phone_type": "cellular",
            "network_operator_name": operator.strip()[:64]
            if operator and operator.strip()
            else None,
            "network_type": (
                self._first(r"getRilDataRadioTechnology=\d+\(([A-Z0-9_]+)\)", text)
                or "unknown"
            )[:32],
            "sim_state": "READY" if voice else "unknown",
            "voice_registration": (voice or "unknown")[:32],
            "data_registration": (data or "unknown")[:32],
            "roaming": bool(roaming and roaming.upper() == "ROAMING"),
        }
        rsrp = self._int(r"rsrp=(-?\d+)", text)
        if rsrp is not None:
            detail["signal_rsrp_dbm"] = rsrp
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def probe_doze_whitelist(self) -> ProbeResult:
        """Read Android's Doze allowlist and report the packages XGPT relies on.

        The command is fixed and read-only. When a package is missing the
        capability is `PERMISSION_REQUIRED` (not a fake success); the typed
        `shizuku.doze.whitelist` action is the only path that may mutate it,
        and only through ExecutionGateway with a one-time approval.
        """

        text, error = self._run_readonly("cmd deviceidle whitelist")
        if error is not None:
            return error
        allowed: set[str] = set()
        for line in (text or "").splitlines():
            for part in line.strip().split(","):
                if part in DOZE_PACKAGES:
                    allowed.add(part)
        missing = [package for package in DOZE_PACKAGES if package not in allowed]
        detail: dict[str, Any] = {
            "packages": {package: package in allowed for package in DOZE_PACKAGES},
            "missing": missing,
            "bridge": "rish",
        }
        if missing:
            return ProbeResult(
                "PERMISSION_REQUIRED",
                "PERMISSION_REQUIRED",
                "این بسته‌ها هنوز از بهینه‌سازی باتری (Doze) معاف نیستند: "
                + "، ".join(missing)
                + ". دکمهٔ «رفع خودکار» آن‌ها را به فهرست معاف اضافه می‌کند.",
                False,
                detail,
            )
        return ProbeResult("AVAILABLE", "GRANTED", None, True, detail)

    def probe_device_info(self) -> ProbeResult:
        """Read a small, non-identifying device summary through the shell bridge."""

        text, error = self._run_readonly("getprop")
        if error is not None:
            return error

        def prop(name: str) -> str | None:
            value = self._first(
                rf"^\[{re.escape(name)}\]: \[([^\]]*)\]", text or ""
            )
            return value.strip() if value and value.strip() else None

        manufacturer = prop("ro.product.manufacturer")
        model = prop("ro.product.model")
        release = prop("ro.build.version.release")
        sdk = prop("ro.build.version.sdk")
        if not all((manufacturer, model, release, sdk)):
            return ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                "Device info output did not match the expected schema",
                False,
            )
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "manufacturer": manufacturer[:64],
                "model": model[:64],
                "android_version": release[:16],
                "sdk": sdk[:8],
                "bridge": "rish",
            },
        )

    def probe_screen_state(self) -> ProbeResult:
        """Read wakefulness/interactive state from a fixed `dumpsys power` call."""

        text, error = self._run_readonly("dumpsys power")
        if error is not None:
            return error
        wakefulness = self._first(r"mWakefulness=([A-Za-z]+)", text or "")
        if wakefulness is None:
            return ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                "Power output did not match the expected schema",
                False,
            )
        interactive_raw = self._first(
            r"mHalInteractiveModeEnabled=(true|false)", text or ""
        )
        interactive = None if interactive_raw is None else interactive_raw == "true"
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "wakefulness": wakefulness[:24],
                "interactive": interactive,
                "screen_on": wakefulness.lower() == "awake",
                "bridge": "rish",
            },
        )

    def probe_battery(self) -> ProbeResult:
        """Read battery level/temperature/status through the shell bridge."""

        text, error = self._run_readonly("dumpsys battery")
        if error is not None:
            return error
        level = self._first(r"level:\s*(\d+)", text or "")
        scale = self._first(r"scale:\s*(\d+)", text or "")
        status_raw = self._first(r"status:\s*(\d+)", text or "")
        temperature = self._first(r"temperature:\s*(\d+)", text or "")
        if level is None:
            return ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                "Battery output did not match the expected schema",
                False,
            )
        status_map = {
            "1": "UNKNOWN",
            "2": "CHARGING",
            "3": "DISCHARGING",
            "4": "NOT_CHARGING",
            "5": "FULL",
        }
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "level": int(level),
                "scale": int(scale) if scale else 100,
                "status": status_map.get(status_raw or "", "UNKNOWN"),
                "temperature_c": (int(temperature) / 10.0) if temperature else None,
                "bridge": "rish",
            },
        )

    def probe_storage(self) -> ProbeResult:
        """Read free/total storage of the shared data partition through rish."""

        text, error = self._run_readonly("df -k /data")
        if error is not None:
            return error
        lines = [line for line in (text or "").splitlines() if line.strip()]
        # Expected: header + data row; pick the last numeric row.
        row = None
        for candidate in reversed(lines):
            parts = candidate.split()
            if len(parts) >= 4 and parts[1].isdigit():
                row = parts
                break
        if row is None:
            return ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                "Storage output did not match the expected schema",
                False,
            )
        try:
            total_kb = int(row[1])
            used_kb = int(row[2])
            free_kb = int(row[3])
        except (ValueError, IndexError):
            return ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                "Storage output did not match the expected schema",
                False,
            )
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "total_mb": round(total_kb / 1024, 1),
                "used_mb": round(used_kb / 1024, 1),
                "free_mb": round(free_kb / 1024, 1),
                "bridge": "rish",
            },
        )

    def probe_network(self) -> ProbeResult:
        """Read connectivity state through dumpsys connectivity (no private data)."""

        text, error = self._run_readonly("dumpsys connectivity")
        if error is not None:
            return error
        active = self._first(r"Active default network: (\d+)", text or "")
        validated = self._first(r"Validated:\s*(true|false)", text or "")
        if active is None and validated is None:
            # Never report AVAILABLE from an output that proved nothing: every
            # sibling parser degrades on a schema mismatch, and so must this.
            return ProbeResult(
                "DEGRADED",
                "UNKNOWN",
                "Connectivity output did not match the expected schema",
                False,
                {"bridge": "rish"},
            )
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "active_default_network": active,
                "validated": (validated == "true") if validated is not None else None,
                "bridge": "rish",
            },
        )

    def whitelist_packages(self) -> dict[str, Any]:
        """Idempotently exempt Termux + Termux:API + Shizuku + the XGPT app from Doze.

        This is the automatic self-heal that unblocks the Termux:API and Shizuku
        capabilities once the privileged bridge is reachable. It only runs fixed
        `cmd deviceidle whitelist` commands; no arbitrary shell is exposed.
        """

        results: dict[str, Any] = {}
        for package in DOZE_PACKAGES:
            try:
                result = self._run(f"cmd deviceidle whitelist +{package}", timeout=15.0)
                results[package] = result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                results[package] = False
        outcome: dict[str, Any] = {
            "ok": all(results.values()),
            "action": "deviceidle-whitelist",
            "packages": results,
        }
        if not outcome["ok"]:
            return outcome
        # Exit code 0 is not proof the allowlist changed: re-read it and fail
        # honestly when the packages are still missing (or unreadable).
        probe = self.probe_doze_whitelist()
        detail = probe.detail if isinstance(probe.detail, dict) else {}
        missing = [item for item in detail.get("missing", []) if isinstance(item, str)]
        if detail and not missing:
            outcome["verified"] = True
            return outcome
        outcome["ok"] = False
        outcome["verified"] = False
        outcome["missing_after"] = missing
        outcome["reason"] = (
            "دستور اجرا شد اما فهرست Doze پس از بررسی دوباره همچنان ناقص است"
            if missing
            else "دستور اجرا شد اما تأیید دوبارهٔ فهرست Doze ممکن نشد"
        )
        return outcome

    def open_url(self, url: str) -> bool:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Only absolute http(s) URLs can be opened")
        if any(character in url for character in "\r\n\x00"):
            raise ValueError("URL contains control characters")
        command = f"am start -a android.intent.action.VIEW -d {shlex.quote(url)}"
        try:
            result = self._run(command, timeout=15.0)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0

    def bring_termux_to_front(self) -> bool:
        """Start the Termux launcher activity as the shell user (best effort)."""
        try:
            result = self._run(
                f"monkey -p {TERMUX_PACKAGE} -c android.intent.category.LAUNCHER 1",
                timeout=15.0,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0
