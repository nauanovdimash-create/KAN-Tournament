import tempfile
import unittest
from pathlib import Path

from teams import TeamStore, parse_player


class TeamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.sqlite3"
        self.store = TeamStore(self.path)
        self.players = [parse_player(f"Player {n}") for n in range(1, 6)]

    def test_parse(self):
        self.assertEqual(parse_player("Test Name 123"), {"nick": "Test Name", "id": "123"})
        for value in (None, "", "Name abc", "Name", "Name １２３"):
            self.assertIsNone(parse_player(value))

    def test_persistence_and_notifications(self):
        team_id = self.store.save("Alpha", self.players, 123, "captain")
        reopened = TeamStore(self.path)
        self.assertEqual(reopened.by_owner(123)["players"], self.players)
        self.assertEqual(reopened.pending()[0]["id"], team_id)
        reopened.mark_sent(team_id)
        self.assertEqual(reopened.pending(), [])

    def test_duplicates(self):
        self.store.save("Alpha", self.players, 123, None)
        with self.assertRaises(ValueError):
            self.store.save("ALPHA", self.players, 456, None)
        with self.assertRaises(ValueError):
            self.store.save("Beta", self.players, 123, None)
        with self.assertRaises(ValueError):
            self.store.save("Beta", [self.players[0]] * 5, 456, None)

    def test_review(self):
        team_id = self.store.save("Alpha", self.players, 123, None)
        self.assertEqual(self.store.list_teams(pending_only=True)[0]["id"], team_id)
        self.assertEqual(self.store.review(team_id, "approved")["status"], "approved")
        self.assertEqual(self.store.list_teams(pending_only=True), [])
        self.assertIsNone(self.store.review(team_id, "rejected"))
        self.assertEqual(self.store.by_owner(123)["status"], "approved")

    def test_tournament_lifecycle(self):
        team = self.store.save("Alpha", self.players, 123, None, "telegram-file-id")
        tournament = self.store.create_tournament("KAN 1")
        self.assertFalse(self.store.add_entry(tournament, team))
        self.store.review(team, "approved")
        self.assertTrue(self.store.add_entry(tournament, team))
        self.assertFalse(self.store.add_entry(tournament, team))
        self.assertEqual(self.store.participants(tournament)[0]["logo"], "telegram-file-id")
        self.store.update_team(team, "name", "Beta")
        self.store.update_team(team, "points", 12)
        self.assertEqual(self.store.ranking()[0]["points"], 12)
        self.store.update_team(team, "status", "archived")
        self.assertEqual(self.store.participants(tournament), [])
        self.store.update_team(team, "status", "pending")
        self.store.review(team, "approved")
        self.assertTrue(self.store.remove_entry(tournament, team))
        self.store.set_tournament_active(tournament, False)
        self.assertFalse(self.store.add_entry(tournament, team))
        self.assertEqual(self.store.tournaments(), [])

    def test_archive_allows_new_registration(self):
        old = self.store.save("Alpha", self.players, 123, None)
        self.store.review(old, "approved")
        tournament = self.store.create_tournament("KAN 1")
        self.store.add_entry(tournament, old)
        self.assertTrue(self.store.archive_team(old))
        self.assertIsNone(self.store.by_owner(123))
        self.assertFalse(self.store.name_exists("Alpha"))
        self.assertEqual(self.store.participants(tournament), [])
        new = self.store.save("Alpha", self.players, 123, None)
        with self.assertRaises(ValueError):
            self.store.restore_team(old)
        self.assertTrue(self.store.delete_team(new))
        self.assertTrue(self.store.restore_team(old))
        self.assertEqual(self.store.by_owner(123)["status"], "pending")
        self.assertTrue(self.store.delete_team(old))
        self.assertIsNone(self.store.get_team(old))


if __name__ == "__main__":
    unittest.main()
