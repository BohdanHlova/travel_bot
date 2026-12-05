import os
from aiogram import Router, F, types
from aiogram.filters import Command, BaseFilter
from aiogram.fsm.context import FSMContext
from sqlalchemy import select, func, delete

from database.db import get_session, User, Tour, Request
from utils.states import AddTourState

# Додаємо стан для чату з клієнтом (з попередніх кроків)
from aiogram.fsm.state import State, StatesGroup
class ReplyToClientState(StatesGroup):
    waiting_for_message = State()
    client_id = State()

router = Router()

class IsAdmin(BaseFilter):
    async def __call__(self, message: types.Message | types.CallbackQuery) -> bool:
        admin_ids = [int(id.strip()) for id in os.getenv("ADMIN_IDS", "").split(",") if id.strip()]
        user_id = message.from_user.id
        return user_id in admin_ids

router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

@router.message(Command("admin"))
async def admin_menu(message: types.Message):
    await message.answer(
        "👑 <b>Панель Адміністратора</b>\n\n"
        "/requests - Переглянути нерозглянуті заявки\n"
        "/tours - Управління турами (пауза/видалення)\n"
        "/add_tour - Додати новий тур\n"
        "/stats - Статистика бота\n"
        "/broadcast [текст] - Розсилка",
        parse_mode="HTML"
    )

# --- Перегляд та обробка заявок ---
@router.message(Command("requests"))
async def view_pending_requests(message: types.Message):
    async with get_session() as session:
        # Шукаємо всі заявки зі статусом pending і одразу підтягуємо пов'язані User та Tour
        query = select(Request).where(Request.status == "pending")
        # Для того, щоб звертатись до request.user.username, потрібен selectinload (але ми зробимо простіше)
        
        requests = (await session.scalars(query)).all()
        
        if not requests:
            return await message.answer("🎉 Необроблених заявок немає!")
            
        for req in requests:
            user = await session.scalar(select(User).where(User.id == req.user_id))
            tour = await session.scalar(select(Tour).where(Tour.id == req.tour_id))
            
            username = f"@{user.username}" if user.username else f"ID: {user.telegram_id}"
            
            admin_kb = types.InlineKeyboardMarkup(inline_keyboard=[
                [
                    types.InlineKeyboardButton(text="✅ Узгодити", callback_data=f"req_approve_{req.id}"),
                    types.InlineKeyboardButton(text="❌ Відхилити", callback_data=f"req_reject_{req.id}")
                ],
                # Додаємо нову кнопку для відповіді
                [
                    types.InlineKeyboardButton(text="💬 Написати клієнту", callback_data=f"reply_to_{req.user_id}")
                ]
            ])
            
            await message.answer(
                f"📄 <b>Заявка #{req.id}</b>\n"
                f"👤 Від: {username}\n"
                f"🏝 Тур: {tour.title}\n"
                f"💰 Бюджет: ${req.budget} | 👥 Людей: {req.people_count}",
                reply_markup=admin_kb
            )

@router.callback_query(F.data.startswith("req_"))
async def handle_request_action(callback: types.CallbackQuery):
    action_data = callback.data.split("_")
    action = action_data[1] # 'approve' або 'reject'
    req_id = int(action_data[2])
    
    new_status = "approved" if action == "approve" else "rejected"
    status_text = "✅ Узгоджено" if action == "approve" else "❌ Відхилено"
    
    async with get_session() as session:
        req = await session.scalar(select(Request).where(Request.id == req_id))
        if req:
            req.status = new_status
            await session.commit()
            
            # Оновлюємо повідомлення у адміна, щоб кнопки зникли
            old_text = callback.message.html_text
            await callback.message.edit_text(
                f"{old_text}\n\n<b>Статус:</b> {status_text}",
                reply_markup=None
            )
            
            # Відправляємо сповіщення клієнту!
            user = await session.scalar(select(User).where(User.id == req.user_id))
            tour = await session.scalar(select(Tour).where(Tour.id == req.tour_id))
            
            client_msg = f"Вашу заявку на тур <b>{tour.title}</b> було <b>{status_text.lower()}</b>."
            if action == "approve":
                client_msg += "\nНаш менеджер скоро зв'яжеться з вами для уточнення деталей оплати!"
                
            try:
                await callback.bot.send_message(user.telegram_id, client_msg, parse_mode="HTML")
            except Exception:
                pass # Клієнт заблокував бота
                
    await callback.answer(f"Заявку #{req_id} опрацьовано!")

# --- Чат з клієнтом ---
@router.callback_query(F.data.startswith("reply_to_"))
async def start_reply_to_client(callback: types.CallbackQuery, state: FSMContext):
    client_id = int(callback.data.split("_")[2])
    
    # Зберігаємо ID клієнта в стан
    await state.update_data(client_id=client_id)
    await state.set_state(ReplyToClientState.waiting_for_message)
    
    # Додаємо кнопку скасування
    cancel_kb = types.ReplyKeyboardMarkup(
        keyboard=[[types.KeyboardButton(text="❌ Скасувати відповідь")]],
        resize_keyboard=True
    )
    
    await callback.message.answer(
        "✍️ Напишіть повідомлення, яке ви хочете надіслати клієнту від імені бота.\n"
        "Воно буде доставлене негайно.",
        reply_markup=cancel_kb
    )
    await callback.answer()

@router.callback_query(F.data.startswith("ban_user_"))
async def ban_user_handler(callback: types.CallbackQuery):
    # Формат: ban_user_{telegram_id}_{request_id}
    data_parts = callback.data.split("_")
    user_tg_id = int(data_parts[2])
    req_id = int(data_parts[3])
    
    async with get_session() as session:
        # Шукаємо користувача
        user = await session.scalar(select(User).where(User.telegram_id == user_tg_id))
        
        if user:
            # 1. Блокуємо користувача
            user.is_banned = True
            
            # 2. Відхиляємо поточну заявку, щоб вона не висіла як pending
            req = await session.scalar(select(Request).where(Request.id == req_id))
            if req:
                req.status = "rejected_banned"
                
            await session.commit()
            
            # Змінюємо повідомлення адміна
            old_text = callback.message.html_text
            await callback.message.edit_text(
                f"{old_text}\n\n<b>Статус:</b> 🚫 Користувача заблоковано назавжди.",
                reply_markup=None
            )
            
            # Опціонально: можемо повідомити користувача, що він у бані
            try:
                await callback.bot.send_message(
                    user_tg_id, 
                    "🚫 Адміністрація обмежила ваш доступ до бота за порушення правил."
                )
            except Exception:
                pass
                
    await callback.answer("Користувача заблоковано!")

@router.message(F.text == "❌ Скасувати відповідь", ReplyToClientState.waiting_for_message)
async def cancel_reply(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("Відповідь скасовано.", reply_markup=types.ReplyKeyboardRemove())

@router.message(ReplyToClientState.waiting_for_message)
async def send_reply_to_client(message: types.Message, state: FSMContext, bot):
    data = await state.get_data()
    client_id = data.get("client_id")
    
    try:
        # Відправляємо повідомлення клієнту від бота
        await bot.send_message(
            chat_id=client_id,
            text=f"👨‍💼 <b>Повідомлення від менеджера:</b>\n\n{message.text}",
            parse_mode="HTML"
        )
        await message.answer("✅ Повідомлення успішно надіслано клієнту!", reply_markup=types.ReplyKeyboardRemove())
    except Exception as e:
        await message.answer(f"❌ Не вдалося надіслати повідомлення. Можливо, користувач заблокував бота.\nПомилка: {e}\nID Клієнта: {client_id}", reply_markup=types.ReplyKeyboardRemove())
    
    await state.clear()

@router.message(Command("stats"))
async def bot_stats(message: types.Message):
    async with get_session() as session:
        users_count = await session.scalar(select(func.count(User.id)))
        tours_count = await session.scalar(select(func.count(Tour.id)))
        
    await message.answer(
        f"📊 <b>Статистика:</b>\n\n"
        f"👥 Всього користувачів: {users_count}\n"
        f"🏝 Активних турів: {tours_count}",
        parse_mode="HTML"
    )

# --- FSM: Додавання туру ---
@router.message(Command("add_tour"))
async def start_add_tour(message: types.Message, state: FSMContext):
    await state.set_state(AddTourState.title)
    await message.answer("Введіть назву туру:")

@router.message(AddTourState.title)
async def add_title(message: types.Message, state: FSMContext):
    await state.update_data(title=message.text)
    await state.set_state(AddTourState.description)
    await message.answer("Введіть опис туру:")

@router.message(AddTourState.description)
async def add_desc(message: types.Message, state: FSMContext):
    await state.update_data(description=message.text)
    await state.set_state(AddTourState.photo)
    await message.answer("Відправте фото для туру:")

@router.message(AddTourState.photo, F.photo)
async def add_photo(message: types.Message, state: FSMContext):
    photo_id = message.photo[-1].file_id
    await state.update_data(photo_id=photo_id)
    await state.set_state(AddTourState.price)
    await message.answer("Введіть ціну (в доларах, лише число):")

@router.message(AddTourState.price)
async def add_price(message: types.Message, state: FSMContext):
    if not message.text.isdigit():
        return await message.answer("Ціна має бути числом.")
    await state.update_data(price=int(message.text))
    await state.set_state(AddTourState.country)
    await message.answer("Введіть країну туру:")

@router.message(AddTourState.country)
async def add_country(message: types.Message, state: FSMContext):
    await state.update_data(country=message.text)
    await state.set_state(AddTourState.is_hot)
    await message.answer("Це гарячий тур? (Так/Ні)")

@router.message(AddTourState.is_hot)
async def add_is_hot(message: types.Message, state: FSMContext):
    is_hot = message.text.lower() in ["так", "yes", "+", "y", "да"]
    data = await state.get_data()
    
    async with get_session() as session:
        new_tour = Tour(
            title=data['title'],
            description=data['description'],
            photo_id=data['photo_id'],
            price=data['price'],
            country=data['country'],
            is_hot=is_hot
        )
        session.add(new_tour)
        await session.commit()

    await state.clear()
    await message.answer("✅ Тур успішно додано до бази даних!")

# ==========================================
# УПРАВЛІННЯ ТУРАМИ
# ==========================================
@router.message(Command("tours"))
async def manage_tours_list(message: types.Message):
    async with get_session() as session:
        # Беремо останні 30 турів
        tours = (await session.scalars(select(Tour).order_by(Tour.id.desc()).limit(30))).all()
        
    if not tours:
        return await message.answer("В базі ще немає жодного туру.")
        
    kb = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(
            text=f"{'🟢' if t.is_active else '🔴'} {t.title}", 
            callback_data=f"mtour_{t.id}"
        )] for t in tours
    ])
    
    await message.answer("🏝 <b>Управління турами</b>\nОберіть тур зі списку:", reply_markup=kb)

@router.callback_query(F.data.startswith("mtour_"))
async def manage_tour_item(callback: types.CallbackQuery):
    tour_id = int(callback.data.split("_")[1])
    
    async with get_session() as session:
        tour = await session.scalar(select(Tour).where(Tour.id == tour_id))
        if not tour:
            return await callback.answer("Тур не знайдено", show_alert=True)
            
        status_text = "🟢 Активний (Доступний клієнтам)" if tour.is_active else "🔴 На паузі (Прихований)"
        pause_btn_text = "⏸ Поставити на паузу" if tour.is_active else "▶️ Відновити тур"
        
        kb = types.InlineKeyboardMarkup(inline_keyboard=[
            [types.InlineKeyboardButton(text=pause_btn_text, callback_data=f"t_pause_{tour.id}")],
            [types.InlineKeyboardButton(text="🗑 Видалити зовсім", callback_data=f"t_delete_{tour.id}")],
            [types.InlineKeyboardButton(text="🔙 Закрити", callback_data="t_close")]
        ])
        
        await callback.message.edit_text(
            f"🏝 <b>{tour.title}</b>\n\n"
            f"📍 Країна: {tour.country}\n"
            f"💰 Ціна: ${tour.price}\n"
            f"📊 Статус: {status_text}\n\n"
            f"Оберіть дію:",
            reply_markup=kb
        )

@router.callback_query(F.data == "t_close")
async def close_tour_menu(callback: types.CallbackQuery):
    await callback.message.delete()

@router.callback_query(F.data.startswith("t_pause_"))
async def toggle_tour_pause(callback: types.CallbackQuery):
    tour_id = int(callback.data.split("_")[2])
    
    async with get_session() as session:
        tour = await session.scalar(select(Tour).where(Tour.id == tour_id))
        if tour:
            tour.is_active = not tour.is_active # Перемикаємо статус
            await session.commit()
            
            new_status = "відновлено ✅" if tour.is_active else "призупинено ⏸"
            await callback.answer(f"Тур {new_status}!", show_alert=True)
            
            # Оновлюємо меню (викликаємо попередню функцію)
            callback.data = f"mtour_{tour.id}"
            await manage_tour_item(callback)

@router.callback_query(F.data.startswith("t_delete_"))
async def delete_tour_completely(callback: types.CallbackQuery):
    tour_id = int(callback.data.split("_")[2])
    
    async with get_session() as session:
        tour = await session.scalar(select(Tour).where(Tour.id == tour_id))
        if tour:
            # 1. Спочатку видаляємо всі заявки, які були прив'язані до цього туру,
            # щоб не отримати помилку Foreign Key або "зламані" профілі користувачів.
            await session.execute(delete(Request).where(Request.tour_id == tour.id))
            
            # 2. Видаляємо сам тур
            await session.delete(tour)
            await session.commit()
            
            await callback.message.edit_text("🗑 <b>Тур та всі заявки до нього успішно видалено з бази.</b>", reply_markup=None)
            await callback.answer("Видалено!")

# --- Розсилка ---
@router.message(Command("broadcast"))
async def broadcast_message(message: types.Message, bot):
    text = message.text.replace("/broadcast", "").strip()
    if not text:
        return await message.answer("Введіть текст після команди. Наприклад: /broadcast Привіт всім!")
    
    async with get_session() as session:
        users = await session.scalars(select(User.telegram_id))
        
    count = 0
    for uid in users:
        try:
            await bot.send_message(uid, text)
            count += 1
        except Exception:
            pass
            
    await message.answer(f"✅ Розсилку завершено. Надіслано {count} повідомлень.")