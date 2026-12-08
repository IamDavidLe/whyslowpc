"""Read provider credentials from the environment or OS keychain only."""

import os


def api_key(provider: str) -> str | None:
    env_name = {"claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}.get(provider)
    if env_name and (value := os.environ.get(env_name)):
        return value
    try:
        import keyring
    except ImportError:
        return None
    try:
        return keyring.get_password("whyslowpc", provider)
    except (keyring.errors.KeyringError, RuntimeError):
        return None
