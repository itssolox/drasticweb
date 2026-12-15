"""Select a service before loading the shared store modules."""

import os

role = "combined"
_bot_settings = {}


def railway(config):
    global role, _bot_settings
    role = "railway"
    _bot_settings = {key: str(value) for key, value in vars(config).items() if key.isupper()}
    for key in (
        "TELEGRAM_API_ID",
        "TELEGRAM_API_HASH",
        "TELEGRAM_BOT_TOKEN",
        "D1_WORKER_URL",
        "D1_WORKER_TOKEN",
        "SUPPLIER_ENCRYPTION_KEY",
    ):
        if not _bot_settings.get(key, "").strip():
            raise SystemExit(f"Missing {key} in railway_config.py")


def setting(name, default=""):
    if role == "railway":
        return _bot_settings.get(name, default)
    return os.getenv(name, default)


class WebOnlyHandlers:
    """Allow the shared bot module to load without a Telegram client or session."""

    def on(self, event):
        return lambda handler: handler
