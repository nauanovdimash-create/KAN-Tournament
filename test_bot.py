import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

_temp = tempfile.TemporaryDirectory()
os.environ["DB_PATH"] = str(Path(_temp.name) / "bot.sqlite3")
os.environ.pop("DATABASE_URL", None)
os.environ["ADMIN_ID"] = "42"
import bot


class State:
    def __init__(self):
        self.data = {}
        self.state = None

    async def update_data(self, **data):
        self.data.update(data)

    async def get_data(self):
        return self.data.copy()

    async def set_state(self, state):
        self.state = state

    async def clear(self):
        self.data.clear()
        self.state = None


def message(text=None, user=123, photo=None):
    return SimpleNamespace(text=text, from_user=SimpleNamespace(id=user, username=None),
                           photo=photo or [], answer=AsyncMock(), answer_photo=AsyncMock(),
                           bot=SimpleNamespace(send_message=AsyncMock(), copy_message=AsyncMock()),
                           chat=SimpleNamespace(id=user), message_id=1)


class BotFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_registration_to_tournament(self):
        state = State()
        await bot.menu(message("📝 Регистрация"), state)
        await bot.name_step(message("Test Team"), state)
        for i in range(5):
            await bot.player_step(message(f"Player{i} {100+i}"), state)
        await bot.logo_step(message(photo=[SimpleNamespace(file_id="logo-file")]), state)
        await bot.confirm_step(message("✅ Отправить"), state)
        team = bot.store.by_owner(123)
        self.assertEqual(team["logo"], "logo-file")
        denied = message(f"/approve {team['id']}", user=999)
        await bot.admin_commands(denied)
        self.assertEqual(bot.store.by_owner(123)["status"], "pending")
        await bot.admin_commands(message(f"/approve {team['id']}", user=42))
        tournament = bot.store.create_tournament("KAN test")
        await bot.manage(message(f"/tadd {tournament} {team['id']}", user=42), state)
        self.assertEqual(bot.store.participants(tournament)[0]["id"], team["id"])
        await bot.menu(message("👥 Мои команды"), state)

    async def test_support(self):
        state = State()
        await bot.menu(message("📞 Поддержка"), state)
        request = message("Помогите")
        await bot.support_message(request, state)
        request.bot.send_message.assert_awaited_once()
        request.bot.copy_message.assert_awaited_once()
