from typing import Callable, Dict, Any, Awaitable
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, TelegramObject
from sqlalchemy import select

from database.db import get_session, User

class BanMiddleware(BaseMiddleware):
    """
    Middleware, який перевіряє кожного користувача перед тим, 
    як дозволити йому взаємодіяти з ботом.
    """
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        
        # Визначення ID користувача (з повідомлення або з колбеку)
        user_id = None
        if isinstance(event, Message):
            user_id = event.from_user.id
        elif isinstance(event, CallbackQuery):
            user_id = event.from_user.id

        if user_id:
            async with get_session() as session:
                user = await session.scalar(select(User).where(User.telegram_id == user_id))
                
                if user and user.is_banned:
                    # Якщо він натиснув на кнопку - показуємо спливаюче вікно
                    if isinstance(event, CallbackQuery):
                        await event.answer("🚫 Ви заблоковані адміністрацією.", show_alert=True)
                    return
        
        return await handler(event, data)