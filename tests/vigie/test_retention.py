"""core/capstore.py (capture layout and index) and core/retention.py (what is kept, how long)."""

import os
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

import vigie_core as E  # noqa: F401  (conftest loads custom_components/vigie/core as this package)

TZ = ZoneInfo("Europe/Paris")
DAY = 86400
R = E.Retention(full=2 * DAY, thin_every=300, thin_until=7 * DAY)  # 48 h, 5 min until 7 days, 45 days, recordings 7 days


def ms(y, mo, d, h=0, mi=0, s=0, milli=0):
    return int(datetime(y, mo, d, h, mi, s, tzinfo=TZ).timestamp()) * 1000 + milli


# ----------------------------------------------------------------------- layout

def test_image_path_round_trip():
    t = ms(2026, 12, 2, 23, 59, 58, 123)
    p = E.image_path("/media/cameras/capture", "living", t, True, TZ)
    assert p == "/media/cameras/capture/2026-12-02/living/living_20261202_235958_123_hd.jpg"
    assert E.parse_image_name(os.path.basename(p), TZ) == ("living", t, True)
    assert E.parse_image_name("living_20261202_235958_123.jpg", TZ) == ("living", t, False)
    assert E.parse_image_name("living_20261202_235958.jpg", TZ) is None  # not a capture image
    assert E.parse_image_name("incident_20261202_120000_living_120001_000.jpg", TZ) is None  # not a capture image name


def test_room_with_underscore():
    t = ms(2026, 12, 3, 1, 2, 3, 4)
    name = E.image_name("cam_garage", t, False, TZ)
    assert E.parse_image_name(name, TZ) == ("cam_garage", t, False)


def test_scan_tree(tmp_path):
    root = tmp_path / "capture"
    t1, t2 = ms(2026, 12, 2, 10), ms(2026, 12, 3, 9, 0, 0, 500)
    for room, t, hd in (("living", t1, False), ("living", t2, True), ("office", t1, True)):
        p = E.image_path(str(root), room, t, hd, TZ)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(b"x")
    (root / "2026-12-02" / "living" / "notes.txt").write_text("not an image")
    found = E.scan_tree(str(root), TZ, ["living", "office", "garden"])
    assert sorted(found["living"]) == [(t1, False), (t2, True)] and found["office"] == [(t1, True)]
    assert found["garden"] == []


# ----------------------------------------------------------------------- index

def test_index_window_bands_and_remove():
    idx = E.CaptureIndex()
    base = ms(2026, 12, 2, 12)
    for i in range(10):  # 10 images 3.3 s apart, every third HD
        idx.add("living", base + i * 3300, i % 3 == 2, 60_000)
    idx.add("living", base + 600_000, True, 60_000)  # 10 min later: a new band
    bands = idx.bands("living", 60_000)
    assert [(b[2], b[3]) for b in bands] == [(7, 3), (0, 1)]
    assert bands[0][0] == base and bands[1][0] == base + 600_000
    w = idx.window("living", base + 3000, base + 10_000)
    assert [t - base for t, _ in w] == [3300, 6600, 9900]
    assert len(idx.window("living", base, base + 700_000, limit=4)) == 4
    idx.remove("living", {base, base + 3300})
    assert idx.count("living") == 9 and idx.bands("living", 60_000)[0][0] == base + 6600
    idx.add("living", base - 1000, False, 60_000)  # an older image (written late): in its place
    assert idx.items("living")[0] == (base - 1000, False)
    idx.merge("living", [(base - 1000, False), (base - 5000, True)])  # a scan: no duplicate
    assert idx.count("living") == 11 and idx.latest("living") == (base + 600_000, True)


def test_bands_cache_not_partial():
    idx = E.CaptureIndex()
    idx.replace("living", [(0, False), (1000, False)])
    idx.add("living", 900_000, False, 60_000)  # bands never computed: still all of them later
    assert [b[0] for b in idx.bands("living", 60_000)] == [0, 900_000]


def test_bands_old_gap():
    idx = E.CaptureIndex()
    for i in range(5):  # thinned: one per 5 min
        idx.add("living", i * 300_000, True, 60_000)
    assert len(idx.bands("living", 60_000)) == 5
    idx.remove("living", {-1})  # nothing removed: same bands
    idx.replace("living", idx.items("living"))
    assert len(idx.bands("living", 60_000, old_before_ms=10**12, old_gap_ms=600_000)) == 1


# ----------------------------------------------------------------------- rules

def test_capture_deletions_tiers():
    now = ms(2026, 12, 10, 12) / 1000
    imgs = []
    for age_h in (1, 47, 49, 24 * 6, 24 * 8, 24 * 46):
        t = int((now - age_h * 3600) * 1000)
        t -= t % 300_000  # the start of a 5-min stretch
        imgs += [(t, False), (t + 3300, False), (t + 6600, True), (t + 9900, False), (t + 16600, True)]
    gone = set(E.capture_deletions(imgs, now, R, set(), []))
    kept = [t for t, _ in imgs if t not in gone]
    by_age = {}
    for t in kept:
        by_age.setdefault(round((now - t / 1000) / 3600), []).append(t)
    assert len(by_age[1]) == 5 and len(by_age[47]) == 5  # all of them under 48 h
    assert len(by_age[49]) == 1 and len(by_age[144]) == 1  # one per 5 min until 7 days: the first HD
    t49 = int((now - 49 * 3600) * 1000)
    t49 -= t49 % 300_000
    assert by_age[49] == [t49 + 6600]
    assert 192 not in by_age and 1104 not in by_age  # 8 days: events only; 46 days: nothing


def test_capture_deletions_protected_and_spans():
    now = 100 * DAY
    old = int((now - 10 * DAY) * 1000)
    imgs = [(old, False), (old + 3300, True), (old + 6600, False)]
    assert E.capture_deletions(imgs, now, R, {old}, []) == [old + 3300, old + 6600]
    span = [((old - 1000) / 1000, (old + 4000) / 1000)]
    assert E.capture_deletions(imgs, now, R, set(), span) == [old + 6600]
    very_old = int((now - 50 * DAY) * 1000)
    assert E.capture_deletions([(very_old, True)], now, R, {very_old}, [(0, now)]) == [very_old]  # 45 days: gone


def test_thinning_without_hd_and_idempotent():
    now = 100 * DAY
    t = int((now - 3 * DAY) * 1000)
    t -= t % 300_000
    imgs = [(t, False), (t + 3300, False), (t + 300_000, False)]  # a camera without HD frames
    gone = E.capture_deletions(imgs, now, R, set(), [])
    assert gone == [t + 3300]
    left = [x for x in imgs if x[0] not in gone]
    assert E.capture_deletions(left, now, R, set(), []) == []  # a second purge: nothing more


def test_file_deletion():
    now = 100 * DAY
    assert not E.file_deletion(now - 3 * DAY, now, R, False, [])
    assert E.file_deletion(now - 8 * DAY, now, R, False, [])
    assert not E.file_deletion(now - 8 * DAY, now, R, True, [])  # an event points to it
    assert E.file_deletion(now - 46 * DAY, now, R, True, [])
    assert E.file_deletion(now - 8 * DAY, now, R, True, [], recording=True)  # a camera's own recording: 7 days, protected or not
    assert not E.file_deletion(now - 8 * DAY, now, R, False, [(now - 9 * DAY, now - 7 * DAY)], recording=True)


def test_media_paths():
    j = {"history": {"living": deque([{"frames": ["/media/cameras/a.jpg"], "hd": None}])},
         "s": [{"events": [{"images": ["/media/cameras/b.jpg", "https://x"]}]}], "n": 3}
    assert E.media_paths(j) == {"/media/cameras/a.jpg", "/media/cameras/b.jpg"}


def test_drive_folder_expired():
    now = datetime(2026, 12, 20, 12, tzinfo=TZ).timestamp()
    f = lambda name: E.drive_folder_expired(name, now, R, TZ)  # noqa: E731
    assert f("test_20261201_101010") is True and f("garden_20261219") is False  # 7 days
    assert f("2026-12-01") is None and f("other_20261201") is None  # not Vigie's
    assert f("incident_20261115_120000") is False and f("incident_20261101_120000") is True and f("drill_20261001_120000") is True  # 45 days
    assert f("tests") is None and f("incident_x") is None and f("2026-13-45") is None


def test_purge_files(tmp_path):
    media, cap = tmp_path / "cameras", tmp_path / "cameras" / "capture"
    rec = media / "frontdoor"
    now = ms(2026, 12, 20, 12) / 1000

    def put(path, age_days):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"jpeg")
        t = now - age_days * DAY
        os.utime(path, (t, t))
        return str(path)

    def cap_img(room, age_days, hd):
        t = int((now - age_days * DAY) * 1000)
        path = E.image_path(str(cap), room, t, hd, TZ)
        put(tmp_path / os.path.relpath(path, tmp_path), 0)  # the capture goes by the time in the name
        return path, t

    fresh, _ = cap_img("living", 1, False)
    old_hd, t_old = cap_img("living", 10, True)
    kept_old, _ = cap_img("living", 11, False)
    person = put(media / "living_20261210_120000_1.jpg", 10)  # a person check's picture, in the journal
    trace = put(media / "living_20261210_120000_door_1.jpg", 10)  # a door picture no event points to
    clip = put(rec / "2026" / "12" / "10" / "a.mp4", 10)
    recent_clip = put(rec / "2026" / "12" / "18" / "b.mp4", 2)
    dry = E.purge_files(str(media), str(cap), [str(rec)], TZ, now, R, {person, kept_old}, [], dry_run=True)
    assert dry["files"] == 3 and os.path.exists(old_hd) and os.path.exists(trace)  # counted, not deleted
    assert dry["by"] == {"capture, events only": [1, 4], "other pictures": [1, 4], "camera recordings": [1, 4]}
    res = E.purge_files(str(media), str(cap), [str(rec)], TZ, now, R, {person, kept_old}, [])
    assert res["capture"] == {"living": {t_old}} and res["files"] == 3 and res["errors"] == 0
    assert os.path.exists(fresh) and os.path.exists(kept_old) and not os.path.exists(old_hd)
    assert os.path.exists(person) and not os.path.exists(trace)
    assert not os.path.exists(clip) and os.path.exists(recent_clip)
    assert not (rec / "2026" / "12" / "10").exists() and rec.exists()  # empty folders go, the roots stay


def test_storage_usage(tmp_path):
    media, cap = tmp_path / "cameras", tmp_path / "cameras" / "capture"
    rec, tmp = media / "frontdoor", media / "tmp"
    now = ms(2026, 12, 20, 12) / 1000

    def put(path, age_days, size=10):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        os.utime(path, (now - age_days * DAY,) * 2)

    put(cap / "2026-12-20" / "living" / "a.jpg", 1)
    put(cap / "2026-12-20" / "living" / "b.jpg", 1, 5)
    put(cap / "2026-12-12" / "living" / "c.jpg", 8, 7)  # between thin_until (7 d) and keep: events and incidents
    put(cap / "2026-12-15" / "living" / "d.jpg", 5)  # thinned zone
    put(rec / "2026" / "12" / "10" / "e.mp4", 10, 100)
    put(media / "living_20261210_120000_1.jpg", 10, 20)
    put(tmp / "chunk.tar.gz", 0, 40)
    res = E.storage_usage(str(media), str(cap), [str(rec)], str(tmp), now, R)
    assert res["by"] == {"capture_full": [2, 15], "capture_thinned": [1, 10], "capture_old": [1, 7],
                         "recordings": [1, 100], "other": [1, 20], "temporary": [1, 40]}
    assert list(res["by"]) == list(E.STORAGE_CATEGORIES)
    assert res["files"] == 7 and res["bytes"] == 192 and res["disk"][0] > 0
    empty = E.storage_usage(str(tmp_path / "nowhere"), str(cap), [], str(tmp), now, R)  # no media folder: all zero
    assert empty["files"] == 0 and set(empty["by"]) == set(E.STORAGE_CATEGORIES)


# ----------------------------------------------------------------------- the backfill's archives

def test_backfill_chunks_and_archive(tmp_path):
    t = ms(2026, 12, 2, 20, 4, 59) / 1000  # 20:04:59 and 20:05:00: two stretches of 5 min
    items = [(t, str(tmp_path / "a_1.jpg")), (t + 1, str(tmp_path / "b_2.jpg")), (t + 400, str(tmp_path / "c_3.jpg")),
             (t + 2, str(tmp_path / "clip.mp4"))]
    chunks = E.backfill_chunks(items, TZ)
    assert [n for n, _ in chunks] == ["backfill_20261202_2010.tar.gz", "backfill_20261202_2005.tar.gz",
                                      "backfill_20261202_2000.tar.gz"]  # newest first, no video
    assert chunks[2][1] == [str(tmp_path / "a_1.jpg")]
    sub = tmp_path / "living"
    sub.mkdir()
    (sub / "x.jpg").write_bytes(b"jpeg")
    import tarfile
    n, size = E.write_archive(str(tmp_path / "tmp" / "a.tar.gz"), [str(sub / "x.jpg"), str(sub / "gone.jpg")])
    assert n == 1 and size > 0
    with tarfile.open(tmp_path / "tmp" / "a.tar.gz") as tar:
        assert tar.getnames() == ["x.jpg"]  # flat: extracted next to the report
