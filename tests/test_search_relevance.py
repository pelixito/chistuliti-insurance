import unittest
from pathlib import Path
from unittest.mock import patch

from policy_analysis.rule_index import semantic_search, embed


class SearchRelevance(unittest.TestCase):
    def hits(self, query, *passages):
        # Имитируем даже полное совпадение векторов у нерелевантных кандидатов.
        records = [(p, {}, embed(query)) for p in passages]
        with patch("policy_analysis.rule_index._read_snapshot", return_value={}), patch(
            "policy_analysis.chroma_index.candidates", return_value=records
        ):
            return [item["text"] for item in semantic_search(Path("."), query)]

    def test_irrelevant(self):
        for query in ("как приготовить борщ", "как приготовить борщ в автомобиле",
                      "погода в Москве", "кто выиграл чемпионат мира"):
            with self.subTest(query=query):
                self.assertEqual(self.hits(query, "Ремонт автомобиля в Москве."), [])

    def test_europrotocol(self):
        text = "Оформление документов о ДТП без участия уполномочен- ных сотрудников поли- ции."
        for query in ("европротокол", "Как оформить ДТП без полиции?"):
            self.assertEqual(self.hits(query, "Сообщить в полицию о ДТП.", text), [text])

    def test_specific_subject(self):
        for query, good, bad in [
            ("ремонт стекла", "Замена лобового стекла.", "Ремонт автомобиля."),
            ("лечение зубов", "Услуги стоматолога.", "Лечение в клинике."),
            ("вызов врача на дом", "Помощь врача на дому.", "Вызов врача в клинику."),
            ("машину украли", "Угон автомобиля.", "Осмотр машины."),
            ("повреждение от града", "Повреждения в результате града.", "Повреждение после ДТП."),
            ("госпитализация", "Лечение в стационаре.", "Операции с наличными."),
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.hits(query, bad, good), [good])

    def test_generic_context_cannot_replace_the_topic(self):
        for query, text in [
            ("как приготовить борщ на дому", "Медицинская помощь на дому."),
            ("как вернуть страховку", "Требуем возврата страховой выплаты."),
            ("как сварить суп в стеклянной посуде", "Замена стеклянной панели."),
            ("ДТП без полиции", "Без франшизы. Справка полиции."),
            ("что не покрывает полис", "Полис покрывает угон автомобиля."),
            ("как оформить европротокол", "Без согласия страховщика предоставить справку полиции."),
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.hits(query, text), [])

    def test_common_questions(self):
        for query, text in [
            ("что не покрывает полис", "Исключения из страхового покрытия."),
            ("как вернуть страховку", "Возврат части страховой премии."),
            ("как получить выплату", "Для получения страхового возмещения требуется заявление."),
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.hits(query, text), [text])

    def test_notification_and_rare_terms(self):
        quote = "В случае угона незамедлительно заявить об этом в полицию."
        self.assertEqual(self.hits("куда обращаться при угоне автомобиля", quote), [quote])
        from policy_analysis.search_relevance import evidence_for
        self.assertIn("безусловн", evidence_for("безусловная франшиза").hints)
