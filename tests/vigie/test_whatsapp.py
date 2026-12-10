"""WhatsApp: config, commands, who may send them, signatures, and what the engine posts to the group."""

import copy
import hashlib
import hmac

import pytest
import yaml

import vigie_core as E  # noqa: E402 - loaded by conftest.py
from vigie_core import whatsapp as W

from test_engine import MAIN, RAW2, arm, pending

GROUP = "120363000000000001@g.us"
GROUP2 = "120363000000000003@g.us"
VISITOR = "120363000000000002@g.us"
WA = {
    "url": "http://waha:3000/", "api_key": "K", "webhook_id": "hook", "hmac_key": "secret",
    "alert_chats": [GROUP, GROUP2], "visitor_chats": VISITOR, "home": "Alice's place",
}

def cfg_with(wa=WA, base=RAW2):
    raw = copy.deepcopy(yaml.safe_load(base) if isinstance(base, str) else base)
    if wa is not None:
        raw["whatsapp"] = copy.deepcopy(wa)
    return E.parse_config(raw)


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def eng(clk):
    return E.Engine(cfg_with(), clock=clk)


def posts(cmds):
    return [c for c in cmds if isinstance(c, E.GroupPost)]


def trigger(eng, mode=E.ARMED_AWAY):
    arm(eng, mode)
    pending(eng, [MAIN], mode=mode)
    return eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": mode})


# ----------------------------------------------------------------------- config

def test_config_parsed():
    wa = cfg_with().whatsapp
    assert wa.enabled and wa.url == "http://waha:3000" and wa.session == "default"
    assert wa.alert_chats == (GROUP, GROUP2) and wa.visitor_chats == (VISITOR,)  # a list, or one id
    assert wa.start_after == 30 and wa.summary_collages == 2 and wa.visit_minutes == 180 and wa.test_chat == ""
    assert cfg_with({**WA, "test_chat": "15555550101@c.us"}).whatsapp.test_chat == "15555550101@c.us"
    assert W.chats_of(wa, W.ALERT) == (GROUP, GROUP2) and W.chats_of(wa, W.TEST) == ()


def test_config_test_chat_only():
    wa = cfg_with({**WA, "alert_chats": [], "visitor_chats": None, "test_chat": "15555550101@c.us"}).whatsapp
    assert wa.enabled and wa.alert_chats == () and W.chat_kind(wa, "15555550101@c.us") == W.TEST


def test_config_absent_is_off():
    assert not cfg_with(None).whatsapp.enabled


@pytest.mark.parametrize("patch,match", [
    ({"hmac_key": ""}, "hmac_key: missing"),
    ({"alert_chats": [], "visitor_chats": [], "test_chat": ""}, "at least one"),
    ({"alert_chats": ["15555550101@c.us"]}, "group id"),
    ({"alert_chats": [GROUP, GROUP]}, "twice"),
    ({"visitor_chats": [GROUP]}, "must all be different"),
    ({"visitor_chats": ["15555550101"]}, "chat id"),
    ({"test_chat": GROUP}, "must all be different"),
    ({"test_chat": "15555550101"}, "test_chat"),
    ({"visit_minutes": 2}, "visit_minutes"),
    ({"summary_collages": 6}, "summary_collages"),
    ({"summary_collages": -1}, "summary_collages"),
    ({"typo": 1}, "unknown key"),
])
def test_config_errors(patch, match):
    with pytest.raises(E.ConfigError, match=match):
        cfg_with({**WA, **patch})


# ----------------------------------------------------------------------- commands

@pytest.mark.parametrize("text,name,minutes", [
    ("désarmer", "disarm", None), ("Désarmer l'alarme stp", "disarm", None), ("STOP", "disarm", None),
    ("desactiver", "disarm", None), ("statut", "status", None), ("État ?", None, None), ("aide", "help", None),
    ("visite", "visit", None), ("Visite 90", "visit", 90), ("visite 2h", "visit", 120),
    ("visite 2h30", "visit", 150), ("visite pendant 45 min", "visit", 45), ("fin", "visit_off", None),
    ("il faudrait désarmer ?", None, None), ("stop, j'y vais tout de suite voir", None, None),
    ("visite bientôt", None, None), ("", None, None), ("désarmer demain", None, None),
    ("Visiteur 2h", "visit", 120), ("invités", "visit", None),
    ("discret", None, None),  # not a command
])
def test_parse_command(text, name, minutes):
    cmd = W.parse_command(text, "fr")
    assert (cmd.name if cmd else None) == name
    if cmd:
        assert cmd.minutes == minutes


def test_sender_phone():
    assert W.sender_phone("15555550101@c.us") == "15555550101"
    assert W.sender_phone("15555550101:12@s.whatsapp.net") == "15555550101"
    assert W.sender_phone("999@lid") == "lid:999"


def test_sender_label():
    # the profile name is the sender's own choice: always with the number's last digits
    assert W.sender_label("Marie", "15555550102") == "Marie (…0102)"
    assert W.sender_label("  ", "15555550102") == "…0102"
    assert W.sender_label("", "lid:999") == "lid:999"
    assert W.sender_label("A\nB" + "x" * 60, "15555550102").startswith("A Bxxx")


@pytest.mark.parametrize("chat,cmd,ok", [
    (GROUP, "disarm", True),  # anyone in an alert group
    (GROUP2, "disarm", True),  # every alert group
    (GROUP, "visit", False),  # not a command of an alert group
    (GROUP, "status", False),  # an alert group is a chat: Vigie never answers there
    (GROUP, "help", False),
    (VISITOR, "visit", True),  # anyone in a visitor chat
    (VISITOR, "visit_off", True),
    (VISITOR, "status", True),
    (VISITOR, "disarm", False),
    ("15555550103@c.us", "visit", False),  # a chat that isn't configured
    ("15555550101@c.us", "disarm", True),  # the test chat: everything
    ("15555550101@c.us", "visit", True),
])
def test_authorize(chat, cmd, ok):
    wa = cfg_with({**WA, "test_chat": "15555550101@c.us"}).whatsapp
    assert (W.authorize(wa, chat, W.ChatCommand(cmd)) is None) is ok


def test_disarm_ok():
    # an alert group: only an alarm going off that the groups were told of
    assert W.disarm_ok(W.ALERT, E.TRIGGERED, True)
    assert not W.disarm_ok(W.ALERT, E.TRIGGERED, False)  # first 30 s, or its posts held (sounds off)
    assert not W.disarm_ok(W.ALERT, E.PENDING, True) and not W.disarm_ok(W.ALERT, E.ARMED_AWAY, True)
    # the test chat: any countdown or alarm
    assert W.disarm_ok(W.TEST, E.PENDING, False) and W.disarm_ok(W.TEST, E.TRIGGERED, False)
    assert not W.disarm_ok(W.TEST, E.ARMED_AWAY, False)


def test_can_disarm_only_during_an_alarm():
    assert W.can_disarm(E.PENDING) and W.can_disarm(E.TRIGGERED)
    assert not W.can_disarm(E.ARMED_AWAY) and not W.can_disarm(E.DISARMED) and not W.can_disarm(None)


def test_visit_minutes_clamped():
    wa = cfg_with().whatsapp
    assert W.visit_minutes(wa, None) == 180 and W.visit_minutes(wa, 1) == 5
    assert W.visit_minutes(wa, 99999) == 1440


def test_signature():
    body = b'{"event":"message"}'
    sig = hmac.new(b"secret", body, hashlib.sha512).hexdigest()
    assert W.verify_signature("secret", body, sig, "sha512")
    assert W.verify_signature("secret", body, sig.upper(), None)
    assert not W.verify_signature("secret", body + b" ", sig, "sha512")
    assert not W.verify_signature("secret", body, None, "sha512")
    assert not W.verify_signature("", body, sig, "sha512")
    assert not W.verify_signature("secret", body, sig, "md5")


def test_norm_jid():
    assert W.norm_jid("15555550101@s.whatsapp.net") == "15555550101@c.us"
    assert W.norm_jid("15555550101:12@s.whatsapp.net") == "15555550101@c.us"
    assert W.norm_jid("15555550101@c.us") == "15555550101@c.us"
    assert W.norm_jid(GROUP) == GROUP and W.norm_jid("999@lid") == "999@lid" and W.norm_jid("") == ""
    assert W.masked_jid("15555550101@c.us") == "…0101@c.us"


def test_parse_webhook_private_chat_spellings():
    body = {"event": "message", "payload": {"id": "m", "from": "15555550101@s.whatsapp.net", "body": "aide"}}
    m = W.parse_webhook(body, "default")
    assert m.chat == m.sender == "15555550101@c.us"  # the test chat as configured


def test_parse_webhook():
    group_msg = {"event": "message", "session": "default",
                 "payload": {"id": "m1", "from": GROUP, "participant": "15555550102@c.us", "body": "désarmer",
                             "fromMe": False}}
    m = W.parse_webhook(group_msg, "default")
    assert (m.chat, m.sender, m.text, m.id) == (GROUP, "15555550102@c.us", "désarmer", "m1")
    direct = {"event": "message", "payload": {"id": "m2", "from": "15555550103@c.us", "body": "fin"}}
    assert W.parse_webhook(direct, "default").sender == "15555550103@c.us"
    assert W.parse_webhook({**group_msg, "payload": {**group_msg["payload"], "fromMe": True}}, "default") is None
    assert W.parse_webhook({**group_msg, "session": "other"}, "default") is None
    assert W.parse_webhook({**group_msg, "event": "message.ack"}, "default") is None
    assert W.parse_webhook([1], "default") is None
    assert m.name == ""  # no profile name in the payload


@pytest.mark.parametrize("data,name", [
    ({"Info": {"PushName": " Marie "}}, "Marie"),  # GOWS (our engine)
    ({"pushName": "Paul"}, "Paul"),  # NOWEB
    ({"notifyName": "Léa"}, "Léa"),  # WEBJS
    ({"Info": {"PushName": ""}}, ""),
    ("not a dict", ""),
])
def test_parse_webhook_push_name(data, name):
    body = {"event": "message", "payload": {"id": "m", "from": GROUP, "participant": "15555550102@c.us",
                                            "body": "stop", "_data": data}}
    assert W.parse_webhook(body, "default").name == name


# ----------------------------------------------------------------------- the group rule

def test_group_gate():
    gate = E.GroupGate()
    a1, a2, b1 = E.GroupPost("a1", incident="A"), E.GroupPost("a2", incident="A"), E.GroupPost("b1", incident="B")
    other = E.SirensOn(E.FULL_AWAY)
    assert gate.split([a1, other], None) == ([a1, other], [])
    run, held = gate.split([b1, other], "sounds off")
    assert run == [other] and held == [(b1, "sounds off")]
    # incident B stays held even once allowed (unmuted mid-alarm: no feed without its start)
    assert gate.split([E.GroupPost("b2", incident="B")], None)[1][0][1] == "sounds off"
    assert gate.split([a2], None) == ([a2], [])  # A was never held
    # neither the mute nor silent alarm touches a group post: the gate is its only rule
    assert a1 in E.split_muted([a1], False)[0] and a1 in E.split_silent([a1], True)[0]


def test_group_gate_forgets_old_incidents():
    gate = E.GroupGate()
    for i in range(30):
        gate.split([E.GroupPost("x", incident=str(i))], "silent alarm")
    assert len(gate.held) == E.GroupGate.KEEP and "29" in gate.held and "0" not in gate.held


# ----------------------------------------------------------------------- engine

def start(eng, clk):
    """The alarm goes off, start_after s pass: the start message."""
    assert not posts(trigger(eng))
    clk.t += 30
    return posts(eng.timer_fired(E.T_GROUP_START))


def test_away_alarm_told_after_30s_then_disarm(eng, clk):
    out = trigger(eng)
    assert not posts(out) and E.StartTimer(E.T_GROUP_START, 30) in out
    assert eng.group_incident == eng.incident and not eng.group_started
    clk.t += 30
    told = posts(eng.timer_fired(E.T_GROUP_START))
    assert len(told) == 1 and told[0].kind == "start" and "Alice's place" in told[0].text and "“stop”" in told[0].text
    assert told[0].incident == eng.incident and eng.group_started
    assert not posts(eng.timer_fired(E.T_GROUP_START))  # once
    inc = eng.incident
    end = posts(eng.alarm_changed(E.TRIGGERED, E.DISARMED, {}))
    assert end == [E.GroupPost("✅ Alarm disarmed.", kind="disarmed", incident=inc)]
    assert not eng.group_incident and not eng.group_started


def test_disarmed_within_30s_nothing(eng, clk):
    trigger(eng)
    clk.t += 20
    out = eng.alarm_changed(E.TRIGGERED, E.DISARMED, {})
    assert not posts(out) and E.CancelTimer(E.T_GROUP_START) in out
    assert not posts(eng.timer_fired(E.T_GROUP_START))  # a late timer does nothing


def test_no_pictures_or_sirens_posts(eng, clk):
    start(eng, clk)
    assert not posts(eng.human_seen(["living"], "living : un homme", eng.incident, image="/media/x"))
    clk.t += eng.cfg.triggered.sustain + 1
    assert not posts(eng.timer_fired(E.T_TICK))  # sirens stopped: not told
    assert not posts(eng.sign("porte ouverte"))  # sirens again: not told


def test_trigger_time_over_tells_nothing(eng, clk):
    start(eng, clk)
    assert not posts(eng.alarm_changed(E.TRIGGERED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY}))
    assert not eng.group_incident


def test_night_alarm_never_posts(eng, clk):
    out = trigger(eng, E.ARMED_NIGHT)
    assert not posts(out) and E.StartTimer(E.T_GROUP_START, 30) not in out
    clk.t += 30
    assert not posts(eng.timer_fired(E.T_GROUP_START))
    assert not posts(eng.alarm_changed(E.TRIGGERED, E.DISARMED, {}))


def test_vacation_posts(eng, clk):
    trigger(eng, E.ARMED_VACATION)
    clk.t += 30
    assert posts(eng.timer_fired(E.T_GROUP_START))


def test_countdown_disarmed_posts_nothing(eng):
    arm(eng)
    assert not posts(pending(eng, [MAIN]))
    assert not posts(eng.alarm_changed(E.PENDING, E.DISARMED, {}))


def test_without_whatsapp_nothing(clk):
    eng = E.Engine(cfg_with(None), clock=clk)
    out = trigger(eng)
    assert not posts(out) and not eng.group_incident and E.StartTimer(E.T_GROUP_START, 30) not in out


def test_restart_keeps_told_state(eng, clk):
    start(eng, clk)
    saved = eng.incident_state()
    assert saved["group_started"]
    eng2 = E.Engine(cfg_with(), clock=clk)
    out = eng2.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY}, saved)
    assert not posts(out) and eng2.group_started and E.StartTimer(E.T_GROUP_START, 30) not in out
    assert posts(eng2.alarm_changed(E.TRIGGERED, E.DISARMED, {}))  # the end is still told


def test_restart_before_told(eng, clk):
    trigger(eng)
    clk.t += 10
    saved = eng.incident_state()
    eng2 = E.Engine(cfg_with(), clock=clk)
    out = eng2.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY}, saved)
    timer = next(c for c in out if isinstance(c, E.StartTimer) and c.name == E.T_GROUP_START)
    assert timer.seconds == 20 and not eng2.group_started


# ----------------------------------------------------------------------- summaries and replay

def pic(path, room, human=False):
    return {"path": path, "room": room, "human": human, "t": 0}


def test_summary_pictures():
    pics = [pic("s1", "living", True), pic("s2", "living", True), pic("b1", "office", True), pic("c1", "kitchen"),
            pic("j1", "garden")]
    assert W.summary_pictures("s1", pics, 3) == ("s1", "b1", "s2")  # key, a new camera with a person, then more
    assert W.summary_pictures("c1", pics, 2) == ("c1", "s1")
    # one per camera first, then the rest in time order
    assert W.summary_pictures("", [pic("c1", "kitchen"), pic("c2", "kitchen"), pic("j1", "garden")], 3) == ("c1", "j1", "c2")
    pictures = [E.Picture("x", 0, "living", human=True), E.Picture("y", 1, "office")]
    assert W.summary_pictures("", pictures, 3) == ("x", "y")  # Picture objects too


def test_summary_tiles_and_collages():
    pics = [{"path": f"p{i}", "room": "living" if i % 2 else "garden_avant", "t": i, "human": False} for i in range(14)]
    tiles = W.summary_tiles("p3", pics, 2)
    assert len(tiles) == 9  # the key picture, then 2 mosaics of 4
    assert tiles[0] == ("p3", "Living") and tiles[1] == ("p0", "Garden avant")
    assert W.collage_groups(list(range(10))) == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]]
    assert W.summary_tiles("p3", pics, 0) == (("p3", "Living"),)  # the key picture alone
    assert W.summary_tiles("", [], 2) == () and W.picture_label("living") == "Living"


def session(events, mode=E.ARMED_AWAY):
    return {"id": "session_x", "mode": mode, "events": events}


T0 = 1_800_000_000.0
TRIG = {"kind": "alarm", "milestone": "triggered", "t": T0, "mode": E.ARMED_AWAY}


def summary(t, text, lk=0.8):
    return {"kind": "summary", "t": t, "text": text, "likelihood": lk, "image": "k.jpg",
            "pictures": [pic("k.jpg", "living", True), pic("b.jpg", "office", True)]}


def test_replay_session():
    cfg = cfg_with()
    ev = [TRIG, summary(T0 + 25, "first"), summary(T0 + 145, "second", 0.3),
          {"kind": "alarm", "milestone": "disarmed", "t": T0 + 200, "by": "Alice"}, summary(T0 + 300, "after")]
    posts_, why = W.replay_session(session(ev), cfg)
    assert why == "" and [p.t - T0 for p in posts_] == [30, 30, 145, 200]
    assert "going off for 30 seconds" in posts_[0].text
    assert posts_[1].text.startswith("🧠 Likely burglary (80%) — first")
    assert posts_[1].images == (("k.jpg", "Living"), ("b.jpg", "Office"))
    assert "Unlikely burglary" in posts_[2].text and posts_[3].text == "✅ Alarm disarmed by Alice."


def test_replay_nothing_told():
    cfg = cfg_with()
    assert W.replay_session(session([]), cfg)[1].startswith("the alarm never went off")
    quick = [TRIG, {"kind": "alarm", "milestone": "disarmed", "t": T0 + 12}]
    assert "12 s after" in W.replay_session(session(quick), cfg)[1]
    night = [{**TRIG, "mode": E.ARMED_NIGHT}]
    assert "armed_night" in W.replay_session(session(night, E.ARMED_NIGHT), cfg)[1]


def test_replay_rearmed_no_end_message():
    posts_, _ = W.replay_session(session([TRIG, {"kind": "alarm", "milestone": "rearmed", "t": T0 + 1800}]), cfg_with())
    assert len(posts_) == 1 and posts_[0].text.startswith("🚨")
