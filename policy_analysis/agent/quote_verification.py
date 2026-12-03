"""Проверка точного совпадения цитаты с текстом страницы."""


def verify_quote(policy, quote, source):
    """Проверить документ, уникальную страницу и дословное присутствие цитаты."""
    if not isinstance(policy, dict) or not isinstance(source, dict):
        return False
    document_id = policy.get("document_id")
    if not isinstance(document_id, str) or not document_id.strip() or source.get("document_id") != document_id:
        return False
    if not isinstance(quote, str) or not quote.strip():
        return False
    page_number = source.get("page_number")
    pages = policy.get("pages")
    if type(page_number) is not int or page_number < 1 or not isinstance(pages, list):
        return False
    matching = [page for page in pages if isinstance(page, dict) and type(page.get("page_number")) is int and page["page_number"] == page_number]
    return len(matching) == 1 and isinstance(matching[0].get("text"), str) and quote in matching[0]["text"]
