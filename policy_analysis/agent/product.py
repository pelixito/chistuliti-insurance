"""Выбор тем для анализа и обнаружение пересекающихся признаков продуктов."""

import re
from dataclasses import replace

from policy_analysis.registry import _PRODUCTS, document_identity


_KASKO_POLICY = re.compile(r"\bполис(?:-оферта)?\s+(?:№\s*)?[«\"]?каско\b", re.I)
_BUNDLE = re.compile(
    r"\bв\s+комплект\s+вход(?:ит|ят)\s+(?:полисы?\s+)?"
    r"(?:каско|осаго|дмс)\b(?:\s*(?:,|\bи\b)\s*(?:полис\s+)?(?:каско|осаго|дмс)\b)*", re.I,
)
_OSAGO_REFERENCE = re.compile(
    r"\bфедеральн\w+\s+закон\w*[^«\"\n]{0,60}[«\"]об\s+обязательном\s+страховании\s+"
    r"гражданской\s+ответственности\s+владельцев\s+транспортных\s+средств[»\"]"
    r"|\bпри\s+отсутствии\s+полиса\s+осаго\s+у\s+виновника\b"
    r"|\bу\s+водителя\b[^.;!?]{0,65}\bвиновником\s+дтп,\s+отсутствует"
    r"(?:\s*/\s*\w+)?\s+полис\s+осаго\b",
    re.I,
)
_OSAGO_SERVICE = re.compile(
    r"\bстраховщик\s+оказывает\s+услуги\s+по\s+страхованию\s+"
    r"(?:на\s+условиях\s+и\s+)?в\s+соответствии\s+с\s+правилами\s+обязательного\s+"
    r"страхования\s+гражданской\s+ответственности\s+владельцев\s+(?:транспортных\s+средств|тс)\b",
    re.I,
)
_DMS_APPENDIX = re.compile(
    r"\bприложение\s*(?:№?\s*\d+(?:\.\d+)*)?\s+к\s+полису\s+добровольного\s+"
    r"медицинского\s+страхования\b", re.I,
)


def _products_in(text):
    return {key for key, pattern in _PRODUCTS.items() if pattern.search(text)}


def _named_products(policy):
    registered, _ = document_identity(policy)
    # Отдельная строка о другом продукте может перекрыть название в шапке.
    header = next((p.text.strip()[:1200] for p in policy.pages if p.text.strip()), "")
    return registered, registered | _products_in(header)


def _without_osago_references(page):
    # Сохраняем границы строк и шапки. Для цитат и реестра остаётся исходный PDF.
    text = _OSAGO_REFERENCE.sub(lambda match: re.sub(r"\S", "·", match[0]), page.text)
    return replace(page, text=text) if text != page.text else page


def product_scope(policy) -> tuple[str, str | None]:
    """Вернуть тему разбора и причину, по которой нельзя привязать правила."""
    registered, products = _named_products(policy)
    if products == {"kasko", "osago"} and any(_KASKO_POLICY.search(p.text) for p in policy.pages):
        # Повторно проверяем те же заголовки без ссылок на закон и полис виновника.
        pages = tuple(_without_osago_references(page) for page in policy.pages)
        _, products = _named_products(replace(policy, pages=pages))
    for page in policy.pages:
        for bundle in _BUNDLE.finditer(page.text):
            products.update(_products_in(bundle[0]))
        if _OSAGO_SERVICE.search(page.text):
            products.add("osago")
        if _DMS_APPENDIX.search(page.text):
            products.add("dms")
    if len(products) > 1:
        return "mixed", ("В тексте упомянуто несколько видов страхования. "
                         "Уточните, какой вид страхования и раздел договора нужно проверить.")
    product = next(iter(products), "unknown")
    if products != registered:
        return product, ("Не удалось однозначно связать полис с правилами. "
                         "Сверьте с договором вид страхования и запросите у страховщика полис "
                         "с явным указанием вида и редакции правил.")
    return product, None


def policy_product(policy):
    return product_scope(policy)[0]


AUDIT_QUERIES = {
    "kasko": "Исключения КАСКО, угон, ДТП, неустановленный виновник, обоюдная вина, "
             "франшиза, лимиты, срок уведомления, перечень рисков по выбранной программе страхования",
    "dms": "ДМС, медицинские услуги, программа страхования, перечень клиник, направление, "
           "предварительное согласование, лимиты посещений, исключения",
    "osago": "ОСАГО, гражданская ответственность, потерпевшие, вред имуществу, жизни и здоровью, "
             "лимиты возмещения, порядок обращения, документы, исключения",
}
GENERAL_QUERY = "Страховые риски, условия покрытия, исключения, лимиты, порядок обращения и сроки"

GUIDANCE = {
    "kasko": "Для ДТП отдельно проверь обоюдную вину и неизвестного виновника. Отличай отсутствие "
             "сведений в документах ГИБДД от отсутствия виновника на месте. Проверь износ и условия ремонта.",
    "dms": "Для ДМС сверь услугу, выбранную программу и клинику. Учитывай требования направления "
           "и согласования. Не запрашивай диагноз и персональные данные.",
    "osago": "Для ОСАГО различай участников ДТП, потерпевшего, вид вреда и объект возмещения. "
             "Не переноси покрытие ущерба одного участника на другого.",
    "mixed": "В тексте несколько видов страхования. Разделяй условия по продуктам. "
             "Если применимый раздел неясен, уточни его и не делай вывод о покрытии.",
}
