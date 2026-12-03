"""Typed, audited actions for user-owned state (invariant I1).

Every user-initiated mutation in the dashboard used to call a manager or the
database directly. Those routes were documented as an audited exception list.
This module closes that list: conversations, provider credentials, permission
toggles and mission lifecycle are now typed actions executed through
``ExecutionGateway.execute_user()`` / ``execute_user_async()``.

Properties kept by design:

- **Consent stays authoritative.** ``permission.grant``/``deny``/``revoke`` are
  typed and audited but are intentionally *not* members of a revocable grant
  group: a revoked group must never be able to lock the owner out of re-granting
  it.
- **Secrets never leak.** Credential actions receive the key as a parameter, and
  the gateway audit records only ``risk`` + ``source``. Validation errors come
  from ``credentials`` and never contain the submitted value.
- **Ownership is still enforced before the call.** Routes verify that the
  conversation/mission belongs to the session; the action receives the owner
  token hash it must write.
"""

from __future__ import annotations

from typing import Any

from xgpt_os.core.policy import ActionSpec, RiskLevel


def _bounded_text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def register_user_actions(
    gateway: Any,
    *,
    database: Any,
    settings: Any,
    permission_center: Any,
    mission_manager: Any | None = None,
) -> None:
    """Register the user-owned state actions on the canonical gateway."""

    from xgpt_os.providers import credentials

    # ----------------------------------------------------------- conversations
    def _conversation_params(params: dict[str, Any]) -> dict[str, Any]:
        return {
            "conversation_id": _bounded_text(params.get("conversation_id"), 64),
            "owner_token_hash": _bounded_text(params.get("owner_token_hash"), 128),
        }

    def _create_conversation(params: dict[str, Any]) -> dict[str, Any]:
        import uuid
        from datetime import UTC, datetime

        conversation_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        database.create_conversation(
            {
                "id": conversation_id,
                "title": "گفتگوی تازه",
                "owner_token_hash": params["owner_token_hash"],
                "created_at": now,
                "updated_at": now,
            }
        )
        database.set_session_conversation(params["owner_token_hash"], conversation_id)
        return {"conversation_id": conversation_id}

    def _claim_conversation(params: dict[str, Any]) -> dict[str, Any]:
        database.claim_conversation(
            params["owner_token_hash"], params["conversation_id"]
        )
        database.set_session_conversation(
            params["owner_token_hash"], params["conversation_id"]
        )
        return {"conversation_id": params["conversation_id"]}

    def _activate_conversation(params: dict[str, Any]) -> dict[str, Any]:
        database.set_session_conversation(
            params["owner_token_hash"], params["conversation_id"]
        )
        return {"conversation_id": params["conversation_id"]}

    def _rename_params(params: dict[str, Any]) -> dict[str, Any]:
        bounded = _conversation_params(params)
        title = _bounded_text(params.get("title"), 120)
        if not title:
            raise ValueError("Title must be 1-120 characters")
        bounded["title"] = title
        return bounded

    def _rename_conversation(params: dict[str, Any]) -> dict[str, Any]:
        database.rename_conversation(params["conversation_id"], params["title"])
        return {"conversation_id": params["conversation_id"]}

    def _archive_conversation(params: dict[str, Any]) -> dict[str, Any]:
        conversation_id = params["conversation_id"]
        database.set_conversation_archived(conversation_id, True)
        if (
            database.get_session_conversation(params["owner_token_hash"])
            == conversation_id
        ):
            database.set_session_conversation(params["owner_token_hash"], "")
        return {"conversation_id": conversation_id}

    def _restore_conversation(params: dict[str, Any]) -> dict[str, Any]:
        database.set_conversation_archived(params["conversation_id"], False)
        return {"conversation_id": params["conversation_id"]}

    def _delete_conversation(params: dict[str, Any]) -> dict[str, Any]:
        conversation_id = params["conversation_id"]
        if not database.delete_conversation(conversation_id):
            raise ValueError("Conversation not found")
        if (
            database.get_session_conversation(params["owner_token_hash"])
            == conversation_id
        ):
            database.set_session_conversation(params["owner_token_hash"], "")
        return {"conversation_id": conversation_id}

    for action_id, description, risk, validate, handler in (
        (
            "conversation.create",
            "Create an empty conversation owned by the current session",
            RiskLevel.LOW,
            _conversation_params,
            _create_conversation,
        ),
        (
            "conversation.claim",
            "Bind an existing owned conversation to the current session",
            RiskLevel.LOW,
            _conversation_params,
            _claim_conversation,
        ),
        (
            "conversation.activate",
            "Point the current session at one of its conversations",
            RiskLevel.LOW,
            _conversation_params,
            _activate_conversation,
        ),
        (
            "conversation.rename",
            "Rename an owned conversation (1-120 characters)",
            RiskLevel.LOW,
            _rename_params,
            _rename_conversation,
        ),
        (
            "conversation.archive",
            "Archive an owned conversation without deleting messages",
            RiskLevel.MEDIUM,
            _conversation_params,
            _archive_conversation,
        ),
        (
            "conversation.restore",
            "Un-archive an owned conversation",
            RiskLevel.MEDIUM,
            _conversation_params,
            _restore_conversation,
        ),
        (
            "conversation.delete",
            "Permanently delete an owned conversation after explicit confirmation",
            RiskLevel.HIGH,
            _conversation_params,
            _delete_conversation,
        ),
    ):
        gateway.register(
            ActionSpec(
                id=action_id,
                description=description,
                risk=risk,
                validate=validate,
                handler=handler,
            )
        )

    # --------------------------------------------------------------- credentials
    def _provider_config(provider_id: str) -> Any:
        config = next(
            (item for item in settings.provider_configs if item.id == provider_id),
            None,
        )
        if config is None:
            raise ValueError("Provider is not configured")
        if not config.api_key_env:
            raise ValueError("Provider has no credential variable")
        return config

    def _credential_params(params: dict[str, Any]) -> dict[str, Any]:
        return {"provider_id": _bounded_text(params.get("provider_id"), 64)}

    def _save_credential_params(params: dict[str, Any]) -> dict[str, Any]:
        bounded = _credential_params(params)
        bounded["api_key"] = params.get("api_key")
        return bounded

    def _save_credential(params: dict[str, Any]) -> dict[str, Any]:
        config = _provider_config(params["provider_id"])
        credentials.save(
            settings.data_dir,
            config.api_key_env,
            params["api_key"],
            settings.provider_configs,
        )
        return {"provider_id": config.id, "env_name": config.api_key_env}

    def _delete_credential(params: dict[str, Any]) -> dict[str, Any]:
        config = _provider_config(params["provider_id"])
        removed = credentials.remove(
            settings.data_dir, config.api_key_env, settings.provider_configs
        )
        return {
            "provider_id": config.id,
            "env_name": config.api_key_env,
            "removed": bool(removed),
        }

    gateway.register(
        ActionSpec(
            id="provider.credential.save",
            description="Store a provider API key without ever echoing it",
            risk=RiskLevel.HIGH,
            validate=_save_credential_params,
            handler=_save_credential,
        )
    )
    gateway.register(
        ActionSpec(
            id="provider.credential.delete",
            description="Remove a stored provider API key",
            risk=RiskLevel.MEDIUM,
            validate=_credential_params,
            handler=_delete_credential,
        )
    )

    # ------------------------------------------------------- provider templates
    def _template_params(params: dict[str, Any]) -> dict[str, Any]:
        return {"template_id": _bounded_text(params.get("template_id"), 64)}

    def _setup_template_params(params: dict[str, Any]) -> dict[str, Any]:
        bounded = _template_params(params)
        bounded["api_key"] = params.get("api_key")
        return bounded

    def _setup_provider(params: dict[str, Any]) -> dict[str, Any]:
        from xgpt_os.providers import templates as provider_templates
        from xgpt_os.providers import user_providers

        source = provider_templates.get_template(params["template_id"])
        if source is None:
            raise ValueError("Unknown provider template")
        config = user_providers.config_for(params["template_id"])
        if config is None:
            raise ValueError("Unknown provider template")
        credentials.save(
            settings.data_dir,
            source.env_var,
            params["api_key"],
            (*settings.provider_configs, config),
        )
        user_providers.add(settings.data_dir, params["template_id"])
        return {"template_id": source.id, "provider_id": config.id}

    def _remove_provider(params: dict[str, Any]) -> dict[str, Any]:
        from xgpt_os.providers import templates as provider_templates
        from xgpt_os.providers import user_providers

        source = provider_templates.get_template(params["template_id"])
        if source is None:
            raise ValueError("Unknown provider template")
        config = user_providers.config_for(params["template_id"])
        if config is None:
            raise ValueError("Unknown provider template")
        credentials.remove(
            settings.data_dir,
            source.env_var,
            (*settings.provider_configs, config),
        )
        user_providers.remove(settings.data_dir, params["template_id"])
        return {"template_id": source.id, "provider_id": config.id}

    gateway.register(
        ActionSpec(
            id="provider.setup",
            description="Register a curated provider template and store its key",
            risk=RiskLevel.HIGH,
            validate=_setup_template_params,
            handler=_setup_provider,
        )
    )
    gateway.register(
        ActionSpec(
            id="provider.remove",
            description="Remove a curated provider template and its stored key",
            risk=RiskLevel.MEDIUM,
            validate=_template_params,
            handler=_remove_provider,
        )
    )

    # --------------------------------------------------------------- permissions
    def _permission_params(params: dict[str, Any]) -> dict[str, Any]:
        return {
            "grant_id": _bounded_text(params.get("grant_id"), 64),
            "acknowledged": bool(params.get("acknowledged", False)),
        }

    def _grant(params: dict[str, Any]) -> dict[str, Any]:
        entry = permission_center.grant(
            params["grant_id"], acknowledge=params["acknowledged"]
        )
        return {"grant": entry}

    def _deny(params: dict[str, Any]) -> dict[str, Any]:
        return {"grant": permission_center.deny(params["grant_id"])}

    def _revoke(params: dict[str, Any]) -> dict[str, Any]:
        return {"grant": permission_center.revoke(params["grant_id"])}

    def _onboarding(params: dict[str, Any]) -> dict[str, Any]:
        permission_center.complete_onboarding()
        return {"completed": True}

    gateway.register(
        ActionSpec(
            id="permission.grant",
            description="Grant one capability group after an explicit acknowledgement",
            risk=RiskLevel.MEDIUM,
            validate=_permission_params,
            handler=_grant,
        )
    )
    gateway.register(
        ActionSpec(
            id="permission.deny",
            description="Record an explicit 'not now' for a capability group",
            risk=RiskLevel.MEDIUM,
            validate=_permission_params,
            handler=_deny,
        )
    )
    gateway.register(
        ActionSpec(
            id="permission.revoke",
            description="Revoke a previously granted capability group",
            risk=RiskLevel.MEDIUM,
            validate=_permission_params,
            handler=_revoke,
        )
    )
    gateway.register(
        ActionSpec(
            id="permission.onboarding.complete",
            description="Finish the first-run permission walkthrough",
            risk=RiskLevel.LOW,
            validate=lambda params: {},
            handler=_onboarding,
        )
    )

    # ------------------------------------------------------------------ missions
    if mission_manager is None:
        return

    def _mission_params(params: dict[str, Any]) -> dict[str, Any]:
        return {"mission_id": _bounded_text(params.get("mission_id"), 64)}

    async def _cancel_mission(params: dict[str, Any]) -> dict[str, Any]:
        cancelled = await mission_manager.cancel(params["mission_id"])
        if not cancelled:
            raise ValueError("Mission cannot be cancelled in its current state")
        return {"mission_id": params["mission_id"]}

    async def _delete_mission(params: dict[str, Any]) -> dict[str, Any]:
        deleted = await mission_manager.delete(params["mission_id"])
        if not deleted:
            raise ValueError("Mission not found")
        return {"mission_id": params["mission_id"]}

    gateway.register(
        ActionSpec(
            id="mission.cancel",
            description="Cancel one mission owned by the current session",
            risk=RiskLevel.MEDIUM,
            validate=_mission_params,
            handler=_cancel_mission,
        )
    )
    gateway.register(
        ActionSpec(
            id="mission.delete",
            description="Delete one mission owned by the current session",
            risk=RiskLevel.MEDIUM,
            validate=_mission_params,
            handler=_delete_mission,
        )
    )
