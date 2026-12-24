<!-- app/static/fonts/README.md -->
# Шрифты сервиса

## Интерфейс и Swagger

Браузер загружает шрифты из `web/` на том же сервере. В [fonts.css](../css/fonts.css) объявлены переменные начертания с отдельными файлами для кириллицы и латиницы. Основной интерфейс использует [Open Sans](https://fontsource.org/fonts/open-sans), а адреса операций и код Swagger используют [Roboto Mono](https://fontsource.org/fonts/roboto-mono). Файлы WOFF2 из пакетов Fontsource Variable 5.3.1 сохраняются вместе с лицензиями SIL OFL 1.1.

Файл `web/symbols.woff2` содержит четыре символа из [DejaVu Sans 2.37](https://github.com/dejavu-fonts/dejavu-fonts/blob/master/LICENSE). Набор для ₽, ←, → и ⟳ подготовлен FontTools под именем Letter Symbols. Условия использования приведены в `web/symbols-LICENSE.txt`. В Git и контекст сборки веб-ресурсы включаются поимённо. Не помещайте материалы печати в этот публичный подкаталог.

## Печать

В корне `app/static/fonts/` хранятся распакованные TTF и условия их использования на конкретном стенде. Устанавливайте только разрешённые для этого окружения шрифты из доверенных источников. Compose подключает каталог только для чтения по пути `/usr/local/share/fonts/outgoing-letter-checker` в API, обработчике, инструментах импорта и тестах.

В `fallback/` хранятся резервные шрифты из системных пакетов образа и их лицензии. DejaVu Sans, Serif и Sans Mono предоставляют в том числе знак рубля. В Liberation Sans, Serif и Mono доступны четыре начертания. OpenSymbol используется для специальных знаков. Источники этих файлов в Debian находятся в `/usr/share/fonts/truetype/{dejavu,liberation2,libreoffice}/`. Системные копии позволяют запускать чистый стенд без частной поставки. Копии из каталога проекта исключены из Git, контекста сборки и HTTP.

При обновлении старого клона перенесите TTF и сопроводительные файлы из корневого каталога шрифтов в `app/static/fonts/` до запуска контейнеров. Проверьте контрольные суммы и исключите перезапись файлов с одинаковыми именами.

| Запрос в Word | Файлы текущего набора | Что искать в PDF |
|---|---|---|
| Arial | Arial.TTF, Arialbd.TTF, Ariali.TTF, Arialbi.TTF из [Core Fonts](https://corefonts.sourceforge.net/) | ArialMT, Arial-BoldMT, Arial-ItalicMT, Arial-BoldItalicMT |
| Tahoma | tahoma.ttf и tahomabd.ttf из [fonts-wine](https://wiki.debian.org/tahoma) | WineTahoma и WineTahomaBold, совместимый вариант |
| Calibri из темы Word | Carlito-Regular.ttf, Carlito-Bold.ttf, Carlito-Italic.ttf и Carlito-BoldItalic.ttf из [fonts-crosextra-carlito](https://packages.debian.org/bookworm/fonts-crosextra-carlito) | Carlito, Carlito-Bold, Carlito-Italic, Carlito-BoldItalic |

Для Tahoma нужны обычное и полужирное начертания. При наличии серверной лицензии на Microsoft Tahoma замените оба файла Wine в закрытом каталоге. Избегайте одновременной установки нескольких версий одного семейства. Сохраняйте документы об источнике и условиях использования отдельно от открытых материалов. Архивы и установщики здесь не нужны.

## Диагностика

После первой установки выполните обычный запуск. Если содержимое подключённой папки поменялось у работающего стенда, дождитесь окончания заданий и перезапустите только процессы проекта, которые кэшируют выбор шрифта.

```bash
bash scripts/up.sh
source scripts/common.sh
"${dc[@]}" exec -T worker python -m app.cli fonts
bash scripts/test.sh
```

Команда fonts показывает имена PostScript, которые Fontconfig подобрал для каждого начертания. Значение null означает, что оно отсутствует или заменено неподходящим. Проверка печати в tests/test_fonts.py создаёт DOCX с кириллицей, печатает его через LibreOffice и проверяет символы в PDF. Если каталог пуст, тест проверяет сообщения о подмене.

В .tmp/reports/inventory.json поле font_faces показывает доступные начертания. Поле fonts отмечает совпадение без известных замен. При использовании Wine или Carlito сервис указывает ограничение в результатах. Подмена влияет на геометрию, проверка свойств XML остаётся доступной. Уже сохранённые проверки и оригиналы не пересчитываются при установке шрифтов.
