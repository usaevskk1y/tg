# Telegram-бот расписания (Яндекс Диск -> Excel -> Telegram)

Бот с закрытым доступом по админ-ключу, главным меню с картинкой, выбором каждой группы по отдельности, автоматическим обновлением расписания с Яндекс Диска и кнопкой поддержки/доната.

## Быстрый старт (Windows / Linux / VPS)

### 1. Создайте бота в Telegram
1. Откройте [@BotFather](https://t.me/BotFather) в Telegram.
2. Отправьте команду `/newbot`.
3. Введите имя и username бота (должен заканчиваться на `bot`).
4. Скопируйте полученный токен (выглядит примерно так: `123456789:ABCdef...`).

### 2. Установите Python и зависимости
Нужен Python 3.10+.
Откройте терминал в папке проекта и выполните:
```bash
py -m pip install -r requirements.txt
```
*(на Linux/macOS вместо `py` используйте `python3`)*

### 3. Настройте `.env`
1. Скопируйте файл `.env.example` в `.env`:
   ```bash
   copy .env.example .env
   ```
   *(на Linux/macOS: `cp .env.example .env`)*
2. Откройте `.env` в любом текстовом редакторе и вставьте свой токен от BotFather:
   ```env
   BOT_TOKEN=ВАШ_ТОКЕН_СЮДА
   ACCESS_KEY=55solanamatveycryptoinject1488
   YADISK_PUBLIC_URL=https://disk.yandex.ru/d/FGGVoohwo53WCg
   POLL_INTERVAL_SECONDS=300
   TIMEZONE=Europe/Moscow
   ```

### 4. Запустите бота
```bash
py bot.py
```
При первом запуске бот скачает актуальные `.xlsx` файлы с Яндекс Диска в `data/cache/` и начнёт проверять обновления каждые 5 минут (`POLL_INTERVAL_SECONDS=300`).
Чтобы бот работал 24/7, запускайте его на VPS/сервере через `systemd`, `screen` или `tmux` (или оставьте запущенным на своём ПК).
