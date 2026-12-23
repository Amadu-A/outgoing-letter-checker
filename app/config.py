# app/config.py
"""Настройки запуска. Секреты проверяются перед сборкой приложения."""

from typing import Literal

from pydantic import PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Совмещает открытый каталог, приватные значения и окружение процесса."""

    model_config = SettingsConfigDict(
        env_file=(".env.example", ".env"), extra="ignore", env_file_encoding="utf-8"
    )
    mode: Literal["local", "server"]
    postgres_host: str
    postgres_db: str
    postgres_user: str
    postgres_port: PositiveInt
    postgres_password: SecretStr
    onec_api_key: SecretStr
    csrf_secret: SecretStr
    rabbitmq_host: str
    rabbitmq_port: PositiveInt
    rabbitmq_user: str
    rabbitmq_vhost: str
    rabbitmq_password: SecretStr
    rabbitmq_queue: str
    shared_vlm_base_url: str
    shared_vlm_model: str
    vlm_timeout: PositiveInt
    vlm_chars: PositiveInt
    vlm_tokens: PositiveInt
    max_files: PositiveInt
    max_file_mb: PositiveInt
    max_batch_mb: PositiveInt
    max_pages: PositiveInt
    max_unpack_mb: PositiveInt
    max_pixels: PositiveInt
    convert_timeout: PositiveInt
    ocr_timeout: PositiveInt
    job_timeout: PositiveInt
    job_lease: PositiveInt
    job_attempts: PositiveInt
    file_ttl_hours: PositiveInt

    def validate_secrets(self) -> None:
        """Не позволяет стартовать с пустым ключом, заглушкой или администратором брокера."""
        keys = [self.postgres_password, self.onec_api_key, self.csrf_secret]
        if self.mode == "server":
            if (
                self.rabbitmq_user != "outgoing-letter-checker"
                or self.rabbitmq_vhost != self.rabbitmq_user
            ):
                raise ValueError("Разрешён только проектный пользователь на собственном vhost")
            keys.append(self.rabbitmq_password)
        for key in keys:
            value = key.get_secret_value()
            if (
                len(value) < 32
                or len(set(value)) < 10
                or any(
                    word in value.lower() for word in ("changeme", "password", "example", "placeholder")
                )
            ):
                raise ValueError("Не задан безопасный секрет проекта")
