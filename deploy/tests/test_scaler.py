"""The bot-server autoscaler's decisions (deploy/vm/scaler.py), with GCP, Docker and Redis faked.

    .venv/bin/python -m pytest deploy/tests
"""
import importlib.util
import os

import pytest

spec = importlib.util.spec_from_file_location("scaler", os.path.join(os.path.dirname(__file__), "..", "vm", "scaler.py"))
scaler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scaler)

PER, MAX = 2, 3


class World:
    """Fake cloud: servers in the group, their heartbeats (bots running), bots on the main VM, the queue."""

    def __init__(self, servers=None, main=0, queued=0):
        self.servers = dict(servers or {})   # name -> bots running (None: booting, no heartbeat yet)
        self.main, self.queued = main, queued
        self.actions, self.now = [], 1000.0

    def install(self, monkeypatch):
        monkeypatch.setattr(scaler, "local_bots", lambda: self.main)
        monkeypatch.setattr(scaler, "servers", lambda zone: {n: "NONE" for n in self.servers})
        monkeypatch.setattr(scaler, "celery_control", lambda action, name: self.actions.append((action, name)))
        monkeypatch.setattr(scaler, "log", lambda msg: None)
        monkeypatch.setattr(scaler.time, "time", lambda: self.now)

        def redis(*args):
            if args[0] == "LLEN":
                return str(self.queued)
            n = self.servers.get(args[1].split(":")[-1])
            return "" if n is None else str(n)
        monkeypatch.setattr(scaler, "redis", redis)

        def sh(*cmd, check=True):
            if "resize" in cmd:
                size = int([c for c in cmd if c.startswith("--size=")][0].split("=")[1])
                self.actions.append(("resize", size))
                for i in range(len(self.servers), size):
                    self.servers[f"new{i}"] = None
            elif "delete-instances" in cmd:
                name = [c for c in cmd if c.startswith("--instances=")][0].split("=")[1]
                self.actions.append(("delete", name))
                self.servers.pop(name)
            return ""
        monkeypatch.setattr(scaler, "sh", sh)

    def step(self, state, seconds=20):
        scaler.once("zone", PER, MAX, state)
        self.now += seconds


def fresh():
    return {"first_seen": {}, "idle_since": {}, "draining": {}}


def test_idle_keeps_no_servers(monkeypatch):
    w = World(main=0)
    w.install(monkeypatch)
    w.step(fresh())
    assert w.actions == []          # the main VM's free slot is the headroom


def test_a_meeting_on_the_main_vm_adds_one_ready_server(monkeypatch):
    w = World(main=1)
    w.install(monkeypatch)
    state = fresh()
    w.step(state)
    assert w.actions == [("resize", 1)]
    w.step(state)                   # booting server counts as free slots: no second one
    assert w.actions == [("resize", 1)]


def test_queued_bots_add_servers_up_to_the_limit(monkeypatch):
    w = World(servers={"a": 2, "b": 2, "c": 2}, main=1, queued=2)
    w.install(monkeypatch)
    w.step(fresh())
    assert not [a for a in w.actions if a[0] == "resize"]     # already at MAX


def test_a_server_with_a_meeting_is_never_removed(monkeypatch):
    w = World(servers={"busy": 1, "idle": 0}, main=0)
    w.install(monkeypatch)
    state = fresh()
    for _ in range(100):            # ~33 min
        w.step(state)
    assert ("delete", "busy") not in w.actions
    assert ("cancel_consumer", "busy") not in w.actions


def test_an_idle_server_is_drained_then_deleted(monkeypatch):
    w = World(servers={"a": 0}, main=0)
    w.install(monkeypatch)
    state = fresh()
    for _ in range(int(scaler.IDLE_S / 20) + 5):
        w.step(state)
    assert ("cancel_consumer", "a") in w.actions
    assert ("delete", "a") in w.actions
    assert w.actions.index(("cancel_consumer", "a")) < w.actions.index(("delete", "a"))


def test_idle_server_kept_when_it_is_the_needed_headroom(monkeypatch):
    w = World(servers={"spare": 0}, main=1)   # main VM busy: the idle server is the only free capacity
    w.install(monkeypatch)
    state = fresh()
    for _ in range(int(scaler.IDLE_S / 20) * 2):
        w.step(state)
    assert ("delete", "spare") not in w.actions and ("cancel_consumer", "spare") not in w.actions


def test_a_bot_landing_while_draining_cancels_the_drain(monkeypatch):
    w = World(servers={"a": 0}, main=0)
    w.install(monkeypatch)
    state = fresh()
    while ("cancel_consumer", "a") not in w.actions:
        w.step(state)
    w.servers["a"] = 1              # a bot started there just before the drain took effect
    w.step(state, seconds=60)
    assert ("add_consumer", "a") in w.actions
    assert ("delete", "a") not in w.actions


def test_a_server_that_never_reports_is_replaced(monkeypatch):
    w = World(servers={"dead": None}, main=1)
    w.install(monkeypatch)
    state = fresh()
    w.step(state)
    w.now += scaler.BOOT_TIMEOUT_S + 1
    w.step(state)
    assert ("delete", "dead") in w.actions
    w.step(state)
    assert w.actions[-1][0] == "resize"     # then a new one, since the headroom is still needed
