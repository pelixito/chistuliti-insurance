"""Временный сервер демонстрации с отдельным хранилищем и HTTPS-туннелем."""
import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path
from threading import Thread

from dotenv import dotenv_values

from .paths import STATE_ROOT
from .web import make_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=STATE_ROOT / ".env")
    args = parser.parse_args()
    root = STATE_ROOT / ".data" / "defense"
    root.mkdir(parents=True, exist_ok=True)
    tunnel = shutil.which("cloudflared") or str(root / "cloudflared")
    settings = dotenv_values(args.env, encoding="utf-8-sig")
    for option in ("GIGACHAT_SCOPE", "GIGACHAT_MODEL"):
        if settings.get(option):
            os.environ[option] = settings[option]
    url_file = root / "url.txt"
    url_file.write_text("")
    with make_server(0, database_path=root / "accounts.sqlite3") as server:
        server.public_host = "pending.invalid"
        local = f"http://127.0.0.1:{server.server_port}"
        command = [tunnel, "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", local]
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIGACHAT_")}
        worker = None
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, env=env) as process:
            try:
                for line in process.stdout:
                    match = re.search(r"https://([a-z0-9-]+[.]trycloudflare[.]com)\b", line)
                    if match:
                        server.public_host = match[1]
                        url_file.write_text(match[0] + "\n")
                        print(match[0], flush=True)
                        break
                    if "ERR" in line or "error" in line.lower():
                        print(line.strip(), flush=True)
                else:
                    raise SystemExit("Туннель не открылся.")
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                Thread(target=log_errors, args=(process.stdout,), daemon=True).start()
                enabled = None
                while process.poll() is None:
                    key = (dotenv_values(args.env, encoding="utf-8-sig").get("GIGACHAT_CREDENTIALS") or "").strip()
                    if key:
                        os.environ["GIGACHAT_CREDENTIALS"] = key
                    else:
                        os.environ.pop("GIGACHAT_CREDENTIALS", None)
                    if enabled != bool(key):
                        enabled = bool(key)
                        print("Ключ загружен" if enabled else "Ожидается ключ GigaChat", flush=True)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                process.terminate()
                url_file.write_text("")
                if worker and worker.is_alive():
                    server.shutdown()


def log_errors(stream):
    for line in stream:
        if "ERR" in line or "Registered tunnel" in line:
            print(line.strip(), flush=True)


if __name__ == "__main__":
    main()
