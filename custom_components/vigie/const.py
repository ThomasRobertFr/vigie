"""Constants for vigie."""

DOMAIN = "vigie"
CONFIG_FILE = "vigie.yaml"
LOGBOOK_NAME = "Vigie"
SERVICE_TEST_SOUNDS = "test_sounds"
SIGNAL_UPDATE = "vigie_update"  # dispatcher: engine state may have changed
EVENT_JOURNAL = "vigie_event"  # bus event: a new journal entry (the panel listens to it)
STORAGE_KEY = "vigie.journal"
# The journal is kept by age (retention.keep, retention.recordings: core/retention.py, pruned hourly); these
# caps only bound a runaway (a camera firing all day for weeks).
SESSIONS_SIZE = 2000
SESSION_EVENTS_MAX = 5000
RECORDINGS_POLL = 30  # s between two looks at a camera's recordings folder
RECORDINGS_LIVE = 600  # s: a recording this recent belongs to the arm session in progress (older: history only)
RECORDINGS_BACKFILL = 86400  # s: older recordings aren't brought in (after a restart or the first run)
HISTORY_SIZE = 10000  # camera events per camera (panel timeline and ◀ ▶); door events too, apart (doors.py)
SYSTEM_EVENTS_SIZE = 20000  # events outside any arm session (panel "System / Disarmed")
LLM_CALLS_SIZE = 5000  # Gemini calls (prompt, images, answer): panel "Gemini calls"
# A late answer beats no answer: a camera's check may take longer than the 30 s between rounds; that
# camera then skips rounds until it is done, the others go on (cameras.py).
CHECK_CALL_TIMEOUT = 30  # s per Gemini call of a camera check (gemini-4: p50 8 s, p90 10 s, some over 12 s)
CHECK_BUDGET = 75  # s for one camera's Gemini chain (all models)
CHECK_TOTAL = 90  # s for one camera's whole check (image + Gemini)
COMMAND_TIMEOUT = 20  # s an inline command (notification, light, alarm service...) may hold up the next ones
TRUSTED_HISTORY_EVERY = 15  # s: while the alarm runs, a camera's repeated detection adds a timeline entry at most this often
# Camera image requests (capture.py). Typical (Tapo): direct 0.2 s (640x352), HD 2.3 to 2.7 s (1080p), also
# with every camera asked at once.
HD_LEAD = 4  # s: during a capture, a camera's HD frame starts this long before each camera check (done by then)
HD_STAGGER = 0.5  # s between two cameras' HD frames before a check
BACKOFF_AFTER = 2  # failures in a row before the capture asks a camera less often
BACKOFF_BASE = 15  # s of the first pause, doubled at each further failure
BACKOFF_MAX = 60
QUEUE_WAIT = 10  # s a background request (the panel) waits for its turn at most
CAMERA_LOG_SIZE = 100  # requests kept per camera (panel stats)
CAPTURE_GAP = 60  # s without an image of a camera that ends a band on its timeline (panel)
UPLOAD_PARALLEL = 4  # Drive uploads at a time: the live ones (capture, events, report)
BACKFILL_PARALLEL = 6  # and the incident's backfill, apart: neither waits behind the other
CAPTURE_WINDOW = 900  # s each side of a moment: the capture's images the panel gets to browse at once
PURGE_EVERY = 3600  # s between two purges (retention.py)
LIVE_FRESH = 3  # s: the panel's live image is taken from memory up to this old, else the camera is asked
LIVE_MAX_AGE = 60  # s: the newest image the panel shows when the camera can't be asked (capture, backoff, busy)
CHECK_FRAME_WAIT = 5  # s a check waits for the capture's first image (an alarm without countdown)
HD_MAX_AGE = 25  # s: a check uses the capture's HD frame up to this old, else its latest direct image
PERSON_CAPTURE_BEFORE = 7  # s: a person check during a capture takes its images from this long before the detection
PERSON_CAPTURE_WAIT = 3.5  # s it waits after the detection for the capture's next image
PANEL_URL = "vigie"
TOOLS_PANEL_URL = "vigie-tools"  # the same page with ?view=tools
PAGE_URL = "/vigie_panel"
