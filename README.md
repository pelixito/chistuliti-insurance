# Страховой разбор

Учебный проект для кейса Сбер 6. Команды читают PDF с текстовым слоем, подбирают условия из полиса и применимых правил, а агент объясняет условия и проверяет учебные события с указанием источников. Пилот вердиктов поддерживает град, износ и угон в КАСКО.

## Структура репозитория

| Папка | Что в ней лежит |
| --- | --- |
| [policy_analysis/](policy_analysis/) | Чтение PDF, модели данных, подбор условий и поиск по правилам |
| [policy_analysis/agent/](policy_analysis/agent/) | Вердикт, объяснение условий, проверка цитат и подключение к GigaChat |
| [policy_analysis/cli/](policy_analysis/cli/) | Команды анализа полиса и объяснения условий |
| [policy_analysis/quality/](policy_analysis/quality/) | Проверки агента и инструменты оценки К5 |
| [web/](web/) | HTML, CSS, JavaScript и изображения. HTTP-сервер находится в [policy_analysis/web.py](policy_analysis/web.py) |
| [examples/](examples/) | Учебные полисы, реестры и сценарии для повторяемого запуска |
| [corpus/](corpus/) | Бланки, заполненные образцы, опубликованные правила и реестры документов |
| [docs/](docs/), [openspec/](openspec/), [schemas/](schemas/) | Документация, спецификации поведения и формат выходного JSON |
| [tests/](tests/) | Автоматические проверки |

Веб-сервер, команды К3 и скрипты оценки теперь запускаются как модули пакета policy_analysis. Команды приведены ниже и в [инструкции К5](docs/quality-assurance.md).

## Установка

Используйте Python 3.12, как в CI. Из корня репозитория в PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

В macOS и Linux окружение активируется командой `source .venv/bin/activate`. Для запуска агента скопируйте [`.env.example`](.env.example) в `.env` и заполните `GIGACHAT_CREDENTIALS`. Для парсера, поиска и автотестов ключ не нужен.

## От PDF до вердикта

```powershell
python -m policy_analysis.retrieve examples/pilot/registry.json kasko-policy theft "Автомобиль угнали. Оба комплекта ключей не переданы." --agent-dir .
```

Команда читает учебный полис и связанную редакцию правил, передаёт дословные условия агенту и добавляет ссылки на источники. В сценарии с отказом ожидаются исключение на странице 12 правил и покрытие с продолжением на страницах 1 и 2 полиса. Если правила нужной редакции недоступны, результат содержит `insufficient_evidence` и пояснение. Для просмотра подобранных условий без обращения к GigaChat запустите команду без `--agent-dir .`. [Реестр и условия пилота](examples/pilot/README.md)

Другие учебные режимы:

```powershell
# Вердикт по граду на учебном PDF по локальным правилам
python -m policy_analysis.cli.policy_cli examples/demo-policy.pdf hail

# Вердикт и объяснения по готовым условиям через GigaChat
python -m policy_analysis.cli.agent_cli --explain examples/agent-hail.json

# Сверка ответов GigaChat с 13 учебными ожиданиями
python -m policy_analysis.quality.agent_check
```

Для вердикта через GigaChat CLI агента также принимает `--pdf ПУТЬ.pdf СОБЫТИЕ "Факты"` или `--parsed-pdf ПУТЬ.json СОБЫТИЕ "Факты"`. Эти режимы распознают учебные формулировки и сверяют цитату с текстом страницы. Проверка цитаты подтверждает её наличие в документе. Применимость условия оценивает модель. [Спецификация агента](docs/agent-spec.md) · [Объяснения условий](docs/explain-spec.md)

## Парсер и поиск по публичным правилам

```powershell
python -m policy_analysis examples/pilot/kasko-policy.pdf
python -m policy_analysis.lookup examples/pilot/kasko-rules-v1.pdf "угон ключей"
python -m policy_analysis.rule_index build examples/public-rules/registry.json .chroma/public
python -m policy_analysis.rule_index search .chroma/public "машину украли" --insurance-type kasko
```

Парсер принимает файл или прямой HTTP(S)-адрес PDF. В JSON сохраняются SHA-256 документа, текст с физическими номерами страниц и дословные фрагменты. У ненумерованного фрагмента `clause_number` равен `null`. Части одного пункта имеют общий `section_id`. ChromaDB хранит фрагменты публичных правил и ищет их по словам и страховым понятиям. [JSON Schema](schemas/policy-analysis.schema.json) · [Пример JSON](examples/policy-analysis.json) · [OpenSpec парсера](openspec/changes/add-pdf-ingestion/proposal.md)

## Веб-чат

После установки зависимостей добавьте ключ в `.env` и запустите в корне проекта:

```powershell
python -m policy_analysis.web
```

Откройте [http://127.0.0.1:8765](http://127.0.0.1:8765), нажмите **«Открыть учебный чат»**, затем **«Проверить пример угона»**. Ожидается отказ с цитатой из правил на странице 12 и ссылками на страницы 1 и 2 полиса. Нажатие на источник открывает PDF на указанной странице.

Чтобы проверить загруженный учебный или обезличенный PDF, откройте **«Мои полисы»**, добавьте файл, выберите град, износ или угон и опишите обстоятельства. Агент получает описание события и выбранные фрагменты PDF. Для загруженного полиса поиск условий ограничен его текстом. [Спецификация веб-чата](docs/web-agent-spec.md)

При открытии [`index.html`](web/index.html) напрямую доступны учебные ответы, предпросмотр PDF и проверка черновика по локальным правилам. Для запроса к агенту откройте сайт через сервер.

## Материалы команды

- [Каталог бланков, заполненных образцов и правил](corpus/README.md) · [Реестр КАСКО](corpus/registers/sources-kasko.md) · [Реестр ОСАГО](corpus/registers/sources-osago.md) · [Реестр ДМС](corpus/registers/sources-dms.md) · [Сравнение аналогов](docs/research/insurance-analogs.md)
- [Проверка качества К5 и формат входных данных](docs/quality-assurance.md) · [Как работать с репозиторием](CONTRIBUTING.md) · [Доска команды](https://miro.com/app/board/uXjVEIzu7OI=/)
