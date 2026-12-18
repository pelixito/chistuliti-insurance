"""Сверка явно ограниченной таблицы с пунктами одного уровня в правилах."""

import re
from dataclasses import dataclass

from policy_analysis.models import ClauseFragment, Policy
from policy_analysis.retrieval import _quote, user_statements


@dataclass(frozen=True)
class RiskDefinition:
    number: str
    title: str
    fragment: ClauseFragment


@dataclass(frozen=True)
class RiskSchedule:
    header: ClauseFragment
    selection: ClauseFragment
    end: ClauseFragment
    scope: ClauseFragment
    selected: RiskDefinition
    alternatives: tuple[RiskDefinition, ...]


def _title(text):
    text = re.sub(r"[-‑]\s*\n\s*", "", text)
    return re.sub(r"(?<=шест)\s+(?=вие\b)", "", " ".join(text.split()))


def _letters(text):
    return re.sub("[^а-яёa-z]", "", text.casefold())


_HEADING = re.compile(r'^(\d+(?:\.\d+)+)\.?\s+«([^«»]{3,160})»')
_EXTENSION = re.compile(
    r"\b(?:дополнительно\s+(?:включ|застрахован|покрыв)\w*|расширени\w*\s+покрытия|"
    r"в\s+отступление\s+от|дополнительн\w+\s+(?:риски?|опци\w*|покрыти\w*)|"
    r"включая\s+риск|застрахован\w*\s+также|все\s+риски)\b", re.I,
)


def risk_schedule(policy: Policy, rules: Policy | None) -> RiskSchedule | None:
    if rules is None:
        return None
    parts = policy.clause_fragments
    starts = [i for i, f in enumerate(parts) if re.match(r"Застрахованные\s+риски\b", f.text, re.I)]
    if len(starts) != 1 or starts[0] + 2 >= len(parts):
        return None
    header, row, end = parts[starts[0]:starts[0] + 3]
    if (header.source.page_number != end.source.page_number
            or not re.match(r"Общая\s+страховая\s+премия\b", end.text, re.I)):
        return None
    number = row.source.clause_number
    if not number or "." not in number or not re.match(r"п\.\s*" + re.escape(number) + r"\.?\s+", row.text, re.I):
        return None
    parent = number.rsplit(".", 1)[0]
    family = re.compile(r"(?<![\d.])" + re.escape(parent) + r"\.\d+\b")
    if family.findall(row.text) != [number] or any(
        _EXTENSION.search(f.text) or any(n != number for n in family.findall(f.text)) for f in parts
    ):
        return None
    definitions = {}
    scope = None
    for f in rules.clause_fragments:
        n = f.source.clause_number
        if n == parent and re.search(r"в\s+любой\s+комбинации|каждый\s+—?\s*в\s+отдельности", f.text, re.I):
            if scope is not None:
                return None
            scope = f
        if not n or n.rpartition(".")[0] != parent:
            continue
        match = _HEADING.match(f.text)
        if not match or match[1] != n:
            continue
        title = _title(match[2])
        previous = definitions.setdefault(n, RiskDefinition(n, title, f))
        if previous.title.casefold() != title.casefold():
            return None
    chosen = definitions.pop(number, None)
    if not chosen or not scope or not definitions or len(definitions) > 15:
        return None
    # В PDF между частями названия могут находиться колонки с суммами.
    name = re.split(r",\s*Правила\b", row.text[2:], flags=re.I)[0]
    name = re.sub(r"\bруб\.", "", name, flags=re.I)
    if _letters(name) != _letters(chosen.title):
        return None
    other_text = _letters(" ".join(f.text for f in parts if f is not row))
    if any(_letters(d.title) in other_text for d in definitions.values()):
        return None
    return RiskSchedule(header, row, end, scope, chosen, tuple(definitions.values()))


def schedule_sources(schedule):
    return (schedule.header, schedule.selection, schedule.end, schedule.scope,
            schedule.selected.fragment, *(d.fragment for d in schedule.alternatives))


def _distinct(schedule, option):
    # Вариант, уже входящий в выбранную защиту, нельзя выдавать за отдельный пробел.
    chosen = schedule.selected
    if not re.match(r"(?:Дорожное происшествие|ДТП)\b", chosen.title, re.I):
        return False
    return not (re.match(r"(?:Дорожное происшествие|ДТП)\b", option.title, re.I)
                or re.search(r"(?<!\d)" + re.escape(option.number) + r"(?!\d)", chosen.fragment.text)
                or _letters(option.title) in _letters(chosen.fragment.text))


def _evidence(schedule, option, policy, rules):
    return [{"role": "basis", **_quote(f, doc, {"document_kind": kind})}
            for kind, doc, fragments in (
                ("policy", policy, (schedule.header, schedule.selection, schedule.end)),
                ("rules", rules, (schedule.scope, option.fragment)))
            for f in fragments]


def schedule_gaps(schedule, policy, rules):
    for option in schedule.alternatives:
        if _distinct(schedule, option):
            yield {"label": "Пробел покрытия",
                   "value": f"В таблице полиса выбран риск «{schedule.selected.title}». "
                            f"Отдельный риск «{option.title}» там не указан. "
                            "Уточните у страховщика, действует ли он по дополнению к полису.",
                   "citations": _evidence(schedule, option, policy, rules)}


def partial_table(schedule, policy, rules, *, audit):
    """Только проверяемые ячейки таблицы, без использования текста ответа модели."""
    for f in schedule_sources(schedule):
        doc = policy if f in (schedule.header, schedule.selection, schedule.end) else rules
        page = f.source.page_number
        if (f.source.document_id != doc.document_id or not 1 <= page <= len(doc.pages)
                or f.text not in doc.pages[page - 1].text):
            return None
    selected = schedule.selected
    field = {"label": "Покрытие", "value": f"В таблице выбран п. {selected.number} «{selected.title}».",
             "citations": _evidence(schedule, selected, policy, rules)}
    rows = []
    if audit:
        for option in schedule.alternatives:
            if _distinct(schedule, option):
                rows.append({"label": "Сверка таблицы",
                             "value": f"«{option.title}» (п. {option.number} правил) "
                                      "не указан как отдельный риск в таблице полиса.",
                             "citations": _evidence(schedule, option, policy, rules)})
    return {"status": "ok", "partial": True, "model_status": "invalid_format",
            "fields": [field], "risks": rows,
            "rules_notice": "Частичная карточка. Модель не вернула данные в нужном формате. "
                            "Программа прочитала таблицу напрямую. Для оценки выплаты "
                            "нужно проверить условия и дополнения к полису."}


_TOPICS = {
    "theft": r"(?:хищение|угон) (?:тс|автомобиля|транспортного средства)",
    "weather": r"(?:природные (?:и техногенные )?факторы|стихийные бедствия)",
    "offroad": r"(?:происшествие|столкновение) вне дорог(?:и)?",
    "vandalism": r"противоправные действия третьих лиц",
}


def schedule_answer(schedule, event, facts, policy, rules):
    """Поясняем отдельный выбор, не устанавливая причину ущерба или право на выплату."""
    text = user_statements(facts).casefold()
    rest, absent = re.subn(r"\b(?:дополнительных опций нет|без дополнительных опций)\b", "", text)
    if not absent or re.search(r"\b(?:опци|дополн|расшир|аддендум|включ|купил|подключ)", rest):
        return None
    matches = [d for d in schedule.alternatives if re.fullmatch(_TOPICS[event], d.title, re.I)]
    if len(matches) != 1 or not _distinct(schedule, matches[0]):
        return None
    option = matches[0]
    if event == "weather" and "гидрометеорологическ" not in option.fragment.text.lower():
        return None
    prompt = {"weather": "Уточните вид явления и место происшествия.",
              "offroad": "Проверьте, относится ли место столкновения к прилегающей территории.",
              "theft": "Уточните у страховщика, как на оценку влияет обнаружение машины.",
              "vandalism": "Уточните, как зафиксированы действия третьего лица."}
    return {"status": "answered", "verdict": None,
            "message": f"В полисе выбран риск «{schedule.selected.title}» (п. {schedule.selected.number}). "
                       f"В правилах отдельно описан риск «{option.title}» (п. {option.number}). "
                       "В таблице полиса он не выбран. Подтвердить выплату по нему не удалось. "
                       + prompt[event],
            "citations": _evidence(schedule, option, policy, rules)}
