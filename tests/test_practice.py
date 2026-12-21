"""The DSA checklist: the document, LeetCode verification, what opens next, waking up, and the spoken commands."""
import time

import pytest

from backend.agents.fast_router import FastRouter
from backend.agents.specialist_agents import LeetCodeAgent
from backend.core import practice_watch, startup_routine
from backend.core.practice_watch import PracticeWatch
from backend.tools import chrome_bridge, practice_tools
from backend.tools.practice_tools import PracticeSheet, load_sheet


class FakeChrome:
    """The user's Chrome: opens pages, and answers with LeetCode submissions (newest first)."""

    def __init__(self):
        self.opened, self.submissions, self.current_accepted = [], [], []
        self.premium, self.error, self.page, self.offsets = False, None, {}, []

    def connected(self):
        return True

    def call(self, action, timeout=30, **params):
        if action == "open_or_focus":
            self.opened.append(params["url"])
            return {"status": "success"}
        if action == "problem_page":
            return {"status": "success", **self.page}
        assert action == "leetcode_submissions"
        self.offsets.append(params["offset"])
        if self.error:
            return {"status": "error", "message": self.error}
        rows = self.submissions[params["offset"]:params["offset"] + 20]
        return {"status": "success", "premium": self.premium, "submissions": rows,
                "has_next": len(self.submissions) > params["offset"] + 20, "current_accepted": self.current_accepted}

    def submit(self, slug, ago=-10, status="Accepted"):
        self.submissions.insert(0, {"slug": slug, "status": status, "timestamp": str(int(time.time()) - ago)})


@pytest.fixture
def chrome(monkeypatch):
    fake = FakeChrome()
    monkeypatch.setattr(chrome_bridge, "shared", lambda: fake)
    monkeypatch.setattr(practice_tools, "_raise_browser_soon", lambda: None)
    monkeypatch.setattr(practice_tools, "open_url", lambda url: pytest.fail("opened outside the user's Chrome"))
    return fake


@pytest.fixture
def sheet(chrome):
    practice = PracticeSheet()
    practice.progress()  # Starts the checklist now
    return practice


def edit(sheet, old, new):
    text = sheet.checklist.read_text(encoding="utf-8")
    assert text.count(old) == 1
    sheet.checklist.write_text(text.replace(old, new), encoding="utf-8")


def states(sheet):
    return {i["number"]: i["state"] for i in sheet.listing()["items"]}


# ---------------------------------------------------------------- the document
def test_every_problem_in_the_ts_file_is_on_the_checklist(sheet):
    source = practice_tools.SHEET_FILE.read_text(encoding="utf-8")
    problems = load_sheet()
    assert len(problems) == source.count("{ sNo:") == 179
    assert [p["number"] for p in problems] == list(range(1, 180))
    assert sheet.checklist.read_text(encoding="utf-8").count("- [ ] ") == 179
    assert next(p for p in problems if p["number"] == 11)["slug"] is None
    assert not any(p["slug"] == "implement-strstr" for p in problems)  # LeetCode renamed it


def test_ticking_and_unticking_in_the_document(sheet):
    edit(sheet, "- [ ] 2. ", "- [x] 2. ")
    edit(sheet, "- [ ] 3. ", "- [-] 3. ")
    assert states(sheet)[2] == "done" and states(sheet)[3] == "skipped"
    assert "**Progress: 1 of 179 solved, 1 skipped**" in sheet.checklist.read_text(encoding="utf-8")
    edit(sheet, "- [x] 2. ", "- [ ] 2. ")
    assert states(sheet)[2] == "open"


def test_notes_survive_and_deleted_lines_come_back(sheet):
    lines = sheet.checklist.read_text(encoding="utf-8").splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith("- [ ] 5. "))
    lines[index:index + 1] = ["  my note: dutch flag"]
    sheet.checklist.write_text("\n".join(lines), encoding="utf-8")
    sheet.set_state(1, "done")
    text = sheet.checklist.read_text(encoding="utf-8")
    assert "  my note: dutch flag\n" in text and text.count("- [ ] 5. ") == 1


def test_a_locked_document_is_not_mistaken_for_an_edit(sheet, monkeypatch):
    real = practice_tools._write

    def locked(path, text):
        if path == sheet.checklist:
            raise PermissionError("in use")
        real(path, text)

    monkeypatch.setattr(practice_tools, "_write", locked)
    sheet.set_state(1, "done")
    assert states(sheet)[1] == "done"  # The document still says [ ], but the user didn't untick it
    monkeypatch.setattr(practice_tools, "_write", real)
    sheet.set_state(2, "done")
    assert "- [x] 1. " in sheet.checklist.read_text(encoding="utf-8")


def test_a_deleted_document_is_rebuilt_with_progress(sheet):
    sheet.set_state(1, "done")
    sheet.checklist.unlink()
    assert states(sheet)[1] == "done"
    assert "- [x] 1. " in sheet.checklist.read_text(encoding="utf-8")


# ---------------------------------------------------------------- opening
def test_opens_in_sheet_order_and_repeats_until_solved(sheet, chrome):
    first = sheet.open_problem()
    assert chrome.opened == ["https://leetcode.com/problems/majority-element/"]
    assert "problem 1, Majority Element-I, on LeetCode" in first["message"]
    assert "still unsolved" in sheet.open_problem()["message"]
    chrome.submit("majority-element")
    assert "accepted Majority Element-I" in sheet.opening_line()
    assert chrome.opened[-1] == "https://leetcode.com/problems/maximum-subarray/"


def test_problem_without_leetcode_link_opens_on_takeuforward(sheet, chrome):
    opened = sheet.open_problem(11)
    assert chrome.opened == ["https://takeuforward.org/practice/dsa/count-inversions"]
    assert "can't verify" in opened["message"]
    assert sheet.mark_done()["status"] == "success" and states(sheet)[11] == "done"


def test_premium_problem_depends_on_the_account(sheet, chrome):
    sheet.open_problem(15)
    assert "takeuforward" in chrome.opened[-1]
    chrome.premium = True
    sheet.check_solved()
    sheet.open_problem(15)
    assert "leetcode.com" in chrome.opened[-1]


def test_skip_opens_the_next_and_skipped_ones_come_last(sheet, chrome):
    sheet.open_problem()
    assert "Skipped Majority Element-I." in sheet.skip_problem()["message"]
    assert "maximum-subarray" in chrome.opened[-1]
    text = sheet.checklist.read_text(encoding="utf-8").replace("- [ ]", "- [x]")
    sheet.checklist.write_text(text, encoding="utf-8")
    assert sheet.progress()["next"] == 1
    sheet.set_state(1, "done")
    assert "Congratulations" in sheet.open_problem()["message"]


def test_without_the_extension_the_default_browser_opens_it(sheet, monkeypatch):
    class NoChrome:
        def connected(self):
            return False

    urls = []
    monkeypatch.setattr(chrome_bridge, "shared", NoChrome)
    monkeypatch.setattr(practice_tools, "open_url", lambda url: urls.append(url) or {"status": "success"})
    assert "problem 1" in sheet.opening_line()
    assert urls == ["https://leetcode.com/problems/majority-element/"]


# ---------------------------------------------------------------- verifying
def test_only_submissions_accepted_after_the_start_count(sheet, chrome):
    chrome.submit("two-sum", ago=86400)
    chrome.submit("3sum", status="Wrong Answer")
    assert sheet.check_solved()["newly_solved"] == []
    chrome.submit("two-sum")
    assert [s["number"] for s in sheet.check_solved()["newly_solved"]] == [13]
    assert "(verified on LeetCode)" in sheet.checklist.read_text(encoding="utf-8")
    assert sheet.check_solved()["newly_solved"] == []  # Announced once


def test_unticked_problem_needs_a_new_accepted_submission(sheet, chrome):
    chrome.submit("two-sum", ago=-1)
    sheet.check_solved()
    time.sleep(1.1)
    sheet.set_state(13, "open")
    assert sheet.check_solved()["newly_solved"] == []
    chrome.submit("two-sum", ago=-60)
    assert len(sheet.check_solved()["newly_solved"]) == 1


def test_looks_further_back_when_there_were_many_submissions(sheet, chrome):
    chrome.submit("two-sum")
    for _ in range(45):
        chrome.submit("3sum", status="Wrong Answer")
    assert [s["number"] for s in sheet.check_solved()["newly_solved"]] == [13]
    assert chrome.offsets == [0, 20, 40]


def test_mark_it_done_is_verified_but_a_number_is_taken_at_its_word(sheet, chrome):
    sheet.open_problem()
    refused = sheet.mark_done()
    assert refused["status"] == "error" and "mark problem 1 as done" in refused["message"]
    assert states(sheet)[1] == "open"
    chrome.current_accepted = [str(int(time.time()) + 5)]
    assert sheet.mark_done()["status"] == "success" and states(sheet)[1] == "done"
    assert sheet.mark_done(2)["status"] == "success" and states(sheet)[2] == "done"


def test_signed_out_still_opens_the_problem(sheet, chrome):
    chrome.error = "You're not signed in to LeetCode in Chrome."
    assert sheet.check_solved()["message"] == chrome.error
    line = sheet.opening_line()
    assert "couldn't check LeetCode" in line and "problem 1" in line


def test_boot_check_is_repeated_once_a_leetcode_tab_is_open(sheet, chrome, monkeypatch):
    """Without a LeetCode tab the sign-in may not be visible; a problem solved yesterday must not be reopened."""
    sheet.open_problem()
    chrome.opened.clear()
    chrome.submit("majority-element")
    real = chrome.call

    def call(action, **params):
        if action == "leetcode_submissions" and not chrome.opened:
            return {"status": "error", "message": "You're not signed in to LeetCode in Chrome."}
        return real(action, **params)

    monkeypatch.setattr(chrome, "call", call)
    line = sheet.opening_line()
    assert "accepted Majority Element-I" in line and "problem 2" in line
    assert chrome.opened[-1].endswith("/maximum-subarray/")


# ---------------------------------------------------------------- help
def test_hint_levels_rise_and_reviews_do_not_count(sheet, chrome):
    chrome.page = {"slug": "two-sum", "title": "Two Sum", "language": "cpp", "code": "x" * 9000, "statement": "s"}
    assert sheet.read_open_problem("hint")["hint_level"] == 1
    assert sheet.read_open_problem("review")["hint_level"] == 1
    second = sheet.read_open_problem()
    assert second["hint_level"] == 2 and second["language"] == "cpp" and second["number_on_sheet"] == 13
    assert len(second["code"]) == 6000


def test_coach_thinks_with_the_main_model_and_sees_the_whole_problem(sheet, chrome, monkeypatch):
    from backend.main import build_registries
    monkeypatch.setenv("APPU_AGENT_MODEL", "haiku")
    chrome.page = {"slug": "two-sum", "title": "Two Sum", "language": "cpp", "code": "int a;", "statement": "s" * 5000 + "END"}
    replies = iter(['{"action": "use_tool", "tool": "read_open_problem", "arguments": {}}',
                    '{"action": "final_answer", "message": "What have you seen before?"}'])
    prompts = []

    class Brain:
        def ask(self, prompt, system_prompt=None, **options):
            assert not options.get("model")
            prompts.append(prompt)
            return {"status": "success", "reply": next(replies)}

    agent = LeetCodeAgent(Brain(), build_registries(practice=sheet)["leetcode_agent"])
    assert agent.run("give me a hint") == "What have you seen before?"
    assert "END" in prompts[-1]


# ---------------------------------------------------------------- spoken commands
@pytest.mark.parametrize("text, expected", [
    ("Open the next LeetCode problem", ("open_problem",)),
    ("open today's problem", ("open_problem",)),
    ("open problem 42", ("open_problem", 42)),
    ("Appu, I solved it", ("check_solved",)),
    ("check if I've solved the leetcode problem", ("check_solved",)),
    ("mark it as done", ("mark_done",)),
    ("mark problem 11 as done", ("mark_done", 11)),
    ("skip this problem", ("skip_problem",)),
    ("what's my DSA progress?", ("progress",)),
    ("how many leetcode problems have I solved", ("progress",)),
    ("open my dsa checklist", ("open_checklist",)),
])
def test_spoken_commands(text, expected):
    calls = []

    class Recorder:
        def __getattr__(self, action):
            return lambda *args: calls.append((action, *args)) or {"status": "success", "message": "ok"}

    assert FastRouter(practice=Recorder()).try_handle(text) == "ok"
    assert calls == [expected]


@pytest.mark.parametrize("text", ["give me a hint for this problem", "why is my code wrong", "explain this leetcode problem"])
def test_help_goes_to_the_agent(text, sheet):
    assert FastRouter(practice=sheet).try_handle(text) is None


# ---------------------------------------------------------------- sign-in and wake-up
def test_problem_opens_before_gmail_is_mentioned():
    startup_routine._reset_for_tests()
    events = []
    startup_routine.run_startup_routine(
        lambda text: events.append(text), lambda: events.append("gmail") or {"status": "success", "total_unread": 0},
        lambda: events.append("opened") or "I've opened problem 1.")
    assert events == ["opened", "Hello sir. I've opened problem 1. Now I'm checking your Gmail.", "gmail",
                      "You have no unread emails."]
    startup_routine._reset_for_tests()


def test_a_broken_checklist_does_not_stop_gmail():
    spoken = []

    def broken():
        raise FileNotFoundError("striver180problemset.ts")

    assert startup_routine.run_wake_routine(spoken.append, lambda: {"status": "success", "total_unread": 0}, broken)
    assert spoken == ["Hello sir. I'm checking your Gmail.", "You have no unread emails."]


def test_wake_waits_until_someone_is_there():
    now, there, calls = [0.0], [False], []
    watch = PracticeWatch(on_wake=lambda: calls.append("wake"), sync=lambda: calls.append("sync"),
                          clock=lambda: now[0], present=lambda: there[0])

    def tick(seconds):
        now[0] += seconds
        watch.tick()

    tick(5)
    assert calls == []
    tick(3600)  # Slept for an hour; Windows woke by itself with the lid shut
    tick(5)
    assert calls == []
    there[0] = True
    tick(5)
    tick(5)
    assert calls == ["wake"]
    for _ in range(40):
        tick(5)
    assert calls == ["wake", "sync"]


def test_slow_leetcode_check_is_not_sleep():
    now, calls = [0.0], []

    def slow():
        now[0] += 90

    watch = PracticeWatch(on_wake=lambda: calls.append("wake"), sync=slow, clock=lambda: now[0], present=lambda: True)
    for _ in range(40):
        now[0] += 5
        watch.tick()
    assert calls == []


def test_windows_presence_checks_work_here():
    assert practice_watch.idle_seconds() >= 0
    assert practice_watch.session_unlocked() in (True, False)
