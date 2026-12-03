"""Every redaction/rejection layer must catch the same credentials.

Regression for the integration audit: `security.redact_secrets` covered
`gsk_`/`AIza` keys while `knowledge._redact` and
`memory.classify_sensitivity` did not, so a Groq or Google key could be
stored in memory or served by the brain graph while logs redacted it.
"""

from __future__ import annotations

import pytest

from xgpt_os.core.knowledge import _redact
from xgpt_os.core.memory import MemoryManager
from xgpt_os.security import redact_secrets

FIXTURES = [
    "groq = gsk_Abc123Def456Ghi789Jkl012Mno345",
    "google = AIzaSyA-BCDeFGhiJKlmnoPQRstUVwxyz12345678",
    "token: ghp_abcdefghij1234567890abcdefghij1234",
    "api_key: sk-abcdefghijklmnop",
    "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBg\n-----END PRIVATE KEY-----",
    # Provider keys whose hyphens defeated the old memory-only regex.
    "anthropic = sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789",
    "openai = sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789",
    "slack = xoxb-1234567890-abcdefghijkl",
    "github = github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz",
    "stripe = sk_live_AbCdEfGhIjKlMnOpQrStUvWxYz",
    "aws = AKIAIOSFODNN7EXAMPLE",
    "aws_secret_access_key = AbCdEfGhIjKlMnOpQrStUvWxYz0123456789ABCD",
    "jwt = eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789",
]


@pytest.mark.parametrize("fixture", FIXTURES)
def test_security_knowledge_and_memory_agree_on_secrets(fixture: str) -> None:
    # The exact replacement marker differs per layer ([REDACTED] vs
    # [REDACTED PRIVATE KEY]); the invariant is that the raw secret is gone.
    redacted = redact_secrets(fixture)
    assert fixture not in redacted and "REDACTED" in redacted
    redacted_knowledge = _redact(fixture)
    assert fixture not in redacted_knowledge and "REDACTED" in redacted_knowledge
    assert MemoryManager.classify_sensitivity(fixture) == "secret"
