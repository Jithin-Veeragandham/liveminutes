"""The bot-server autoscaler. Runs on the main VM (systemd service liveminutes-scaler, from startup.sh), every 20 s.

Capacity: the main VM runs 1 meeting bot itself (its own launcher); each bot server in the managed instance group
liveminutes-launchers runs up to lm-bots-per-launcher. The scaler keeps at least HEADROOM free bot slot ready, so a
new meeting never waits for a server to boot (that takes ~2-3 min), plus one slot per bot still in the queue:

  scale up    free slots < bots waiting in the queue + HEADROOM, and fewer than lm-max-launchers servers:
              add one server (a server still booting counts as free slots already, so it never over-adds)
  scale down  a server that has run no bot for IDLE_S, when the others still leave HEADROOM free:
              1. drain it: its launcher stops taking bots (celery cancel_consumer)
              2. next round, still no bot on it: delete it. A bot that slipped in meanwhile: undo the drain.
              A server with a meeting running on it is never removed.
  broken      a server that never reports (no heartbeat BOOT_TIMEOUT_S after it appeared): deleted, then replaced
              by the scale-up rule if still needed.

Every decision is logged (journal tag liveminutes-scaler -> Cloud Logging). State: /mnt/data/state/scaler.json.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

HEADROOM = 1
MAIN_VM_SLOTS = 1
IDLE_S = 600
DRAIN_S = 30
BOOT_TIMEOUT_S = 900
STATE = "/mnt/data/state/scaler.json"
MIG = "liveminutes-launchers"
REDIS = "attendee-redis-1"
WORKER = "attendee-attendee-worker-local-1"


def meta(path):
    req = urllib.request.Request(f"http://metadata.google.internal/computeMetadata/v1/{path}",
                                 headers={"Metadata-Flavor": "Google"})
    return urllib.request.urlopen(req, timeout=5).read().decode()


def sh(*cmd, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:4])}...: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def log(msg):
    print(f"scaler: {msg}", flush=True)
    subprocess.run(["logger", "-t", "liveminutes-scaler", msg])


def redis(*args):
    pw = sh("bash", "-c", "grep '^REDIS_PASSWORD=' /mnt/data/app/repo/.env | cut -d= -f2-")
    return sh("docker", "exec", REDIS, "redis-cli", "--no-auth-warning", "-a", pw, "-n", "5", *args)


def local_bots():
    out = sh("docker", "ps", "-q", "--filter", "label=attendee.type=ephemeral-bot", "--filter", "status=running")
    return len(out.split()) if out else 0


def servers(zone):
    rows = json.loads(sh("gcloud", "compute", "instance-groups", "managed", "list-instances", MIG,
                         "--zone", zone, "--format=json"))
    # A server already being deleted is gone as far as capacity goes.
    return {r["instance"].rsplit("/", 1)[-1]: r.get("currentAction", "NONE") for r in rows
            if r.get("currentAction") not in ("DELETING", "ABANDONING")}


def celery_control(action, name):
    sh("docker", "exec", WORKER, "celery", "-A", "attendee", "control", action, "bot_launcher_vm",
       "-d", f"launcher@{name}", check=False)


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"first_seen": {}, "idle_since": {}, "draining": {}}


def save_state(state):
    with open(STATE + ".tmp", "w") as f:
        json.dump(state, f)
    os.replace(STATE + ".tmp", STATE)


def once(zone, per_server, max_servers, state):
    now = time.time()
    mine = local_bots()
    queued = int(redis("LLEN", "bot_launcher_vm") or 0)
    group = servers(zone)
    for key in state:
        for name in list(state[key]):
            if name not in group:
                del state[key][name]
    beats = {}
    for name in group:
        state["first_seen"].setdefault(name, now)
        v = redis("GET", f"lm:launcher:{name}")
        beats[name] = int(v) if v.strip().isdigit() else None

    free = MAIN_VM_SLOTS - mine
    for name, n in beats.items():
        if name in state["draining"]:
            continue
        free += per_server - (n if n is not None else 0)   # booting: its slots are on the way
    need = queued + HEADROOM
    active = mine + sum(n or 0 for n in beats.values())

    # broken servers: never reported
    for name, n in beats.items():
        if n is None and now - state["first_seen"][name] > BOOT_TIMEOUT_S and group[name] == "NONE":
            log(f"{name} never reported in {BOOT_TIMEOUT_S // 60} min: deleting it")
            sh("gcloud", "compute", "instance-groups", "managed", "delete-instances", MIG, "--zone", zone,
               f"--instances={name}", "--quiet")
            return

    # scale up
    if free < need and len(group) < max_servers:
        log(f"scale up: {active} bots running, {queued} waiting, {free} free slots < {need}: "
            f"{len(group)} -> {len(group) + 1} bot servers")
        sh("gcloud", "compute", "instance-groups", "managed", "resize", MIG, "--zone", zone,
           f"--size={len(group) + 1}", "--quiet")
        return
    if free < need:
        log(f"at the limit: {len(group)} bot servers (lm-max-launchers), {queued} bots waiting")

    # drains in progress: delete, or undo if a bot landed
    for name, since in list(state["draining"].items()):
        if beats.get(name):
            log(f"{name}: a bot started while draining; keeping it")
            celery_control("add_consumer", name)
            del state["draining"][name]
        elif now - since >= DRAIN_S:
            log(f"scale down: deleting idle bot server {name}")
            sh("gcloud", "compute", "instance-groups", "managed", "delete-instances", MIG, "--zone", zone,
               f"--instances={name}", "--quiet")
            del state["draining"][name]
            return

    # idle servers: drain one if the rest still leave headroom
    for name, n in beats.items():
        if n == 0:
            state["idle_since"].setdefault(name, now)
        else:
            state["idle_since"].pop(name, None)
    for name, since in state["idle_since"].items():
        if name in state["draining"] or now - since < IDLE_S:
            continue
        if free - per_server >= need:
            log(f"{name} idle for {int((now - since) // 60)} min: draining it")
            celery_control("cancel_consumer", name)
            state["draining"][name] = now
            return


def main():
    zone = meta("instance/zone").rsplit("/", 1)[-1]
    per_server = int(meta("instance/attributes/lm-bots-per-launcher"))
    max_servers = int(meta("instance/attributes/lm-max-launchers"))
    loop = "--loop" in sys.argv
    log(f"started: main VM {MAIN_VM_SLOTS} bot, bot servers {per_server} bots each, at most {max_servers}")
    while True:
        state = load_state()
        try:
            if os.path.exists("/mnt/data/state/bootstrapped"):
                once(zone, per_server, max_servers, state)
        except Exception as e:   # keep going: the next round tries again
            log(f"error: {type(e).__name__}: {e}")
        save_state(state)
        if not loop:
            return
        time.sleep(20)


if __name__ == "__main__":
    main()
