import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_bot import bot, State, message


def handler(observer, name):
    return next(h.callback for h in observer.handlers if h.callback.__name__ == name)


def query(data, user=42):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=user),
                           message=message(user=user), answer=AsyncMock())


class NavigationTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_create_with_buttons(self):
        navigate = handler(bot.dp.callback_query, "navigate")
        submit = handler(bot.dp.message, "input_value")
        state = State()
        await navigate(query("ui:admin"), state)
        await navigate(query("ui:admincups"), state)
        await navigate(query("ui:wizardadmin:tcreate"), state)
        await submit(message("Button Cup", user=42), state)
        self.assertTrue(any(t["name"] == "Button Cup" for t in bot.store.tournaments()))

    async def test_admin_navigation_is_private(self):
        navigate = handler(bot.dp.callback_query, "navigate")
        q = query("ui:admincups", user=999)
        await navigate(q, State())
        q.answer.assert_awaited_once()
        q.message.answer.assert_not_awaited()

    async def test_player_home(self):
        navigate = handler(bot.dp.callback_query, "navigate")
        q = query("ui:cups:0", user=999)
        await navigate(q, State())
        q.message.answer.assert_awaited_once()

    async def test_format_and_channel_permissions(self):
        navigate = handler(bot.dp.callback_query, "navigate")
        submit = handler(bot.dp.message, "input_value")
        state = State()
        await navigate(query("ui:cupsize:2"), state)
        await submit(message("Allies Cup", user=42), state)
        cup = next(t for t in bot.store.tournaments() if t["name"] == "Allies Cup")
        self.assertEqual(cup["team_size"], 2)
        q = query("ui:channel", user=999)
        await navigate(q, State())
        q.message.answer.assert_not_awaited()
