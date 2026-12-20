"""Several Claude Code and Codex sessions share one room and its order."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from process_support import SOCKET_TMP, cleanup_temporary

SOURCE = Path(__file__).parents[1] / "plugins/claude/mcp/session.py"


def posts(delivery):
    return [m for m in json.loads(delivery.split("\n", 1)[1])["messages"] if "text" in m]


class RoomTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        sys.path.insert(0, str(SOURCE.parent))
        self.addCleanup(sys.path.remove, str(SOURCE.parent))
        spec = importlib.util.spec_from_file_location("acdc_rooms", SOURCE)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory(dir=SOCKET_TMP)
        self.addCleanup(cleanup_temporary, self.temp)
        self.root = Path(self.temp.name) / "s"
        # Each session's own user inputs, as its native transcript would show them.
        self.inputs = {}
        evidence = patch.object(
            self.module,
            "recent_requests",
            lambda agent, thread: {"requests": list(self.inputs.get(thread, []))},
        )
        evidence.start()
        self.addCleanup(evidence.stop)
        self.queued = []

        async def queue(thread, text):
            self.queued.append((thread, text))

        codex = patch.object(self.module, "queue_codex", queue)
        codex.start()
        self.addCleanup(codex.stop)
        self.lead = await self.session("claude", "11111111-1111-1111-1111-111111111111")
        self.codex = await self.session("codex", "22222222-2222-2222-2222-222222222222")
        self.critic = await self.session("claude", "33333333-3333-3333-3333-333333333333")
        self.inputs[self.lead.thread_id] = ["Discuss the design with both of them."]

    async def session(self, agent, session_id):
        relay = self.module.SessionRelay(self.root, agent, "/w", session_id, os.getpid())
        await relay.start()
        self.addAsyncCleanup(relay.close)
        return relay

    async def gather_room(self):
        await self.lead.connect(self.codex.id)
        await self.lead.connect(self.critic.id)

    async def test_three_sessions_share_one_room_and_one_order(self):
        await self.gather_room()
        self.assertEqual({self.lead.room, self.codex.room, self.critic.room}, {self.lead.room})
        await self.lead.send(["all"], "Proposal A")
        await self.codex.send([self.critic.id], "A breaks on Windows")
        [first] = self.queued
        self.assertEqual([p["text"] for p in posts(first[1])], ["Proposal A"])
        critic = [p["text"] for p in posts(await self.critic.take())]
        self.assertEqual(critic, ["Proposal A", "A breaks on Windows"])

    async def test_only_named_members_wake_but_all_read_in_order_later(self):
        await self.gather_room()
        await self.lead.send([self.critic.id], "Critic, review A")
        self.assertEqual(self.queued, [])
        self.assertTrue(self.critic.woken.is_set())
        await self.critic.send([self.lead.id], "A is fine")
        await self.lead.send([self.codex.id], "Codex, implement A")
        [(thread, delivery)] = self.queued
        self.assertEqual(thread, self.codex.thread_id)
        self.assertEqual(
            [p["text"] for p in posts(delivery)],
            ["Critic, review A", "A is fine", "Codex, implement A"],
        )

    async def test_more_than_two_members_must_name_who_answers(self):
        await self.gather_room()
        with self.assertRaisesRegex(ValueError, "name who should answer"):
            await self.lead.send(None, "anyone?")
        with self.assertRaisesRegex(ValueError, "Not in this room"):
            await self.lead.send(["claude-00000000-0000-0000-0000-000000000000"], "you?")
        self.assertEqual(self.module.read_events(self.root, self.lead.room)[-1]["kind"], "join")

    async def test_a_late_member_is_woken_only_for_new_posts_and_can_read_history(self):
        await self.lead.connect(self.codex.id)
        await self.lead.send(None, "Earlier decision")
        self.queued.clear()
        await self.lead.connect(self.critic.id)
        self.assertFalse(self.critic.woken.is_set())
        history = self.critic.read_room(0)
        self.assertEqual([m.get("text") for m in history["messages"] if "text" in m], ["Earlier decision"])
        await self.lead.send([self.critic.id], "Your view?")
        self.assertEqual([p["text"] for p in posts(await self.critic.take())], ["Your view?"])

    async def test_agent_posts_stop_waking_until_a_user_speaks(self):
        with patch.object(self.module, "AGENT_POST_LIMIT", 3):
            await self.lead.connect(self.critic.id)
            await self.lead.send(None, "1")  # Preceded by the lead user's request.
            await self.critic.send(None, "2")
            await self.lead.send(None, "3")
            stalled = await self.critic.send(None, "4")
            self.assertEqual(stalled["woken"], {})
            self.assertIn("Ask your user", stalled["notice"])
            status = await self.lead.status()
            self.assertEqual(status["room"]["agent_posts_left"], 0)
            self.inputs[self.critic.thread_id] = ["Keep going, critic."]
            resumed = await self.critic.send(None, "5")
            self.assertEqual(resumed["woken"], {self.lead.id: "accepted"})

    async def test_the_room_outlives_its_starter_who_stays_its_authority(self):
        await self.gather_room()
        await self.lead.disconnect()
        self.assertEqual(self.codex.room, self.critic.room)
        result = await self.critic.send(None, "Still here")
        self.assertEqual(result["woken"], {self.codex.id: "queued"})
        status = await self.critic.status()
        self.assertEqual(status["room"]["started_by"], self.lead.id)
        self.assertEqual(
            status["user_request_evidence"]["requests"],
            ["Discuss the design with both of them."],
        )
        self.assertEqual(
            [m["id"] for m in status["room"]["members"]], [self.codex.id, self.critic.id]
        )

    async def test_reading_the_room_pages_through_long_history(self):
        await self.lead.connect(self.critic.id)
        for n in range(4):
            await self.lead.send(None, f"{n}" + "가" * 4000)
        texts, since = [], 0
        while since is not None:
            page = self.critic.read_room(since)
            texts.extend(m["text"][0] for m in page["messages"] if "text" in m)
            since = page["next_since"]
        self.assertEqual(texts, ["0", "1", "2", "3"])

    async def test_a_session_in_another_room_cannot_be_pulled_in(self):
        await self.lead.connect(self.codex.id)
        with self.assertRaisesRegex(ValueError, "another room"):
            await self.critic.connect(self.codex.id)
        self.assertIsNone(self.critic.room)
        self.assertEqual(self.codex.room, self.lead.room)


if __name__ == "__main__":
    unittest.main()
