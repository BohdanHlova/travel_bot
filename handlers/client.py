import os
from aiogram import Router, F, types
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters.callback_data import CallbackData
from sqlalchemy import select, func

from database.db import get_session, User, Tour, Request
from utils.states import SearchTourState

router = Router()

# Ліміт одночасних необроблених заявок для одного користувача
MAX_PENDING_REQUESTS = 3

# --- CallbackData Factory ---
class ApplyTourCB(CallbackData, prefix="apply"):
    tour_id: int
    budget: int
    people_count: int

# --- Keyboards ---
def main_keyboard() -> ReplyKeyboardMarkup:
    kb = [
        [KeyboardButton(text="🔍 Знайти тур"), KeyboardButton(text="🔥 Гарячі тури")],
        [KeyboardButton(text="📞 Зв'язок з менеджером"), KeyboardButton(text="👤 Мій профіль")]
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)

def apply_tour_keyboard(tour_id: int, budget: int, people_count: int) -> InlineKeyboardMarkup:
    cb_data = ApplyTourCB(tour_id=tour_id, budget=budget, people_count=people_count).pack()
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Залишити заявку", callback_data=cb_data)]
    ])

# --- Handlers ---
@router.message(CommandStart())
async def cmd_start(message: types.Message):
    async with get_session() as session:
        user = await session.scalar(select(User).where(User.telegram_id == message.from_user.id))
        if not user:
            new_user = User(telegram_id=message.from_user.id, username=message.from_user.username)
            session.add(new_user)
            await session.commit()
            
    welcome_text = (
        f"Привіт, {message.from_user.first_name}! 👋\n"
        "Вітаємо у нашому туристичному агентстві. Оберіть дію в меню нижче:"
    )
    await message.answer(welcome_text, reply_markup=main_keyboard())

# --- FSM: Пошук туру ---
@router.message(F.text == "🔍 Знайти тур")
async def start_tour_search(message: types.Message, state: FSMContext):
    await state.set_state(SearchTourState.country)
    await message.answer("Введіть країну, куди б ви хотіли поїхати (наприклад: Єгипет, Туреччина):")

@router.message(SearchTourState.country)
async def process_country(message: types.Message, state: FSMContext):
    await state.update_data(country=message.text)
    await state.set_state(SearchTourState.budget)
    await message.answer("Який ваш максимальний бюджет (у доларах)? Введіть число:")

@router.message(SearchTourState.budget)
async def process_budget(message: types.Message, state: FSMContext):
    if not message.text.isdigit():
        return await message.answer("Будь ласка, введіть числове значення бюджету.")
    
    await state.update_data(budget=int(message.text))
    await state.set_state(SearchTourState.people_count)
    await message.answer("Скільки людей поїде?")

@router.message(SearchTourState.people_count)
async def process_people(message: types.Message, state: FSMContext):
    if not message.text.isdigit():
        return await message.answer("Будь ласка, введіть числове значення.")
        
    people_count = int(message.text)
    data = await state.get_data()
    country = data.get('country')
    budget = data.get('budget')
    
    await state.clear()
    await message.answer("⏳ Шукаємо тури за вашим запитом...")

    async with get_session() as session:
        query = select(Tour).where(
            Tour.price <= budget,
            Tour.is_active == True
        )
        tours_by_budget = (await session.scalars(query)).all()

    search_country = country.lower().strip()
    matched_tours = [
        tour for tour in tours_by_budget 
        if search_country in tour.country.lower()
    ]
    
    final_tours = matched_tours[:5]

    if not final_tours:
        await message.answer("На жаль, за вашим запитом нічого не знайдено 😢", reply_markup=main_keyboard())
        return

    for tour in final_tours:
        caption = (
            f"🏝 <b>{tour.title}</b>\n\n"
            f"📍 Країна: {tour.country}\n"
            f"💰 Ціна туру: ${tour.price}\n\n"
            f"📝 Опис: {tour.description}"
        )
        await message.answer_photo(
            photo=tour.photo_id,
            caption=caption,
            parse_mode="HTML",
            reply_markup=apply_tour_keyboard(tour.id, budget, people_count)
        )

# --- Інші кнопки головного меню ---
@router.message(F.text == "🔥 Гарячі тури")
async def show_hot_tours(message: types.Message):
    await message.answer("⏳ Шукаємо найгарячіші пропозиції...")
    async with get_session() as session:
        tours = (await session.scalars(select(Tour).where(
            Tour.is_hot == True,
            Tour.is_active == True
        ).limit(5))).all()

    if not tours:
        return await message.answer("Наразі немає гарячих турів. 🔥", reply_markup=main_keyboard())

    for tour in tours:
        caption = (
            f"🔥 <b>ГАРЯЧИЙ ТУР: {tour.title}</b>\n\n"
            f"📍 Країна: {tour.country}\n"
            f"💰 Ціна: ${tour.price}\n\n"
            f"📝 Опис: {tour.description}"
        )
        await message.answer_photo(
            photo=tour.photo_id, caption=caption, parse_mode="HTML",
            reply_markup=apply_tour_keyboard(tour.id, budget=tour.price, people_count=1)
        )

@router.message(F.text == "📞 Зв'язок з менеджером")
async def contact_manager(message: types.Message):
    await message.answer(
        "📞 <b>Наші контакти:</b>\n"
        "👨‍💼 Telegram-менеджер: @lolvveryz\n"
        "☎️ Телефон: +380 (95) 942-99-56\n"
        "📧 Email: glovab2007@gmail.com", 
        parse_mode="HTML"
    )

# --- ОНОВЛЕНИЙ ПРОФІЛЬ (Історія заявок) ---
@router.message(F.text == "👤 Мій профіль")
async def my_profile(message: types.Message):
    async with get_session() as session:
        user = await session.scalar(select(User).where(User.telegram_id == message.from_user.id))
        if not user:
            return await message.answer("Ваш профіль не знайдено. Натисніть /start")
            
        # Отримуємо останні 5 заявок користувача (нові зверху)
        query = select(Request).where(Request.user_id == user.id).order_by(Request.created_at.desc()).limit(5)
        recent_requests = (await session.scalars(query)).all()
        
    profile_text = (
        f"👤 <b>Ваш профіль:</b>\n"
        f"🆔 ID: <code>{message.from_user.id}</code>\n"
        f"📅 З нами з: {user.join_date.strftime('%d.%m.%Y')}\n\n"
    )

    if not recent_requests:
        profile_text += "У вас ще немає заявок на тури. Ви можете знайти тур через меню!"
    else:
        profile_text += "📝 <b>Ваші останні заявки:</b>\n\n"
        async with get_session() as session: # Відкриваємо сесію для отримання назв турів
            for req in recent_requests:
                tour = await session.scalar(select(Tour).where(Tour.id == req.tour_id))
                tour_title = tour.title if tour else "Невідомий тур"
                
                # Визначаємо статус
                if req.status == "pending":
                    status_str = "⏳ Очікує розгляду"
                elif req.status == "approved":
                    status_str = "✅ Узгоджено"
                else:
                    status_str = "❌ Відхилено"
                    
                profile_text += f"▪️ <b>{tour_title}</b>\n   └ Статус: {status_str}\n\n"

    await message.answer(profile_text, parse_mode="HTML")

# --- ОНОВЛЕНИЙ CALLBACK: Антиспам система ---
@router.callback_query(ApplyTourCB.filter())
async def process_tour_application(callback: types.CallbackQuery, callback_data: ApplyTourCB):
    async with get_session() as session:
        user = await session.scalar(select(User).where(User.telegram_id == callback.from_user.id))
        
        if not user:
            return await callback.answer("Спочатку натисніть /start", show_alert=True)
            
        # 1. ПЕРЕВІРКА НА СПАМ: Рахуємо скільки заявок у статусі pending
        pending_count = await session.scalar(
            select(func.count(Request.id)).where(Request.user_id == user.id, Request.status == "pending")
        )
        
        if pending_count >= MAX_PENDING_REQUESTS:
            # Прибираємо кнопку, щоб юзер більше не клацав
            await callback.message.edit_reply_markup(reply_markup=None)
            return await callback.message.answer(
                f"⚠️ <b>Антиспам система:</b>\n\n"
                f"У вас вже є {MAX_PENDING_REQUESTS} необроблені заявки. "
                f"Будь ласка, дочекайтеся відповіді менеджера або перевірте статус у розділі «👤 Мій профіль».",
                parse_mode="HTML"
            )
            
        # 2. Якщо перевірку пройдено - зберігаємо заявку
        tour = await session.scalar(select(Tour).where(Tour.id == callback_data.tour_id))
        if tour:
            new_request = Request(
                user_id=user.id, 
                tour_id=tour.id,
                budget=callback_data.budget,
                people_count=callback_data.people_count
            )
            session.add(new_request)
            await session.commit()
            
            # Відправляємо сповіщення адмінам
            admin_ids = [int(id.strip()) for id in os.getenv("ADMIN_IDS", "").split(",") if id.strip()]
            
            admin_kb = InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Узгодити", callback_data=f"req_approve_{new_request.id}"),
                    InlineKeyboardButton(text="❌ Відхилити", callback_data=f"req_reject_{new_request.id}")
                ],
                [
                    InlineKeyboardButton(text="💬 Написати", callback_data=f"reply_to_{user.telegram_id}"),
                    # НОВА КНОПКА БЛОКУВАННЯ
                    InlineKeyboardButton(text="🚫 Бан", callback_data=f"ban_user_{user.telegram_id}_{new_request.id}")
                ]
            ])
            
            if user.username:
                username_display = f"@{user.username}"
            else:
                username_display = f'<a href="tg://user?id={user.telegram_id}">Профіль клієнта (ID: {user.telegram_id})</a>'
                
            admin_text = (
                f"🚨 <b>НОВА ЗАЯВКА #{new_request.id}</b> 🚨\n\n"
                f"👤 Клієнт: {username_display}\n"
                f"🏝 Тур: <b>{tour.title}</b> ({tour.country})\n"
                f"💰 Макс. бюджет: ${callback_data.budget}\n"
                f"👥 Кількість людей: {callback_data.people_count}\n"
                f"💵 Вартість туру: ${tour.price}\n\n"
                f"Оберіть дію:"
            )
            
            for admin_id in admin_ids:
                try:
                    await callback.bot.send_message(admin_id, admin_text, reply_markup=admin_kb)
                except Exception:
                    pass
            
            await callback.message.edit_reply_markup(reply_markup=None)
            await callback.message.answer(
                "✅ Вашу заявку успішно прийнято!\n\n"
                "Відстежувати статус заявки можна у розділі «👤 Мій профіль».",
                parse_mode="HTML"
            )
    
    await callback.answer()