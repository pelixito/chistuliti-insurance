# Страховой разбор

## Чтение PDF

Требуется Python 3.11 или новее.

```sh
python -m pip install .
python -m policy_analysis path/to/policy.pdf
```

Команда выводит JSON с полями `document_id` (SHA-256 файла), `source` (имя файла) и `pages` (список объектов с `page_number` и `text`). Номера страниц начинаются с 1. Пустые страницы сохраняют своё место в списке.

Если файл недоступен, повреждён, зашифрован или в нём нет извлекаемого текста, команда выводит сообщение об ошибке и возвращает код 1.

Контракт и статус задачи описаны в [OpenSpec](openspec/changes/add-pdf-ingestion/proposal.md).

```sh
python -m unittest discover -s tests -v
```
