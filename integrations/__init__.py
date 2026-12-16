"""Optional integrations that run outside the tool registry."""

from integrations.telegram_bot import TelegramAPI, TelegramBot  # noqa: F401

__all__ = ["TelegramAPI", "TelegramBot"]
