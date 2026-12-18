import unittest

from policy_analysis.agent.risk_schedule import risk_schedule
from policy_analysis.models import ClauseFragment, Policy, PolicyPage, SourceReference


def doc(*entries, key="a"):
    return Policy(key * 64, key + ".pdf", (PolicyPage(1, "\n".join(t for _, t in entries)),),
                  tuple(ClauseFragment(t, SourceReference(key * 64, 1, n)) for n, t in entries))


TABLE = [(None, "Застрахованные риски"), ("7.3.8", "п. 7.3.8. Дорожное происшествие по вине третьих лиц"),
         (None, "Общая страховая премия 2500 руб.")]
OPTIONS = [("7.3", "7.3. Риски могут быть застрахованы в любой комбинации."),
           ("7.3.8", "7.3.8. «Дорожное происшествие по вине третьих лиц»."),
           ("7.3.9", "7.3.9. «Хище-\nние ТС». Кража автомобиля."),
           ("7.3.9", "7.3.9. «Хищение ТС». Продолжение."),
           ("7.3.9.1", "7.3.9.1. «Кража»."), ("7.3.10", "п. 7.3.10. «Ссылка»."),
           ("9.1", "9.1. «Пожар».")]


class ScheduleTest(unittest.TestCase):
    def test_siblings(self):
        result = risk_schedule(doc(*TABLE), doc(*OPTIONS, key="b"))
        self.assertEqual(result.selected.number, "7.3.8")
        self.assertEqual([a.title for a in result.alternatives], ["Хищение ТС"])
        self.assertEqual(result.alternatives[0].fragment.text, OPTIONS[2][1])

    def test_conflict_or_incomplete_list(self):
        for table in (TABLE[:-1], TABLE[1:], TABLE[:2] + [OPTIONS[2], TABLE[2]],
                      [TABLE[0], ("7.3.8", "п. 7.3.8. Иное название"), TABLE[2]],
                      TABLE + [(None, "Дополнительно застрахован риск «Хищение ТС».")],
                      TABLE + [(None, "Дополнительно включено страхование от угона.")],
                      TABLE + [(None, "Застрахованные риски также включают кражу.")],
                      [TABLE[0], ("7.3.8", TABLE[1][1] + " и п. 7.3.9. Хищение ТС"), TABLE[2]]):
            self.assertIsNone(risk_schedule(doc(*table), doc(*OPTIONS, key="b")))
        for rules in [None, doc(*OPTIONS[1:]), doc(*OPTIONS, ("7.3.9", "7.3.9. «Пожар»."))]:
            self.assertIsNone(risk_schedule(doc(*TABLE), rules))
