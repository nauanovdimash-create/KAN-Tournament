import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_bot import bot, State, message
from navigation import route_reply, has_reply_action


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

    async def test_native_keyboard_routes(self):
        msg = message("🏆 Турниры", user=777)
        markup = bot.nav_home(msg.from_user)
        self.assertEqual(markup.keyboard[0][0].text, "🏆 Турниры")
        self.assertTrue(await has_reply_action(msg))
        await route_reply(msg, State(), bot.nav_navigate)
        msg.answer.assert_awaited_once()

    async def test_delete_tournament_requires_admin_confirmation(self):
        navigate = handler(bot.dp.callback_query, "navigate")
        tid = bot.store.create_tournament("Delete test")
        await navigate(query(f"ui:eventdelconfirm:{tid}", user=999), State())
        self.assertIsNotNone(bot.store.tournament(tid))
        await navigate(query(f"ui:eventdelete:{tid}"), State())
        self.assertIsNotNone(bot.store.tournament(tid))
        await navigate(query(f"ui:eventdelconfirm:{tid}"), State())
        self.assertIsNone(bot.store.tournament(tid))

    async def test_player_home(self):
        navigate = handler(bot.dp.callback_query, "navigate")
        q = query("ui:cups:0", user=999)
        await navigate(q, State())
        q.message.answer.assert_awaited_once()

    async def test_format_and_channel_permissions(self):
        navigate = handler(bot.dp.callback_query, "navigate")
        submit = handler(bot.dp.message, "input_value")
        state = State()
        bot.competition.set_setting("channel_id", "-100123", 42)
        await navigate(query("ui:eventnew"), state)
        await submit(message("Allies Cup", user=42), state)
        await navigate(query("ui:cupsize:2"), state)
        await navigate(query("ui:eventskip"), state)
        await navigate(query("ui:eventduration:60"), state)
        await navigate(query("ui:eventdelay:15"), state)
        publish = query("ui:eventpublish")
        publish.message.bot.get_me = AsyncMock(return_value=SimpleNamespace(username="TestBot"))
        await navigate(publish, state)
        cup = next(t for t in bot.store.tournaments() if t["name"] == "Allies Cup")
        self.assertEqual(cup["team_size"], 2)
        self.assertTrue(cup["registration_until"])
        publish.message.bot.send_message.assert_awaited_once()
        q = query("ui:channel", user=999)
        await navigate(q, State())
        q.message.answer.assert_not_awaited()
