import pytest

from app.privacy_gate import PrivacyGateError, redact_text, validate_external_payload


def test_redact_text_scrubs_secrets_and_pii() -> None:
    sample = (
        "Debug this request:\n"
        "GEMINI_API_KEY=AIzaSyDummyKey1234567890abcdefg\n"
        'OPENAI_KEY="sk-proj-1234567890abcdef123456"\n'
        "GITHUB_TOKEN=ghp_1234567890abcdefghijklmnop\n"
        "SLACK_TOKEN=xoxb-1234567890-abcdef\n"
        "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
        "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\n"
        "DB_PASSWORD=super_secret_pw\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEAtest\n"
        "-----END RSA PRIVATE KEY-----\n"
        "Email bill.butler@example.com or call (555) 123-4567."
    )

    result = redact_text(sample)
    redacted = result["redacted_text"]

    assert result["had_redactions"] is True
    assert "AIzaSyDummyKey" not in redacted
    assert "sk-proj-1234567890" not in redacted
    assert "ghp_1234567890" not in redacted
    assert "xoxb-1234567890" not in redacted
    assert "AKIAIOSFODNN7EXAMPLE" not in redacted
    assert "eyJhbGciOiJIUzI1Ni" not in redacted
    assert "super_secret_pw" not in redacted
    assert "MIIEowIBAAKCAQEAtest" not in redacted
    assert "bill.butler@example.com" not in redacted
    assert "123-4567" not in redacted

    assert "[REDACTED_PRIVATE_KEY]" in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "Bearer [REDACTED_TOKEN]" in redacted


def test_redact_text_preserves_clean_prompt() -> None:
    clean = "Why does FastAPI return 422 when a Pydantic field is missing?"
    result = redact_text(clean)

    assert result["had_redactions"] is False
    assert result["redactions"] == []
    assert result["redacted_text"] == clean


def test_validate_external_payload_blocks_unapproved_and_images() -> None:
    with pytest.raises(PrivacyGateError, match="explicit user approval"):
        validate_external_payload("Hello", approved=False)

    with pytest.raises(PrivacyGateError, match="cannot be empty"):
        validate_external_payload("   ", approved=True)

    with pytest.raises(PrivacyGateError, match="Image attachment blocked"):
        validate_external_payload(
            "Analyze this error",
            approved=True,
            attach_image=True,
            image_explicitly_approved=False,
        )

    # Allowed when both prompt and image are explicitly approved
    validate_external_payload(
        "Analyze this error",
        approved=True,
        attach_image=True,
        image_explicitly_approved=True,
    )
