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

### База публичных правил и поиск по смыслу

В [реестре публичных правил](examples/public-rules/README.md) есть по одному документу КАСКО, ОСАГО и ДМС. Для каждого документа зафиксирована редакция и ссылка на источник. ChromaDB хранит дословные фрагменты со страницами и номерами пунктов. Поиск использует локальные векторы страховых понятий и слов. Например, запрос «машину украли» находит фрагменты про угон. Для индекса и поиска ключ API не нужен.

```sh
python -m pip install ".[search]"
python -m policy_analysis.rule_index build examples/public-rules/registry.json .chroma/public
python -m policy_analysis.rule_index search .chroma/public "машину украли" --insurance-type kasko
```

### Подбор условий для К3

```sh
python -m policy_analysis.rule_index build examples/pilot/registry.json .chroma/pilot
python -m policy_analysis.retrieve examples/pilot/registry.json kasko-policy theft "Автомобиль угнали. Ключи не переданы." --index .chroma/pilot > agent-input.json
```

Обычный вход `python -m agent_cli agent-input.json` принимает `event_id`, `facts` и `clauses`. Подборщик заполняет поля, которые читает К3.

| Данные | Поле в `clauses[]` для К3 |
| --- | --- |
| Вид условия | `kind` (`coverage` или `exclusion`) |
| Дословный текст | `quote` |
| Страница исходного PDF | `source.page`, из `page_number` парсера |
| Номер пункта | `source.clause_number`, `null` у ненумерованных условий |
| Идентификатор PDF | `source.document_id` |
| Суммы в рублях | `limit_rub`, `deductible_rub`, `null` при отсутствии суммы |
| Остальные части условия | `supporting_quotes` с отдельным источником для каждой цитаты |

Подборщик сначала передаёт условия полиса, затем условия явно перечисленных в нём редакций правил. Пункты, заменённые договором, задаются в реестре через `overrides`. Если применимая редакция недоступна или условия по событию не найдены, возвращается `insufficient_evidence`. Пилотный подбор `Clause` поддерживает град, износ и угон. Публичный индекс подходит для поиска и сравнения документов независимо от сценария вердикта. [Реестр учебного пилота](examples/pilot/README.md)

### Запуск от PDF до вердикта

Создайте рядом отдельную рабочую копию ветки К3. К2 и К3 используют разные версии `pypdf`. В папке К3 установите её зависимости в отдельное окружение и настройте `.env` по инструкции коллеги. [Ветка К3](https://github.com/pelixito/chistuliti-insurance/tree/feat/insurance-agent)

```sh
git fetch origin feat/insurance-agent
git worktree add --detach ../insurance-agent FETCH_HEAD
```

Из рабочей копии К2 укажите путь к К3 и абсолютный путь к его Python. При необходимости команды `build` и `retrieve` можно запускать из одного и того же виртуального окружения К2. Параметр `--index` включает ранжирование по ChromaDB.

```sh
python -m policy_analysis.retrieve examples/pilot/registry.json kasko-policy theft "Автомобиль угнали. Оба комплекта ключей не переданы." --index .chroma/pilot --agent-dir ../insurance-agent --agent-python "C:/path/to/insurance-agent/.venv/Scripts/python.exe"
```

К3 формирует вердикт и выбирает основную цитату. К2 сверяет её с исходным `Clause` и добавляет `verdict.citations`. В пилоте с отказом по угону список показывает исключение на странице 12 правил, покрытие на странице 1 полиса и продолжение на странице 2. Каждая цитата имеет собственный источник.
