# Примеры страховых полисов

В этой ветке собраны исходные бланки и заполненные образцы ОСАГО, ДМС и КАСКО. Если нужно изучить структуру документа, откройте бланк. Если нужно посмотреть, как выглядят заполненные поля, откройте соответствующий PDF в последнем столбце.

В каждом разделе папка `templates` содержит бланки, изображения и текстовые версии, а папка `filled` — заполненные PDF. Текстовые версии удобны для поиска по названиям полей. Во всех заполненных примерах использованы вымышленные данные. Это учебные образцы.

## ОСАГО

Обязательное страхование гражданской ответственности владельцев транспортных средств. Официальный бланк и заполненный полис состоят из трёх страниц.

| Документ | Бланк | Текст и изображения | Заполненный PDF |
| --- | --- | --- | --- |
| Официальный бланк ОСАГО | [PDF](./osago/templates/osago-official.pdf) | [Текст](./osago/templates/osago-official.txt), [страница 1](./osago/templates/osago-official-1.jpg), [страница 2](./osago/templates/osago-official-2.jpg), [страница 3](./osago/templates/osago-official-3.jpg) | [Полис ОСАГО](./osago/filled/osago.pdf) |

## ДМС

Добровольное медицинское страхование. Здесь есть электронный полис, бумажный полис, пластиковая карта и отдельный договор РЕСО. В PDF карты показаны обе стороны.

| Документ | Бланк | Текст и изображения | Заполненный PDF |
| --- | --- | --- | --- |
| Электронный полис | [PDF](./dms/templates/01-electronic-dms.pdf) | [Текст](./dms/templates/dms1.txt), [изображение](./dms/templates/01-electronic-dms.png) | [Электронный полис ДМС](./dms/filled/dms-electronic.pdf) |
| Бумажный полис | [PDF](./dms/templates/02-paper-dms.pdf) | [Текст](./dms/templates/dms2.txt), [изображение](./dms/templates/02-paper-dms.png) | [Бумажный полис ДМС](./dms/filled/dms-paper.pdf) |
| Пластиковая карта | [PDF](./dms/templates/03-plastic-dms.pdf) | [Текст](./dms/templates/dms3.txt), [изображение](./dms/templates/03-plastic-dms.png) | [Карта ДМС](./dms/filled/dms-card.pdf) |
| Договор «ДОКТОР РЕСО» | [Бланк страховщика, приложение № 5](https://reso-life.ru/export/sites/reso_life/About/medicine-insurance-01-04-2023.pdf#page=73) | [Описание образца](./insurance-policy-examples.md) | [Договор ДМС РЕСО](./dms/filled/dms-reso.pdf) |

## КАСКО

Добровольное страхование автомобиля. Здесь есть общий учебный бланк и отдельная полис-оферта Росгосстраха «Простые правила», вариант 1.

| Документ | Бланк | Текст и изображения | Заполненный PDF |
| --- | --- | --- | --- |
| Общий бланк КАСКО | [PDF](./kasko/templates/kasko.pdf) | [Текст](./kasko/templates/kasko.txt), [изображение](./kasko/templates/kasko.jpg) | [Полис КАСКО](./kasko/filled/kasko.pdf) |
| Полис-оферта Росгосстраха | [Бланк полиса-оферты](https://terrkomf.ru/upload/iblock/71f/yvvwo380jgqbef02b1dynqi56t6zh1n9/%D0%9F%D0%BE%D0%BB%D0%B8%D1%81-%D0%BE%D1%84%D0%B5%D1%80%D1%82%D0%B0_%D0%92%D0%B0%D1%80%D0%B8%D0%B0%D0%BD%D1%82%201.pdf) | [Описание образца](./insurance-policy-examples.md) | [КАСКО Росгосстраха](./kasko/filled/kasko-rosgosstrakh.pdf) |

## Полные правила страхования и тарифы

Опубликованные правила и тарифы собраны в папках `osago`, `dms` и `kasko`. Даты в таблице относятся к сохранённым редакциям. Для сканов ДМС «Читать на GitHub» открывает страницы прямо в репозитории. «Скачать PDF» сохраняет исходный файл.

| Вид | Документ | PDF в репозитории | Источник |
| --- | --- | --- | --- |
| ОСАГО | Положение Банка России от 01.04.2024 № 837-П, первоначальная редакция со всеми приложениями | [PDF](./osago/cbr-837-p-2024-04-01.pdf), 44 стр. | [ГАРАНТ](https://www.garant.ru/products/ipo/prime/doc/409468139/), [Вестник Банка России, с. 15–58](https://www.cbr.ru/Queries/XsltBlock/File/131643/-1/2506#page=17), [текст с изменениями](https://base.garant.ru/409568139/) |
| ДМС | АО «СОГАЗ» — правила ДМС граждан в редакции от 22.07.2019 с тарифами от 30.06.2020 | [Читать на GitHub](./dms/preview/sogaz-dms-2019-07-22.md) · [Скачать PDF](https://github.com/pelixito/chistuliti-insurance/raw/refs/heads/document-examples/dms/sogaz-dms-2019-07-22.pdf), 89 стр. | [СОГАЗ](https://www.sogaz.ru/upload/iblock/f12/003_pravila-dobrovolnogo-meditsinskogo-strakhovaniya-grazhdan-ot-22.07.2019_tarify-ot-30.06.2020.pdf) |
| ДМС | ООО «СК СОГАЗ-ЖИЗНЬ» — правила ДМС в редакции от 01.11.2019 | [Скачать PDF](https://github.com/pelixito/chistuliti-insurance/raw/refs/heads/document-examples/dms/sogaz-life-dms-rules.pdf), 21 стр. | [СОГАЗ-ЖИЗНЬ](https://sogaz-life.ru/upload/x36/2481b190c1ef287d4a007159.pdf) |
| ДМС | ООО СК «Газпром Страхование» — правила ДМС по приказу от 01.04.2022 № 20-од | [Читать на GitHub](./dms/preview/gazprom-insurance-dms-rules-2022-04-01.md) · [Скачать PDF](https://github.com/pelixito/chistuliti-insurance/raw/refs/heads/document-examples/dms/gazprom-insurance-dms-rules-2022-04-01.pdf), 82 стр. | [Газпром Страхование](https://gazpromins.ru/documents/pravila-dobrovolnogo-medicinskogo-strahovaniya-ot-01-04-2022-20-od.pdf) |
| ДМС | ООО СК «Газпром Страхование» — тарифы к правилам ДМС от 01.04.2022, приложение № 1.1 к приказу № 20-од | [Читать на GitHub](./dms/preview/gazprom-insurance-dms-tariffs-2022-04-01.md) · [Скачать PDF](https://github.com/pelixito/chistuliti-insurance/raw/refs/heads/document-examples/dms/gazprom-insurance-dms-tariffs-2022-04-01.pdf), 4 стр. | [PDF на сайте СОГАЗ](https://www.sogaz.ru/vtbins/documents/tarify-k-pravilam-dobrovolnogo-medicinskogo-strahovaniya-ot-01-04-2022-20-od.pdf) |
| КАСКО | СПАО «Ингосстрах» — правила страхования транспортных средств от 13.05.2025 | [PDF](./kasko/ingosstrakh-vehicle-rules-2025-05-13.pdf), 101 стр. | [Ингосстрах](https://ingos.ru/docs/prav_strakh_ts-13-05-2025.pdf), [исходная ссылка](https://www.ingos.ru/docs/prav_strakh_ts-13-05-2025.pdf) |
| КАСКО | АО «СОГАЗ» — правила страхования ТС, гражданской ответственности и финансовых рисков (включая GAP), редакция от 01.03.2024 | [PDF](./kasko/sogaz-vehicle-liability-gap-2024-03-01.pdf), 111 стр. | [СОГАЗ](https://www.sogaz.ru/upload/iblock/f7f/5cuu6baobbq3y8xrgwh8qgo8070o0vk8/170_Pravila-strakhovaniya-TS-GO-FR-GAP-ot-01.03.2024.pdf) |
| КАСКО | АО «АльфаСтрахование» — правила страхования средств наземного транспорта от 29.05.2025 | [PDF](./kasko/alfastrakhovanie-vehicle-rules-2025-05-29.pdf), 35 стр. | [Каталог правил КАСКО](https://www.alfastrah.ru/rules/avtomobil/kasko/), [PDF страховщика](https://www.alfastrah.ru/upload/iblock/da8/6hxelk9vq4cnlhue3okjcluz1lowk2k0.pdf) |

## Справочные материалы

- [About documents.md](./About%20documents.md) — правовая база, различия между видами страхования и списки полей для проверки.
- [description.md](./description.md) — какие данные обычно указывают в полисах и в каких форматах их выпускают. Актуальные ссылки на файлы после переноса приведены в таблицах выше.
- [insurance-policy-examples.md](./insurance-policy-examples.md) — разбор опубликованных образцов и замечания к их формулировкам.
- [Ошибки и неточности](./%D0%BE%D1%88%D0%B8%D0%B1%D0%BA%D0%B8%20%D0%B8%20%D0%BD%D0%B5%D1%82%D0%BE%D1%87%D0%BD%D0%BE%D1%81%D1%82%D0%B8.md) — замечания к опубликованным правилам, тарифам и источникам.
