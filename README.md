# Travel Bot

Telegram-бот турагенції (aiogram 3 + SQLite): клієнтська частина, адмін-панель, бан-middleware.

## Запуск

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # впишіть свій BOT_TOKEN та ADMIN_IDS
python main.py
```

База `travel_agency.db` створюється автоматично при першому запуску.
Токен ніколи не комітиться: `.env` у `.gitignore`.
