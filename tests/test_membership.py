"""Regression tests for the read-only Cast membership action.

Run with python -m unittest discover -s tests in a Home Assistant environment
with the Google Cast dependencies installed. No hardware or network is needed.
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from uuid import UUID

from homeassistant import loader
from homeassistant.core import Context, HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import condition, script, trigger
from homeassistant.helpers import config_validation as cv
from pychromecast.const import CAST_TYPE_AUDIO, CAST_TYPE_GROUP

from custom_components.cast_group_sync import async_setup
from custom_components.cast_group_sync.const import DOMAIN
from custom_components.cast_group_sync.session import CastSessions


def receiver(app, session):
    """An endpoint with only the fields the integration reads."""
    return NS(
        status=NS(app_id=app, session_id=session),
        socket_client=NS(is_connected=True, stop=NS(is_set=lambda: False)),
        is_idle=False,
        cast_info=NS(friendly_name="Group"),
        media_controller=NS(
            status=NS(player_state="PLAYING", last_updated=datetime.now(UTC))
        ),
    )


def example():
    """Two independent groups share a speaker. It follows the smaller one."""
    music = receiver("radio", "first-session")
    book = receiver("audiobook", "second-session")
    stock = {}
    for i in range(1, 12):
        group = i in (10, 11)
        if group:
            cast = music if i == 10 else book
        else:
            cast = receiver(
                "audiobook" if i >= 7 else "radio",
                "second-session" if i >= 7 else "first-session",
            )
        stock[UUID(int=i)] = NS(
            entity_id=f"media_player.{'group' if group else 'speaker'}_{i}",
            available=True,
            _cast_info=NS(
                uuid=UUID(int=i),
                cast_info=NS(
                    cast_type=CAST_TYPE_GROUP if group else CAST_TYPE_AUDIO,
                    model_name="Group" if group else "Speaker",
                ),
            ),
            _chromecast=cast,
            media_status=None,
            media_status_received=None,
        )
    sessions = CastSessions(NS())
    sessions._stock_entities = lambda: stock
    sessions._registered_uuids = lambda: set(stock)
    raw = {
        UUID(int=10): {
            "chromecast": music,
            "listener": NS(_mz=NS(members=[UUID(int=i).hex for i in range(1, 8)])),
        },
        UUID(int=11): {
            "chromecast": book,
            "listener": NS(_mz=NS(members=[str(UUID(int=i)) for i in range(7, 10)])),
        },
    }
    entry = NS(runtime_data=NS(multizone_manager=NS(_groups=raw)))
    sessions._cast_entry = lambda: entry
    return sessions, stock, raw


def registry():
    return NS(
        async_get=lambda entity_id: (
            NS(unique_id=UUID(int=int(entity_id.rsplit("_", 1)[-1])).hex)
            if entity_id[-1].isdigit()
            else None
        ),
        async_get_entity_id=lambda domain, platform, uid: (
            f"media_player.synced_{UUID(uid).int}"
        ),
    )


SHARED = "media_player.speaker_7"


class MembershipTest(TestCase):
    def setUp(self):
        self.sessions, self.stock, self.raw = example()
        self.peer = self.stock[UUID(int=7)]._chromecast
        self.book = self.raw[UUID(int=11)]
        self.enterContext(
            patch(
                "custom_components.cast_group_sync.session.er.async_get",
                return_value=registry(),
            )
        )

    def test_audible_overlap(self):
        """The listener heard the book even though the wrapper selected music."""
        before = self.sessions.session_for(UUID(int=7))
        self.assertEqual(len(before.members), 7)
        self.assertIs(before.source, self.raw[UUID(int=10)]["chromecast"])
        data = self.sessions.membership()
        self.assertTrue(data["speakers"][SHARED]["overlap"])
        self.assertEqual(
            data["speakers"][SHARED]["synced_entity_id"], "media_player.synced_7"
        )
        music, book = data["groups"]
        self.assertEqual([len(g["members"]) for g in (music, book)], [7, 3])
        self.assertFalse(music["members"][SHARED]["session_match"])
        self.assertTrue(book["members"][SHARED]["session_match"])
        self.assertEqual(book["entity_id"], "media_player.group_11")
        self.assertNotIn("second-session", json.dumps(data))
        self.assertEqual(self.sessions.session_for(UUID(int=7)).members, before.members)

    def test_audible_follower_with_different_app_and_no_session_id(self):
        # The speaker was audible, but its local IDs didn't establish that.
        # A silent follower can produce the same report. Keep both claims.
        self.peer.status = NS(app_id="follower", session_id=None)
        data = self.sessions.membership()
        self.assertTrue(data["speakers"][SHARED]["overlap"])
        for group in data["groups"]:
            self.assertIsNone(group["members"][SHARED]["session_match"])
            self.assertFalse(group["members"][SHARED]["app_match"])
        self.assertEqual(
            self.sessions.session_for(UUID(int=7)).source,
            self.raw[UUID(int=10)]["chromecast"],
        )

    def test_handoff_and_missing_local_status(self):
        self.peer.status = None
        music, book = self.sessions.membership()["groups"]
        self.assertIsNone(book["members"][SHARED]["session_match"])
        self.assertIsNone(music["members"][SHARED]["app_match"])
        self.peer.status = self.raw[UUID(int=10)]["chromecast"].status
        music, book = self.sessions.membership()["groups"]
        self.assertTrue(music["members"][SHARED]["session_match"])
        self.assertFalse(book["members"][SHARED]["app_match"])
        self.assertIn(SHARED, book["members"])

    def test_idle_roster_not_a_second_running_app(self):
        self.book["chromecast"].is_idle = True
        data = self.sessions.membership()
        self.assertFalse(data["speakers"][SHARED]["overlap"])
        self.assertIn(SHARED, data["groups"][1]["members"])
        self.assertFalse(data["groups"][1]["app_running"])

    def test_disconnected_does_not_reuse_old_status(self):
        self.book["chromecast"].socket_client.is_connected = False
        group = self.sessions.membership()["groups"][1]
        self.assertFalse(group["connected"])
        self.assertIsNone(group["app_running"])
        self.assertIsNone(group["player_state"])
        self.assertIsNone(group["members"][SHARED]["session_match"])

    def test_unresolved_entries_and_renames(self):
        self.book["listener"]._mz.members.extend(["bad-id", UUID(int=555).hex])
        self.stock[UUID(int=7)].entity_id = "media_player.renamed"
        group = self.sessions.membership()["groups"][1]
        self.assertEqual(group["unresolved"], 2)
        self.assertIn("media_player.renamed", group["members"])
        self.assertNotIn(SHARED, group["members"])

    def test_feed_failure_is_not_empty_inventory(self):
        self.raw.clear()
        self.assertTrue(self.sessions.membership()["cast_feed_available"])
        self.sessions._cast_entry = lambda: None
        self.assertFalse(self.sessions.membership()["cast_feed_available"])

    def test_matching_app_does_not_resolve_competing_sessions(self):
        self.raw[UUID(int=10)]["chromecast"].status.app_id = "audiobook"
        data = self.sessions.membership()
        self.assertTrue(data["speakers"][SHARED]["overlap"])
        self.assertTrue(all(g["members"][SHARED]["app_match"] for g in data["groups"]))
        self.assertFalse(data["groups"][0]["members"][SHARED]["session_match"])

    def test_hub_is_not_silently_lost_without_display_support(self):
        hub = self.stock[UUID(int=9)]._cast_info.cast_info
        hub.cast_type = "cast"
        hub.model_name = "Google Nest Hub"
        data = self.sessions.membership()
        group = data["groups"][1]
        self.assertEqual(len(group["members"]) + group["unresolved"], 3)
        self.assertTrue(data["speakers"][SHARED]["overlap"])

    def test_pending_changes_and_duplicate_feeds(self):
        self.sessions._pending.append(object())  # Must not enter _apply_pending.
        self.sessions._tracked[UUID(int=11)] = NS(
            chromecast=receiver("radio", "third"),
            multizone=NS(members=[str(UUID(int=9))]),
        )
        data = self.sessions.membership()
        self.assertEqual(len(data["groups"]), 3)
        self.assertEqual(data["groups"][-1]["source"], DOMAIN)
        self.assertFalse(data["speakers"]["media_player.speaker_9"]["overlap"])

    def test_same_endpoint_with_conflicting_pair_reports(self):
        uid = UUID(int=11)
        self.sessions._tracked[uid] = NS(
            chromecast=receiver("radio", "third"),
            multizone=NS(members=[uid.hex]),
        )
        for _ in range(2):
            data = self.sessions.membership()
            self.assertNotIn("media_player.group_11", data["speakers"])
            self.assertEqual(sum(g["duplicate"] for g in data["groups"]), 2)
            self.assertTrue(data["speakers"][SHARED]["overlap"])
            first = self.book["listener"]._mz
            second = self.sessions._tracked[uid].multizone
            first.members, second.members = second.members, first.members

    def test_unreadable_roster_keeps_other_groups(self):
        for value in (None, []):
            self.book["listener"]._mz.members = value
            music, book = self.sessions.membership()["groups"]
            self.assertEqual(len(music["members"]), 7)
            self.assertEqual(book["members"], None if value is None else {})
        self.book["chromecast"].socket_client.stop.is_set = lambda: True
        del self.book["listener"]
        self.assertIsNone(self.sessions.membership()["groups"][1]["members"])
        self.assertEqual(len(self.sessions._stock_groups()), 1)
        del self.raw[UUID(int=11)]
        group = self.sessions.membership()["groups"][1]
        self.assertEqual(group["entity_id"], "media_player.group_11")
        self.assertIsNone(group["members"])

    def test_missing_multizone_entry_keeps_connected_receiver(self):
        del self.raw[UUID(int=11)]
        group = self.sessions.membership()["groups"][1]
        self.assertIsNone(group["members"])
        self.assertTrue(group["connected"])
        self.assertTrue(group["app_running"])
        self.assertEqual(group["player_state"], "PLAYING")

    def test_tracked_cache_cannot_hide_a_connected_stock_receiver(self):
        uid = UUID(int=11)
        del self.raw[uid]
        tracked = receiver("radio", "old-session")
        tracked.socket_client.is_connected = False
        self.sessions._tracked[uid] = NS(
            chromecast=tracked, multizone=NS(members=[UUID(int=7).hex])
        )
        reports = [
            g
            for g in self.sessions.membership()["groups"]
            if g["entity_id"] == "media_player.group_11"
        ]
        self.assertEqual(len(reports), 2)
        self.assertTrue(all(g["duplicate"] for g in reports))
        stock = next(g for g in reports if g["source"] == "cast")
        self.assertTrue(stock["connected"])
        self.assertIsNone(stock["members"])
        self.assertTrue(stock["app_running"])
        self.assertEqual(stock["player_state"], "PLAYING")

    def test_missing_listener_retains_receiver_evidence(self):
        del self.book["listener"]
        group = self.sessions.membership()["groups"][1]
        self.assertIsNone(group["members"])
        self.assertTrue(group["connected"])
        self.assertTrue(group["app_running"])
        self.assertEqual(group["player_state"], "PLAYING")

    def test_duplicate_stereo_pair_stays_one_output(self):
        uid = UUID(int=11)
        self.book["listener"]._mz.members = [uid.hex]
        self.sessions._tracked[uid] = NS(
            chromecast=receiver("pair", "paired"),
            multizone=NS(members=[str(uid)]),
        )
        self.raw[UUID(int=10)]["listener"]._mz.members.append(uid.hex)
        data = self.sessions.membership()
        self.assertIn("media_player.group_11", data["speakers"])
        self.assertIn("media_player.group_11", data["groups"][0]["members"])
        self.assertEqual(data["groups"][0]["unresolved"], 0)
        self.sessions._tracked[uid].chromecast.socket_client.is_connected = False
        data = self.sessions.membership()
        self.assertIn("media_player.group_11", data["speakers"])
        self.assertEqual(data["groups"][0]["unresolved"], 0)

    def test_anonymous_reports_have_snapshot_local_references(self):
        del self.stock[UUID(int=11)]
        for n in (11, 12):
            self.sessions._tracked[UUID(int=n)] = NS(
                chromecast=receiver("radio", "anonymous"),
                multizone=NS(members=[UUID(int=7).hex]),
            )
        _, stock, duplicate, other = self.sessions.membership()["groups"]
        self.assertIsNone(stock["entity_id"])
        self.assertEqual(stock["endpoint"], duplicate["endpoint"])
        self.assertNotEqual(stock["endpoint"], other["endpoint"])

    def test_direct_group_status_only(self):
        old = datetime(2020, 1, 1, tzinfo=UTC)
        self.book["chromecast"].media_controller.status.last_updated = old
        self.assertEqual(
            self.sessions.membership()["groups"][1]["media_updated_at"], old.isoformat()
        )
        self.book["chromecast"].media_controller.status = None
        self.stock[UUID(int=7)].media_status = NS(player_state="PLAYING")
        self.assertIsNone(self.sessions.membership()["groups"][1]["player_state"])

    def test_dynamic_group_and_stereo_pair(self):
        self.book["listener"]._mz.members = [UUID(int=11).hex]
        self.sessions._tracked[UUID(int=12)] = NS(
            chromecast=receiver("radio", "third"),
            multizone=NS(members=[str(UUID(int=11))]),
        )
        data = self.sessions.membership()
        self.assertIn("media_player.group_11", data["speakers"])
        self.assertEqual(len(data["groups"]), 2)
        self.assertTrue(data["groups"][1]["dynamic"])
        self.assertIsNone(data["groups"][1]["entity_id"])


class ActionTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = HomeAssistant("/nonexistent/membership-test")
        self.entries = [NS(runtime_data=NS(membership=lambda: {"groups": []}))]
        self.hass.config_entries = NS(async_loaded_entries=lambda domain: self.entries)
        await async_setup(self.hass, {})

    async def call(self, context=None):
        return await self.hass.services.async_call(
            DOMAIN,
            "get_membership",
            blocking=True,
            return_response=True,
            context=context,
        )

    async def test_response_and_reload(self):
        self.assertIs(
            self.hass.services.supports_response(DOMAIN, "get_membership"),
            SupportsResponse.ONLY,
        )
        self.assertEqual(await self.call(), {"groups": []})
        self.entries.clear()
        with self.assertRaises(HomeAssistantError):
            await self.call()
        self.entries.append(NS(runtime_data=NS(membership=lambda: {"new": True})))
        self.assertEqual(await self.call(), {"new": True})

    async def test_automation_response_variable(self):
        loader.async_setup(self.hass)
        await trigger.async_setup(self.hass)
        await condition.async_setup(self.hass)
        self.entries[0].runtime_data = example()[0]
        steps = cv.SCRIPT_SCHEMA(
            [
                {
                    "action": "cast_group_sync.get_membership",
                    "response_variable": "cast",
                },
                {
                    "variables": {
                        "claims": (
                            "{{ cast.groups | selectattr('app_running', 'eq', true) "
                            "| selectattr('members', 'mapping') "
                            "| selectattr('members', 'contains', 'media_player.speaker_7') "
                            "| map(attribute='endpoint') | unique | list }}"
                        )
                    }
                },
            ]
        )
        actions = await script.async_validate_actions_config(self.hass, steps)
        runner = script.Script(self.hass, actions, "Check groups", "automation")
        with patch(
            "custom_components.cast_group_sync.session.er.async_get",
            return_value=registry(),
        ):
            result = await runner.async_run(context=Context())
        self.assertTrue(result.variables["cast"]["speakers"][SHARED]["overlap"])
        self.assertCountEqual(
            result.variables["claims"],
            [0, 1],
        )

    async def test_access(self):
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=NS(is_admin=False)))
        with self.assertRaises(Unauthorized):
            await self.call(Context(user_id="not-admin"))
        self.hass.auth.async_get_user.return_value = NS(is_admin=True)
        self.assertEqual(await self.call(Context(user_id="admin")), {"groups": []})
