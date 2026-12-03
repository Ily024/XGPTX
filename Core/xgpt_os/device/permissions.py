"""XGPT Permission Center — one-time, scope-based capability consent.

This module keeps three different kinds of authority strictly apart:

* **OS permission** — issued by Android / Termux / Shizuku. It is *probed*
  through the existing :class:`CapabilityRegistry` and is never faked, never
  stored as "granted", and never restored by this module.
* **XGPT capability grant** — the user's own yes/no answer to "may XGPT use
  this group of capabilities?". It is recorded once during onboarding, shown in
  one central place, and revocable at any time.
* **Operation approval** — the per-operation confirmation enforced by
  :class:`PolicyEngine` for MEDIUM/HIGH risk actions. A grant never downgrades
  it: consenting to a capability does not turn a write into an auto-run.

Persistence is a small JSON file inside the runtime ``data_dir`` (mode 0600) so
that no database schema change is required, state survives restarts, and a
rollback never touches the live SQLite database.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

STATE_NOT_REQUESTED = "NOT_REQUESTED"
STATE_GRANTED = "GRANTED"
STATE_DENIED = "DENIED"

ALLOWED_STATES = frozenset({STATE_NOT_REQUESTED, STATE_GRANTED, STATE_DENIED})

# Availability projection used when an OS-side revocation has to be detected.
_BAD_AVAILABILITY = frozenset({"BLOCKED", "UNAVAILABLE", "UNKNOWN"})
_DEGRADED_AVAILABILITY = frozenset({"DEGRADED"})


@dataclass(frozen=True, slots=True)
class GrantSpec:
    """A single, explainable permission scope shown in the Permission Center."""

    id: str
    group: str
    title: str
    purpose: str
    scope: tuple[str, ...]
    capability_ids: tuple[str, ...]
    action_ids: tuple[str, ...]
    requires_os_permission: str


GROUPS: tuple[dict[str, str], ...] = (
    {
        "id": "A",
        "title": "دسترسی پایهٔ Termux",
        "description": "شناسایی Termux بومی، دسترسی به مسیرهای مجاز و بررسی نصب Termux:API.",
    },
    {
        "id": "B",
        "title": "Shizuku و پل Rish",
        "description": "اتصال پل شیزوکو، بررسی UID واقعی و دسترسی‌های اعطاشده.",
    },
    {
        "id": "C",
        "title": "قابلیت‌های دستگاه",
        "description": "باتری، شبکه، صدا، کلیپ‌بورد، اعلان‌ها، سنسورها، دوربین، مکان و ذخیره‌سازی.",
    },
    {
        "id": "D",
        "title": "عملیات پیشرفته",
        "description": "پروفایل ترمینال، Doze، فرمان‌های محدود شل و عملیات حساس حافظه/پروژه.",
    },
)

GRANT_SPECS: tuple[GrantSpec, ...] = (
    GrantSpec(
        id="termux.base",
        group="A",
        title="هستهٔ Termux",
        purpose=(
            "اجازه می‌دهد XGPT محیط Termux را شناسایی کند، فضای آزاد ذخیره‌سازی را "
            "بخواند و وجود Termux:API را بررسی کند. هیچ فایلی تغییر نمی‌کند."
        ),
        scope=(
            "خواندن متغیرهای محیطی Termux (PREFIX، TERMUX_VERSION)",
            "خواندن مسیرهای داخل $PREFIX و فضای آزاد دیسک",
            "بررسی وجود باینری‌های termux-api بدون اجرای عملیات حساس",
        ),
        capability_ids=("termux.runtime", "termux.storage", "termux_api.storage.read"),
        action_ids=(),
        requires_os_permission="none",
    ),
    GrantSpec(
        id="shizuku.bridge",
        group="B",
        title="پل Shizuku / Rish",
        purpose=(
            "اجازه می‌دهد XGPT از پل Rish برای عملیات فقط‌خواندن سیستم استفاده کند و "
            "وضعیت و UID واقعی پل را بسنجد. هیچ تنظیم دستگاهی تغییر نمی‌کند."
        ),
        scope=(
            "اجرای دستورات فقط‌خواندن ثابت از طریق rish با UID اندازه‌گیری‌شده",
            "باز کردن داشبورد XGPT و آوردن Termux به پیش‌زمینه",
            "بدون هیچ دستور shell دلخواه یا سرویس bridge سمت میزبان",
        ),
        capability_ids=(
            "termux.shizuku",
            "shizuku.device.info",
            "shizuku.screen.state",
            "shizuku.battery",
            "shizuku.storage",
            "shizuku.network",
        ),
        action_ids=("shizuku.dashboard.open", "shizuku.termux.foreground"),
        requires_os_permission="shizuku",
    ),
    GrantSpec(
        id="device.readout",
        group="C",
        title="داده و بازخورد دستگاه",
        purpose=(
            "اجازه می‌دهد XGPT وضعیت باتری و شبکه را بخواند و بازخورد کوتاه (Toast، "
            "لرزش، صدا، اعلان، کلیپ‌بورد) نشان دهد. محتوای خصوصی مانند کلیپ‌بورد "
            "و مکان فقط با تأیید تک‌مصرف هر عملیات خوانده می‌شود."
        ),
        scope=(
            "خواندن باتری/شبکه/صدا/حسگرها با خروجی پاکسازی‌شده",
            "نمایش Toast، لرزش کوتاه و اعلان بومی Termux",
            "کلیپ‌بورد، مکان و دوربین همیشه پشت تأیید تک‌مصرف می‌مانند",
        ),
        capability_ids=(
            "termux_api.battery.read",
            "termux_api.wifi.read",
            "termux_api.audio.read",
            "termux_api.clipboard",
            "termux_api.feedback",
            "termux_api.telephony.read",
            "termux_api.location.read",
            "termux_api.camera.info",
            "termux_api.sensors.read",
            "termux_api.notifications.read",
            "termux_api.torch.capability",
        ),
        action_ids=(
            "termux.toast",
            "termux.vibrate",
            "termux.tts.speak",
            "termux.notification",
            "termux.clipboard.set",
            "termux.clipboard.get",
        ),
        requires_os_permission="termux-api",
    ),
    GrantSpec(
        id="advanced.ops",
        group="D",
        title="عملیات پیشرفته",
        purpose=(
            "اجازه می‌دهد XGPT پروفایل ترمینال را پیش‌نمایش و اعمال کند، فرمان‌های "
            "محدود شل را طبق طبقه‌بندی سیاست اجرا کند و عملیات حساس حافظه/پروژه را "
            "اعمال کند. هر عملیات نوشتنی همچنان تأیید انسانی لازم دارد."
        ),
        scope=(
            "Doze و Wake-Lock و چراغ‌قوه فقط با تأیید تک‌مصرف",
            "شل فقط داخل workspace با دستورات RESTRICTED مسدود",
            "نوشتن فایل/حافظه و اجرای تست فقط با تأیید MEDIUM/HIGH",
        ),
        capability_ids=("shizuku.doze.whitelist",),
        action_ids=(
            "termux.torch",
            "termux.wake_lock",
            "shizuku.doze.whitelist",
            "terminal.profile.preview",
            "terminal.profile.apply",
            "terminal.profile.optimize",
            "terminal.profile.rollback",
            "termux.shell.exec",
            "termux.shell.classify",
            "termux.shell.history",
            "memory.save",
            "memory.update",
            "memory.delete",
            "memory.restore",
            "workspace.file.read",
            "workspace.file.list",
            "workspace.code.search",
            "workspace.git.status",
            "workspace.file.write",
            "workspace.test.run",
            "workspace.frontend.build",
            "device.info",
            "device.screen.state",
            "device.battery",
            "device.shizuku.probe",
        ),
        requires_os_permission="shizuku",
    ),
)

ACTION_TO_GRANT: dict[str, GrantSpec] = {
    action_id: spec for spec in GRANT_SPECS for action_id in spec.action_ids
}
CAPABILITY_TO_GRANT: dict[str, GrantSpec] = {
    capability_id: spec for spec in GRANT_SPECS for capability_id in spec.capability_ids
}


# Actions that manage consent or remove a secret are always available to the
# owner, even when the capability group that contains them was revoked.
SELF_MANAGED_ACTIONS = frozenset(
    {
        # Consent itself.
        "permission.grant",
        "permission.deny",
        "permission.revoke",
        "permission.onboarding.complete",
        # Provider configuration and stored keys.
        "provider.setup",
        "provider.remove",
        "provider.credential.save",
        "provider.credential.delete",
        # The owner's own conversation/mission records (no device side effect).
        "conversation.create",
        "conversation.claim",
        "conversation.activate",
        "conversation.rename",
        "conversation.archive",
        "conversation.restore",
        "conversation.delete",
        "mission.cancel",
        "mission.delete",
    }
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class PermissionCenter:
    """Persistent, explainable consent for XGPT capability groups."""

    FILE_NAME = "permissions.json"

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / self.FILE_NAME
        self._state: dict[str, Any] = self._load()

    # ----------------------------------------------------------- persistence
    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        grants = raw.get("grants")
        if not isinstance(grants, dict):
            grants = {}
        clean: dict[str, Any] = {}
        for spec in GRANT_SPECS:
            entry = grants.get(spec.id)
            if not isinstance(entry, dict) or entry.get("state") not in ALLOWED_STATES:
                continue
            clean[spec.id] = {
                "state": entry["state"],
                "purpose_acknowledged": bool(entry.get("purpose_acknowledged")),
                "granted_at": entry.get("granted_at"),
                "revoked_at": entry.get("revoked_at"),
                "scope_snapshot": list(entry.get("scope_snapshot") or spec.scope),
            }
        return {
            "schema": 1,
            "onboarding_completed": bool(raw.get("onboarding_completed")),
            "onboarding_completed_at": raw.get("onboarding_completed_at"),
            "updated_at": raw.get("updated_at"),
            "grants": clean,
        }

    def _save(self) -> None:
        self._state["updated_at"] = _now()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        payload = json.dumps(self._state, ensure_ascii=False, indent=2)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------- mutations
    @property
    def onboarding_completed(self) -> bool:
        return bool(self._state["onboarding_completed"])

    def grant(self, grant_id: str, *, acknowledge: bool) -> dict[str, Any]:
        spec = self._spec(grant_id)
        if not acknowledge:
            raise ValueError("هدف هر مجوز باید پیش از اعطا صریحاً تأیید شود")
        previous = self._state["grants"].get(spec.id, {})
        self._state["grants"][spec.id] = {
            "state": STATE_GRANTED,
            "purpose_acknowledged": True,
            "granted_at": _now(),
            "revoked_at": None,
            "scope_snapshot": list(spec.scope),
        }
        if previous.get("state") == STATE_DENIED:
            # Re-granting after a denial is a real state change; keep the audit trail honest.
            self._state["grants"][spec.id]["revoked_at"] = previous.get("revoked_at")
        self._save()
        return self._grant_view(spec, self._state["grants"][spec.id])

    def deny(self, grant_id: str) -> dict[str, Any]:
        """Record an explicit 'not now' during onboarding or later."""

        spec = self._spec(grant_id)
        previous = self._state["grants"].get(spec.id, {})
        self._state["grants"][spec.id] = {
            "state": STATE_DENIED,
            "purpose_acknowledged": bool(previous.get("purpose_acknowledged")),
            "granted_at": previous.get("granted_at"),
            "revoked_at": _now(),
            "scope_snapshot": list(spec.scope),
        }
        self._save()
        return self._grant_view(spec, self._state["grants"][spec.id])

    def revoke(self, grant_id: str) -> dict[str, Any]:
        spec = self._spec(grant_id)
        existing = self._state["grants"].get(spec.id)
        if not existing or existing["state"] != STATE_GRANTED:
            raise ValueError("این مجوز اکنون اعطا نشده است")
        return self.deny(grant_id)

    def complete_onboarding(self) -> dict[str, Any]:
        """Mark the first-run wizard as done. It never re-requests anything."""

        if not self._state["onboarding_completed"]:
            self._state["onboarding_completed"] = True
            self._state["onboarding_completed_at"] = _now()
            self._save()
        return {
            "onboarding_completed": True,
            "onboarding_completed_at": self._state["onboarding_completed_at"],
        }

    # --------------------------------------------------------------- queries
    @staticmethod
    def _spec(grant_id: str) -> GrantSpec:
        spec = next((item for item in GRANT_SPECS if item.id == grant_id), None)
        if spec is None:
            raise KeyError(f"Unknown permission grant: {grant_id}")
        return spec

    @staticmethod
    def _grant_view(spec: GrantSpec, entry: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = entry or {}
        return {
            "id": spec.id,
            "group": spec.group,
            "title": spec.title,
            "purpose": spec.purpose,
            "scope": list(spec.scope),
            "requires_os_permission": spec.requires_os_permission,
            "capability_ids": list(spec.capability_ids),
            "action_ids": list(spec.action_ids),
            "state": entry.get("state", STATE_NOT_REQUESTED),
            "purpose_acknowledged": bool(entry.get("purpose_acknowledged")),
            "granted_at": entry.get("granted_at"),
            "revoked_at": entry.get("revoked_at"),
        }

    @staticmethod
    def _worst(availability: Iterable[str]) -> str:
        values = [str(value).upper() for value in availability]
        if not values:
            return "UNKNOWN"
        if any(value in _BAD_AVAILABILITY for value in values):
            # UNKNOWN only wins when nothing is known at all.
            if any(value in {"BLOCKED", "UNAVAILABLE"} for value in values):
                return "BLOCKED"
            return "UNKNOWN"
        if any(value in _DEGRADED_AVAILABILITY for value in values):
            return "DEGRADED"
        return "AVAILABLE"

    def status(
        self,
        availability_by_capability: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Return groups + grants merged with *probed* OS availability.

        The OS answer is never overwritten: a revoked XGPT grant is reported
        next to the real probe result, so the dashboard can say "the bridge
        works, but you have switched it off in XGPT".
        """

        availability = availability_by_capability or {}
        grants: dict[str, dict[str, Any]] = {}
        for spec in GRANT_SPECS:
            view = self._grant_view(spec, self._state["grants"].get(spec.id))
            observed = [
                str(availability.get(capability_id, "UNKNOWN"))
                for capability_id in spec.capability_ids
            ]
            os_status = self._worst(observed)
            degraded = [
                capability_id
                for capability_id in spec.capability_ids
                if str(availability.get(capability_id, "UNKNOWN")).upper() not in {"AVAILABLE"}
            ]
            state = str(view["state"])
            if state == STATE_DENIED:
                effective = "DENIED_BY_USER"
            elif state == STATE_GRANTED and os_status in {"BLOCKED", "UNAVAILABLE"}:
                # Android itself is blocking the capability (revoked or never
                # granted on the OS side — XGPT cannot tell which, and does
                # not pretend it can).
                effective = "OS_REVOKED"
            elif state == STATE_GRANTED and os_status == "UNKNOWN":
                # Never probed / bridge not configured yet: nothing was
                # revoked, so claiming OS_REVOKED here would be a lie.
                effective = "OS_UNVERIFIED"
            elif state == STATE_GRANTED and os_status == "DEGRADED":
                effective = "GRANTED_DEGRADED"
            elif state == STATE_GRANTED:
                effective = "GRANTED"
            else:
                effective = "NOT_REQUESTED"
            view["os_status"] = os_status
            view["degraded_capabilities"] = degraded
            view["effective"] = effective
            grants[spec.id] = view

        groups = []
        for group in GROUPS:
            groups.append(
                {
                    **group,
                    "grants": [grants[spec.id] for spec in GRANT_SPECS if spec.group == group["id"]],
                }
            )
        answered = sum(
            1 for entry in grants.values() if entry["state"] in {STATE_GRANTED, STATE_DENIED}
        )
        return {
            "onboarding_completed": bool(self._state["onboarding_completed"]),
            "onboarding_completed_at": self._state["onboarding_completed_at"],
            "updated_at": self._state.get("updated_at"),
            "groups": groups,
            "answered": answered,
            "total": len(GRANT_SPECS),
        }

    def state_for(self, grant_id: str) -> str:
        entry = self._state["grants"].get(self._spec(grant_id).id)
        return str(entry["state"]) if entry else STATE_NOT_REQUESTED

    # ------------------------------------------------------------------ gate
    def action_gate(self, action_id: str) -> str | None:
        """Return a Persian refusal reason when the user revoked the group.

        Consent, provider configuration and the owner's own conversation/mission
        records are self-managed: a revoked capability group must never lock the
        owner out of re-granting it, removing a stored key, or managing their own
        local records.
        """

        if action_id in SELF_MANAGED_ACTIONS:
            return None
        spec = ACTION_TO_GRANT.get(action_id)
        if spec is None:
            return None
        if self.state_for(spec.id) != STATE_DENIED:
            return None
        return (
            f"عملیات «{action_id}» در گروه «{spec.title}» توسط شما در مرکز مجوزها "
            "لغو شده است. برای اجرای دوباره، همان گروه را دوباره اجازه دهید."
        )

    def capability_gate(self, capability_id: str) -> str | None:
        spec = CAPABILITY_TO_GRANT.get(capability_id)
        if spec is None:
            return None
        if self.state_for(spec.id) != STATE_DENIED:
            return None
        return (
            f"دسترسی «{capability_id}» در گروه «{spec.title}» توسط شما در مرکز مجوزها "
            "لغو شده است."
        )

    def gate(self, action_id: str, params: dict[str, Any] | None = None) -> str | None:
        """ExecutionGateway-compatible signature (``params`` is intentionally ignored)."""

        return self.action_gate(action_id)

    def coverage(self, registered_action_ids: Iterable[str]) -> dict[str, Any]:
        """Which registered actions are explained (grant scope or self-managed).

        Owner-record actions are deliberately not members of a revocable
        capability group, so they are explained by ``SELF_MANAGED_ACTIONS``
        instead. Anything in neither set is an audit finding.
        """

        known = set(ACTION_TO_GRANT) | SELF_MANAGED_ACTIONS
        registered = set(registered_action_ids)
        return {
            "registered": len(registered),
            "covered": len(registered & known),
            "self_managed": len(registered & SELF_MANAGED_ACTIONS),
            "uncovered": sorted(registered - known),
            "stale": sorted(known - registered),
        }


def availability_map(described: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Project ``CapabilityRegistry.describe_all()`` rows onto availability."""

    return {
        str(item.get("capability_id")): str(item.get("availability", "UNKNOWN"))
        for item in described
    }
