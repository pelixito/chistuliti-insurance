# Страховой разбор

Локальный сайт для разбора полиса КАСКО. Загрузите PDF с текстовым слоем, выберите град, износ или угон и опишите событие. Агент проверит условия загруженного полиса и покажет цитату со ссылкой на страницу, если данных достаточно.

## Запуск

Выполните из корня репозитория в PowerShell с Python 3.12:

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
~~~

Заполните `GIGACHAT_CREDENTIALS` в локальном файле `.env`, затем запустите сервер:

~~~powershell
python -m policy_analysis.web
~~~

Откройте [Мои полисы](http://127.0.0.1:8765/workspace.html) и добавьте PDF до 25 МБ. В GigaChat передаются описание события и выбранные фрагменты PDF. Используйте обезличенные данные. [Редактор черновика](web/draft.html) можно открыть отдельно.

## Где лежит код

- [web/](web/) — страницы, стили, JavaScript и изображения.
- [policy_analysis/](policy_analysis/) — веб-сервер, парсер PDF, подбор условий и агент.
