# Страховой разбор

Локальный сайт для разбора полиса КАСКО. Загрузите PDF с текстовым слоем и опишите, что произошло. Агент определит событие (град, износ или угон), при необходимости уточнит обстоятельства, затем проверит условия полиса и покажет цитату со ссылкой на страницу, если данных достаточно.

## Запуск

Выполните из корня репозитория в PowerShell с Python 3.12:

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
~~~

На macOS и Linux создайте окружение командой `python3.12 -m venv .venv`, активируйте его через `source .venv/bin/activate`, затем установите зависимости и выполните `cp -n .env.example .env`.

Заполните `GIGACHAT_CREDENTIALS` в локальном файле `.env`. Модель и адрес API можно указать в `GIGACHAT_MODEL` и `GIGACHAT_BASE_URL`. Запустите сервер:

~~~powershell
python -m policy_analysis.web
~~~

Откройте [Мои полисы](http://127.0.0.1:8765/workspace.html) и добавьте PDF до 25 МБ. Задайте вопрос о тексте договора или опишите событие КАСКО. На вопрос о договоре чат отвечает по загруженному PDF и показывает цитату со страницей. В GigaChat передаются вопрос или описание события, ответы на уточняющие вопросы и выбранные фрагменты PDF. Используйте обезличенные данные. [Редактор черновика](web/draft.html) можно открыть отдельно.

Если для проверки события полис ссылается на правила, нажмите **«Приложить PDF правил»** и выберите файл нужной редакции. Для учебного угона используйте [полис КАСКО](https://github.com/pelixito/chistuliti-insurance/blob/ff954b51f26f73c0ae0c5b0aea4f7c769fe42f0c/examples/pilot/kasko-policy.pdf) и [правила редакции 1](https://github.com/pelixito/chistuliti-insurance/blob/ff954b51f26f73c0ae0c5b0aea4f7c769fe42f0c/examples/pilot/kasko-rules-v1.pdf). Если чат уже запросил документ, нажмите **«Повторить проверку»** после загрузки.

## Где лежит код

- [web/](web/) — страницы, стили, JavaScript и изображения.
- [policy_analysis/](policy_analysis/) — веб-сервер, парсер PDF, подбор условий и агент.

## Поиск по публичным правилам

В «Моих полисах» откройте «Поиск по правилам» в боковой панели. Поиск работает по публичным документам КАСКО, ОСАГО и ДМС. Найденный фрагмент содержит ссылку на страницу PDF, из которого был извлечён текст. Результаты поиска служат справкой и не используются агентом для решения по загруженному полису.

Для первого запуска установите дополнение и соберите локальный индекс. Реестр ссылается на PDF из зафиксированной версии ветки `document-examples`.

~~~powershell
python -m pip install ".[search]"
python -m policy_analysis.rule_index build examples/public-rules/registry.json .chroma/public
python -m policy_analysis.web
~~~

После обновления корпуса или векторизации повторите команду `build`. Для поиска из командной строки используйте `python -m policy_analysis.rule_index search .chroma/public "угон автомобиля" --insurance-type kasko`.
