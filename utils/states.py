from aiogram.fsm.state import State, StatesGroup

class SearchTourState(StatesGroup):
    country = State()
    budget = State()
    people_count = State()

class AddTourState(StatesGroup):
    title = State()
    description = State()
    photo = State()
    price = State()
    country = State()
    is_hot = State()