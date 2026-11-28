"""python3 -m unittest test_pet  -- fixture Firstmate-style state dirs, no live home touched."""
import datetime, json, os, re, subprocess, sys, tempfile, threading, time, unittest, zlib
from unittest import mock
import pet

NOW = 1790000000

class Home:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.state = os.path.join(self.root, "state")
        os.makedirs(self.state)

    def worker(self, wid, project="demo", kind="ship", lines=(), born=NOW - 600, active=NOW - 60, fed=NOW - 3600, pr=""):
        meta = os.path.join(self.state, wid + ".meta")
        with open(meta, "w") as f:
            f.write(f"project=/x/projects/{project}\nkind={kind}\nspawn_gen=s{born}.1.2\n"
                    f"herdr_workspace_id=w1\nherdr_tab_id=w1:t2\nherdr_pane_id=w1:p2\n" + (f"pr={pr}\n" if pr else ""))
        status = os.path.join(self.state, wid + ".status")
        if lines:
            with open(status, "w") as f: f.write("".join(l + "\n" for l in lines))
            os.utime(status, (active, active))
        handled = os.path.join(self.state, wid + ".inbox", "handled")
        os.makedirs(handled, exist_ok=True)
        os.utime(handled, (fed, fed))
        return wid

    def read(self, wid, now=NOW): return pet.read_worker(self.state, wid, now)

class Moods(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def check(self, lines, mood, bubble="", **kw):
        w = self.h.read(self.h.worker("demo-task", lines=lines, **kw))
        self.assertEqual(w["mood"], mood)
        self.assertEqual(w["bubble"], bubble)
        return w

    def test_busy_before_first_status(self): self.check([], "busy")
    def test_busy(self): self.check([f"working [at={NOW}]: building the thing"], "busy")
    def test_training(self): self.check([f"working [at={NOW}]: running no-mistakes validation"], "training")
    def test_paused_on_validation(self): self.check([f"paused [at={NOW}]: no-mistakes run in progress"], "training")
    def test_decision_calls(self): self.check([f"needs-decision [at={NOW}]: A or B"], "calling", "your call!")
    def test_resolved_decision_back_to_busy(self):
        self.check([f"needs-decision [key=k] [at={NOW}]: A or B", f"resolved [key=k] [at={NOW}]: A"], "busy")
    def test_pr_ready(self): self.check([f"done [at={NOW}]: PR https://x/pull/1"], "calling", "PR ready!")
    def test_report_ready(self): self.check([f"done [at={NOW}]: report written"], "calling", "report ready!", kind="scout")
    def test_blocked_sick(self): self.check([f"blocked [at={NOW}]: CI red"], "sick")
    def test_failed_sick(self): self.check([f"failed [at={NOW}]: gave up"], "sick")
    def test_merged_party(self): self.check([f"done [at={NOW}]: merged into main"], "party")
    def test_asleep_when_silent(self):
        self.check([f"working [at={NOW - 7200}]: building"], "asleep", active=NOW - pet.ASLEEP_SECS - 60)
    def test_calling_never_sleeps(self):
        self.check([f"needs-decision [at={NOW - 7200}]: A or B"], "calling", bubble="your call!", active=NOW - 7200)

class Decisions(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def plain(self, lines): return [pet.TAG.sub("", l) for l in lines]

    def test_fold_open_resolved_and_blocked(self):
        k = lambda wid, *lines, **kw: self.h.read(self.h.worker(wid, lines=list(lines), **kw))["decision"]
        d = k("demo-a", f"needs-decision [key=k] [at={NOW - 120}]: A or B", f"working [at={NOW}]: x")  # status_state's rule: an unresolved ask stays the newest state only until a later line
        self.assertIsNone(d)
        d = k("demo-b", f"working [at={NOW - 600}]: go", f"needs-decision [key=k] [at={NOW - 120}]: ship A or B?")
        self.assertEqual((d["kind"], d["text"], d["waiting"], d["report"], d["pr"]), ("needs-decision", "ship A or B?", "2m", "", ""))
        self.assertIsNone(k("demo-c", f"needs-decision [key=k] [at={NOW - 9}]: A?", f"resolved [key=k] [at={NOW}]: A"))
        self.assertIsNone(k("demo-d", f"blocked [key=k] [at={NOW - 9}]: CI", f"captain-held [key=k] [at={NOW}]: wait"))
        self.assertEqual(k("demo-e", f"blocked [at={NOW - 3600}]: CI red")["kind"], "blocked")
        self.assertIsNone(k("demo-f", f"done [at={NOW}]: PR https://x/pull/1"))

    def test_links(self):
        wid = self.h.worker("demo-l", lines=[f"needs-decision [at={NOW}]: A or B"], pr="https://x/pull/7")
        os.makedirs(os.path.join(self.h.root, "data", wid)); open(os.path.join(self.h.root, "data", wid, "report.md"), "w").close()
        d = self.h.read(wid)["decision"]
        self.assertEqual((d["report"], d["pr"]), (os.path.join(self.h.root, "data", wid, "report.md"), "https://x/pull/7"))

    def test_backlog_title_and_hold(self):
        os.makedirs(os.path.join(self.h.root, "data"))
        with open(os.path.join(self.h.root, "data", "backlog.md"), "w") as f:
            f.write("# Backlog\n## In flight\n- [ ] demo-r - garmin: post-race rehaul (incl. load) (repo: g) (kind: task) (since 2026-10-01) (hold: x) (hold-kind: captain) (hold-until: 2026-10-25)\n"
                    "- [ ] demo-s - why the chart is empty (repo: m) (kind: scout) (since 2026-10-09)\n  - [ ] not-a-task - indented\n")
        r = self.h.read(self.h.worker("demo-r", lines=[f"done [at={NOW}]: PR https://x/pull/9 checks green"], pr="https://x/pull/9"))["decision"]
        s = self.h.read(self.h.worker("demo-s", kind="scout", lines=[f"done [at={NOW}]: report"]))["decision"]
        n = self.h.read(self.h.worker("demo-n", lines=[f"needs-decision [at={NOW}]: q"]))["decision"]
        self.assertEqual([(x["title"], x["hold"]) for x in (r, s, n)], [("post-race rehaul (incl. load)", "2026-10-25"), ("why the chart is empty", ""), ("", "")])

    def test_view(self):
        wid = self.h.worker("demo-l", lines=[f"needs-decision [at={NOW - 300}]: found X; blocked on Y; need a choice"], pr="https://x/pull/7")
        ws = [self.h.read(wid), self.h.read(self.h.worker("demo-q", lines=[f"working [at={NOW}]: go"]))]
        out = self.plain(pet.draw(ws, [], 40, view="d"))
        self.assertEqual(len(out), pet.FULL_ROWS)
        body = "\n".join(out)
        for s in ("needs you · 1", "demo", "decide", "waiting 5m", "found X; blocked on Y; need a choice", "waiting 5m · PR #7", "d back", "t trophies"):
            self.assertIn(s, body)
        self.assertNotIn("demo-q", body)
        self.assertNotIn("building", body)  # the Mochis are replaced
        self.assertIn("d needs you (1)", "\n".join(self.plain(pet.draw(ws, [], 40))))
        strip = self.plain(pet.draw(ws, [], pet.STRIP_ROWS, view="d"))
        self.assertIn("d back", strip[0])
        self.assertEqual(len(strip), pet.STRIP_ROWS)
        self.assertIn("d needs you (1)", self.plain(pet.draw(ws, [], pet.STRIP_ROWS))[0])
        self.assertTrue(all(pet.vis(l) == pet.W for l in strip))

    def test_count_in_hint(self):
        mk = lambda n: [self.h.read(self.h.worker(f"demo-n{i}", lines=[f"needs-decision [at={NOW - i}]: q"])) for i in range(n)]
        for n in (0, 1, 3):
            ws = mk(n)
            for out in (pet.draw(ws, [], 40, 156), pet.draw(ws, [], pet.STRIP_ROWS, 156)):
                body = "\n".join(self.plain(out))
                self.assertIn(f"d needs you ({n})" if n else "d needs you", body)
                self.assertEqual("(" in body.split("d needs you")[1][:2], n > 0)
        raw = "\n".join(pet.draw(mk(1), [], 40, 156))
        self.assertIn(pet.c(pet.HEAD, " needs you (1)", True), raw)  # the accent, not dim
        self.assertNotIn(pet.c(pet.DIM, " needs you"), "\n".join(pet.draw(mk(1), [], 40, 156)))
        self.assertIn(pet.c(pet.DIM, " needs you"), "\n".join(pet.draw(mk(0), [], 40, 156)))
        self.assertIn("d needs you (3)", self.plain(pet.draw(mk(3), [], pet.STRIP_ROWS, 60))[0])  # tight: the count still shows, later hints drop first

    def test_review_card(self):
        a = self.h.read(self.h.worker("demo-r", lines=[f"done [at={NOW - 300}]: ready"], pr="https://x/pull/9"))
        s = self.h.read(self.h.worker("demo-s", kind="scout", lines=[f"done [at={NOW - 900}]: report ready"]))
        m = self.h.read(self.h.worker("demo-m", lines=[f"done [at={NOW}]: merged https://x/pull/8"], pr="https://x/pull/8"))
        n = self.h.read(self.h.worker("demo-n", lines=[f"done [at={NOW}]: local"]))
        self.assertEqual((a["decision"]["kind"], a["decision"]["pr"]), ("review", "https://x/pull/9"))
        self.assertEqual(s["decision"]["kind"], "review")
        self.assertIsNone(m["decision"]); self.assertIsNone(n["decision"])
        self.assertEqual([x["id"] for x in pet.decisions_of([a, s, m, n])], ["demo-s", "demo-r"])  # oldest wait first
        body = "\n".join(self.plain(pet.draw([a, s], [], 40, view="d")))
        for t in ("needs you · 2", "review & merge PR #9 · ready", "read the report · report ready", "waiting 15m"): self.assertIn(t, body)

    def test_cards_lead_with_the_action(self):
        ws = [self.h.read(self.h.worker(f"demo-{k}", lines=[f"{st} [at={NOW - i}]: x"], pr="https://x/pull/1" if st == "done" else ""))
              for i, (k, st) in enumerate((("a", "needs-decision"), ("b", "blocked"), ("c", "done")))]
        heads = [self.plain(pet.decision_card(x, 78))[0] for x in ws]
        self.assertEqual([h.split()[1] for h in heads], ["decide", "unblock", "review"])
        self.assertEqual({h.index("demo") for h in heads}, {11})  # the project lines up under any action

    def test_empty_and_overflow(self):
        self.assertIn("needs you · none", self.plain(pet.draw([], [], 40, view="d"))[2])
        ws = [self.h.read(self.h.worker(f"demo-t{i}", lines=[f"needs-decision [at={NOW - i}]: q{i}"])) for i in range(6)]
        out = self.plain(pet.draw(ws, [], 40, 156, view="d"))  # six Mochis fit one row at 156 columns: 11 lines
        self.assertEqual(len(out), pet.FULL_ROWS)
        self.assertIn("+3 more", "\n".join(out))  # heading + 3 cards of 3 lines would not leave a line for it: 2 cards fit
        self.assertIn("t5", "\n".join(out))  # oldest wait (at=NOW-5) first
        self.assertNotIn("t0", "\n".join(out))

    def test_calling_label_tag(self):
        w = self.h.read(self.h.worker("demo-tagged", lines=[f"needs-decision [at={NOW}]: which colour for the bikeshed"]))
        label = self.plain(pet.cell(1, w))[7]
        self.assertIn("tagged · which", label)
        self.assertLessEqual(len(label), pet.CW)
        self.assertEqual(len(pet.cell(1, w)), pet.CH)
        busy = self.h.read(self.h.worker("demo-plain", lines=[f"working [at={NOW}]: go"]))
        self.assertNotIn("·", self.plain(pet.cell(1, busy))[7])

    def test_once_cli_shows_tag(self):
        self.h.worker("demo-cli", lines=[f"needs-decision [at={int(time.time())}]: pick one"], active=time.time())
        out = subprocess.run([sys.executable, pet.__file__, "--once"], env={**os.environ, "FM_HOME": self.h.root}, capture_output=True, text=True, check=True).stdout
        self.assertIn("pick one", re.sub(r"\x1b\[[0-9;]*m", "", out))

class Answers(unittest.TestCase):  # answering a needs-you card: subprocess.run is mocked or a stand-in script in a temp home; no real inbox is ever written
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    OPTS = "PR https://x/pull/21 open, CI never reports. Options: (a) accept the PR with no CI, (b) add no_ci: true on master; (c) keep waiting until merge. Recommend (a) or (b)."

    def card(self, wid="demo-ci", line=None, **kw):
        return self.h.read(self.h.worker(wid, lines=[line or f"needs-decision [key=nm-1-ci] [at={NOW - 60}]: {self.OPTS}"], **kw))

    def ok(self, out='{"outcome":"created","id":"n-7","saved":true}', code=0, err=""):
        return mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, out + "\n", err))

    def test_options_from_the_text(self):
        self.assertEqual(pet.options(self.OPTS), ["(a) accept the PR with no CI", "(b) add no_ci: true on master", "(c) keep waiting until merge"])
        self.assertEqual(pet.options("pick (1) fast (2) safe"), ["(1) fast", "(2) safe"])
        self.assertEqual(pet.options("Options: A (recommended) drop the secret, keep /code; B stop blocked. Details: /x/y.md"),
                         ["A (recommended) drop the secret, keep /code", "B stop blocked"])
        self.assertEqual(pet.options("tests pass. Should I use red, green, or blue?"), ["Should I use red", "green", "blue"])
        self.assertEqual(pet.options("Should I squash the commits or keep them?"), ["Should I squash the commits", "keep them"])
        self.assertEqual(pet.options("Should I merge now or wait?"), ["Should I merge now", "wait"])
        self.assertEqual(pet.options("keep Chatter separate or merge it into mapa?"), ["keep Chatter separate", "merge it into mapa"])
        for none in ("which colour for the bikeshed", "A or B", "found X; blocked on Y", "see (a) only", "", None, "is it ready?"):
            self.assertEqual(pet.options(none), [], none)

    def test_note_stands_alone(self):
        os.makedirs(os.path.join(self.h.root, "data"))
        with open(os.path.join(self.h.root, "data", "backlog.md"), "w") as f: f.write("- [ ] demo-ci - demo: wire the CI (repo: d)\n")
        x = self.card()
        self.assertEqual(x["decision"]["key"], "nm-1-ci")
        note = pet.answer_note(x, "(b) add no_ci: true on master")
        self.assertTrue(note.startswith("Captain's answer to demo task demo-ci: (b) add no_ci: true on master\n"))  # fm-inbox's summary is the first 100 characters
        for s in ("Task: wire the CI", "the decision [key=nm-1-ci] raised ", "https://x/pull/21", self.OPTS, "Wardens"): self.assertIn(s, note)
        blocked = pet.answer_note(self.card("demo-b", f"blocked [at={NOW}]: CI red"), "rerun it")
        self.assertIn("It answers the blocker raised", blocked)
        self.assertNotIn("Task:", blocked)

    def test_request_id_is_stable_per_task_decision_and_answer(self):
        x, rid = self.card(), pet.request_id(self.card(), "yes")
        self.assertEqual(pet.request_id(x, "yes"), rid)
        self.assertEqual(pet.request_id(dict(x, decision=dict(x["decision"], at=NOW + 99, waiting="9h")), "yes"), rid)  # the wait moves on; the id does not
        self.assertRegex(rid, r"^wardens-[0-9a-f]{32}$")  # fm-inbox.sh's request-id alphabet, well under 128
        others = {pet.request_id(x, "no"), pet.request_id(self.card("demo-other"), "yes"),
                  pet.request_id(self.card(line=f"needs-decision [key=nm-1-ci] [at={NOW - 60}]: another question"), "yes"),
                  pet.request_id(self.card(line=f"needs-decision [key=nm-1-ci] [at={NOW - 5}]: {self.OPTS}"), "yes")}
        self.assertNotIn(rid, others)
        self.assertEqual(len(others), 4)

    def test_nothing_is_sent_without_f(self):
        x = self.card()
        a = pet.Answer(lambda text, rid: pet.send_note(self.h.root, text, rid))
        with self.ok() as run:
            for keys in ("2", "1qtdcwr\r\n\x7fs", "\x1b", "e", "maybe\r", "\x1b", "e\r\r", "\x1b"):  # pick, wander, cancel; type, Enter, cancel; an empty answer
                for k in keys: a.key(k, [x])
            self.assertIsNone(a.mode)
            run.assert_not_called()
            for k in "1f": a.key(k, [x])
            run.assert_called_once()
            cmd, kw = run.call_args
            self.assertEqual(cmd[0], [os.path.join(self.h.root, "bin", "fm-inbox.sh"), "note", "--request-id", pet.request_id(x, "(a) accept the PR with no CI"),
                                      "--json", "--", pet.answer_note(x, "(a) accept the PR with no CI")])
            self.assertEqual(kw["env"]["FM_HOME"], self.h.root)
            a.key("f", [x])  # f again with nothing waiting: nothing
            run.assert_called_once()
            for k in "e  ship  it \rf": a.key(k, [x])
            self.assertEqual(run.call_count, 2)
            self.assertTrue(run.call_args[0][0][-1].startswith("Captain's answer to demo task demo-ci: ship it\n"))

    def test_receipt_on_the_card_and_failures_shown(self):
        x = self.card()
        a = pet.Answer(lambda text, rid: pet.send_note(self.h.root, text, rid))
        body = lambda: "\n".join(pet.TAG.sub("", l) for l in pet.decision_room([x], 11, 78, a))
        for k in "1": a.key(k, [x])
        self.assertIn("send › (a) accept the PR with no CI", body())
        self.assertIn("f send to Firstmate · Esc cancel", body())
        with self.ok(): a.key("f", [x])
        self.assertIn("✓ sent to Firstmate (note n-7) · (a) accept the PR with no CI", body())
        with self.ok('{"outcome":"replay","id":"n-7","saved":true}'): a.key("1", [x]); a.key("f", [x])
        self.assertIn("✓ already sent to Firstmate (note n-7)", body())
        with self.ok("", 1, "fm-inbox: request id reserved but unreadable") as run: a.key("1", [x]); a.key("f", [x])
        self.assertIn("✗ not sent: fm-inbox: request id reserved but unreadable", body())
        run.assert_called_once()  # a failure is shown, never retried
        with self.ok('{"outcome":"created","id":"n-8","saved":true,"announced":false}', 3, "firstmate was NOT woken"): a.key("1", [x]); a.key("f", [x])
        self.assertIn("✗ saved as note n-8 but Firstmate was not woken", body())
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("no fm-inbox.sh")): a.key("1", [x]); a.key("f", [x])
        self.assertIn("✗ not sent: no fm-inbox.sh", body())

    def test_a_closed_decision_is_not_answered(self):
        x = self.card()
        a = pet.Answer(lambda text, rid: pet.send_note(self.h.root, text, rid))
        y = self.card("demo-other")
        body = lambda decs: "\n".join(pet.TAG.sub("", l) for l in pet.decision_room(decs, 11, 78, a))
        with self.ok() as run:
            a.key("1", [x, y])
            self.assertIn("f send to Firstmate · Esc cancel", body([x, y]))
            shown = body([y])  # x resolves at the next poll, before f
            self.assertIn("✗ not sent: it closed before f", shown)
            self.assertNotIn("Esc cancel", shown)
            self.assertIn("1-3 pick", shown)
            self.assertFalse(a.key("q", [y]))  # q closes the pane again, as the footer says
            a.key("f", [y])
            run.assert_not_called()
            self.assertTrue(a.key("1", [y]))  # the hinted pick works and starts a new answer
            self.assertEqual(a.mode, "confirm")
            self.assertNotIn("closed before f", body([y]))

    def test_stand_in_script_gets_the_note(self):  # a fake bin/fm-inbox.sh in the temp home: the real call shape, still no real inbox
        os.makedirs(os.path.join(self.h.root, "bin"))
        script, got = os.path.join(self.h.root, "bin", "fm-inbox.sh"), os.path.join(self.h.root, "argv.json")
        with open(script, "w") as f:
            f.write(f"#!{sys.executable}\nimport json, os, sys\njson.dump([sys.argv[1:], os.environ['FM_HOME']], open({got!r}, 'w'))\n"
                    "print(json.dumps(dict(outcome='created', id='n-1', saved=True)))\n")
        os.chmod(script, 0o755)
        self.assertEqual(pet.send_note(self.h.root, "hello\nthere", "wardens-abc"), (True, "sent to Firstmate (note n-1)"))
        with open(got) as f: self.assertEqual(json.load(f), [["note", "--request-id", "wardens-abc", "--json", "--", "hello\nthere"], self.h.root])

    def test_picked_card_shows_its_options_and_keys(self):
        ws = [self.card(), self.card("demo-b", f"blocked [at={NOW}]: CI red")]
        a = pet.Answer(lambda *_: (True, ""))
        strip = [pet.TAG.sub("", l) for l in pet.draw(ws, [], pet.STRIP_ROWS, view="d", ans=a)]
        self.assertEqual(len(strip), pet.STRIP_ROWS)
        self.assertTrue(all(pet.vis(l) == pet.W for l in strip))
        body = "\n".join(strip)
        for s in ("▸● decide", "1 (a) accept the PR with no CI", "3 (c) keep waiting until merge", "1-3 pick · e type an answer · a s other cards"): self.assertIn(s, body)
        self.assertNotIn("▸", "\n".join(pet.TAG.sub("", l) for l in pet.draw(ws, [], pet.STRIP_ROWS, view="d")))  # --once and the other views: no picking
        a.key("s", ws)
        body = "\n".join(pet.TAG.sub("", l) for l in pet.draw(ws, [], pet.STRIP_ROWS, view="d", ans=a))
        self.assertIn("▸● unblock", body)
        self.assertIn("e type an answer · a s other cards", body)
        self.assertNotIn("pick ·", body)  # "CI red" lists no options
        a.key("e", ws)
        for k in "rerun": a.key(k, ws)
        self.assertIn("answer › rerun", "\n".join(pet.TAG.sub("", l) for l in pet.draw(ws, [], pet.STRIP_ROWS, view="d", ans=a)))
        self.assertTrue(a.key("t", ws))  # typing: t is a letter of the answer
        a.key("\x1b", ws)
        self.assertFalse(a.key("t", ws))  # back out: the view's own keys run
        self.assertFalse(a.key("e", []))  # nothing to answer

    def test_picked_card_keeps_its_keys_beside_another_card(self):  # two cards in the strip (11 rows): a long answer still leaves the picked card and its keys on screen
        ws = [self.card(), self.card("demo-b", f"blocked [at={NOW}]: CI red")]
        a = pet.Answer(lambda *_: (True, ""))
        body = lambda: "\n".join(pet.TAG.sub("", l) for l in pet.draw(ws, [], pet.STRIP_ROWS, view="d", ans=a))
        for k in "e" + "ship it after the flaky suite is rerun once more " * 12: a.key(k, ws)
        self.assertIn("Enter done · Esc cancel", body())
        a.key("\r", ws)
        for s in ("▸● decide", "send › ship it", "f send to Firstmate · Esc cancel", "+1 more"): self.assertIn(s, body())

    def test_keys_split_escape_sequences(self):
        self.assertEqual(pet.KEYS.findall("\x1b[A\x1bOBa\x1b"), ["\x1b[A", "\x1bOB", "a", "\x1b"])
        self.assertEqual(pet.KEYS.findall("ok é"), list("ok é"))

class ReviewPipeline(unittest.TestCase):  # bin/fm-crew-state.sh is stubbed (subprocess.run's stand-in, or a fake script in the temp home); no real Firstmate script runs
    RUNNING = "state: working · source: run-step · validating (running) · run: 01ABC"
    FIXING = "state: working · source: run-step · validating (fixing) · run: 01ABC"
    BACKGROUND = "state: working · source: run-step · validating (background run)"
    PARKED = "state: parked · source: run-step · parked at review: 2 finding(s) · run: 01ABC"
    PANE = "state: working · source: pane · harness busy (claude-hook)"

    def setUp(self):
        self.h = Home()
        os.makedirs(os.path.join(self.h.root, "bin"))
        self.script = os.path.join(self.h.root, "bin", "fm-crew-state.sh")
        with open(self.script, "w") as f: f.write("#!/bin/sh\nexit 1\n")  # only its presence counts: run is stubbed below
        os.chmod(self.script, 0o755)
    def tearDown(self): self.h.tmp.cleanup()

    def stub(self, out, code=0, calls=None):
        def run(cmd, **kw):
            if calls is not None: calls.append((cmd, kw["env"]["FM_HOME"], kw["env"].get("FM_CREW_STATE_NO_FORGE")))
            if isinstance(out, Exception): raise out
            return subprocess.CompletedProcess(cmd, code, out + "\n", "")
        return run

    def poll(self, out, code=0, lines=(f"working [at={NOW}]: building the thing",), active=NOW - 60, **kw):
        self.h.worker("demo-task", lines=list(lines), active=active, **kw)
        return pet.Pet(self.h.root, crew=pet.CrewState(self.h.root, self.stub(out, code), wait=True)).poll(NOW)[0]

    def labels(self, w): return [pet.TAG.sub("", l).strip() for l in pet.cell(1, {**w, "acc": None})[6:]]

    def test_running_reviews_and_never_sleeps(self):
        w = self.poll(self.RUNNING, active=NOW - pet.ASLEEP_SECS - 600)  # a long quiet run: the status file has not moved
        self.assertEqual((w["mood"], w["label"], w["sub"], w["bubble"], w["hn"]), ("training", "reviewing", "running", "", "no-mistakes"))
        self.assertEqual(self.labels(w)[2:], ["reviewing · 10m", "●●●●● no-mistakes", "running"])
        self.assertTrue(all(pet.vis(l) <= pet.CW for l in pet.cell(1, {**w, "acc": None})))

    def test_fixing_and_background_run(self):
        self.assertEqual(self.labels(self.poll(self.FIXING))[4], "fixing")
        self.h.tmp.cleanup(); self.setUp()
        self.assertEqual(self.labels(self.poll(self.BACKGROUND))[4], "background run")

    def test_status_line_says_something_else(self):  # the latest line says done, but the pipeline is what runs now
        w = self.poll(self.RUNNING, lines=[f"done [at={NOW}]: handing off to the pipeline"])
        self.assertEqual((w["mood"], w["label"], w["bubble"]), ("training", "reviewing", ""))

    def test_paused_for_a_decision_needs_a_call(self):
        w = self.poll(self.PARKED, lines=[f"needs-decision [key=nm-1-review] [at={NOW}]: ask-user findings=f1"])
        self.assertEqual((w["mood"], w["label"], w["bubble"], w["sub"]), ("training", "reviewing", "needs a call", ""))
        self.assertEqual(self.labels(w)[4], '"needs a call"')
        self.assertEqual(w["decision"]["kind"], "needs-decision")  # its needs-you card stays

    def test_not_a_pipeline_step(self):
        w = self.poll(self.PANE)
        self.assertEqual((w["mood"], w["sub"], w.get("label")), ("busy", "building", None))
        self.h.tmp.cleanup(); self.setUp()  # the text's guess of validation is answered by the script: no pipeline
        w = self.poll(self.PANE, lines=[f"working [at={NOW}]: validation passed locally"])
        self.assertEqual((w["mood"], w["sub"]), ("busy", "building"))
        self.h.tmp.cleanup(); self.setUp()  # a finished run is not the current step
        self.assertEqual(self.poll("state: done · source: run-step · checks green: PR ready for review", lines=[f"done [at={NOW}]: PR https://x/pull/1"])["bubble"], "PR ready!")

    def test_failure_falls_back_to_the_status_line(self):
        for out, code in (("", 1), (self.RUNNING, 2), (subprocess.TimeoutExpired("x", 10), 0), (OSError("gone"), 0), ("garbage", 0),
                          ("state: unknown · source: none · worktree gone (torn down?)", 0)):
            with self.subTest(out=out):
                w = self.poll(out, code, lines=[f"working [at={NOW}]: running no-mistakes validation"])
                self.assertEqual((w["mood"], w["sub"], w.get("label")), ("training", "validating", None))
                self.assertEqual(self.poll(out, code)["mood"], "busy")

    def test_missing_script_falls_back_without_running(self):
        os.remove(self.script)
        calls = []
        self.h.worker("demo-task", lines=[f"working [at={NOW}]: running no-mistakes validation"])
        w = pet.Pet(self.h.root, crew=pet.CrewState(self.h.root, self.stub(self.RUNNING, calls=calls), wait=True)).poll(NOW)[0]
        self.assertEqual((w["mood"], w["sub"], calls), ("training", "validating", []))

    def test_merged_and_main_are_not_asked(self):
        calls = []
        self.h.worker("demo-done", lines=[f"done [at={NOW}]: merged into main"])
        pt = pet.Pet(self.h.root, lambda: [dict(cwd=self.h.root, agent_status="working", pane_id="p1")],
                     pet.CrewState(self.h.root, self.stub(self.RUNNING, calls=calls), wait=True))
        self.assertEqual([w["mood"] for w in pt.poll(NOW)], ["busy", "party"])
        self.assertEqual(calls, [])

    def test_cached_briefly_and_asked_in_the_background(self):
        calls, gate = [], threading.Event()
        def run(cmd, **kw):
            gate.wait(5); calls.append((cmd, kw["env"]["FM_HOME"], kw["env"].get("FM_CREW_STATE_NO_FORGE")))
            return subprocess.CompletedProcess(cmd, 0, self.RUNNING + "\n", "")
        self.h.worker("demo-task", lines=[f"working [at={NOW}]: building"])
        crew = pet.CrewState(self.h.root, run)
        pt = pet.Pet(self.h.root, crew=crew)
        self.assertEqual(pt.poll(NOW)[0]["mood"], "busy")  # the answer is not in yet: the poll did not wait for it
        self.assertEqual(pt.poll(NOW + 1)[0]["mood"], "busy")  # still asking: no second call
        gate.set()
        for _ in range(500):
            if crew.answers: break
            time.sleep(0.01)
        self.assertEqual(pt.poll(NOW + 2)[0]["label"], "reviewing")
        self.assertEqual(pt.poll(NOW + pet.CREW_TTL - 1)[0]["label"], "reviewing")
        self.assertEqual(calls, [([self.script, "demo-task"], self.h.root, "1")])  # one call, in the home, with no forge read
        pt.poll(NOW + pet.CREW_TTL + 1)  # stale: asked again, the old answer still shows meanwhile
        for _ in range(500):
            if len(calls) == 2: break
            time.sleep(0.01)
        self.assertEqual(len(calls), 2)

    def test_unexpected_error_is_no_answer_and_asked_again(self):
        calls = []
        def run(cmd, **kw):
            calls.append(cmd)
            if len(calls) == 1: raise ValueError("boom")
            return subprocess.CompletedProcess(cmd, 0, self.RUNNING + "\n", "")
        self.h.worker("demo-task", lines=[f"working [at={NOW}]: running no-mistakes validation"])
        pt = pet.Pet(self.h.root, crew=pet.CrewState(self.h.root, run, wait=True))
        w = pt.poll(NOW)[0]
        self.assertEqual((w["mood"], w["sub"], w.get("label")), ("training", "validating", None))
        self.assertEqual(pt.poll(NOW + pet.CREW_TTL - 1)[0].get("label"), None)
        self.assertEqual(len(calls), 1)
        self.assertEqual(pt.poll(NOW + pet.CREW_TTL + 1)[0]["label"], "reviewing")
        self.assertEqual(len(calls), 2)

    def test_pipeline_step_lines(self):
        self.assertEqual([pet.pipeline_step(l) for l in (self.RUNNING, self.FIXING, self.BACKGROUND, self.PARKED, self.PANE, None, "",
                                                          "state: working · source: run-step · ci running · run: 01ABC",
                                                          "state: failed · source: run-step · run failed")],
                         ["running", "fixing", "background run", "needs a call", "", None, None, "ci", ""])

class Title(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def plain(self, lines): return [pet.TAG.sub("", l) for l in lines]
    def crew(self, calls=1, busy=3):
        return ([pet.main_worker(dict(agent_status="working"))] +
                [self.h.read(self.h.worker(f"demo-c{i}", lines=[f"needs-decision [at={NOW - i}]: q"])) for i in range(calls)] +
                [self.h.read(self.h.worker(f"demo-b{i}", lines=[f"working [at={NOW}]: go"])) for i in range(busy)])

    def test_crew_summary_not_the_name(self):
        out = self.plain(pet.render(self.crew(), [], landed=2))
        self.assertTrue(out[0].startswith("╭─ ⚓ 4 aboard · 1 needs you · 2 landed today ─"), out[0])  # the main session is not a worker
        self.assertNotIn("Wallie", "\n".join(out))  # Herdr's pane label already names it
        self.assertIn("2 need you", self.plain(pet.render(self.crew(2), []))[0])
        self.assertTrue(self.plain(pet.render(self.crew(0, 1), []))[0].startswith("╭─ ⚓ 1 aboard ─"))  # nothing waiting, nothing landed: just who is aboard
        self.assertTrue(self.plain(pet.render([], []))[0].startswith("╭─ ⚓ 0 aboard ─"))
        self.assertTrue(self.plain(pet.render_strip(self.crew(), [], 240, landed=2))[0].startswith("╭─ ⚓ 4 aboard · 2 landed today ─"))  # the strip's "d needs you (1)" says it once

    def test_anchor_is_two_columns(self):
        self.assertEqual((pet.vis("⚓ 4"), pet.vis(pet.c(pet.FG, "⚓"))), (4, 2))
        for out in (pet.render(self.crew(), [], landed=2), pet.render_strip(self.crew(), [], landed=2)):
            self.assertEqual({pet.vis(l) for l in out}, {pet.W})

    def test_tight_bar_drops_least_important_first(self):
        crew = self.crew(1, 8)
        bar = lambda width, **kw: self.plain(pet.render_strip(crew, [], width, landed=12, **kw))[0]
        wide = bar(240)
        for t in ("⚓ 9 aboard · 12 landed today", "+2 more", "q close", "d needs you (1)", "t trophies", "c log", "w week"): self.assertIn(t, wide)
        tight = bar(80)  # 80 columns: the last hints go, then "landed today"; "t trophies" would go next
        for t in ("⚓ 9 aboard", "+2 more", "q close", "d needs you (1)", "t trophies"): self.assertIn(t, tight)
        for t in ("landed", "c log", "w week"): self.assertNotIn(t, tight)
        self.assertIn("⚓ 9 aboard · 12 landed today", bar(100))  # "landed today" outlives "c log"
        self.assertNotIn("c log", bar(100))
        quiet = self.plain(pet.render_strip(self.crew(0, 9), [], 80, landed=12))[0]  # nothing waits: "t trophies" outlives "landed today"
        self.assertIn("t trophies", quiet)
        full = self.plain(pet.render(crew, [], 80, landed=12))[0]  # the full panel's hints live in the footer, so its title keeps every part
        self.assertIn("⚓ 9 aboard · 1 needs you · 12 landed today", full)

    def test_landed_counts_today_in_either_span(self):
        with open(os.path.join(self.h.state, "fleet-ledger.jsonl"), "w") as f:
            for task, ts in (("a-old", NOW - 3 * 86400), ("a-one", NOW - 60), ("a-two", NOW - 30)): f.write(json.dumps(dict(v=1, ts=ts, event="task.merged", task=task, via="local")) + "\n")
        p = pet.Pet(self.h.root)
        p.poll(NOW)
        today = sum(datetime.date.fromtimestamp(ts) == datetime.date.fromtimestamp(NOW) for ts in (NOW - 60, NOW - 30))
        self.assertEqual(p.landed, today)
        p.week = False
        p.poll(NOW)
        self.assertEqual(p.landed, today)

    def test_held_worker_is_hidden_until_released(self):
        os.makedirs(os.path.join(self.h.root, "data"))
        bl = os.path.join(self.h.root, "data", "backlog.md")
        for wid in ("demo-h", "demo-u", "demo-t"): self.h.worker(wid, lines=[f"working [at={NOW}]: go"])
        def ids():
            return sorted(w["id"] for w in pet.Pet(self.h.root).poll(NOW))
        def write(held, until):
            with open(bl, "w") as f:
                f.write(f"- [ ] demo-h - held one (repo: d) (kind: task){' (hold: x) (hold-kind: captain)' if held else ''}\n- [ ] demo-u - plain (repo: d) (kind: task)\n"
                        f"- [ ] demo-t - dated (repo: d) (kind: task) (hold: y) (hold-kind: captain) (hold-until: 2026-10-25)\n" if until else
                        f"- [ ] demo-h - held one (repo: d) (kind: task){' (hold: x) (hold-kind: captain)' if held else ''}\n- [ ] demo-u - plain (repo: d) (kind: task)\n- [ ] demo-t - dated (repo: d) (kind: task)\n")
        write(True, True)
        self.assertEqual(ids(), ["demo-u"])  # held and hold-until both hidden, the unheld one shown
        write(False, False)
        self.assertEqual(ids(), ["demo-h", "demo-t", "demo-u"])  # released: they are back

    def test_dividers_join_the_frame(self):
        out = [l.replace("⚓", "⚓ ") for l in self.plain(pet.render(self.crew(), []))]  # one character a column
        j = 1 + pet.W - 2 - pet.TW
        self.assertEqual((out[0][j], out[-3][j], out[-3][0], out[-3][-1]), ("┬", "┴", "├", "┤"))  # the trophy column joins the top and the footer rule
        self.assertTrue(all(l[j] == "│" for l in out[1:-3]))
        strip = self.plain(pet.render_strip(self.crew(), []))
        self.assertEqual(strip[-1][j], "┴")
        for view in "tdl": self.assertNotIn("┴", "".join(self.plain(pet.render(self.crew(), [], view=view))))  # full-width views have no column

    def test_long_wait_stays_in_its_cell(self):
        for waited in (5 * 60, 2 * 3600, 4 * 86400 + 13 * 3600):
            x = self.h.read(self.h.worker(f"demo-w{waited}", lines=[f"needs-decision [at={NOW - waited}]: q"], active=NOW - waited))
            self.assertEqual({pet.vis(l) for l in pet.cell(1, x)}, {pet.CW})
        self.assertIn("●●●●● 4d 13h", pet.TAG.sub("", pet.cell(1, dict(x, hunger=5))[9]))

    def test_mochi_grid_starts_at_the_left_and_frame_fills_the_pane(self):
        label = lambda w: self.plain(pet.render_strip(self.crew(0, 1), [], w))[1 + 6].index("1 main")
        self.assertEqual({label(w) for w in (80, 150, 272)}, {label(80)})  # a wide pane does not push two Mochis towards its middle
        self.assertLessEqual(label(80), 1 + 2 + pet.CW // 2)
        self.assertEqual({pet.vis(l) for l in pet.render_strip(self.crew(), [], 150)}, {150})

class Keys(unittest.TestCase):
    LEFT = set("qwertasdfgzxcvb")

    def test_every_hint_is_a_left_hand_key(self):
        ws = [pet.main_worker(dict(agent_status="blocked"))]
        bars = [pet.TAG.sub("", l) for view in (None, "t", "d", "c", "g") for l in (pet.render(ws, [], 240, view=view)[-2], pet.render_strip(ws, [], 240, view=view)[0])]
        keys = {k for b in bars for k in re.findall(r"(?:^|  |· )([a-z]) (?:trophies|needs you|log|crew|week|today|redraw|close|back|prev|next)", b)}
        self.assertEqual(keys, set("qtdcgwr"))
        self.assertTrue(keys <= self.LEFT)
        self.assertIn("c log", bars[0])
        pages = pet.TAG.sub("", pet.page_keys(0, 2))
        self.assertIn("a prev s next", pages)
        self.assertTrue(set(re.findall(r"\b([a-z]) (?:prev|next)", pages)) <= self.LEFT)

    def test_old_right_hand_keys_still_work(self):
        self.assertEqual(pet.ALIASES, dict(l="c", n="s", p="a"))

class Hunger(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def test_drains_only_while_calling_and_feeds_on_message(self):
        waited = 2 * pet.HUNGER_STEP + 30
        wid = self.h.worker("demo-a", lines=[f"needs-decision [at={NOW - waited}]: A or B"], active=NOW - waited)
        self.assertEqual(self.h.read(wid)["hunger"], 3)
        handled = os.path.join(self.h.state, wid + ".inbox", "handled")
        os.utime(handled, (NOW - 5, NOW - 5))  # a message was handled: fed back to full
        self.assertEqual(self.h.read(wid)["hunger"], 5)
        self.assertEqual(self.h.read(wid, NOW + pet.HUNGER_STEP)["hunger"], 4)  # and drains again from the feed

    def test_long_busy_or_afk_is_not_hungry(self):
        wid = self.h.worker("demo-b", lines=[f"working [at={NOW - 86400}]: building"], active=NOW - 86400)
        self.assertEqual(self.h.read(wid)["hunger"], 5)

    def test_leaving_calling_feeds(self):
        wid = self.h.worker("demo-c", lines=[f"needs-decision [key=k] [at={NOW - 9999}]: A?", f"resolved [key=k] [at={NOW}]: A"])
        self.assertEqual(self.h.read(wid)["hunger"], 5)

class Panel(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def plain(self, lines): return [pet.TAG.sub("", l) for l in lines]

    def test_eight_shown_then_more(self):
        for i in range(10): self.h.worker(f"demo-t{i}", lines=[f"working [at={NOW}]: go"], born=NOW - 600 + i)
        p = pet.Pet(self.h.root)
        out = self.plain(pet.render(p.poll(NOW), p.trophies))
        self.assertIn("+2 more", out[0])
        self.assertIn("8 demo", "\n".join(out))
        self.assertNotIn("9 demo", "\n".join(out))
        self.assertTrue(all(pet.vis(l) == pet.W for l in out), [pet.vis(l) for l in out])

    def test_layout_one_to_nine(self):
        for n in range(1, 10):  # 80 columns: the trophy column leaves two Mochis across, so up to four rows
            rows = -(-min(n, 8) // 2)
            self.assertEqual(pet.grid(n), (2, rows, pet.W))
            self.assertEqual(pet.strip_rows(n), pet.STRIP_ROWS + pet.CH * (rows - 1))
            ws = [dict(id=f"demo-t{i}", project="demo", mood="busy", bubble="", sub="", age="1m", hunger=5, hn="fed", acc="cap") for i in range(n)]
            out = self.plain(pet.render_strip(ws, []))
            self.assertEqual(len(out), pet.strip_rows(n))
            self.assertTrue(all(pet.vis(l) == pet.W for l in out), (n, [pet.vis(l) for l in out]))
            self.assertEqual(("+1 more" in out[0]), n == 9)
        self.assertEqual(pet.grid(8, 240), (8, 1, 240))  # a wide pane fits all eight in one row; the frame fills the pane
        self.assertEqual(pet.grid(8, 160), (6, 2, 160))
        self.assertEqual(pet.grid(3, 40), (2, 2, pet.W))  # narrower than 80 keeps the 80-column frame
        self.assertEqual(pet.layout_for(pet.FULL_ROWS, 8, 240), "full")
        self.assertEqual(pet.layout_for(pet.FULL_ROWS, 8), "strip")  # four rows need a taller pane for the full panel
        self.assertEqual(pet.layout_for(pet.FULL_ROWS + 3 * pet.CH, 8), "full")

    def test_accessories_everyone_wears_one(self):
        ids = [self.h.worker(f"demo-t{i}", lines=[f"working [at={NOW}]: go"], born=NOW - 900 + i) for i in range(7)]
        c = self.h.worker("other-one", project="other", lines=[f"working [at={NOW}]: go"])
        p = pet.Pet(self.h.root)
        ws = {w["id"]: w for w in p.poll(NOW)}
        self.assertEqual([ws[i]["acc"] for i in ids], ["collar", "scarf", "cap", "sunglasses", "mask", "collar", "scarf"])
        self.assertEqual(ws[c]["acc"], "collar")  # a lone worker is not bare
        os.remove(os.path.join(self.h.state, ids[1] + ".meta"))
        self.h.worker("demo-new", lines=[f"working [at={NOW}]: go"], born=NOW)
        ws = {w["id"]: w for w in p.poll(NOW + 3)}
        self.assertEqual(ws["demo-new"]["acc"], "scarf")  # a newcomer takes the first free one; the others keep theirs
        self.assertEqual(ws[ids[2]]["acc"], "cap")
        self.assertEqual(pet.colour_of("demo"), pet.colour_of("demo"))

    def test_accessories_show_on_the_sprite(self):
        for i in range(len(pet.PROJECT_PALS)):
            bare = pet.creature("busy", None, i)
            self.assertEqual(len({bare} | {pet.creature("busy", a, i) for a in pet.ACCS}), 1 + len(pet.ACCS))

    def test_animation_frames(self):
        for m in pet.MC:
            for a in pet.ACCS:
                f0, f1 = pet.creature(m, a, 6, 0), pet.creature(m, a, 6, 1)
                self.assertNotEqual(f0, f1, (m, a))  # every mood moves
                self.assertEqual(len(f1), 6)
                self.assertTrue(all(pet.vis(l) == 12 for l in f1))  # same footprint: the cell never jitters
        self.assertEqual(pet.creature("busy", "cap", 0), pet.creature("busy", "cap", 0, 0))  # frame 0 is the still
        ws = [dict(id="demo-a", project="demo", mood="busy", bubble="", sub="", age="1m", hunger=5, hn="fed", acc="cap"),
              dict(id="demo-b", project="demo", mood="asleep", bubble="", sub="", age="1m", hunger=5, hn="fed", acc="scarf")]
        c = lambda t: [pet.cell(i, w, t)[:6] for i, w in enumerate(ws, 1)]
        self.assertNotEqual(c(0)[0], c(1)[0])  # busy moves every tick
        self.assertEqual(c(0)[1], c(1)[1])  # asleep breathes at half speed
        self.assertNotEqual(c(1)[1], c(2)[1])
        self.assertEqual(pet.cell(1, ws[0])[:6], [pet.center(x, pet.CW) for x in pet.creature("busy", "cap", pet.colour_of("demo"))])  # still: frame 0 for all

    def test_label_two_lines(self):
        w = dict(id="kara-web-unhide", project="kara-website", mood="busy", bubble="", sub="", age="1m", hunger=5, hn="fed", acc="cap")
        cell = [pet.TAG.sub("", l) for l in pet.cell(2, w)]
        self.assertEqual((cell[6].strip(), cell[7].strip()), ("2 kara-website", "unhide"))
        long = dict(w, id="x-" + "y" * 40, project="p" * 40)
        cell = [pet.TAG.sub("", l) for l in pet.cell(12, long)]
        self.assertEqual((len(cell[6]), len(cell[7])), (pet.CW, pet.CW))
        self.assertEqual(cell[6].strip(), "12 " + "p" * 14 + "…")  # each line is cut to the column on its own, one column free
        self.assertTrue(cell[7].strip().endswith("…") and len(cell[7].strip()) == pet.CW - 1)

    THREE = json.dumps(dict(v=1, ts=NOW - 5, event="task.merged", task="a-three", via="pr")) + "\n"

    def ledger(self, *recs, raw=""):
        with open(os.path.join(self.h.state, "fleet-ledger.jsonl"), "a") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs) + raw)

    def test_ledger_merges_pr_and_local_and_junk(self):
        pet_ = pet.Pet(self.h.root)
        self.assertEqual(pet_.poll(NOW), [])  # no ledger file yet
        self.assertEqual(pet_.trophies, [])
        self.ledger(dict(v=1, ts=NOW - 50, event="task.dispatched", task="a-one", project="/x/projects/alpha"),
                    dict(v=1, ts=NOW - 40, event="task.merged", task="a-one", via="pr", pr="https://x/pull/1"),
                    dict(v=1, ts=NOW - 30, event="task.merged", task="a-two", via="local", extra=[1]),
                    dict(v=1, ts=NOW - 20, event="task.future", task="a-one"), dict(ts="x", event="task.merged", task="bad"),
                    dict(v=1, ts=NOW - 40, event="task.merged", task="a-one", via="pr"),  # a repeated record is one trophy
                    raw="\nnot json\n[1]\n" + self.THREE[:20])  # blank, malformed, non-object, then a half-written last line
        pet_.poll(NOW)
        self.assertEqual([t[:2] for t in pet_.trophies], [("alpha", "one"), (None, "a two")])
        self.ledger(raw=self.THREE[20:])  # the line is completed later: now it counts
        pet_.poll(NOW + 3)
        self.assertEqual(len(pet_.trophies), 3)
        off = pet_.ledger.off
        pet_.poll(NOW + 6)
        self.assertEqual(pet_.ledger.off, off)  # only new bytes are read
        fresh = pet.Pet(self.h.root)
        fresh.poll(NOW)
        self.assertEqual(len(fresh.trophies), 3)  # persists across restarts
        open(os.path.join(self.h.state, "fleet-ledger.jsonl"), "w").close()  # truncated: start over
        pet_.poll(NOW + 9)
        self.assertEqual(pet_.trophies, [])

    def test_project_lookup_order(self):
        self.h.worker("m-meta", project="frommeta")
        self.h.worker("m-both", project="frommeta")
        self.ledger(dict(v=1, ts=NOW, event="task.dispatched", task="m-both", project="/p/fromledger"),
                    dict(v=1, ts=NOW, event="task.dispatched", task="m-null", project=None),
                    *[dict(v=1, ts=NOW, event="task.merged", task=t, via="local") for t in ("m-meta", "m-both", "m-null")])
        p = pet.Pet(self.h.root)
        p.poll(NOW)
        self.assertEqual(sorted(t[:2] for t in p.trophies if t[0]), [("fromledger", "both"), ("frommeta", "meta")])
        self.assertEqual([t[:2] for t in p.trophies if not t[0]], [(None, "m null")])  # neither: project omitted

    def test_project_falls_back_to_projects_md(self):
        os.makedirs(os.path.join(self.h.root, "data"))
        with open(os.path.join(self.h.root, "data", "projects.md"), "w") as f:
            f.write("# Projects\n\n- sb [x] - short\n- sbmail [no-mistakes] - Purchase orders\n")
        self.ledger(*[dict(v=1, ts=NOW, event="task.merged", task=t, via="local") for t in ("sbmail-inbound-line-search", "sbmailer-x", "sb-y")])
        p = pet.Pet(self.h.root)
        p.poll(NOW)
        self.assertEqual(sorted((t[0], t[3]) for t in p.trophies if t[0]), [("sb", "y"), ("sbmail", "inbound-line-search")])  # longest match wins; sbmailer-x has none

    def test_only_todays_merges(self):
        day = 86400
        self.ledger(*[dict(v=1, ts=NOW + k * day, event="task.merged", task=n, via="local") for n, k in (("old", -2), ("yest", -1), ("now", 0), ("later", 1))])
        p = pet.Pet(self.h.root)
        p.week = False
        p.poll(NOW)
        self.assertEqual([t[1] for t in p.trophies], ["now"])
        p.poll(NOW + day)
        self.assertEqual([t[1] for t in p.trophies], ["later"])

    def test_party_on_new_merge_for_a_shown_worker(self):
        wid = self.h.worker("demo-merge", lines=[f"done [at={NOW}]: PR https://x/pull/1"])
        self.ledger(dict(v=1, ts=NOW - 900, event="task.merged", task=wid, via="pr"))  # backlog at startup: no party
        p = pet.Pet(self.h.root)
        self.assertEqual(p.poll(NOW)[0]["mood"], "calling")
        self.ledger(dict(v=1, ts=NOW, event="task.merged", task=wid, via="pr"), dict(v=1, ts=NOW, event="task.merged", task="gone-one", via="local"))
        w = p.poll(NOW + 3)[0]
        self.assertEqual((w["mood"], w["sub"], w["bubble"]), ("party", "merged!", ""))
        self.assertEqual(p.poll(NOW + 3 + pet.PARTY_SECS - 1)[0]["mood"], "party")
        self.assertEqual(p.poll(NOW + 3 + pet.PARTY_SECS)[0]["mood"], "calling")  # the party ends; the cup is already in the column
        self.assertEqual(len(p.trophies), 3)

    def test_trophy_column(self):
        items = [(f"p{i}", "t", "12:0" + str(i % 10), "t", "local") for i in range(30)]
        col = [pet.TAG.sub("", l) for l in pet.trophy_col(items, 8)]
        self.assertEqual(len(col), 8)
        self.assertTrue(all(len(l) == pet.TW for l in col))
        self.assertIn("today: 30", col[1])
        self.assertRegex(col[2], r"p29 +×1 $")  # newest project on top
        self.assertIn("last 12:09", col[3])
        self.assertRegex(col[4], r"p28 +×1 $")
        self.assertIn("+28 more", col[6])  # overflow counts projects: 30 total, 2 shown
        self.assertIn("none yet today", pet.TAG.sub("", "".join(pet.trophy_col([], 4))))
        self.assertNotIn("more", "".join(pet.TAG.sub("", l) for l in pet.trophy_col(items[:2], 8)))

    def test_trophy_week_window(self):
        at = lambda d, h=12, m=0: time.mktime((2026, 9, d, h, m, 0, 0, 0, -1))  # Sep 21 2026 is a Monday
        merged = [dict(task=f"a-{n}", ts=ts, project="a", ref="") for n, ts in
                  (("sun", at(20, 23, 59)), ("mon", at(21, 0, 0)), ("wed", at(23, 14, 5)), ("sun2", at(27, 23, 59)), ("next", at(28, 0, 0)))]
        names = lambda now, week: [t[1] for t in pet.trophies_today(merged, now, week)]
        self.assertEqual(names(at(23, 15), True), ["mon", "wed", "sun2"])  # Monday 00:00 through Sunday; the Sunday before and Monday after are out
        self.assertEqual(names(at(27, 23, 59), True), ["mon", "wed", "sun2"])
        self.assertEqual(names(at(28, 1), True), ["next"])
        self.assertEqual(names(at(23, 15), False), ["wed"])  # today alone is unchanged
        self.assertEqual([t[2] for t in pet.trophies_today(merged, at(23, 15), True)][1], "Wed 14:05")
        self.assertEqual(pet.trophies_today(merged, at(23, 15))[0][2], "14:05")

    def test_trophy_week_toggle(self):
        self.ledger(dict(v=1, ts=NOW - 3 * 86400, event="task.merged", task="a-old", via="local"),
                    dict(v=1, ts=NOW, event="task.merged", task="a-new", via="local"))
        p = pet.Pet(self.h.root)
        self.assertTrue(p.week)  # opens on this week
        p.poll(NOW)
        self.assertEqual(len(p.trophies), 2 if time.localtime(NOW).tm_wday >= 3 else 1)  # three days back is this week only from Thursday on
        p.week = False
        p.poll(NOW)
        self.assertEqual([t[1] for t in p.trophies], ["a new"])
        items = [("a", "x", "Mon 09:00", "fix-x", "PR #7")]
        col = [pet.TAG.sub("", l) for l in pet.trophy_col(items, 8, True)]
        self.assertIn("trophies · this week", col[0])
        self.assertIn("this week: 1", col[1])
        self.assertIn("last Mon 09:00", col[3])
        self.assertIn("none yet this week", "".join(pet.TAG.sub("", l) for l in pet.trophy_col([], 4, True)))
        out = [pet.TAG.sub("", l) for l in pet.trophy_room(items, 4, 70, True)]
        self.assertIn("trophy room · this week", out[0])
        self.assertIn("Mon 09:00 fix-x PR #7", out[2])
        ws = [pet.main_worker(dict(agent_status="working"))]
        self.assertIn("w week", "".join(pet.TAG.sub("", l) for l in pet.render(ws, items)))
        self.assertIn("w today", "".join(pet.TAG.sub("", l) for l in pet.render(ws, items, week=True)))
        self.assertIn("w today", pet.TAG.sub("", pet.draw(ws, items, pet.STRIP_ROWS, 120, week=True)[0]))

    def test_trophies_group_by_project_newest_first(self):
        items = [("a", "x", "09:00", "x", ""), ("b", "y", "10:00", "y", ""), ("a", "z", "11:00", "z", ""), (None, "q", "12:00", "q", "")]
        self.assertEqual([(p, len(ts)) for p, ts in pet.by_project(items)], [(None, 1), ("a", 2), ("b", 1)])
        col = [pet.TAG.sub("", l) for l in pet.trophy_col(items, 12)]
        self.assertIn("today: 4", col[1])
        self.assertRegex(col[2], r"no project +×1 $")
        self.assertRegex(col[4], r" a +×2 $")  # counts flush right, so they line up
        self.assertIn("last 11:00", col[5])  # the newest merge of the project

    def test_room_name_and_ref(self):
        self.assertEqual(pet.room_name("alpha-fix-it", "alpha"), "fix-it")
        self.assertEqual(pet.room_name("alpha", "alpha"), "alpha")
        self.assertEqual(pet.room_name("beta-x", "alpha"), "beta-x")
        self.assertEqual(pet.room_name("beta-x", None), "beta-x")
        self.ledger(dict(v=1, ts=NOW - 3, event="task.dispatched", task="a-one", project="/x/a"),
                    dict(v=1, ts=NOW - 2, event="task.merged", task="a-one", via="pr", pr="https://github.com/o/r/pull/42"),
                    dict(v=1, ts=NOW - 1, event="task.merged", task="a-two", via="local"))
        p = pet.Pet(self.h.root)
        p.poll(NOW)
        self.assertEqual([t[3:] for t in p.trophies], [("one", "PR #42", "https://github.com/o/r/pull/42"), ("a-two", "local", "")])

    def test_trophy_room(self):
        items = [("a", "x", "09:00", "fix-x", "PR #7"), ("b", "y", "10:00", "y", "local"), ("a", "z", "11:00", "z", "PR #9")]
        out = [pet.TAG.sub("", l) for l in pet.trophy_room(items, 9, 70)]
        self.assertEqual((len(out), {len(l) for l in out}), (9, {70}))
        self.assertIn("trophy room", out[0])
        self.assertIn("a ×2", out[1])  # newest project first (a's 11:00 beats b's 10:00)
        self.assertIn("11:00 z PR #9", out[2])
        self.assertIn("09:00 fix-x PR #7", out[3])
        self.assertIn("b ×1", out[4])
        self.assertIn("10:00 y local", out[5])
        self.assertIn("none yet today", pet.TAG.sub("", pet.trophy_room([], 3, 70)[0]))

    def test_trophy_room_flows_across_the_width(self):
        txt = lambda ls: [pet.TAG.sub("", l) for l in ls]
        items = [(f"p{i % 3}", "t", f"{i:02d}:00", f"task{i}", "local") for i in range(12)]  # 3 projects x 4 merges = 15 lines
        for w, _ in ((70, 1), (78, 2), (108, 3), (180, 5)):
            out = txt(pet.trophy_room(items, 11, w))
            self.assertEqual((len(out), {len(l) for l in out}), (11, {w}))
            shown = " ".join(out)
            if w >= 108: self.assertTrue(all(f"task{i}" in shown for i in range(12)), w)  # all of it at once
        self.assertEqual(len(pet.trophy_pages(items, 11, 108)), 1)
        self.assertEqual(len(pet.trophy_pages(items, 11, 108)[0]), 2)  # 15 lines, 10 a column: side by side, not paged
        self.assertEqual(txt(pet.trophy_room(items, 11, 108))[2].count("task"), 2)
        # more than fits in one column (10 lines) at 70 wide: paged, every merge on exactly one page, header says so
        pages = pet.trophy_pages(items, 11, 70)
        self.assertGreater(len(pages), 1)
        seen = [i for pg in range(len(pages)) for i in range(12) if f"task{i} " in " ".join(txt(pet.trophy_room(items, 11, 70, page=pg))) + " "]
        self.assertEqual(sorted(seen), list(range(12)))
        self.assertIn(f"page 2/{len(pages)}", txt(pet.trophy_room(items, 11, 70, page=1))[0])
        self.assertIn("page 1/", txt(pet.trophy_room(items, 11, 70, page=-5))[0])  # out of range clamps
        self.assertIn(f"page {len(pages)}/", txt(pet.trophy_room(items, 11, 70, page=99))[0])
        self.assertNotIn("page", txt(pet.trophy_room(items[:2], 11, 70))[0])
        self.assertIn("a prev s next", txt(pet.trophy_room(items, 11, 70))[0])
        # a project longer than a column carries on in the next one under a "↳" line; no header ends a column alone
        many = [("big", "t", "09:00", f"m{i}", "") for i in range(14)]
        cols = pet.trophy_pages(many, 11, 78)[0]
        self.assertTrue(pet.TAG.sub("", cols[1][0]).strip().startswith("↳ big"))
        self.assertEqual(len(cols[0]), 10)

    def test_trophy_room_paging_in_the_frame(self):
        ws = [pet.main_worker(dict(agent_status="working"))]
        items = [("demo", "t", "12:00", f"t{i}", "local") for i in range(30)]
        for width in (80, 120, 200):
            a, b = pet.draw(ws, items, 40, width, view="t"), pet.draw(ws, items, 40, width, view="t", page=1)
            self.assertEqual({len(pet.TAG.sub("", l)) for l in a}, {len(pet.TAG.sub("", l)) for l in b})
            self.assertEqual(len(a), len(pet.draw(ws, items, 40, width)))

    def test_room_toggle_keeps_the_height(self):
        ws = [pet.main_worker(dict(agent_status="working"))]
        items = [("demo", "t", "12:00", "t", "local")] * 5
        for rows in (pet.STRIP_ROWS, 40):
            a, b = pet.draw(ws, items, rows), pet.draw(ws, items, rows, view="t")
            self.assertEqual(len(a), len(b))
            self.assertNotIn("main", "".join(pet.TAG.sub("", l) for l in b[3:-3]))
        self.assertIn("t trophies", "".join(pet.TAG.sub("", l) for l in pet.draw(ws, items, 40)))
        self.assertIn("t back", "".join(pet.TAG.sub("", l) for l in pet.draw(ws, items, 40, view="t")))
        self.assertIn("t back", pet.TAG.sub("", pet.draw(ws, items, pet.STRIP_ROWS, view="t")[0]))
        self.assertIn("t trophies", pet.TAG.sub("", pet.draw(ws, items, pet.STRIP_ROWS)[0]))

    def pixels(self, lines):  # sprite markup -> its half-cell pixels, one colour (or ".") each, whatever glyphs draw them
        rows = []
        for line in lines:
            top, bot = [], []
            for t, fg, bg, bold, ln, rev in pet.parse(line):
                for ch in t:
                    a, b = {" ": (None, None), "█": (fg, fg), "▀": (fg, bg), "▄": (bg, fg)}[ch]
                    if rev: a, b = b, a  # a reversed ▀ shows the background on top and its colour below
                    top.append(a or "."); bot.append(b or ".")
            rows += [" ".join(top), " ".join(bot)]
        return "\n".join(rows)

    def test_sprites_match_the_agreed_mochi(self):
        # crc32 of every mood x colour x accessory (frame 0) pixel as drawn by the approved design (herdr-pet-tamagotchi-alts/build.py),
        # except the teal collar, red instead of cyan so it shows. A change here means the pet no longer looks like the Mochi the captain picked.
        s = "\n".join(self.pixels(pet.creature(m, a, i)) for m in pet.MC for i in range(8) for a in [None] + pet.ACCS)
        self.assertEqual(zlib.crc32(s.encode()), 1808506160)
        self.assertTrue(all(len(pet.creature(m)) == 6 for m in pet.MC))

    def test_split_cells_all_use_the_upper_half(self):  # ▀ and ▄ round differently in an odd-height cell (Ghostty at 8 x 17): mixed, a line's edges step by a pixel
        drawn = "".join(pet.TAG.sub("", l) for m in pet.MC for i in range(len(pet.PALS)) for a in [None] + pet.ACCS for f in (0, 1) for l in pet.creature(m, a, i, f))
        self.assertEqual(set(drawn), {" ", "▀", "█"})
        self.assertEqual(pet.to_ansi("{#ffb454}{v}▀{/}"), "\x1b[0;7;38;2;255;180;84m▀\x1b[0m")

    def test_focus_cmds(self):
        self.assertEqual(pet.focus_cmds(dict(ws="w1", tab="w1:t2"), "h"), [["h", "workspace", "focus", "w1"], ["h", "tab", "focus", "w1:t2"]])

    def test_short_task(self):
        self.assertEqual(pet.short_task("kara-web-unhide", "kara-website"), "unhide")
        self.assertEqual(pet.short_task("aml-universal-features", "research"), "aml universal features")

    def test_once_cli(self):
        self.h.worker("demo-cli", lines=[f"working [at={int(time.time())}]: go"], active=time.time())
        out = subprocess.run([sys.executable, pet.__file__, "--once"], env={**os.environ, "FM_HOME": self.h.root},
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("demo", out)
        self.assertIn("busy", out)

    def test_hearts_solid_and_hollow(self):
        h = self.plain([pet.hearts(3)])[0]
        self.assertEqual((h, pet.vis(pet.hearts(3))), ("●●●○○", 5))
        self.assertNotIn("♥", pet.hearts(5))

class Links(unittest.TestCase):
    URL = "https://github.com/o/r/pull/42"
    OPEN, CLOSE = f"\x1b]8;;{URL}\x1b\\", "\x1b]8;;\x1b\\"

    def test_link_takes_no_columns(self):
        s = "a " + pet.link(self.URL, pet.c(pet.DIM, "PR #42")) + " b"
        self.assertEqual(pet.vis(s), len("a PR #42 b"))
        self.assertEqual(pet.TAG.sub("", s), "a PR #42 b")
        self.assertEqual(pet.vis(pet.padr(s, 20)), 20)
        self.assertEqual(pet.vis(pet.center(s, 20)), 20)
        out = pet.to_ansi(s)
        self.assertEqual(out.count(self.OPEN), 1)
        self.assertEqual(re.sub(r"\x1b\]8;;[^\x1b]*\x1b\\|\x1b\[[0-9;]*m", "", out), "a PR #42 b")  # OSC 8 wraps only the PR text
        self.assertEqual(sorted([out.index(self.OPEN), out.index("PR #42"), out.index(self.CLOSE), out.index(" b")]),
                         [out.index(self.OPEN), out.index("PR #42"), out.index(self.CLOSE), out.index(" b")])
        self.assertTrue(pet.to_ansi("{>" + self.URL + "}open").endswith(self.CLOSE + "\x1b[0m"))  # a link never runs past its line

    def test_only_plain_urls_link(self):
        for bad in ("", None, "javascript:alert(1)", "https://x/pull/1\x1b]8;;evil", "https://x/{b}", "https://x /pull/1"):
            self.assertEqual(pet.link(bad, "PR"), "PR", bad)

    def test_review_card_says_what_and_links_the_pr_once(self):
        d = dict(kind="review", text=f"PR {self.URL} checks green", waiting="4d 13h", at=0, report="/fm/data/x/report.md", pr=self.URL,
                 title="post-race training-engine rehaul", hold="2026-10-25")
        x = dict(id="demo-x", project="demo", decision=d)
        lines = pet.decision_card(x, 120)
        self.assertEqual([pet.TAG.sub("", l) for l in lines], [" ● review  demo · post-race training-engine rehaul", "   review & merge PR #42 · checks green",
                                                               "   waiting 4d 13h · report data/x/report.md · on hold to 2026-10-25"])
        out = "".join(pet.to_ansi(l) for l in lines)
        self.assertEqual(out.count(self.OPEN), 1)  # the PR once, as a short link to the full URL
        self.assertIn(self.OPEN + "PR #42" + self.CLOSE, out)
        self.assertNotIn(self.URL, pet.TAG.sub("", "".join(lines)))
        for w in (60, 40, 24):  # narrow: every line is cut to the width, never past it
            for l in pet.decision_card(x, w): self.assertLessEqual(pet.vis(l), w)
        bare = pet.TAG.sub("", "\n".join(pet.decision_card(dict(x, decision=dict(d, report="", pr="", title="", hold="", text="report ready")), 80)))
        self.assertEqual(bare, " ● review  demo · x\n   read the report · report ready\n   waiting 4d 13h")  # a scout: no PR, the short task name

    def test_decide_card_keeps_its_question(self):
        d = dict(kind="needs-decision", text=f"ship A or B? see {self.URL}", waiting="5m", at=0, report="", pr=self.URL)
        lines = [pet.TAG.sub("", l) for l in pet.decision_card(dict(id="demo-x", project="demo", decision=d), 80)]
        self.assertEqual(lines[1:], ["   ship A or B? see PR #42", "   waiting 5m · PR #42"])

    def test_trophy_room_links_prs_with_a_url_only(self):
        items = [("a", "x", "09:00", "fix-x", "PR #42", self.URL), ("a", "y", "10:00", "y", "PR #7", ""), ("a", "z", "11:00", "z", "local", "")]
        lines = pet.trophy_room(items, 6, 70)
        self.assertEqual({pet.vis(l) for l in lines}, {70})
        out = "\n".join(pet.to_ansi(l) for l in lines)
        self.assertEqual(out.count("\x1b]8;;https"), 1)  # PR #7 has no URL in its record: plain text, never a guessed link
        self.assertIn(self.OPEN + "PR #42" + "\x1b[0m" + self.CLOSE, out)
        self.assertIn("09:00 fix-x PR #42", pet.TAG.sub("", "".join(lines)))

    def test_frames_stay_square_with_links(self):
        h = Home()
        try:
            ws = [h.read(h.worker("demo-l", lines=[f"done [at={NOW}]: ready"], pr=self.URL))]
            items = [("demo", "l", "12:00", "l", "PR #42", self.URL)] * 3
            for rows, width, view in ((40, 80, "d"), (40, 80, "t"), (pet.STRIP_ROWS, 80, "d"), (pet.STRIP_ROWS, 156, "t")):
                out = pet.draw(ws, items, rows, width, view=view)
                self.assertEqual(len({pet.vis(l) for l in out}), 1, (rows, width, view))
                self.assertIn("\x1b]8;;https", "".join(pet.to_ansi(l) for l in out))
        finally: h.tmp.cleanup()

class CaptainsLog(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def at(self, d, hr=12, m=0): return int(time.mktime((2026, 10, d, hr, m, 0, 0, 0, -1)))
    def plain(self, lines): return [pet.TAG.sub("", l) for l in lines]

    def ledger(self, *recs):
        with open(os.path.join(self.h.state, "fleet-ledger.jsonl"), "a") as f: f.write("".join(json.dumps(dict(v=1, **r)) + "\n" for r in recs))

    def st(self, d, hr, task, state, text="x"): return dict(ts=self.at(d, hr), event="task.status", task=task, state=state, key=None, text=text)

    def fleet(self):
        a = self.at
        self.ledger(dict(ts=a(8, 9), event="task.dispatched", task="kara-x", project="/p/client-kara"),
                    dict(ts=a(8, 9), event="task.dispatched", task="portal-y", project="kara-portal"),
                    self.st(8, 10, "kara-x", "needs-decision"), self.st(8, 11, "kara-x", "needs-decision", "again"),  # asked twice: one decision
                    self.st(8, 12, "portal-y", "blocked"), self.st(8, 13, "portal-y", "failed"),
                    self.st(8, 14, "kara-x", "working"),  # a later line closes the ask without an answer
                    self.st(8, 15, "kara-x", "needs-decision", "token?"),
                    self.st(9, 9, "kara-x", "resolved"), self.st(9, 9, "kara-x", "resolved"),  # a repeated record counts once
                    self.st(9, 10, "kara-x", "done"), self.st(9, 10, "kara-x", "done", "again"),
                    dict(ts=a(9, 11), event="task.merged", task="kara-x", via="pr", pr="https://github.com/o/client-kara/pull/25"),
                    dict(ts=a(9, 12), event="task.merged", task="portal-y", via="pr", pr="https://github.com/o/kara-portal/pull/4"),
                    dict(ts=a(9, 13), event="task.merged", task="pet-z", via="local"), dict(ts=a(9, 14), event="task.merged", task="pet-w", via="local"),
                    dict(ts=a(9, 15), event="task.dispatched", task="kara-v", project="client-kara"),
                    self.st(9, 16, "kara-v", "needs-decision"), self.st(9, 17, "portal-q", "blocked"),
                    dict(ts=a(7, 10), event="task.dispatched", task="gone-u", project="garmin"), self.st(7, 11, "gone-u", "paused"),
                    dict(ts=a(1, 10), event="task.cleaned_up", task="gone-u"))
        p = pet.Pet(self.h.root)
        p.poll(a(9, 18))
        return p

    def test_one_entry_per_day_newest_first(self):
        p = self.fleet()
        text = [(d.isoformat(), pet.TAG.sub("", " ".join(ws))) for d, ws in p.log]
        self.assertEqual([d for d, _ in text], ["2026-10-09", "2026-10-08", "2026-10-07", "2026-10-01"])
        self.assertEqual(text[0][1], "Day 2026-10-09. One task set sail. Two PRs landed (client-kara #25, kara-portal #4). Two local branches landed (pet-z, pet-w). "
                                     "One task reported done. One decision raised, one answered. One blocker hit. client-kara waits on your call. portal-q is stuck on a blocker.")
        self.assertEqual(text[1][1], "Day 2026-10-08. Two tasks set sail. Two decisions raised. One blocker hit. One task ran aground (kara-portal). client-kara waited on your call.")
        self.assertEqual(text[2][1], "Day 2026-10-07. One task set sail.")
        self.assertEqual(text[3][1], "Day 2026-10-01. Quiet seas.")  # records, but nothing the log tells

    def test_prs_link_and_locals_count(self):
        p = self.fleet()
        words = p.log[0][1]
        self.assertIn("\x1b]8;;https://github.com/o/client-kara/pull/25\x1b\\", "".join(pet.to_ansi(w) for w in words))
        self.ledger(dict(ts=self.at(9, 17), event="task.merged", task="pet-z", via="local"))
        p.poll(self.at(9, 18))
        self.assertIn("Three local branches landed (pet-z ×2, pet-w).", pet.TAG.sub("", " ".join(p.log[0][1])))
        log = p.log
        p.poll(self.at(9, 19))
        self.assertIs(p.log, log)  # nothing new in the ledger: not rebuilt
        p.poll(self.at(10, 9))
        self.assertIn("client-kara waited on your call.", pet.TAG.sub("", " ".join(p.log[0][1])))  # a new day: yesterday's waits are past tense

    def test_view_fits_and_pages(self):
        p = self.fleet()
        for w in (60, 78, 154):  # the frame's room is never under 78; 60 still fits the heading
            pages = pet.log_pages(p.log, 11, w)
            for pg in range(len(pages)):
                out = pet.log_room(p.log, 11, w, pg)
                self.assertEqual((len(out), {pet.vis(l) for l in out}), (11, {w}))
            seen = " ".join(" ".join(self.plain(pet.log_room(p.log, 11, w, pg))) for pg in range(len(pages)))
            self.assertTrue(all(f"Day 2026-10-0{d}" in seen for d in (1, 7, 8, 9)), w)  # every day on some page
        self.assertEqual(len(pet.log_pages(p.log, 30, 154)), 1)
        self.assertGreater(len(pet.log_pages(p.log, 11, 60)), 1)
        self.assertIn("page 2/", self.plain(pet.log_room(p.log, 11, 60, 1))[0])
        self.assertIn("captain's log · four days", self.plain(pet.log_room(p.log, 11, 78))[0])
        self.assertIn("nothing logged yet", self.plain(pet.log_room([], 11, 78))[0])
        self.assertEqual(pet.wrap([pet.c(pet.FG, "x" * 50)], 10), [pet.c(pet.FG, "x" * 9 + "…")])  # too long for any line: cut, not overflowing

    def test_view_in_the_frame(self):
        p = self.fleet()
        ws = [pet.main_worker(dict(agent_status="working"))]
        for rows in (40, pet.STRIP_ROWS):
            a, b = pet.draw(ws, [], rows), pet.draw(ws, [], rows, view="c", log=p.log)
            self.assertEqual((len(a), {pet.vis(l) for l in b}), (len(b), {pet.W}))
            body = "\n".join(self.plain(b))
            self.assertIn("Day 2026-10-09.", body)
            self.assertIn("c back", body)
            self.assertNotIn("main session", body)  # the Mochis are replaced
        self.assertIn("c log", "\n".join(self.plain(pet.draw(ws, [], 40))))
        self.assertIn("c log", self.plain(pet.draw(ws, [], pet.STRIP_ROWS, 120))[0])
        self.assertIn("c back", self.plain(pet.draw(ws * 9, [], pet.STRIP_ROWS, 60, view="c"))[0])  # tight: the open log's way back stays

class MainMochi(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def pet(self, status="working", cwd=None, n=0):
        for i in range(n): self.h.worker(f"demo-t{i}", lines=[f"working [at={NOW}]: go"], born=NOW - 600 + i)
        panes = [dict(pane_id="w1:p9", cwd="/elsewhere", agent_status="working"),
                 dict(pane_id="w1:p1", cwd=cwd or self.h.root, agent_status=status, workspace_id="w1", tab_id="w1:t1")]
        return pet.Pet(self.h.root, lambda: panes)

    def test_first_and_own_colour(self):
        ws = self.pet(n=2).poll(NOW)
        self.assertEqual([w["id"] for w in ws], ["firstmate", "demo-t0", "demo-t1"])
        m = ws[0]
        self.assertEqual((m["colour"], m["acc"], m["hunger"]), (pet.MAIN, "collar", None))
        self.assertNotIn(pet.MAIN, {pet.colour_of(p) for p in ("demo", "kara-website", "x", "y")})  # never a project colour
        self.assertEqual(pet.colour_of("anything") < len(pet.PROJECT_PALS), True)
        self.assertNotIn(pet.PALS[pet.MAIN]["B"], [p["B"] for p in pet.PROJECT_PALS])
        self.assertNotEqual(pet.PALS[pet.MAIN]["L"], pet.PALS[pet.MAIN]["B"])  # collar shows on the body
        self.assertEqual(pet.focus_cmds(m), [["herdr", "workspace", "focus", "w1"], ["herdr", "tab", "focus", "w1:t1"]])
        lines = pet.render(ws, [])
        self.assertIn(pet.center(pet.creature("busy", "collar", pet.MAIN)[2], pet.CW), "\n".join(lines))
        out = "\n".join(pet.TAG.sub("", l) for l in lines)
        self.assertIn("1 main", out)
        self.assertIn("firstmate", out)
        self.assertIn("main session", out)
        self.assertTrue(all(pet.vis(l) == pet.W for l in lines))

    def test_absent_without_home_pane_or_herdr(self):
        self.assertEqual(self.pet(cwd="/elsewhere").poll(NOW), [])
        self.assertEqual(pet.Pet(self.h.root).poll(NOW), [])  # no Herdr
        def boom(): raise FileNotFoundError("herdr")
        self.assertEqual(pet.Pet(self.h.root, boom).poll(NOW), [])  # Herdr gone: never an error

    def test_mood_from_agent_status(self):
        got = {s: self.pet(s).poll(NOW)[0] for s in ("working", "idle", "blocked", "done", "unknown")}
        self.assertEqual({s: (w["mood"], w["bubble"]) for s, w in got.items()},
                         dict(working=("busy", ""), idle=("asleep", ""), blocked=("calling", "needs you!"), done=("asleep", ""), unknown=("asleep", "")))

    def test_counts_toward_eight(self):
        ws = self.pet(n=8).poll(NOW)
        self.assertEqual(len(ws), 9)
        out = [pet.TAG.sub("", l) for l in pet.render_strip(ws, [])]
        self.assertIn("+1 more", out[0])
        self.assertIn("8 demo", "\n".join(out))
        self.assertIn("t6", "\n".join(out))
        self.assertNotIn("t7", "\n".join(out))
        self.assertEqual(len(out), pet.strip_rows(9))

class SecondMate(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def mate(self, wid="mini", lines=(), host="mac-mini", active=NOW - 60):
        with open(os.path.join(self.h.state, wid + ".meta"), "w") as f:
            f.write(f"window=remote:{wid}\nproject=/Users/x/firstmate-remote\nkind=secondmate\nmode=secondmate\nremote_host={host}\n")
        if lines:
            st = os.path.join(self.h.state, wid + ".status")
            with open(st, "w") as f: f.write("".join(l + "\n" for l in lines))
            os.utime(st, (active, active))
        return self.h.read(wid)

    def test_labelled_by_id_with_a_fixed_look(self):
        w = self.mate(lines=[f"working [at={NOW}]: building a remote thing"])
        self.assertEqual((w["id"], w["project"], w["colour"], w["acc"], w["kind"]), ("mini", "mini", pet.SECOND, "collar", "secondmate"))
        self.assertNotIn(pet.SECOND, {pet.colour_of(p) for p in ("demo", "firstmate-remote", "x", "y")})
        self.assertNotIn(pet.PALS[pet.SECOND]["B"], [p["B"] for p in pet.PROJECT_PALS + [pet.MAIN_PAL]])
        self.assertNotEqual(pet.PALS[pet.SECOND]["L"], pet.PALS[pet.SECOND]["B"])  # the collar shows on the body

    def test_quiet_or_working_is_a_calm_doze(self):
        for lines in ([], [f"working [at={NOW - 7200}]: building"], [f"done [at={NOW}]: PR https://x/pull/1"], [f"failed [at={NOW}]: no"]):
            w = self.mate(lines=lines, active=NOW - 7200)
            self.assertEqual((w["mood"], w["bubble"], w["sub"], w["decision"]), ("asleep", "", "idle", None))
            self.assertNotIn("silent", w["sub"])
            self.assertNotIn(w["sub"], ("building", "investigating"))

    def test_open_decision_calls_and_blocker_sickens(self):
        w = self.mate(lines=[f"needs-decision [key=k] [at={NOW - 120}]: A or B"])
        self.assertEqual((w["mood"], w["bubble"], w["decision"]["kind"], w["decision"]["key"]), ("calling", "your call!", "needs-decision", "k"))
        self.assertEqual(w["hunger"], 5)
        w = self.mate(lines=[f"blocked [at={NOW}]: no disk"])
        self.assertEqual((w["mood"], w["decision"]["kind"]), ("sick", "blocked"))
        w = self.mate(lines=[f"needs-decision [key=k] [at={NOW}]: A or B", f"resolved [key=k] [at={NOW}]: A"])
        self.assertEqual((w["mood"], w["decision"]), ("asleep", None))

    def test_order_main_then_second_mates_then_workers(self):
        self.h.worker("demo-a", lines=[f"working [at={NOW}]: go"], born=NOW - 900)
        self.mate("mini"); self.mate("alpha")
        panes = [dict(pane_id="w1:p1", cwd=self.h.root, agent_status="working", workspace_id="w1", tab_id="w1:t1")]
        p = pet.Pet(self.h.root, lambda: panes)
        ws = p.poll(NOW)
        self.assertEqual([w["id"] for w in ws], ["firstmate", "alpha", "mini", "demo-a"])
        self.assertEqual(p.accs, {"demo-a": "collar"})  # a second mate takes no accessory from the project cycle
        self.assertIn("1 aboard", pet.TAG.sub("", pet.render_strip(ws, [])[0]))  # only workers are aboard

    def test_no_party_no_crew_no_trophy_attribution(self):
        self.mate("mini")
        asked = []
        class Spy:
            def __call__(self, wid, now): asked.append(wid)
            def forget(self, live): pass
        p = pet.Pet(self.h.root, crew=Spy())
        p.poll(NOW)
        with open(os.path.join(self.h.state, "fleet-ledger.jsonl"), "w") as f:
            f.write(json.dumps(dict(task="mini", event="task.merged", ts=NOW + 1, pr="https://github.com/o/r/pull/3")) + "\n")
        ws = p.poll(NOW + 2)
        self.assertEqual((asked, ws[0]["mood"]), ([], "asleep"))
        self.assertIsNone(p.trophies[0][0])  # not credited to firstmate-remote

    def test_card_and_cell_text(self):
        w = self.mate(lines=[f"needs-decision [at={NOW}]: A or B"])
        card = [pet.TAG.sub("", l) for l in pet.decision_card(w, 80)]
        self.assertIn("decide", card[0]); self.assertIn("mini", card[0]); self.assertNotIn("firstmate-remote", card[0])
        out = "\n".join(pet.TAG.sub("", l) for l in pet.render([w, self.mate("quiet", host="")], []))
        self.assertIn("1 mini", out); self.assertIn("mac-mini", out); self.assertIn("2 quiet", out); self.assertNotIn("firstmate-remote", out)
        self.assertTrue(all(pet.vis(l) == pet.W for l in pet.render([w], [])))

class MateFold(unittest.TestCase):  # slice A: a second mate's whole routed log, folded per key like Firstmate's own fold
    def setUp(self): self.h = SecondMate("test_open_decision_calls_and_blocker_sickens"); self.h.setUp(); self.m = self.h.mate
    def tearDown(self): self.h.tearDown()

    def test_a_decision_older_than_8kb_and_an_unrelated_later_done_stay_open(self):
        pad = [f"working [at={NOW - 5000 + i}]: " + "x" * 200 for i in range(60)]  # about 12 KB of later chatter
        lines = [f"needs-decision [key=weko-prototype] [at={NOW - 9000}]: A or B"] + pad + [f"done [at={NOW - 10}]: weko-proposal-review-r1 landed"]
        w = self.m(lines=lines)
        self.assertGreater(sum(len(l) + 1 for l in lines[1:]), 8192)
        self.assertEqual((w["mood"], w["decision"]["key"], w["decision"]["kind"], w["bubble"]), ("calling", "weko-prototype", "needs-decision", "your call!"))

    def test_resolved_closes_only_its_key_and_a_bare_line_is_default(self):
        w = self.m(lines=[f"needs-decision [key=a] [at={NOW - 50}]: A?", f"blocked [at={NOW - 40}]: no disk", f"needs-decision [key=b] [at={NOW - 30}]: B?",
                          f"resolved [key=a] [at={NOW - 20}]: A", f"done [at={NOW - 10}]: other work"])
        self.assertEqual([(d["kind"], d["key"]) for d in sorted(w["decisions"], key=lambda d: d["at"])], [("blocked", ""), ("needs-decision", "b")])
        self.assertEqual((w["mood"], w["bubble"]), ("calling", "2 need you!"))
        w = self.m(lines=[f"blocked [at={NOW}]: no disk", f"resolved [at={NOW}]: cleared"])  # a bare resolved closes the bare blocker
        self.assertEqual((w["mood"], w["decisions"]), ("asleep", []))
        w = self.m(lines=[f"blocked [at={NOW - 5}]: no disk", f"resolved [key=other] [at={NOW}]: not it"])
        self.assertEqual((w["mood"], len(w["decisions"])), ("sick", 1))

    def test_asked_again_is_one_card_and_a_terminal_event_never_closes_a_key(self):
        w = self.m(lines=[f"needs-decision [key=a] [at={NOW - 90}]: first", f"needs-decision [key=a] [at={NOW - 30}]: again", f"failed [at={NOW}]: other", f"paused [key=a] [at={NOW}]: x"])
        self.assertEqual([(d["key"], d["text"]) for d in w["decisions"]], [("a", "again")])

    def test_unbracketed_corr_token_and_note_head_key(self):
        c = "0123456789abcdef"
        w = self.m(lines=[f"needs-decision corr={c} [key=texte-du-mur] [at={NOW - 9}]: pick corr={c} a wall", f"needs-decision: [key=nh] [at={NOW}] note-head key", "note: ignored"])
        self.assertEqual([(d["key"], d["text"]) for d in w["decisions"]], [("texte-du-mur", "pick a wall"), ("nh", "[at=%d] note-head key" % NOW)])
        w = self.m(lines=[f"needs-decision [key=k] [at={NOW - 9}]: A?", f"resolved corr={c} [key=k] [at={NOW}]: A"])
        self.assertEqual(w["decisions"], [])
        self.assertNotIn("corr=", " ".join(d["text"] for d in self.m(lines=[f"needs-decision [corr={c}] [key=z]: hello [corr={c}]"])["decisions"]))

    def test_malformed_key_is_skipped_not_made_default(self):
        w = self.m(lines=["needs-decision [key=bad!]: x", "needs-decision [key=a/b]: y"])
        self.assertEqual(w["decisions"], [])

    def test_captain_hold_relays_count_on_hold_and_sit_last(self):
        w = self.m("personal", lines=[f"needs-decision [key=captain-hold-garmin-1] [at={NOW - 500}]: pick a rule", f"needs-decision [key=captain-hold-garmin-2] [at={NOW - 400}]: another rule"])
        self.assertEqual((w["mood"], w["bubble"], w["sub"], w["holds"], w["decision"], w["hunger"]), ("asleep", "", "2 on hold", 2, None, None))
        both = self.m("mixed", lines=[f"needs-decision [key=captain-hold-x] [at={NOW - 900}]: rule", f"needs-decision [key=real] [at={NOW - 10}]: A or B"])
        self.assertEqual((both["mood"], both["bubble"], both["holds"], both["decision"]["key"]), ("calling", "your call!", 1, "real"))
        cards = pet.decisions_of([w, both])
        self.assertEqual([c["decision"]["kind"] for c in cards], ["needs-decision", "hold", "hold", "hold"])
        self.assertEqual(cards[0]["decision"]["key"], "real")
        text = "\n".join(pet.TAG.sub("", l) for l in pet.decision_room(cards, 11, 78))
        self.assertIn("decide  mixed", text); self.assertIn("on hold personal", text)

    def test_one_card_per_open_key_tagged_with_the_mate(self):
        w = self.m(lines=[f"needs-decision [key=k1] [at={NOW - 300}]: first?", f"blocked [key=k2] [at={NOW - 100}]: second"])
        cards = pet.decisions_of([w])
        self.assertEqual([c["decision"]["key"] for c in cards], ["k1", "k2"])
        card = [pet.TAG.sub("", l) for l in pet.decision_card(cards[1], 80)]
        self.assertIn("unblock", card[0]); self.assertIn("mini", card[0]); self.assertIn("k2", card[0])
        self.assertEqual(len({pet.ident(c) for c in cards}), 2)
        self.assertIn("2 need you", pet.TAG.sub("", pet.render([w], [])[0]))

    def test_whole_file_is_read_again_only_when_it_changes(self):
        path = os.path.join(self.h.h.state, "mini.status")
        self.m(lines=[f"needs-decision [key=a] [at={NOW}]: A?"])
        before = pet.mate_fold.cache_info()
        self.h.h.read("mini"); self.h.h.read("mini")
        after = pet.mate_fold.cache_info()
        self.assertEqual((after.misses, after.hits), (before.misses, before.hits + 2))
        with open(path, "a") as f: f.write(f"resolved [key=a] [at={NOW + 1}]: A\n")
        self.assertEqual(self.h.h.read("mini")["decisions"], [])
        self.assertEqual(pet.mate_fold.cache_info().misses, after.misses + 1)

    def test_remote_text_cannot_carry_escapes_or_markup(self):
        w = self.m(lines=["needs-decision [key=k]: hi \x1b]8;;http://evil\x07 {>http://evil.example/x} {#ff0000}red{/}"])
        t = w["decisions"][0]["text"]
        self.assertNotRegex(t, r"[\x00-\x1f{}]")

def summary(gen=NOW - 60, valid=True, active=(), endpoints=(), queued=0, **extra):
    return json.dumps(dict(schema=pet.SUMMARY_SCHEMA, generated_epoch=gen, valid=valid, active_children=list(active), endpoints=list(endpoints), queued=[], counts=dict(queued=queued), **extra))

BUSY = [dict(id="mapa-store-settings", state="working", source="run-step", name="mapa: store settings revamp", doing="validating (running)"),
        dict(id="sbmail-invoices", state="working", source="pane", name="sbmail: unexplained invoices", doing="building")]
ENDS = [dict(id="mapa-store-settings", state="working", source="run-step"), dict(id="sbmail-invoices", state="working", source="pane"),
        dict(id="weko-prototype", state="parked", source="child-state"), dict(id="v1.6", state="done", source="child-state")]

class RemoteCrew(unittest.TestCase):  # slice B: fm-on.sh is stubbed (subprocess.run's stand-in); no real transport runs
    def setUp(self):
        self.h = Home()
        os.makedirs(os.path.join(self.h.root, "bin"))
        self.script = os.path.join(self.h.root, "bin", "fm-on.sh")
        with open(self.script, "w") as f: f.write("#!/bin/sh\nexit 1\n")  # only its presence counts: run is stubbed
        os.chmod(self.script, 0o755)
    def tearDown(self): self.h.tmp.cleanup()

    def mate(self, wid="mini", host="mac-mini", lines=()):
        with open(os.path.join(self.h.state, wid + ".meta"), "w") as f:
            f.write(f"project=/Users/x/firstmate-remote\nkind=secondmate\n" + (f"remote_host={host}\n" if host else ""))
        if lines:
            with open(os.path.join(self.h.state, wid + ".status"), "w") as f: f.write("".join(l + "\n" for l in lines))

    def stub(self, out, code=0, calls=None):
        def run(cmd, **kw):
            if calls is not None: calls.append((cmd, kw))
            if isinstance(out, Exception): raise out
            o = out(cmd) if callable(out) else out
            return subprocess.CompletedProcess(cmd, code, o, "")
        return run

    def poll(self, run, now=NOW, ms=None, mates=("mini",)):
        for m in mates: self.mate(m) if not os.path.exists(os.path.join(self.h.state, m + ".meta")) else None
        ms = ms or pet.MateSummary(self.h.root, run, wait=True)
        return pet.Pet(self.h.root, remote=ms), ms

    def text(self, lines): return [pet.TAG.sub("", l) for l in lines]

    # -- the read itself
    def test_command_session_timeout_and_env(self):
        calls = []
        p, _ = self.poll(self.stub(summary(active=BUSY), calls=calls))
        p.poll(NOW)
        (cmd, kw), = calls
        self.assertEqual(cmd, [self.script, "mini", "fm-remote-file.sh", "get", "state/home-summary.json", "262144"])
        self.assertEqual((kw["start_new_session"], kw["timeout"], kw["env"]["FM_HOME"], kw["stdin"]), (True, 10, self.h.root, subprocess.DEVNULL))

    def test_only_remote_second_mates_are_read(self):
        calls = []
        self.mate("local", host=""); self.h.worker("demo-a", lines=[f"working [at={NOW}]: go"])
        p, _ = self.poll(self.stub(summary(), calls=calls), mates=("mini", "local"))
        ws = p.poll(NOW)
        self.assertEqual([c[0][1] for c in calls], ["mini"])
        local = next(w for w in ws if w["id"] == "local")
        self.assertEqual((local["crew"]["status"], "line2" in local), ("off", False))

    def test_summary_crew_labels(self):
        p, _ = self.poll(self.stub(summary(active=BUSY, endpoints=ENDS, queued=2)))
        w = p.poll(NOW)[0]
        self.assertEqual((w["line2"], w["crew_n"], w["sub"]), ("mac-mini · 3 crew", 3, "1 reviewing"))  # "1 reviewing · 1 working · 1 parked, 2 queued" is longer than a cell: the least important parts go
        self.assertTrue(all(pet.vis(l) <= pet.CW for l in pet.cell(1, w)))
        out = "\n".join(self.text(pet.render_strip([w], [], 120)))
        self.assertIn("mac-mini · 3 crew", out); self.assertIn("⚓ 0 aboard · 3 on mates", out)
        self.assertIn("3 on mates", "\n".join(self.text(pet.render([w], []))))

    def test_glance_forms(self):
        g = lambda parts, secs, fresh=True, un=False: pet.glance(parts, secs, fresh, un, pet.CW - 1)
        self.assertEqual(g(["1 parked", "5 held"], 30), "1 parked · 5 held")
        self.assertEqual(g(["2 reviewing", "3 parked"], 30), "2 reviewing")  # 22 columns do not fit 18: the least important part goes
        self.assertEqual(g(["3 on hold"], 2 * 86400, False), "2d old · 3 on hold")  # "as of 2d · 3 on hold" is 20
        self.assertEqual(g(["1 parked"], 400, False), "6m old · 1 parked")
        self.assertEqual(g([], 2 * 86400, False), "as of 2d")
        self.assertEqual(g(["3 on hold"], 400, False, True), "unreachable")
        self.assertEqual(g([], 30), "idle")

    def test_idle_home_shows_age_and_holds(self):
        self.mate("personal", lines=[f"needs-decision [key=captain-hold-g{i}] [at={NOW - 9000}]: rule" for i in range(3)])
        p, _ = self.poll(self.stub(summary(gen=NOW - 2 * 86400 - 300, queued=4)), mates=("personal",))
        w = p.poll(NOW)[0]
        self.assertEqual((w["line2"], w["sub"], w["mood"]), ("mac-mini · 0 crew", "as of 2d", "asleep"))  # 4 queued · 3 on hold cannot fit beside it
        self.assertEqual(self.text(pet.cell(1, w))[-1].strip(), "as of 2d")
        self.assertNotIn("on mates", pet.TAG.sub("", pet.render_strip([w], [])[0]))  # nobody aboard: no "0 on mates"
        crew = "\n".join(self.text(pet.crew_room([w], 11, 78)))
        self.assertIn("personal · mac-mini · as of 2d", crew); self.assertIn("nobody aboard · 4 queued · 3 on hold", crew)

    def test_valid_false_is_partial_but_trusted(self):
        p, _ = self.poll(self.stub(summary(valid=False, active=BUSY, endpoints=ENDS, reason="in-flight backlog item has terminal child state")))
        w = p.poll(NOW)[0]
        self.assertEqual((w["crew_n"], w["crew"]["status"], w["crew"]["partial"]), (3, "ok", True))
        self.assertIn("partial", "\n".join(self.text(pet.crew_room([w], 11, 78))))

    def test_children_state_title_and_doing(self):
        p, _ = self.poll(self.stub(summary(active=BUSY, endpoints=ENDS)))
        w = p.poll(NOW)[0]
        self.assertEqual([(k["id"], k["state"]) for k in w["crew"]["children"]],
                         [("mapa-store-settings", "reviewing"), ("sbmail-invoices", "working"), ("weko-prototype", "parked"), ("v1.6", "done")])
        text = "\n".join(self.text(pet.crew_room([w], 11, 78)))
        self.assertRegex(text, r"● reviewing\s+mapa-store-settings\s+mapa: store settings revamp")
        self.assertRegex(text, r"● parked\s+weko-prototype"); self.assertRegex(text, r"● done\s+v1\.6")
        self.assertIn("mini · mac-mini · as of 1m", text)

    # -- failures
    def test_failure_with_no_good_read_says_crew_unknown_and_falls_back_to_the_log(self):
        self.mate("mini", lines=[f"needs-decision [key=k] [at={NOW - 100}]: A or B"])
        for run in (self.stub("", code=255), self.stub(subprocess.TimeoutExpired("fm-on.sh", 10)), self.stub("not json {"), self.stub(OSError("gone")),
                    self.stub(json.dumps(dict(schema="other", generated_epoch=NOW, active_children=[]))), self.stub(json.dumps(dict(schema=pet.SUMMARY_SCHEMA, generated_epoch=NOW, active_children="x"))),
                    self.stub(summary(gen="soon")), self.stub("[1]"), self.stub("null")):
            p, _ = self.poll(run)
            w = p.poll(NOW)[0]
            self.assertEqual((w["line2"], w["crew"]["status"], w["mood"], w["bubble"], len(w["decisions"])), ("mac-mini · crew ?", "unknown", "calling", "your call!", 1))
            self.assertNotIn("crew_n", w)
            self.assertIn("crew ?", "\n".join(self.text(pet.crew_room([w], 11, 78))))

    def test_failure_keeps_the_last_good_data_marked_unreachable(self):
        answers = [summary(gen=NOW - 30, active=BUSY, endpoints=ENDS), None]
        def run(cmd, **kw):
            a = answers[0] if len(answers) == 1 or answers.pop(0) else None
            return subprocess.CompletedProcess(cmd, 0 if a else 255, a or "", "")
        calls = iter([summary(gen=NOW - 30, active=BUSY, endpoints=ENDS)])
        ms = pet.MateSummary(self.h.root, lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, next(calls), ""), wait=True)
        p, _ = self.poll(None, ms=ms)
        self.assertEqual(p.poll(NOW)[0]["crew"]["status"], "ok")
        ms.run = self.stub("", code=255)
        w = p.poll(NOW + 7 * 60)[0]
        self.assertEqual((w["crew"]["status"], w["crew_n"], w["line2"], w["sub"]), ("unreachable", 3, "mac-mini · 3 crew", "unreachable"))
        text = "\n".join(self.text(pet.crew_room([w], 11, 78)))
        self.assertIn("mini · mac-mini · as of 7m · unreachable", text); self.assertIn("mapa-store-settings", text)
        ms.run = self.stub(summary(gen=NOW + 7 * 60, active=[]))  # it comes back
        w = p.poll(NOW + 14 * 60)[0]
        self.assertEqual((w["crew"]["status"], w["crew_n"]), ("ok", 0))

    def test_a_new_answer_is_asked_for_only_every_minute(self):
        calls = []
        p, ms = self.poll(self.stub(summary(), calls=calls))
        for t in (0, 3, 30, 59): p.poll(NOW + t)
        self.assertEqual(len(calls), 1)
        p.poll(NOW + 60); p.poll(NOW + 63)
        self.assertEqual(len(calls), 2)

    def test_the_poll_never_waits_for_the_read(self):
        started, release, done = threading.Event(), threading.Event(), []
        def run(cmd, **kw):
            started.set(); release.wait(5)
            return subprocess.CompletedProcess(cmd, 0, summary(active=BUSY), "")
        self.mate("mini")
        ms = pet.MateSummary(self.h.root, run)  # background: the real mode
        p = pet.Pet(self.h.root, remote=ms)
        t0 = time.time(); w = p.poll(NOW)[0]
        self.assertLess(time.time() - t0, 1)
        self.assertEqual((w["line2"], w["crew"]["status"]), ("mac-mini · crew ?", "unknown"))
        self.assertTrue(started.wait(2))
        p.poll(NOW + 1)  # still asking: no second read is started
        release.set()
        for _ in range(100):
            if ms.recs.get("mini"): break
            time.sleep(0.02)
        self.assertEqual(p.poll(NOW + 2)[0]["crew"]["status"], "ok")

    def test_missing_script_is_no_answer(self):
        os.remove(self.script)
        calls = []
        p, _ = self.poll(self.stub(summary(), calls=calls))
        self.assertEqual((calls, p.poll(NOW)[0]["line2"]), ([], "mac-mini · crew ?"))

    def test_mates_that_leave_are_forgotten(self):
        p, ms = self.poll(self.stub(summary()))
        p.poll(NOW)
        self.assertIn("mini", ms.recs)
        os.remove(os.path.join(self.h.state, "mini.meta"))
        p.poll(NOW + 1)
        self.assertEqual(ms.recs, {})

    def test_remote_text_is_cleaned(self):
        evil = [dict(id="x", state="working", source="pane", name="hi \x1b]8;;http://e\x07 {>http://e/x}{#ff0000}", doing="y")]
        p, _ = self.poll(self.stub(summary(active=evil)))
        w = p.poll(NOW)[0]
        text = "\n".join(pet.to_ansi(l) for l in pet.crew_room([w], 11, 78))
        self.assertNotIn("\x1b]8;;http", text); self.assertNotIn("\x07", text)
        self.assertNotRegex(w["crew"]["children"][0]["title"], r"[\x00-\x1f{}]")

    # -- PET_REMOTE
    def fake_fm_on(self, marker):
        with open(self.script, "w") as f: f.write(f"#!/bin/sh\necho \"$@\" >> '{marker}'\ncat <<'EOF'\n{summary(active=BUSY, endpoints=ENDS)}\nEOF\n")

    def run_once(self, remote):
        import contextlib, io
        env = {"FM_HOME": self.h.root, "HERDR_BIN_PATH": "/nonexistent/herdr", "PET_REMOTE": remote, "HERDR_PLUGIN_CONFIG_DIR": ""}
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(buf): self.assertEqual(pet.main(["--once", "--strip"]), 0)
        return pet.TAG.sub("", re.sub(r"\x1b\[[0-9;]*m|\x1b\]8;;[^\x1b]*\x1b\\", "", buf.getvalue()))

    def test_pet_remote_zero_makes_no_remote_read_at_all(self):
        marker = os.path.join(self.h.root, "marker")
        self.fake_fm_on(marker); self.mate("mini")
        out = self.run_once("0")
        self.assertFalse(os.path.exists(marker))
        self.assertNotIn("crew ?", out); self.assertNotRegex(out, r"· \d+ crew"); self.assertIn("mac-mini", out)
        for off in ("off", "no", "false", "OFF"): self.assertFalse(self.run_once_remote_flag(off))
        self.assertTrue(self.run_once_remote_flag("1"))

    def run_once_remote_flag(self, v):
        with mock.patch.dict(os.environ, {"PET_REMOTE": v}): return pet.remote()

    def test_default_reads_through_the_stub_script_in_the_home(self):
        marker = os.path.join(self.h.root, "marker")
        self.fake_fm_on(marker); self.mate("mini")
        out = self.run_once("1")
        self.assertIn("mac-mini · 3 crew", out)
        with open(marker) as f: self.assertEqual(f.read().strip(), "mini fm-remote-file.sh get state/home-summary.json 262144")

    def test_real_runner_kills_the_whole_group_on_timeout(self):
        pidfile = os.path.join(self.h.root, "child.pid")
        t0 = time.time()
        with self.assertRaises(subprocess.TimeoutExpired): pet.run_group(["sh", "-c", f"sleep 30 & echo $! > '{pidfile}'; wait"], timeout=0.5, env=dict(os.environ))
        self.assertLess(time.time() - t0, 5)
        time.sleep(0.2)
        with open(pidfile) as f: pid = int(f.read())
        with self.assertRaises(ProcessLookupError): os.kill(pid, 0)  # the grandchild went with it
        r = pet.run_group(["sh", "-c", "echo hi; tty >&2 || true"], timeout=5, env=dict(os.environ))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, b"hi"))

class CrewScreen(unittest.TestCase):
    def warden(self, name, host="mac-mini", **crew):
        w = pet.read_secondmate(name, {"remote_host": host} if host else {}, (), NOW, NOW)
        w["crew"] = dict(dict(status="ok", children=[], queued=0, holds=0, secs=60, partial=False), **crew)
        w["crew_n"] = len([k for k in w["crew"]["children"] if k["state"] != "done"])
        return w

    def mates(self, n_kids=3):
        kids = [dict(id=f"task-{j}", state="working", title=f"title {j}", doing="d") for j in range(n_kids)]
        return [self.warden("mini", children=kids), self.warden("personal", queued=1)]

    def test_screen_replaces_the_mochis_with_a_full_frame_in_both_layouts(self):
        ws = self.mates()
        for width in (80, 120):
            for lay in (pet.render, pet.render_strip):
                out = lay(ws, [], width, view="g")
                self.assertTrue(all(pet.vis(l) == max(width, pet.W) for l in out), lay)
                text = "\n".join(pet.TAG.sub("", l) for l in out)
                self.assertIn("crew · two mates · 3 aboard", text); self.assertIn("g back", text)
                self.assertNotIn("trophies ·", "\n".join(pet.TAG.sub("", l) for l in out[1:]))  # the trophy column is gone from the rows
        self.assertEqual(len(pet.render_strip(ws, [], view="g")), len(pet.render_strip(ws, [])))  # the strip keeps its height

    def test_hint_in_both_bars_and_it_is_a_left_hand_key(self):
        for lay, i in ((pet.render, -2), (pet.render_strip, 0)):
            self.assertIn("g crew", pet.TAG.sub("", lay(self.mates(), [], 160)[i]))
        self.assertIn("g", Keys.LEFT)

    def test_strip_keeps_the_crew_hint_on_a_tight_bar_before_the_log(self):
        bar = pet.TAG.sub("", pet.render_strip(self.mates(), [], 80)[0])
        self.assertIn("g crew", bar)
        self.assertEqual(pet.vis(pet.render_strip(self.mates(), [], 80)[0]), 80)
        self.assertIn("g back", pet.TAG.sub("", pet.render_strip(self.mates(), [], 80, view="g")[0]))

    def test_idle_home_says_nobody_aboard(self):
        w = self.mates()[1]
        text = "\n".join(pet.TAG.sub("", l) for l in pet.crew_room([w], 11, 78))
        self.assertIn("nobody aboard · 1 queued", text)

    def test_unreachable_off_and_unknown_headers(self):
        a, b = self.mates()
        a["crew"].update(status="unreachable", secs=7 * 60)
        b["crew"].update(status="unknown")
        c, d = self.warden("loc", host="", status="off"), self.warden("off", status="off")
        text = "\n".join(pet.TAG.sub("", l) for l in pet.crew_room([a, b, c, d], 15, 78))
        self.assertIn("mini · mac-mini · as of 7m · unreachable", text); self.assertIn("personal · mac-mini · crew ?", text)
        self.assertIn("loc · second mate · no remote home", text); self.assertIn("off · mac-mini · crew not read · PET_REMOTE=0", text)
        self.assertIn(pet.HEART.lstrip("#"), "".join(pet.crew_room([a], 11, 78)))  # "unreachable" is in the alarm colour
        self.assertEqual(pet.TAG.sub("", pet.crew_room([], 11, 60)[0]).strip(), "crew · no second mates")

    def test_pages_when_the_crew_does_not_fit(self):
        ws = self.mates(14)
        pages = pet.crew_pages(ws, 11, 78)
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(len(p) <= 10 for p in pages))
        self.assertIn("page 1/", pet.TAG.sub("", pet.crew_room(ws, 11, 78)[0]))
        self.assertIn("page 2/", pet.TAG.sub("", pet.crew_room(ws, 11, 78, 1)[0]))
        for p in pages: self.assertFalse(len(p) == 1 and not p[0].startswith("  "), "a mate's header alone on a page")
        self.assertEqual(sum("task-" in pet.TAG.sub("", l) for p in pages for l in p), 14)

    def test_the_g_key_opens_and_closes_the_screen_in_the_live_pane(self):
        import pty, select, fcntl, termios, struct, signal
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        os.makedirs(os.path.join(tmp.name, "state"))
        with open(os.path.join(tmp.name, "state", "mini.meta"), "w") as f: f.write("kind=secondmate\nproject=/x\n")
        m, sl = pty.openpty()
        fcntl.ioctl(sl, termios.TIOCSWINSZ, struct.pack("HHHH", 14, 90, 0, 0))
        env = {**os.environ, "FM_HOME": tmp.name, "PET_REMOTE": "0", "PET_ANIMATE": "0", "HERDR_BIN_PATH": "/nonexistent/herdr", "HERDR_PLUGIN_CONFIG_DIR": ""}
        p = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(pet.__file__)), "pet.py")], stdin=sl, stdout=sl, stderr=sl, env=env, start_new_session=True)
        os.close(sl)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), os.close(m)))
        def until(needle, timeout=8):
            buf, end = b"", time.time() + timeout
            while time.time() < end:
                if select.select([m], [], [], 0.2)[0]:
                    try: buf += os.read(m, 65536)
                    except OSError: break
                    if needle in re.sub(rb"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x1b]*\x1b\\", b"", buf): return True
            return False
        self.assertTrue(until(b"g crew"))
        os.write(m, b"g")
        self.assertTrue(until(b"crew \xc2\xb7 one mate"))
        os.write(m, b"g")
        self.assertTrue(until(b"g crew"))
        os.write(m, b"q")
        end = time.time() + 8
        while p.poll() is None and time.time() < end:  # keep draining the pty, or the pane's exit blocks on its own output
            if select.select([m], [], [], 0.1)[0]:
                try: os.read(m, 65536)
                except OSError: break
        self.assertEqual(p.poll(), 0)

class Strip(unittest.TestCase):
    def setUp(self): self.h = Home()
    def tearDown(self): self.h.tmp.cleanup()

    def plain(self, lines): return [pet.TAG.sub("", l) for l in lines]

    def test_layout_follows_height(self):
        self.assertEqual(pet.layout_for(pet.FULL_ROWS), "full")
        self.assertEqual(pet.layout_for(pet.FULL_ROWS - 1), "strip")
        self.assertEqual(len(pet.draw([], [], 40)), pet.FULL_ROWS)  # the full panel is exactly FULL_ROWS tall
        self.assertEqual(len(pet.draw([], [], pet.STRIP_ROWS)), pet.STRIP_ROWS)  # and the strip STRIP_ROWS
        self.assertEqual(len(pet.draw([], [], 3)), 3)  # a tiny pane is clipped, never scrolled

    def test_strip_draws_mochi(self):
        for i in range(10): self.h.worker(f"demo-t{i}", lines=[f"needs-decision [at={NOW}]: A or B"], born=NOW - 600 + i)
        p = pet.Pet(self.h.root)
        p.trophies = [("demo", f"cup{i}", "12:0" + str(i), f"cup{i}", "") for i in range(60)]
        ws = p.poll(NOW)
        p.trophies = [("demo", f"cup{i}", "12:0" + str(i), f"cup{i}", "") for i in range(60)]
        self.assertEqual(len(pet.draw(ws, p.trophies, pet.STRIP_ROWS)), pet.STRIP_ROWS)  # a short pane clips, never scrolls
        rows = pet.strip_rows(len(ws))  # eight Mochis, two across: four rows
        lines = pet.draw(ws, p.trophies, rows)
        out = self.plain(lines)
        self.assertEqual((len(out), rows), (2 + 4 * pet.CH, pet.STRIP_ROWS + 3 * pet.CH))
        self.assertTrue(all(pet.vis(l) == pet.W for l in out), [pet.vis(l) for l in out])
        self.assertIn("+2 more", out[0])
        self.assertIn("q close", out[0])
        sprite = pet.creature("calling", ws[1]["acc"], pet.colour_of("demo"))
        self.assertIn(pet.center(sprite[2], pet.CW), lines[3])  # the real sprite, not a face
        self.assertIn("2 demo", out[7])  # project on its own line, the task under it
        self.assertIn("t1", out[8])
        self.assertIn("calling", out[9])
        self.assertIn("●●●●●", out[10])
        self.assertIn('"your call!"', out[11])
        self.assertIn("7 demo", out[1 + 3 * pet.CH + 6])
        self.assertIn("trophies · today", out[1])
        self.assertIn("today: 60", out[2])
        self.assertRegex(out[3], r"demo +×60 │$")  # one cup for the whole project
        self.assertIn("last 12:059", out[4])
        self.assertNotIn("more", out[5][-pet.TW:])  # a single project never overflows
        self.assertTrue(all(o[-pet.TW - 1] == "│" for o in out[1:-1]))  # the column sits at the right edge

    def test_strip_empty(self):
        out = self.plain(pet.render_strip([], []))
        self.assertEqual(len(out), pet.STRIP_ROWS)
        self.assertIn("no workers aboard", "\n".join(out))
        self.assertIn("none yet today", out[2])
        self.assertTrue(all(pet.vis(l) == pet.W for l in out))

class Pin(unittest.TestCase):
    HOME, ROOT = "/fm", "/plugins/firstmate.pet"
    WS = [dict(workspace_id="w1", active_tab_id="w1:t1", focused=False), dict(workspace_id="w2", active_tab_id="w2:t3", focused=True)]
    def pane(self, pid, cwd, **kw): return dict(pane_id=pid, cwd=cwd, tab_id=pid.replace(":p", ":t"), **kw)

    def test_opens_under_the_firstmate_pane(self):
        panes = [self.pane("w2:p3", "/x", focused=True), self.pane("w1:p1", self.HOME)]
        self.assertEqual(pet.pin_target(panes, self.WS, self.HOME), "w1:p1")

    def test_falls_back_to_the_active_tab(self):
        panes = [self.pane("w1:p1", "/a"), self.pane("w2:p3", "/b"), self.pane("w2:p4", "/c", focused=True)]
        panes[2]["tab_id"] = "w2:t3"
        self.assertEqual(pet.pin_target(panes, self.WS, self.HOME), "w2:p4")
        self.assertEqual(pet.pin_target(panes[:2], self.WS, self.HOME), "w2:p3")
        self.assertFalse(pet.pin_target([], self.WS, self.HOME))

    def test_realpath_match(self):
        with tempfile.TemporaryDirectory() as d:
            link = d + "-link"
            os.symlink(d, link)
            try: self.assertEqual(pet.pin_target([self.pane("w1:p1", os.path.realpath(d))], self.WS, link), "w1:p1")
            finally: os.remove(link)

    def test_pet_pane_found_by_label_only(self):
        self.assertTrue(pet.is_pet(self.pane("w1:p2", self.ROOT, label=pet.TITLE)))
        self.assertFalse(pet.is_pet(self.pane("w1:p3", self.ROOT)))  # a shell in the plugin dir is not the pet

    def test_restored_shell_is_not_a_running_pet(self):  # shapes from `herdr pane process-info`
        live = dict(foreground_processes=[dict(cmdline="python3 /plugins/firstmate.pet/pet.py")])
        husk = dict(foreground_processes=[dict(cmdline="-zsh")])
        self.assertTrue(pet.running_pet(live))
        self.assertFalse(pet.running_pet(husk))
        self.assertFalse(pet.running_pet({}))

    def test_strip_amount(self):
        self.assertEqual(pet.strip_amount(20, 20, 8), 0.3)  # 40-row tab: 20 -> 8 rows
        self.assertEqual(pet.strip_amount(8, 32, 18), -0.25)  # a second row: 8 -> 18 rows
        self.assertEqual(pet.strip_amount(8, 32, 8), 0)  # already right: leave it

    def test_animate_setting(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "config"), "w") as f: f.write("PET_ANIMATE=off\n")
            env = {k: v for k, v in os.environ.items() if k != "PET_ANIMATE"}
            code = "import pet; print(pet.animate())"
            run = lambda e: subprocess.run([sys.executable, "-c", code], env=e, cwd=os.path.dirname(pet.__file__), capture_output=True, text=True).stdout.strip()
            self.assertEqual(run(env), "True")
            self.assertEqual(run({**env, "HERDR_PLUGIN_CONFIG_DIR": d}), "False")
            self.assertEqual(run({**env, "PET_ANIMATE": "0"}), "False")

    def test_refocus_after_swap(self):
        fm = self.pane("w1:p1", self.HOME)
        nb = lambda d: {"right": "w1:p2"}.get(d)
        self.assertEqual(pet.refocus_cmds(None, fm, nb), [])
        self.assertEqual(pet.refocus_cmds(fm, fm, nb), [])  # focus was on the Firstmate pane: swap keeps it there
        other_tab = dict(pane_id="w2:p5", tab_id="w2:t3", workspace_id="w2")
        self.assertEqual(pet.refocus_cmds(other_tab, fm, nb), [["workspace", "focus", "w2"], ["tab", "focus", "w2:t3"]])
        beside = dict(pane_id="w1:p2", tab_id="w1:t1", workspace_id="w1")
        self.assertEqual(pet.refocus_cmds(beside, fm, nb), [["pane", "focus", "--pane", "w1:p1", "--direction", "right"]])

if __name__ == "__main__":
    unittest.main()
