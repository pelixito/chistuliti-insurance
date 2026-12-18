"""Локальные учётные записи и персональные данные рабочих областей."""
import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager


class WorkspaceConflict(ValueError):
    pass


def validate_pdf(value):
    if not isinstance(value, dict) or value.get("type") != "application/pdf":
        raise ValueError("Ожидается вложение PDF.")
    encoded = value.get("__pdfBlob")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((25 * 1024 * 1024 + 2) // 3):
        raise ValueError("Выберите PDF до 25 МиБ.")
    data = base64.b64decode(encoded, validate=True)
    if len(data) > 25 * 1024 * 1024 or b"%PDF-" not in data[:1024]:
        raise ValueError("Ожидается PDF размером до 25 МиБ.")


class Storage:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE COLLATE NOCASE, salt BLOB NOT NULL, password BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS attachments (
                    user_id INTEGER NOT NULL, chat_id TEXT NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY(user_id, chat_id)
                );
                CREATE TABLE IF NOT EXISTS entries (user_id INTEGER NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(user_id, kind, id));
            ''')
            if "version" not in {row[1] for row in db.execute("PRAGMA table_info(entries)")}:
                db.execute("ALTER TABLE entries ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        Path(self.path).chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def login(self, login, password, register=False):
        if not isinstance(login, str) or not 3 <= len(login.strip()) <= 45 or not isinstance(password, str) or not 8 <= len(password) <= 256:
            raise ValueError('Логин должен содержать от 3 до 45 символов, пароль — от 8 до 256.')
        login = login.strip()
        with self.connect() as db:
            if register:
                salt = secrets.token_bytes(16)
                digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
                try:
                    db.execute('INSERT INTO users(login, salt, password) VALUES (?, ?, ?)', (login, salt, digest))
                except sqlite3.IntegrityError as e:
                    raise ValueError('Этот логин уже занят.') from e
            row = db.execute('SELECT id, login, salt, password FROM users WHERE login = ?', (login,)).fetchone()
            salt = row[2] if row else bytes(16)
            digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
            if not row or not hmac.compare_digest(digest, row[3]):
                raise ValueError('Неверный логин или пароль.')
            token = secrets.token_urlsafe(32)
            db.execute('DELETE FROM sessions WHERE expires < ?', (int(time.time()),))
            db.execute('INSERT INTO sessions VALUES (?, ?, ?)', (hashlib.sha256(token.encode()).hexdigest(), row[0], int(time.time()) + 30*86400))
            return token, row[1]

    def user(self, token):
        with self.connect() as db:
            return db.execute('SELECT users.id, users.login FROM sessions JOIN users ON users.id = sessions.user_id WHERE sessions.token = ? AND sessions.expires > ?', (hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()

    def logout(self, token):
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE token = ?', (hashlib.sha256(token.encode()).hexdigest(),))

    def entries(self, user_id):
        with self.connect() as db:
            rows = db.execute(
                """SELECT kind, json_object('id', id, 'name', json_extract(data, '$.name'),
                                            'category', json_extract(data, '$.category'),
                                            'fileName', json_extract(data, '$.fileName'),
                                            'autoName', json_extract(data, '$.autoName'),
                                            'icon', json_extract(data, '$.icon')), version
                   FROM entries WHERE user_id = ?""", (user_id,),
            ).fetchall()
        result = {"folders": [], "policies": []}
        for kind, data, version in rows:
            result[kind].append({**json.loads(data), "_version": version})
        return result

    def chat(self, user_id, chat_id):
        with self.connect() as db:
            row = db.execute(
                """SELECT entries.data, entries.version, attachments.data FROM entries
                   LEFT JOIN attachments ON attachments.user_id = entries.user_id AND attachments.chat_id = entries.id
                   WHERE entries.user_id = ? AND entries.kind = 'policies' AND entries.id = ?""",
                (user_id, chat_id),
            ).fetchone()
        if row is None:
            return None
        return {**json.loads(row[0]), **(json.loads(row[2]) if row[2] else {}), "_version": row[1]}

    def save(self, user_id, payload):
        kind, entry = payload.get('kind'), payload.get('entry')
        if kind not in ('folders', 'policies') or not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or len(entry['id']) > 200:
            raise ValueError('Некорректные данные чата.')
        version = payload.get("version", 0)
        remove = payload.get("remove", False)
        if type(version) is not int or not 0 <= version < 2**63 - 1 or type(remove) is not bool:
            raise ValueError("Некорректная версия записи.")
        keep_attachments = payload.get("keep_attachments", False)
        if type(keep_attachments) is not bool or (keep_attachments and (not version or kind != "policies")):
            raise ValueError("Некорректный режим сохранения вложений.")
        attachments = {}
        if not remove:
            entry = dict(entry)
            if not isinstance(entry.get("name"), str) or not 0 < len(entry["name"]) <= 255:
                raise ValueError("Укажите название длиной до 255 символов.")
            if kind == "policies":
                if not isinstance(entry.get("category"), str) or not isinstance(entry.get("messages", []), list):
                    raise ValueError("Некорректные данные чата.")
                if "file" in entry:
                    validate_pdf(entry["file"])
                rules = entry.get("rulesDocuments", {})
                if not isinstance(rules, dict) or len(rules) > 3:
                    raise ValueError("В чате можно хранить до трёх файлов правил.")
                for rule in rules.values():
                    if not isinstance(rule, dict) or not isinstance(rule.get("name"), str):
                        raise ValueError("Некорректные данные правил.")
                    validate_pdf(rule.get("file"))
                attachments = {key: entry.pop(key) for key in ("file", "rulesDocuments") if key in entry}
                if keep_attachments and attachments:
                    raise ValueError("Вложения уже сохранены.")
            data = json.dumps(entry, ensure_ascii=False)
        key = (user_id, kind, entry["id"])
        with self.connect() as db:
            if keep_attachments:
                old = db.execute("""SELECT data FROM entries
                                  WHERE user_id = ? AND kind = ? AND id = ? AND version = ?
                                  AND (json_type(data, '$.file') IS NOT NULL OR json_type(data, '$.rulesDocuments') IS NOT NULL)""",
                                 (*key, version)).fetchone()
                if old:
                    previous = json.loads(old[0])
                    attachments = {field: previous[field] for field in ("file", "rulesDocuments") if field in previous}
                    keep_attachments = False
            if remove:
                changed = db.execute("DELETE FROM entries WHERE user_id = ? AND kind = ? AND id = ? AND version = ?", (*key, version))
            elif version:
                changed = db.execute("UPDATE entries SET data = ?, version = version + 1 WHERE user_id = ? AND kind = ? AND id = ? AND version = ?", (data, *key, version))
            else:
                changed = db.execute("INSERT OR IGNORE INTO entries(user_id, kind, id, data, version) VALUES (?, ?, ?, ?, 1)", (*key, data))
            if changed.rowcount != 1:
                raise WorkspaceConflict("Запись изменилась в другой вкладке. Обновите рабочую область.")
            if kind == "policies" and not keep_attachments:
                if attachments and not remove:
                    encoded = json.dumps(attachments, ensure_ascii=False)
                    used, = db.execute(
                        "SELECT coalesce(sum(length(data)), 0) FROM attachments WHERE user_id = ? AND chat_id != ?",
                        (user_id, entry["id"]),
                    ).fetchone()
                    if used + len(encoded) > 512 * 1024 * 1024:
                        raise ValueError("Достигнут лимит хранения PDF для аккаунта.")
                    db.execute("INSERT OR REPLACE INTO attachments VALUES (?, ?, ?)",
                               (user_id, entry["id"], encoded))
                else:
                    db.execute("DELETE FROM attachments WHERE user_id = ? AND chat_id = ?", (user_id, entry["id"]))
        return version + 1
