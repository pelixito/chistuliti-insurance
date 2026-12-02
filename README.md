# Страховой разбор

## Чтение PDF

Требуется Python 3.11 или новее.

```sh
python -m pip install .
python -m policy_analysis path/to/policy.pdf
```

Команда выводит JSON с полями `document_id` (SHA-256 файла), `source` (имя файла) и `pages` (список объектов с `page_number` и `text`). Номера страниц начинаются с 1. Пустые страницы сохраняют своё место в списке.

В `clause_fragments` каждый фрагмент содержит текст и ссылку на источник с полями `document_id`, `page_number` и `clause_number`. Нумерованный пункт начинается с новой строки, например `1.`, `1)`, `1.2`, `1.2.` или `пункт 1.2`. Если пункт продолжается на следующей странице, продолжение получает тот же `clause_number` и номер своей страницы.

Если файл недоступен, повреждён, зашифрован или в нём нет извлекаемого текста, команда выводит сообщение об ошибке и возвращает код 1.

## JSON-контракт

[Схема](schemas/policy-analysis.schema.json) описывает `Policy`, `Clause` и `Verdict`. В [учебном примере](examples/policy-analysis.json) условия и вердикт содержат дословную цитату и ссылку на пункт и страницу. `Clause.limit` выражается целым числом рублей или `null`. Если данных для решения недостаточно, `verdict` равен `null`.

Команда чтения PDF возвращает `Policy`. Сбор условий и формирование вердикта используют этот контракт на следующих этапах. Сценарии описаны в [OpenSpec](openspec/changes/add-pdf-ingestion/proposal.md).

## Проверки

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

## Пилот К2

Парсер принимает путь к файлу или прямой HTTP(S)-адрес PDF. На выходе один JSON. В нём `pages` сохраняет весь исходный текст и физические номера страниц, а `clause_fragments` связывает дословные фрагменты с источником. У абзаца без номера `clause_number` равен `null`. Части одного пункта, в том числе на разных страницах, имеют общий `section_id`. Длинные фрагменты делятся по границам предложений с ориентиром на 1000 символов. На URL-загрузку установлен таймаут и лимит 32 МиБ. Для проверки нужны PDF с текстовым слоем.

```sh
python -m policy_analysis "examples/pilot/kasko-policy.pdf" > policy.json
python -m policy_analysis "https://example.org/policy.pdf" > policy-from-url.json
python -m policy_analysis.lookup "examples/pilot/kasko-rules-v1.pdf" "угон ключей"
```

### Поиск условий для агента

```sh
python -m policy_analysis.retrieve examples/pilot/registry.json kasko-policy theft "Автомобиль угнали. Ключи не переданы." > agent-input.json
```

Команда выдаёт `event_id`, `facts` и список `clauses` для обычного входа агента. В каждой записи `Clause` есть дословная цитата, источник, лимит и франшиза в рублях. У продолжения пункта сохраняется отдельная цитата в `supporting_quotes` со своей страницей. Внутри JSON парсера номер страницы называется `page_number`. В источнике для агента используется `page`, как в D7.

Передавайте агенту результат со статусом `ready`. Статус `insufficient_evidence` сопровождается сообщением о недоступных правилах или об отсутствии условий по событию. Простой поиск `lookup` работает по словам запроса. Подбор `Clause` в пилоте использует правила для учебных формулировок про град, износ и угон.

Формат и примеры документов описаны в [реестре пилота](examples/pilot/README.md). Для проверки на трёх видах страхования используйте текстовые PDF из [ветки с образцами](https://github.com/pelixito/chistuliti-insurance/tree/document-examples).
