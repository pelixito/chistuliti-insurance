"""Подсказки локального поиска только для уже привязанных правил."""

from policy_analysis import rule_index
from policy_analysis.agent.index_context import current_index
from policy_analysis.models import ClauseFragment, Policy
from policy_analysis.paths import RESOURCE_ROOT
from policy_analysis.registry import load_registry


def ranked_rule_fragments(rules: Policy | None, query: str, *, limit: int = 5) -> dict[int, ClauseFragment]:
    """Вернуть исходные фрагменты PDF в порядке поиска, не доверяя тексту из индекса."""
    if rules is None or not rules.clause_fragments or not query.strip() or limit < 1:
        return {}
    try:
        registry = load_registry(RESOURCE_ROOT / "examples" / "public-rules" / "registry.json")
        editions = {key: entry.edition for key, entry in registry.items()
                    if entry.kind == "rules" and entry.sha256 == rules.document_id}
        if not editions:
            from policy_analysis.verified_index import verified_entries

            editions = {key: entry.edition for key, entry in verified_entries(require_all=False).items()
                        if entry.sha256 == rules.document_id}
        if len(set(editions.values())) != 1:
            return {}
        hits = rule_index.semantic_search(current_index(), query, registry_ids=list(editions),
                                          document_kind="rules", limit=limit)
    except (OSError, ValueError):
        # Индекс необязателен. При его отсутствии сохраняется поиск в самом PDF.
        return {}
    if not hits:
        return {}

    original = {
        (part.source.page_number, part.source.clause_number, part.text): index
        for index, part in enumerate(rules.clause_fragments)
        if part.source.document_id == rules.document_id
    }
    selected = {}
    for hit in hits:
        source = hit.get("source") if isinstance(hit, dict) else None
        if not isinstance(source, dict) or source.get("kind") != "rules":
            continue
        key = source.get("registry_id")
        if not isinstance(key, str) or key not in editions or source.get("edition") != editions[key]:
            continue
        if source.get("document_id") != rules.document_id or type(source.get("page")) is not int:
            continue
        number, text = source.get("clause_number"), hit.get("text")
        if (number is not None and not isinstance(number, str)) or not isinstance(text, str):
            continue
        index = original.get((source["page"], number, text))
        if index is not None:
            selected[index] = rules.clause_fragments[index]
            if len(selected) == limit:
                break
    return selected
