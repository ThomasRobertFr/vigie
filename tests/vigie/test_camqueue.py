"""The camera queue: nobody turned away for a busy camera, the alarm's requests first."""

import asyncio

import pytest

import vigie_core as E  # noqa: F401  (conftest loads custom_components/vigie/core as this package)


def run(coro):
    return asyncio.run(coro)


def test_pick_image_memory_then_join_then_new():
    mem = {"direct": (b"sd", 100.0), "hd": (b"hd", 98.0)}
    assert E.pick_image(mem, {}, ("direct", "hd"), 3, 101.0) == ("mem", "direct")  # the newest accepted
    assert E.pick_image(mem, {}, ("hd",), 3, 101.0) == ("mem", "hd")
    assert E.pick_image(mem, {}, ("hd",), 2, 101.0) is None  # too old: a new request
    assert E.pick_image(mem, {}, ("hd",), None, 101.0) is None  # no max_age: never from memory
    waiting, running = E.Req("direct", False), E.Req("hd", False)
    running.go = asyncio.Future(loop=asyncio.new_event_loop())
    running.go.set_result(None)
    inflight = {"direct": waiting, "hd": running}
    assert E.pick_image({}, inflight, ("direct", "hd"), 3, 0) == ("join", "hd")  # running before waiting
    assert E.pick_image({}, {"direct": waiting}, ("direct", "hd"), 3, 0) == ("join", "direct")
    assert E.pick_image({}, {"direct": waiting}, ("hd",), 3, 0) is None  # not an accepted kind


def test_pick_image_alarm_wants_an_image_taken_after_the_event():
    running, waiting = E.Req("hd", False), E.Req("hd", False)
    running.go = asyncio.Future(loop=asyncio.new_event_loop())
    running.go.set_result(None)
    running.sent = 100.0
    assert E.pick_image({}, {"hd": running}, ("hd",), None, 102.0) == ("join", "hd")  # background: any
    assert E.pick_image({}, {"hd": running}, ("hd",), None, 102.0, since=102.0) is None  # asked before the event
    assert E.pick_image({}, {"hd": running}, ("hd",), None, 102.0, since=99.0) == ("join", "hd")
    assert E.pick_image({}, {"hd": waiting}, ("hd",), None, 102.0, since=102.0) == ("join", "hd")  # not asked yet


def test_queue_one_at_a_time_alarm_first():
    async def main():
        q, order = E.CamQueue(), []
        gate = asyncio.Event()

        async def job(name, high, hold=None):
            async with q.turn(E.Req(name, high), wait=5):
                order.append(name)
                if hold:
                    await hold.wait()

        first = asyncio.create_task(job("panel", False, gate))
        await asyncio.sleep(0)
        assert q.running is not None
        bg = asyncio.create_task(job("trace", False))
        await asyncio.sleep(0)
        alarm = asyncio.create_task(job("check", True))
        await asyncio.sleep(0)
        assert order == ["panel"] and len(q.waiting) == 2
        gate.set()
        await asyncio.gather(first, bg, alarm)
        assert order == ["panel", "check", "trace"]  # the alarm's request overtook the waiting background one
        assert not q.busy

    run(main())


def test_background_wait_times_out_unless_joined_by_the_alarm():
    async def main():
        q, gate = E.CamQueue(), asyncio.Event()

        async def hold():
            async with q.turn(E.Req("hd", True)):
                await gate.wait()

        holder = asyncio.create_task(hold())
        await asyncio.sleep(0)
        with pytest.raises(E.QueueTimeout):
            async with q.turn(E.Req("direct", False), wait=0.05):
                pass
        assert q.waiting == []  # out of the line

        req = E.Req("direct", False)

        async def bg():
            async with q.turn(req, wait=0.05):
                return "served"

        t = asyncio.create_task(bg())
        await asyncio.sleep(0)
        req.high = True  # an alarm request joined it: it waits like one
        await asyncio.sleep(0.1)
        assert not t.done()
        gate.set()
        assert await t == "served"
        await holder

    run(main())


def test_cancelled_request_hands_the_camera_on():
    async def main():
        q, gate = E.CamQueue(), asyncio.Event()

        async def job(high, hold=None):
            async with q.turn(E.Req("hd", high)):
                if hold:
                    await hold.wait()
                return True

        a = asyncio.create_task(job(True, gate))
        await asyncio.sleep(0)
        b = asyncio.create_task(job(True))
        await asyncio.sleep(0)
        b.cancel()  # cancelled while waiting: leaves the line
        await asyncio.sleep(0)
        assert q.waiting == []
        a.cancel()  # cancelled while running: the camera is free again
        await asyncio.sleep(0)
        assert not q.busy
        assert await job(False) is True

    run(main())
