# Обломис — локальный разбор полисов КАСКО

Отвечай по-русски. Начинай с `git status -sb`. Ищи по символам через `rg`, читай только нужные участки и связанные тесты. README.md и аудит открывай по необходимости. При изменении структуры или команд актуализируй эту памятку.

## Где искать

- В `policy_analysis/` запрос идёт из `web.py` в `analysis.py:analyze`. Вопросы по договору — `document_questions.py`, проверка события — `agent/verdict_agent.py`, GigaChat — `agent/gigachat.py`.
- PDF — `pdf_ingestion.py`, поиск условий — `retrieval.py`, цитаты — `citations.py`, карточка — `profile.py`, подбор правил — `registry.py`, SQLite — `storage.py`.
- Публичный поиск (`public_rules.py`, `rule_index.py`) только для справки. Выводы по полису обосновывай цитатами со страницами из полиса и применимых правил.
- В `web/` главная — `index.html`, кабинет и чат — `workspace.html` и `app.js`, карточка — `profile.js`, отчёт — `report.js`.

- Редактор договоров — `web/contracts.html`, `contracts.css`, `contracts.js` и `policy_analysis/contracts.py`. Для PDF нужны системные шрифты macOS или Liberation 2 в Linux.

- Пробный кабинет без сервера модели — web/demo.html, demo.js, demo.css. Для публикации нужны эти файлы (demo.html как index.html), assets/brand.svg и assets/policy-desk.webp. QR — docs/oblomis-qr.png.

## Команды из корня (macOS, Python 3.12)

- Запуск — `.venv/bin/python -m policy_analysis.web` → http://127.0.0.1:8765/workspace.html
- Тесты — `.venv/bin/python -m unittest discover -s tests` и `node --test tests/policy_ui.test.js`.
- Поиск через ChromaDB — после установки `requirements-search.txt` выполните `python -m policy_analysis.rule_index import-chroma .chroma/public`. Хранилище находится в подкаталоге `chroma-v2` активного индекса.
- Для ручной проверки есть PDF в `examples/pilot/`. Береги данные в `.data/`, не выводи секреты из `.env`. Исключай из обзора `.venv/`, `.chroma/` и `build/`.

- Временный показ с ноутбука — `.venv/bin/python -m policy_analysis.defense --env /путь/к/.env`. Нужен cloudflared в PATH или .data/defense/cloudflared. Отдельная база и текущий URL лежат в .data/defense/. Проверяй ссылку извне перед показом, после перезапуска адрес меняется.
