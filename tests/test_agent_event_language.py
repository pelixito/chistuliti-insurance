import unittest

from policy_analysis.agent.context import incident_reported, schedule_event


class EventLanguageTests(unittest.TestCase):
    def test_explicit_events(self):
        examples = {
            "theft": ["Машину похитили, ключи остались у меня.", "Ночью похитили мой автомобиль.",
                      "ТС было похищено. ДТП и дополнительных опций нет."],
            "vandalism": ["Третье лицо умышленно повредило припаркованную машину.",
                          "Автомобиль намеренно поцарапали третьи лица.",
                          "Дверь умышленно повреждена третьим лицом."],
            "weather": ["Машину повредило опасное гидрометеорологическое явление, факт подтверждён.",
                        "Авто пострадало от опасного гидрометеорологического явления. ДТП не было."],
            "offroad": ["Машина повреждена вне дороги при столкновении с препятствием.",
                        "Вне дорог общего пользования я врезался в столб.",
                        "Автомобиль столкнулся с оградой за пределами дороги."],
        }
        for event, examples_for_event in examples.items():
            for text in examples_for_event:
                with self.subTest(text=text):
                    self.assertEqual(schedule_event(text), event)
                    if event != "weather":
                        self.assertTrue(incident_reported("accident" if event == "offroad" else event, text))
                    else:
                        self.assertFalse(incident_reported("hail", text))

    def test_unrelated_or_incomplete_facts(self):
        for text in ("Из автомобиля похитили вещи.", "Похитили ключи от автомобиля.",
                     "Из моей машины похитили телефон.", "Похитили автомобильные ключи.",
                     "Похитили автомобиль или вещи?", "Авто похитили. Возможно, это сделали знакомые.",
                     "Третье лицо случайно повредило автомобиль.", "Я намеренно повредил машину.",
                     "Прогнозируется опасное гидрометеорологическое явление.", "Град побил крышу.",
                     "Машина съехала с дороги.", "Вне дороги лопнуло колесо.", "Было ДТП.",
                     "На дороге машина столкнулась с деревом. Потом выехал вне дороги.",
                     "Случай.\nУточнение. Вопрос: Машину похитили?\nОтвет пользователя: Нет."):
            with self.subTest(text=text):
                self.assertIsNone(schedule_event(text))

    def test_unconfirmed_or_competing_causes(self):
        for text in ("Авто не похитили.", "Не уверен, что машину похитили.", "Машину похитили?",
                     "Похитили автомобиль, наверное.", "Если машину похитили, что делать?",
                     "Третье лицо не умышленно повредило машину.", "Вандалы не повредили авто.",
                     "Опасное гидрометеорологическое явление не повредило машину.",
                     "Машина столкнулась с забором не вне дороги.", "Вне дороги столкновения не было.",
                     "Машину угнали, затем случилось ДТП.", "Машину похитили или вандалы разбили дверь.",
                     "Пожар повредил машину. Потом машину похитили.", "Машину угнали. Угона не было."):
            with self.subTest(text=text):
                self.assertIsNone(schedule_event(text))

    def test_negative_event_does_not_confirm_model_label(self):
        for event, text in (("theft", "Хищения нет."), ("accident", "ДТП и дополнительных опций нет."),
                            ("vandalism", "Третье лицо умышленно не повредило машину."),
                            ("theft", "Неизвестно, похитили ли машину.")):
            with self.subTest(text=text):
                self.assertFalse(incident_reported(event, text))
