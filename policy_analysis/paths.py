"""Пути к ресурсам рабочей копии проекта."""

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GIGACHAT_CA_PATH = PROJECT_ROOT / "certs" / "russian_trusted_root_ca.pem"
