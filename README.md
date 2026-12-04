# Страховой разбор

Локальный сайт для разбора страхового полиса. Загрузите PDF с текстовым слоем, задайте вопрос об условиях договора или опишите страховой случай. Для проверки выплаты по КАСКО поддерживаются град, естественный износ и угон. Чат показывает вывод и цитаты со страницами документа или запрашивает недостающие сведения.

## Запуск

Команды выполняются из корня репозитория. Используйте Python 3.12, как в CI.

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

**macOS и Linux**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
```

Для чата заполните `GIGACHAT_CREDENTIALS` в локальном `.env`. В [.env.example](.env.example) также указаны параметры модели, области доступа API и адреса API. Запустите сервер:

```bash
python -m policy_analysis.web
```

Откройте [Мои полисы](http://127.0.0.1:8765/workspace.html) и добавьте PDF до 25 МБ. Для учебного прогона скачайте [полис КАСКО](https://github.com/pelixito/chistuliti-insurance/blob/ff954b51f26f73c0ae0c5b0aea4f7c769fe42f0c/examples/pilot/kasko-policy.pdf) и задайте вопрос об условиях полиса. Для сценария с угоном приложите [правила редакции 1](https://github.com/pelixito/chistuliti-insurance/blob/ff954b51f26f73c0ae0c5b0aea4f7c769fe42f0c/examples/pilot/kasko-rules-v1.pdf) через **«Приложить PDF правил»**. Если чат уже запросил правила, после загрузки нажмите **«Повторить проверку»**.

PDF хранится в браузере и при проверке передаётся локальному серверу. GigaChat получает текст вопроса или события, уточнения и выбранные фрагменты документов. Для демо используйте обезличенные данные.

## Архитектура

```mermaid
flowchart TD
    UI[Мои полисы] -->|POST /api/analyze| PDF[Извлечение текста и привязка к страницам]
    PDF --> Route[Классификация запроса в GigaChat]
    Route -->|Вопрос о договоре| QA[Поиск фрагментов полиса и ответ GigaChat]
    Route -->|Проверка события| Terms[Подбор условий полиса и приложенных правил]
    Terms --> Agent[LangGraph: оценка условий в GigaChat и выбор вердикта в Python]
    QA --> Result[Ответ с цитатами или запрос уточнения]
    Agent --> Result
    Result --> UI
    Corpus[Реестр публичных PDF] -->|Сборка индекса| Chroma[Локальная ChromaDB]
    UI -->|POST /api/search-rules| Chroma
    Chroma -->|Фрагменты и ссылки на PDF| UI
```

| Где искать | За что отвечает |
| --- | --- |
| [web/](web/) | Главная страница, «Мои полисы» и редактор черновика. `app.js` ведёт чат и хранит PDF и историю в IndexedDB. `rules.js` показывает выдачу публичных правил. `draft.js` проверяет черновик по чек-листу в браузере. |
| [policy_analysis/web.py](policy_analysis/web.py) | Локальный HTTP-сервер. Раздаёт страницы и принимает запросы на разбор полиса и поиск по правилам. |
| [PDF и фрагменты](policy_analysis/pdf_ingestion.py) | `pypdf` извлекает текст по страницам. `clause_references.py` выделяет фрагменты и номера пунктов, `models.py` описывает структуры документа. |
| [policy_analysis/analysis.py](policy_analysis/analysis.py) | Проверяет входные данные, определяет тип запроса, запрашивает уточнения и проверяет редакцию приложенных правил через `registry.py`. |
| [Вопросы о договоре](policy_analysis/document_questions.py) | Подбирает фрагменты из загруженного полиса, передаёт их GigaChat и сверяет цитаты модели с исходным текстом и проверяет, подтверждают ли они ответ. |
| [Вердикт по событию](policy_analysis/agent/verdict_agent.py) | `retrieval.py` выделяет покрытие, исключения, лимиты и франшизы. GigaChat оценивает применимость найденных пунктов. Python проверяет распознанные даты и суммы, применяет приоритет исключений и формирует итог. `citations.py` прикрепляет фрагменты и ссылки на страницы. |
| [Публичные правила](policy_analysis/rule_index.py) | `rule_index.py` читает [реестр PDF](examples/public-rules/registry.json), `semantic_features.py` строит представления для поиска, ChromaDB хранит фрагменты и метаданные. Поиск показывает справочные материалы. Для вердикта используются загруженный полис и приложенный PDF правил. |
| [certs/](certs/) и [.env.example](.env.example) | Сертификат для соединения с GigaChat и шаблон настроек. Клиент модели создаёт `policy_analysis/agent/gigachat.py`. |
| [tests/](tests/) и [CI](.github/workflows/ci.yml) | Автоматические проверки разбора текста, подбора условий, вопросов по PDF, вердиктов и поиска. |

## Поиск по публичным правилам

В боковой панели «Моих полисов» откройте **«Поиск по правилам»**. Для КАСКО, ОСАГО и ДМС выдача содержит фрагменты и ссылки на страницы PDF. Для первоначальной сборки нужен доступ к PDF из реестра.

```bash
python -m pip install ".[search]"
python -m policy_analysis.rule_index build examples/public-rules/registry.json .chroma/public
python -m policy_analysis.web
```

После изменения корпуса или способа построения векторов повторите `build`. Проверить поиск из терминала можно командой `python -m policy_analysis.rule_index search .chroma/public "угон автомобиля" --insurance-type kasko`.

## Проверки

```bash
python -m pip install ".[search]"
python -m unittest discover -s tests -v
python -m policy_analysis.web --help
```

При успешном прогоне `unittest` выводит `OK`. Тесты используют ответы-заглушки GigaChat и локальные данные, поэтому для них ключ API не нужен. CI также проверяет синтаксис JavaScript с помощью `node --check`.

Для прогона на полном проекте договора и правилах страхования используйте [инструкцию к проверкам длинных PDF](tests/README.md).
