"""Пути к ресурсам рабочей копии проекта."""

import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
IN_CHECKOUT = (PROJECT_ROOT / "pyproject.toml").is_file() and (PROJECT_ROOT / "web").is_dir()
RESOURCE_ROOT = PROJECT_ROOT if IN_CHECKOUT else Path(sys.prefix) / "share" / "chistuliti-insurance"
STATE_ROOT = PROJECT_ROOT if IN_CHECKOUT else Path.home() / ".chistuliti-insurance"
GIGACHAT_CA_PATH = RESOURCE_ROOT / "certs" / "russian_trusted_root_ca.pem"
