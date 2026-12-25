
import asyncio
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
import os

TOKEN = os.getenv("9164042798:AAG9gVqv4j25Mb2uf_yVLI8JbFuSUfWZj8I")

if not TOKEN:
    raise RuntimeError("BOT_TOKEN не задан!")

bot = Bot(token=TOKEN)
dp = Dispatcher()

keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🏆 Турниры")],
        [KeyboardButton(text="📝 Регистрация")],
        [KeyboardButton(text="👥 Мои команды")],
        [KeyboardButton(text="📊 Рейтинг")],
        [KeyboardButton(text="📞 Поддержка")]
    ],
    resize_keyboard=True
)

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "👑 KAN TOURNAMENT\n\n"
        "Добро пожаловать!\n"
        "Платформа турниров Standoff 2.\n\n"
        "Выбери нужный раздел:",
        reply_markup=keyboard
    )

@dp.message()
async def menu(message: Message):
    answers = {
        "🏆 Турниры": "🏆 Здесь будут доступны турниры KAN TOURNAMENT.",
        "📝 Регистрация": "📝 Скоро здесь появится регистрация команд.",
        "👥 Мои команды": "👥 Здесь будут отображаться твои команды.",
        "📊 Рейтинг": "📊 Здесь будет рейтинг команд.",
        "📞 Поддержка": "📞 По вопросам обращайся к администрации."
    }

    await message.answer(
        answers.get(message.text, "Выбери раздел в меню.")
    )

async def main():
    print("KAN TOURNAMENT BOT запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
