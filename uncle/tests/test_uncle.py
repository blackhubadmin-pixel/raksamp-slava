"""Прогон без сети. Нужен скачанный движок (rakbot.ENGINE или PYRAKBR_DIR)."""
import os
import struct
import sys
import unittest
from unittest import mock

import rakbot
from uncle import pilot, quest

ENGINE = os.environ.get("PYRAKBR_DIR") or str(rakbot.ENGINE)


@unittest.skipUnless(os.path.isfile(os.path.join(ENGINE, "bot.py")), "нет движка")
class UncleTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, ENGINE)
        from logic.managers import PlayerInfo
        from samp.packets import PacketBuilder, RPCBuilder
        self.player = PlayerInfo(0)
        self.session, self.api = mock.Mock(), mock.Mock()
        self.session.players.bot = self.player
        self.api.getbotsyncstate.side_effect = lambda: self.player.sync_state
        self.api.getbotposition.side_effect = self.player.get_position
        self.api.getbotinterior.return_value = 0
        self.api.getallpickups.return_value = {}
        self.api.getbottargetposition.return_value = None
        self.uncle = pilot.UncleSlava(self.session, self.api, PacketBuilder, RPCBuilder, lambda _: None)

    def goal(self, text):
        self.uncle.on_json(39, {"o": 1, "mq": text})

    def sent(self, name):
        return [c.args[0] for c in self.session._sender.send.call_args_list
                if name in c.kwargs.values()]

    def test_first_car_route_is_replayed_to_the_end(self):
        from samp.sync import PlayerSyncScheduler
        self.session.sync = PlayerSyncScheduler()
        route = quest.load_car_route()
        self.player.set_current_vehicle(7)
        self.player.sync_state = "vehicle"
        self.player.update_position(*struct.unpack_from("<3f", route[0][1], 25))
        clock = [100.0]
        with mock.patch("time.monotonic", lambda: clock[0]):
            self.goal("Отправиться в магазин '24/7'")
            for _ in range(3000):
                clock[0] += pilot.TICK
                self.uncle.tick(clock[0])
                if _ == 1500:  # без звонка rip держит машину перед концом
                    self.assertFalse(self.uncle.state["route_done"])
                    self.uncle.state["stage7_call_sent"] = True
        self.assertTrue(self.uncle.state["route_done"])
        frames = self.sent("vehicle_sync")
        self.assertEqual(struct.unpack_from("<H", frames[-1], 1)[0], 7)
        self.assertEqual(frames[-1][25:37], route[-1][1][25:37])
        self.assertTrue(self.session.sync.enabled)

    def test_does_not_start_sync_during_handshake(self):
        from samp.sync import PlayerSyncScheduler
        self.session.sync = PlayerSyncScheduler()  # как в движке: до входа выключен
        self.uncle.tick(1000.0)
        self.assertFalse(self.session.sync.enabled)

    def test_bot_can_walk_after_first_goal_without_spawn_rpc(self):
        from samp.sync import PlayerSyncScheduler
        sync = self.session.sync = PlayerSyncScheduler()
        sync.session = self.session
        self.api.getbotposition.side_effect = lambda: (2760.0, -2441.0, 21.8)
        self.api.getall3dtextlabels.return_value = {}
        self.api.MoveToCoord.side_effect = lambda *a, **k: self.walked.append(a)
        self.walked = []
        self.goal("Подойти к дяде Славе")
        self.uncle.tick(1000.0)
        self.uncle.tick(1002.0)
        self.assertTrue(sync.enabled)
        self.assertTrue(self.walked)

    def test_npc_reply_and_interact_rpc(self):
        self.goal("Подойти к дяде Славе")
        self.player.update_position(*pilot.UNCLE)
        self.api.getall3dtextlabels.return_value = {}
        self.uncle.tick(1e9)
        self.uncle.tick(1e9 + 2)
        self.assertEqual(len(self.sent("picked_up_interact")), 1)
        self.uncle.on_json(63, {"o": 1, "b": [{"bk": 0}]})
        self.assertEqual(self.uncle.state["reply"][:2], (63, {"bk": 0}))

    def test_every_recorded_route_loads(self):
        for name in os.listdir(os.path.dirname(quest.__file__)):
            if name.endswith(".bin"):
                self.assertGreater(len(quest.load_car_route(name)), 100, name)

    def test_repair_kit_is_bought_without_cashier_pickup(self):
        self.player.update_position(*pilot.CASHIER)
        self.api.getbotinterior.return_value = 1
        clock = [100.0]
        with mock.patch("time.monotonic", lambda: clock[0]):
            self.goal("Купить ремонтный набор")
            self.api.sendchat.side_effect = lambda _: self.uncle.on_dialog(
                "Магазин 24/7", "1. Аптечка\t300 руб\n2. Ремонтный набор\t400 руб", 2)
            for _ in range(300):
                clock[0] += pilot.TICK
                self.uncle.tick(clock[0])
        replies = [c.args[1] for c in self.session.send_json.call_args_list if c.args[0] == 10]
        self.assertEqual(replies, [{"r": 1, "i": "2. Ремонтный набор", "l": 1}])
