"""The panel's pushed live images: `LiveHub`, the listeners of `vigie/live/subscribe`."""

import vigie_core as E


def test_notify_reaches_every_listener_until_removed():
    hub, got_a, got_b = E.LiveHub(), [], []
    remove_a = hub.add(lambda *a: got_a.append(a))
    hub.add(lambda *a: got_b.append(a))
    hub.notify("living", "hd", 12.5)
    assert got_a == got_b == [("living", "hd", 12.5)]
    remove_a()
    remove_a()  # twice: nothing (the websocket may unsubscribe and close)
    hub.notify("kitchen", "direct", 13.0)
    assert got_a == [("living", "hd", 12.5)] and got_b[-1] == ("kitchen", "direct", 13.0)
    assert len(hub) == 1


def test_a_failing_listener_does_not_stop_the_others(caplog):
    hub, got = E.LiveHub(), []

    def broken(*_):
        raise RuntimeError("closed")

    hub.add(broken)
    hub.add(lambda *a: got.append(a))
    hub.notify("living", "direct", 1.0)
    assert got == [("living", "direct", 1.0)]
    assert "live image listener failed" in caplog.text


def test_a_listener_removed_during_notify_is_skipped():
    hub, got = E.LiveHub(), []
    removers = []
    removers.append(hub.add(lambda *a: removers[1]()))  # the first one removes the second
    removers.append(hub.add(lambda *a: got.append(a)))
    hub.notify("living", "direct", 1.0)
    assert got == [] and len(hub) == 1
