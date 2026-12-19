"""Локальный просмотр источников до первого вызова модели."""

import hmac
import json
from hashlib import sha256

from .analysis import RequestError, read_uploaded_policy
from .privacy import protected_matches, sensitive_parts


class PDFReviewRequired(RequestError):
    def __init__(self):
        super().__init__(409, "Сначала проверьте данные в PDF.")


def sources(payload):
    for role, title, document in (("policy", "Полис", payload), ("rules", "Правила", payload.get("rules_document"))):
        if document is None:
            continue
        pdf = read_uploaded_policy(document)
        for page in pdf.pages:
            yield role + ":" + pdf.document_id, f"{title} · стр. {page.page_number}", page.text


def locations(pages, manual):
    # Достаточно первого вхождения. При чтении маскируем все повторы во всех источниках.
    matches = protected_matches({value: i for i, value in enumerate(manual)})
    found = {}
    if matches:
        for page, text in enumerate(pages):
            for start, end, index in matches(text):
                found.setdefault(index, [page, start, end])
    return [found[index] for index in sorted(found)]


def review_request(payload, session, *, preview, storage, user_id, save_only=False):
    if not isinstance(payload, dict):
        raise RequestError(400, "Проверьте данные запроса.")
    if payload.get("mode") == "general":
        raise RequestError(400, "В общем чате проверка данных не используется.")
    approval = payload.pop("privacy", None)
    chat = payload.get("chat_id")
    if not preview and approval is None and (not chat or save_only):
        raise PDFReviewRequired()
    if approval is not None and not isinstance(approval, dict):
        raise RequestError(400, "Проверьте данные подтверждения.")
    if chat is not None and (not isinstance(chat, str) or not 1 <= len(chat) <= 200):
        raise RequestError(400, "Проверьте идентификатор чата.")
    editing = payload.get("edit_privacy") is True
    if (editing and (not chat or payload.get("mode") != "profile")) or (not preview and editing != save_only):
        raise RequestError(400, "Проверьте режим сохранения замен.")

    documents = list(sources(payload))
    pages = {}
    for key, _, text in documents:
        if chat:
            pages.setdefault(key, []).append(text)
    saved = storage.reviews(user_id, chat) if pages else {}
    fingerprints = {key: sha256(json.dumps(texts, ensure_ascii=False).encode()).hexdigest()
                    for key, texts in pages.items()}
    reviewed = {key: saved[key] for key, digest in fingerprints.items()
                if key in saved and saved[key]["text"] == digest}
    pending = pages.keys() - reviewed.keys()
    if not preview and approval is None:
        if not pages or pending:
            raise PDFReviewRequired()
    else:
        scope = [chat, editing, fingerprints, reviewed] if chat else payload
        body = json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()
        ticket = hmac.digest(session.encode(), b"privacy-review:" + body, "sha256").hex()
        if preview and pages and not pending and not editing:
            return {"ticket": ticket, "reused": True}

    saved_manual = list(dict.fromkeys(
        " ".join(pages[key][page][start:end].split())
        for key, review in reviewed.items() for page, start, end in review["locations"]
    ))
    manual = []
    if not preview and approval is not None:
        if approval.get("ticket") != ticket:
            raise RequestError(409, "Документ или замены изменились. Повторите проверку.")
        manual = approval.get("manual")
        if (not isinstance(manual, list) or len(manual) > 100 or
                any(not isinstance(item, str) or not item.strip() or len(item) > 1000 for item in manual)
                or sum(map(len, manual)) > 12000):
            raise RequestError(400, "Проверьте список скрытых фрагментов.")
        if pending or editing:
            updates = {key: {"text": fingerprints[key], "locations": locations(pages[key], manual)}
                       for key in (pages if editing else pending)}
            storage.save_reviews(user_id, chat, saved, updates)
        if save_only:
            return {"saved": True}

    values = {value: kind for _, _, text in documents for value, kind in sensitive_parts(text) if kind}
    if not editing:
        values.update(dict.fromkeys(saved_manual, "manual"))
    values.update(dict.fromkeys(manual, "manual"))
    matches = protected_matches(values)
    if preview:
        sections = [{"title": title, "parts": list(sensitive_parts(text, matches))}
                    for key, title, text in documents if editing or key not in reviewed]
        return {"ticket": ticket, "sections": sections, "manual": saved_manual if editing else []}
    return matches
