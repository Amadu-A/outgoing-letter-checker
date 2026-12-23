<!-- fonts/README.md -->
# Шрифты печати

Сюда помещают распакованные TTF из доверенных источников для конкретного стенда. Используйте файлы, для которых разрешена установка в этом окружении. Git отслеживает только эту инструкцию. Каталог исключён из сборки образа. Compose монтирует его только для чтения в API, обработчик, инструменты импорта и тесты. Веб-сервер доступа к нему не имеет.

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
