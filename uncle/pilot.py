"""Заменяет живой клиент, на который рассчитан rip: ходит, садится в машину,
подаёт команды этапам и тактует поездки собственным потоком."""
import json
import math
import re
import struct
import threading
import time
from collections import deque
from pathlib import Path

from . import quest
from .compat import BrRpc

TICK = 0.03  # поездкам нужно не меньше ~18 кадров в секунду
TRACKS = json.loads((Path(__file__).parent / "walk_paths.json").read_text(encoding="utf-8"))
PATHS = {key: [tuple(p) for p in row["points"]] for key, row in TRACKS.items()}
SHOP_DOOR = [(2750.61, -2419.57, 20.90)]  # запасная точка, если дверь неизвестна
UNCLE = (2749.39, -2441.68, 21.81)
KIOSK = (2744.19, -2429.08, 21.8)
PARKING = (2747.95, -2424.09, 21.8)
CASHIER = (1547.13, 414.24, 1001.04)
SHOP_EXIT = (1544.05, 416.30, 1001.04)
CANISTER = (2241.57, -1783.60, 21.76)
DOOR2 = (2241.66, -1796.44, 21.76)
LOCKER = (540.51, 515.35, 1000.31)
ON_FOOT = {1, 2, 3, 4, 8, 9, 10, 16, 17, 18, 19, 23, 24, 25, 26, 27}
ENTER_CAR = {5, 11, 20, 28}


class _Events(dict):
    def on(self, name, fn):
        self[name] = fn


class UncleSlava:
    def __init__(self, session, api, packet_builder, rpc_builder, log):
        self.session, self.api = session, api
        self.packets, self.rpcs, self._log = packet_builder, rpc_builder, log
        self.lock = threading.RLock()
        self._halt = threading.Event()
        self.journal = deque(maxlen=150)  # переживает переподключения
        self.beat_at = 0.0
        self.thread = None
        self.reset()

    # ---- интерфейс, который ожидает quest.py ----
    def log(self, text):
        line = f"{time.strftime('%H:%M:%S')} {str(text)[:400]}"
        with self.lock:
            self.journal.append(line)
        self._log(line)

    def send_br_rpc(self, rpc_id, payload):
        name = "picked_up_pickup" if rpc_id == BrRpc.PICKED_UP_PICKUP else "picked_up_interact"
        packet = self.packets.rpc(self.rpcs.create(rpc_id, payload))
        self.session._sender.send(packet, rpc_name=name)

    def send_br_interface(self, gui, data, **_delivery):
        # Незнакомое имя пакета движок шлёт как RELIABLE, канал 0 — как в rip.
        self.session.send_json(gui, data, packet_name="interface_uncle")

    def send_to_br(self, packet, **_delivery):
        position = struct.unpack_from("<3f", packet, 25)
        if self.state["route_done"] and position == self.last_frame:
            return  # маршрут кончился, дальше синхронизацию ведёт движок
        self.session.sync.enabled = False
        self.frame_at = time.monotonic()
        self.last_frame = position
        self.session.players.bot.update_position(*position)
        self.session._sender.send(bytes(packet), packet_name="vehicle_sync")

    # ---- жизненный цикл ----
    def reset(self):
        with self.lock:
            self.events = _Events()
            self.state = quest.setup(self, self.events)
            self.stage = -1
            self.since = self.next_action = self.frame_at = 0.0
            self.step = self.car = self.path = None
            self.last_frame = self.interior = self.parked = None
            self.frozen = False
            self.checkpoint = None

    def start(self):
        self.thread = threading.Thread(target=self._run, name="uncle-slava", daemon=True)
        self.thread.start()

    def stop(self):
        self._halt.set()

    def _run(self):
        while not self._halt.wait(TICK):
            try:
                if self.session.connected:
                    with self.lock:
                        self.tick(time.monotonic())
            except Exception as exc:
                self.log(f"[UNCLE] ошибка: {type(exc).__name__}: {exc}")
                self._halt.wait(1.0)

    @property
    def done(self):
        return bool(self.state["final_reward_seen"])

    def status(self):
        with self.lock:
            return {"stage": self.state["stage"], "total": len(quest.GOALS),
                    "goal": self.state["goal"], "done": self.done, "log": list(self.journal)}

    # ---- входящие события ----
    def attach(self, emitter):
        def on_freeze(api, value):
            self.frozen = bool(value)

        def on_checkpoint(api, x, y, z, radius):
            self.checkpoint = (x, y, z)

        def on_checkpoint_off(api):
            self.checkpoint = None

        def on_disconnect(api):
            self.log(f"[UNCLE] связь закрыта на этапе {self.state['stage']}: {self.state['goal']}")
            self.reset()

        emitter.on("onReceiveJSON", sync=True)(lambda api, gui, data: self.on_json(gui, data))
        emitter.on("onShowDialog", sync=True)(
            lambda api, dialog_id, style, title, info, *_: self.on_dialog(title, info, style))
        emitter.on("OnFreeze", sync=True)(on_freeze)
        emitter.on("OnSetCheckpoint", sync=True)(on_checkpoint)
        emitter.on("OnDisableCheckpoint", sync=True)(on_checkpoint_off)
        emitter.on("disconnect", sync=True)(on_disconnect)

    def on_json(self, interface_id, data):
        if isinstance(data, dict):
            with self.lock:
                self.events["OnPacketBRReceive"]({"screen": {"interface_id": interface_id, "json": data}})

    def on_dialog(self, title, info, style=None):
        def clean(value):
            return re.sub(r"\{[0-9A-Fa-f]{6,8}\}", "", str(value or ""))
        with self.lock:
            self.log(f"[UNCLE] диалог: {clean(title)!r} | {clean(info)[:200]!r}")
            self.events["OnRpcBRReceive"](BrRpc.SCR_DIALOG_BOX,
                                          {"dialog_title": clean(title), "dialog_info": clean(info),
                                           "dialog_style": style})

    # ---- такт ----
    def tick(self, now):
        api, state = self.api, self.state
        bot = self.session.players.bot
        interior = api.getbotinterior()
        if interior != self.interior:
            if self.interior is not None and interior in (0, 1):
                self.events["OnRpcBRReceive"](BrRpc.SCR_SET_INTERIOR, bytes([interior]))
            self.interior = interior
        state["pickups"] = {pid: (row["x"], row["y"], row["z"])
                            for pid, row in api.getallpickups().items()}
        self.events["OnPacketBRReceive"]({})  # таймеры ответов
        sync = api.getbotsyncstate()
        if sync == "vehicle":
            self.parked = api.getbotposition()  # где окажется машина после выхода
            if not self.frozen:
                self.events["OnPacketSAMPReceive"]({"body": self.packets.vehicle_sync(bot)})
        elif sync == "onfoot":
            self.events["OnPacketSAMPReceive"]({"body": self.packets.player_sync(bot)})
        # Движок включает синхронизацию только после RPC spawn, а в обучении его может не быть.
        # Пришло задание — мы уже в игре; до этого не трогаем (иначе ломается подключение).
        if state["stage"] and not self.session.sync.enabled and now - self.frame_at > 0.5:
            self.session.sync.start()
            self.log("[UNCLE] синхронизация игрока включена")

        stage = state["stage"]
        if stage != self.stage:
            self.stage, self.since, self.step = stage, now, None
            self.next_action = now + 1.0
            state["job"] = False
            if stage and api.getbottargetposition() is not None:
                api.StopMoveToCoord()
        if now - self.beat_at >= 15:
            self.beat_at = now
            position = ", ".join(f"{v:.1f}" for v in api.getbotposition())
            self.log(f"[UNCLE] этап {stage} | {sync} | interior {interior} | позиция {position}"
                     f" | заморожен {self.frozen} | пикапов {len(state['pickups'])}")
        if not state["paused"] and not self.frozen and not self.done:
            self.act(stage, sync, interior, now)

    def every(self, now, seconds):
        if now < self.next_action:
            return False
        self.next_action = now + seconds
        return True

    def command(self, name):
        self.events["OnCommand"](name, "")

    def walk(self, point, radius=0.6):
        """True, когда дошли."""
        position = self.api.getbotposition()
        if math.dist(position, point) <= radius:
            return True
        if self.api.getbottargetposition() is None and math.dist(position, point) <= 80:
            self.api.MoveToCoord(*point, mode="walk", completion_distance=radius * 0.7,
                                 stop_on_dialog=True)
        return False

    def follow(self, key, radius=0.8):
        points = PATHS[key]
        if self.step is None or self.path != key:
            self.path = key
            position = self.api.getbotposition()
            self.step = min(range(len(points)), key=lambda i: math.dist(position, points[i]))
        while self.walk(points[self.step], radius):
            if self.step == len(points) - 1:
                return True
            self.step += 1
        return False

    def press_pickup(self):
        position = self.api.getbotposition()
        near = [(math.dist(position, p), pid) for pid, p in self.state["pickups"].items()]
        if near and min(near)[0] <= 2.0:
            self.api.SendPickup(min(near)[1])

    def act(self, stage, sync, interior, now):
        state = self.state
        if sync == "vehicle":
            arrived = state["route_done"] and state["skip_trip_accepted"]
            leave = stage in ON_FOOT and (stage != 23 or arrived or now - self.since > 120)
            if stage == 29:
                leave = arrived or state["route_skip"]
            if leave and self.every(now, 4.0):
                self.api.setbotvehicle(0)
                self.step = None
            return
        if sync != "onfoot":
            return
        if stage in ENTER_CAR:
            self.enter_car(now)
        elif stage in (1, 3, 29):
            if self.walk(self.uncle(), 1.5) and self.every(now, 6.0) and not state["reply"]:
                self.command("tutorial_interact")
        elif stage == 2:
            if self.walk(KIOSK) and self.every(now, 5.0):
                self.command("tutorial_pickup")
        elif stage == 4:
            if self.walk(PARKING) and self.every(now, 4.0) and not state["reply"]:
                self.command("tutorial_pickup")
                self.command("tutorial_interact")
        elif stage in (8, 18):
            self.shop(stage, interior, now)
        elif stage == 9:
            if self.every(now, 8.0) and not state["reply"]:
                self.api.open_inventory()
        elif stage in (10, 19):
            target = SHOP_EXIT
            if interior and self.walk(target, 1.0) and self.every(now, 8.0):
                self.command("tutorial_pickup")
        elif stage == 16:
            if self.follow("canister") and self.walk(CANISTER, 0.4) and self.every(now, 6.0):
                self.command("tutorial_pickup")
        elif stage == 17:
            if not interior and self.follow("second_door") and self.every(now, 6.0):
                self.command("tutorial_pickup")
        elif stage == 23:
            if not interior and self.follow("mine_door") and self.every(now, 5.0):
                self.press_pickup()
        elif stage == 24:
            if state.get("job"):
                self.follow("ore")
            elif self.follow("locker") and self.walk(LOCKER, 0.6) and self.every(now, 6.0):
                self.command("tutorial_pickup")
        elif stage in (25, 26, 27):
            key = {25: "belt", 26: "foreman", 27: "mine_exit"}[stage]
            if interior and self.follow(key) and self.every(now, 5.0):
                self.press_pickup()

    def uncle(self):
        for label in self.api.getall3dtextlabels().values():
            text = re.sub(r"\{[0-9A-Fa-f]{6,8}\}", "", str(label.get("text", ""))).casefold()
            if "дядя слава" in text and label.get("attached_vehicle_id") == 65535:
                return tuple(label[k] for k in ("x", "y", "z"))
        return UNCLE

    def shop(self, stage, interior, now):
        if not interior:
            if stage == 8:
                door = self.checkpoint
                if door is None or math.dist(door, self.api.getbotposition()) > 40:
                    door = SHOP_DOOR[0]
                if self.walk(door, 1.0) and self.every(now, 5.0):
                    self.press_pickup()
            return
        if not self.walk(CASHIER, 1.2) or self.state["reply"]:
            return
        sent = self.state["medkit_sent_at"]
        if sent:
            if now - sent > 10:  # цель не сменилась: покупка не прошла, пробуем ещё раз
                self.log("[UNCLE] покупка не подтверждена, повторяю")
                self.state["medkit_sent_at"] = self.state["shop_dialog_at"] = 0.0
                self.state["repeat_pickup_count"] = 0
            return
        # У rip на этапе 18 пикап запускал человек командой tutorial_pickup.
        if not self.state["repeat_pickup"]:
            self.command("tutorial_pickup")
            self.state["repeat_pickup"] = True
        if now - self.since > 3 and self.every(now, 6.0):
            self.log(f"[UNCLE] этап {stage}: открываю меню магазина командой /buy")
            self.api.sendchat("/buy")

    def enter_car(self, now):
        position = self.api.getbotposition()
        cars = self.api.getallvehicles()
        if self.parked is None and self.car not in cars:
            near = sorted((math.dist(position, (c["x"], c["y"], c["z"])), vid)
                          for vid, c in cars.items())
            if not near or near[0][0] > 40:
                return
            self.car = near[0][1]
        # Позицию своей машины сервер боту не присылает: в списке она остаётся там,
        # где появилась, поэтому после поездки идём туда, где сами её оставили.
        target = self.parked or tuple(cars[self.car][k] for k in ("x", "y", "z"))
        if self.walk(target, 2.5) and self.every(now, 6.0):
            if self.api.setbotvehicle(self.car):
                self.session.players.bot.update_position(*target)
