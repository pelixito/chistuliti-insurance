# Как вносить изменения

1. Создайте ветку от свежей `main` и внесите изменения по одной задаче.
2. Откройте pull request в `main`, укажите задачу и способ проверки. Назначьте одного ревьюера из команды.
3. Дождитесь зелёного `Repository checks` и одобрения ревьюера. Используйте **Squash and merge**, чтобы в `main` на каждую задачу был один коммит.

## Проверки

GitHub Actions запускает `Repository checks` для pull request в `main` и после обновления `main`. Для pull request проверяются пробельные ошибки в изменённых строках. Если в ветке есть спецификации или предложения OpenSpec, CI валидирует их. Повторить локально с Node.js 24:

```powershell
npx --yes @fission-ai/openspec@2.2.0 validate --all --strict --no-interactive
```

Для запуска проверок из корня проекта нужны Python 3.12, uv и Node.js 24.
Основная установка пропускает тесты ChromaDB, поэтому CI отдельно запускает их с зависимостями поиска.

```powershell
uv sync --locked --no-editable
uv run --locked --no-sync python -m unittest discover -s tests -v
uv run --locked --no-sync --with-requirements requirements-search.txt python -m unittest discover -s tests -p test_chroma_index.py -v
node --test tests/*.test.js
uv audit --locked
```

Ключи API храните локально в `.env`. В CI используйте синтетические данные для проверок полисов.
