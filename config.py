"""Конфигурация бота."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Config:
    bot_token: str
    access_key: str
    admin_chat_id: int | None
    yadisk_public_url: str
    poll_interval_seconds: int
    timezone: ZoneInfo
    data_dir: Path
    cache_dir: Path
    db_path: Path
    welcome_image_path: Path
    auth_prompt_image_path: Path


def load_config() -> Config:
    data_dir = BASE_DIR / "data"
    cache_dir = data_dir / "cache"
    data_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    tz_name = os.getenv("TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"
    poll_interval = int(os.getenv("POLL_INTERVAL_SECONDS", "300"))
    admin_raw = os.getenv("ADMIN_CHAT_ID", "").strip()
    admin_chat_id = int(admin_raw) if admin_raw.isdigit() else None

    return Config(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        access_key=os.getenv("ACCESS_KEY", "55solanamatveycryptoinject1488").strip(),
        admin_chat_id=admin_chat_id,
        yadisk_public_url=os.getenv(
            "YADISK_PUBLIC_URL", "https://disk.yandex.ru/d/FGGVoohwo53WCg"
        ).strip(),
        poll_interval_seconds=max(30, poll_interval),
        timezone=ZoneInfo(tz_name),
        data_dir=data_dir,
        cache_dir=cache_dir,
        db_path=data_dir / "bot.db",
        welcome_image_path=BASE_DIR / "assets" / "welcome.jpg",
        auth_prompt_image_path=BASE_DIR / "assets" / "auth_prompt.jpg",
    )
