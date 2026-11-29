"""Command line and notifiers: clear errors instead of tracebacks, send-once checks, state saved after a send."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import FIXTURE, ROOT

from lineup_monitor import __main__ as cli
from lineup_monitor.config import ConfigError
from lineup_monitor.notify import SmtpNotifier, StdoutNotifier, make_notifier


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class ReportCommandTest(unittest.TestCase):
    def test_fixture_report(self):
        code, out, err = run("report", "--fixture", FIXTURE)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Week 12 lineup check, 2030 season", out)
        self.assertIn("1. RB: Marlo Quint (RB-GRN) is on bye. Start Nils Hargrove (RB-FRN).", out)

    def test_json_report(self):
        code, out, _ = run("report", "--fixture", FIXTURE, "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual([d["kind"] for d in data["decisions"] if d["certain"]], ["start", "start", "start", "add"])

    def test_user_mistakes_give_one_line_errors(self):
        cases = [(), ("--fixture", os.path.join(FIXTURE, "nope")), ("--fixture", FIXTURE, "--now", "noon"),
                 ("--config", os.path.join(FIXTURE, "missing.json"))]
        for extra in cases:
            with self.subTest(extra=extra):
                code, out, err = run("report", *extra)
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("error: "), err)
                self.assertNotIn("Traceback", err)

    def test_live_mode_needs_a_league_id(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"owner": "Dana Kim"}, handle)
            code, _, err = run("report", "--config", path)
            self.assertEqual(code, 2)
            self.assertIn("league_id", err)

    def test_help(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as caught:
            cli.main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("never changes a lineup", out.getvalue())

    def test_demo_images_are_up_to_date(self):
        proc = subprocess.run([sys.executable, "docs/make_demo_images.py", "--check"], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout.decode() + proc.stderr.decode())


class CheckCommandTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.folder.name, "state.json")

    def tearDown(self):
        self.folder.cleanup()

    def check(self, *extra):
        return run("check", "--fixture", FIXTURE, "--state", self.state, *extra)

    def test_sends_new_actions_once_and_quiet_runs_print_nothing(self):
        code, out, err = self.check()
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("Lineup: 4 new actions for week 12"), out)
        self.assertNotIn("Data notes", out)
        self.assertTrue(os.path.exists(self.state))
        self.assertEqual(self.check(), (0, "", ""))     # cron mails any output, so a quiet run prints none
        self.assertEqual(self.check("-v"), (0, "No new actions since the last check.\n", ""))

    def test_lock_window_gate(self):
        self.assertEqual(self.check("--lock-window-only"), (0, "", ""))
        code, out, _ = self.check("--lock-window-only", "--verbose")
        self.assertEqual((code, out), (0, "Outside every lock window: nothing to check.\n"))
        self.assertFalse(os.path.exists(self.state))
        # 60 minutes before the early kickoffs: inside the window. The next claim runs after the
        # games lock, so the kicker slot can no longer be fixed and is reported as unfillable.
        code, out, _ = self.check("--lock-window-only", "--now", "2030-11-17T17:00:00+00:00")
        self.assertEqual(code, 0)
        self.assertIn("will score zero", out)

    def test_failed_send_saves_no_state_so_the_next_run_retries(self):
        failing = mock.Mock()
        failing.send.side_effect = OSError("connection refused")
        with mock.patch.object(cli, "make_notifier", return_value=failing):
            code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("next run will retry", err)
        self.assertFalse(os.path.exists(self.state))

    def test_corrupt_state_is_reported_and_replaced(self):
        with open(self.state, "w", encoding="utf-8") as handle:
            handle.write("{half a file")
        code, out, err = self.check()
        self.assertEqual(code, 0)
        self.assertIn("warning: state file is not valid JSON", err)
        self.assertIn("4 new actions", out)
        with open(self.state, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["leagues"]["100000001/u1"]["period"], "2030-12")

    def test_a_file_that_is_not_state_is_refused_not_overwritten(self):
        for content in ({"owner": "Avery Chen"}, [1, 2]):
            with self.subTest(content=content):
                with open(self.state, "w", encoding="utf-8") as handle:
                    json.dump(content, handle)
                code, out, err = self.check()
                self.assertEqual((code, out), (2, ""))
                self.assertIn("is not a lineup-monitor state file", err)
                with open(self.state, encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle), content)

    def test_an_unwritable_state_path_fails_before_anything_is_sent(self):
        folder = os.path.join(self.folder.name, "a-folder")
        os.mkdir(folder)
        code, out, err = run("check", "--fixture", FIXTURE, "--state", folder)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("state file is a folder", err)

    def test_stale_games_file_is_alerted_and_warned_about(self):
        with tempfile.TemporaryDirectory() as copy:
            league = os.path.join(copy, "league")
            shutil.copytree(FIXTURE, league)
            games = os.path.join(league, "games.json")
            with open(games, encoding="utf-8") as handle:
                data = json.load(handle)
            data["week"] = 11
            with open(games, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            code, out, err = run("check", "--fixture", league, "--state", self.state)
            self.assertEqual(code, 0)
            self.assertIn("warning: the games file is for week 11, not week 12; it was ignored", err)
            self.assertIn("1. Inputs: the games file is for week 11, not week 12.", out)
            self.assertIn("Data notes:", out)
            self.assertNotIn("is on bye", out)          # bye facts are unknown, not "no byes"
            # The lock-window gate cannot judge a window without games, so it does not stay silent.
            os.unlink(self.state)
            code, out, _ = run("check", "--fixture", league, "--state", self.state, "--lock-window-only")
            self.assertIn("Inputs: the games file", out)
            code, out, _ = run("check", "--fixture", league, "--state", self.state)
            self.assertEqual(out, "")                   # sent once per week, like every other action

    def edited_fixture(self, copy, name, edit):
        """A copy of the fixture league with one file changed by `edit` (None deletes the file)."""
        league = os.path.join(copy, "league")
        shutil.copytree(FIXTURE, league)
        path = os.path.join(league, name + ".json")
        if edit is None:
            os.unlink(path)
            return league
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        edit(data)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return league

    def test_a_missing_users_file_is_named_when_the_owner_is_a_display_name(self):
        with tempfile.TemporaryDirectory() as copy:
            league = self.edited_fixture(copy, "users", None)
            code, out, err = run("report", "--fixture", league)
            self.assertEqual((code, out), (2, ""))
            self.assertTrue(err.startswith("error: cannot find the roster for 'Avery Chen'"), err)
            self.assertIn("users list is unavailable", err)
            self.assertNotIn("Traceback", err)

    def test_a_starter_who_is_not_on_the_roster_is_a_data_note_not_a_traceback(self):
        def edit(rosters):
            rosters[0]["starters"][4] = "p30"            # a free agent, not on this roster
            rosters[0]["starters"][5] = rosters[0]["starters"][0]   # and one starter named twice
        with tempfile.TemporaryDirectory() as copy:
            league = self.edited_fixture(copy, "rosters", edit)
            code, out, err = run("report", "--fixture", league)
            self.assertEqual(code, 0, err)
            self.assertIn("DATA NOTES", out)
            self.assertIn("is not an active player on this roster", " ".join(out.split()))
            self.assertIn("twice", out)
            code, out, err = run("check", "--fixture", league, "--state", self.state)
            self.assertEqual(code, 0, err)
            self.assertIn("warning: the starters list puts", err)

    def test_a_hand_written_file_with_a_number_for_a_list_is_a_one_line_error(self):
        def edit(rosters):
            rosters[0]["players"] = 15
        with tempfile.TemporaryDirectory() as copy:
            league = self.edited_fixture(copy, "rosters", edit)
            code, out, err = run("report", "--fixture", league)
            self.assertEqual((code, out), (2, ""))
            self.assertEqual(err, 'error: rosters: entry 1 (owner u1): "players" must be a list of player ids, '
                                  "not a number\n")

    def test_an_alert_that_needs_a_reshuffle_names_every_move(self):
        def edit(rosters):
            rosters[0]["starters"][6] = "p07"            # a running back at FLEX instead of an empty slot
        with tempfile.TemporaryDirectory() as copy:
            league = self.edited_fixture(copy, "rosters", edit)
            code, out, err = run("check", "--fixture", league, "--state", self.state)
            self.assertEqual((code, err), (0, ""))
            text = " ".join(out.split())
            self.assertIn("1. RB: Marlo Quint (RB-GRN) is on bye. Move Nils Hargrove (RB-FRN) from FLEX to RB "
                          "and start Kip Larkin (WR-WIL) at FLEX.", text)
            self.assertNotIn("below", text)              # an alert has no lineup listing to point at

    def test_smtp_misconfiguration_fails_even_on_a_quiet_run(self):
        with tempfile.TemporaryDirectory() as folder:
            config = os.path.join(folder, "config.json")
            with open(os.path.join(FIXTURE, "config.json"), encoding="utf-8") as handle:
                data = json.load(handle)
            for name in ("projections", "games", "usage"):
                data[name] = os.path.join(FIXTURE, data[name])
            data["notify"] = "smtp"
            with open(config, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            clean = {k: v for k, v in os.environ.items() if not k.startswith("LINEUP_")}
            with mock.patch.dict(os.environ, clean, clear=True):
                self.check()                            # stdout run: records the actions as sent
                code, out, err = run("check", "--fixture", FIXTURE, "--config", config, "--state", self.state)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("LINEUP_SMTP_HOST", err)


class NotifierTest(unittest.TestCase):
    ENV = {"LINEUP_SMTP_HOST": "smtp.example.com", "LINEUP_SMTP_USER": "alerts@example.com",
           "LINEUP_SMTP_PASSWORD": "not-a-real-secret", "LINEUP_SMTP_TO": "avery@example.com"}

    def test_stdout_is_the_default(self):
        self.assertIsInstance(make_notifier("stdout"), StdoutNotifier)
        stream = io.StringIO()
        StdoutNotifier(stream).send("Subject", "Body\n")
        self.assertEqual(stream.getvalue(), "Subject\n\nBody\n")

    def test_smtp_needs_its_environment(self):
        with self.assertRaises(ConfigError) as caught:
            SmtpNotifier({"LINEUP_SMTP_HOST": "smtp.example.com"})
        self.assertIn("LINEUP_SMTP_PASSWORD", str(caught.exception))
        with self.assertRaises(ConfigError):
            SmtpNotifier(dict(self.ENV, LINEUP_SMTP_PORT="abc"))

    def test_smtp_send_uses_starttls_and_login(self):
        server = mock.MagicMock()
        factory = mock.Mock(return_value=server)
        server.__enter__.return_value = server
        SmtpNotifier(self.ENV, smtp=factory).send("Lineup: 1 new action", "1. K: ...\n")
        factory.assert_called_once_with("smtp.example.com", 587, timeout=20)
        server.starttls.assert_called_once()
        server.login.assert_called_once_with("alerts@example.com", "not-a-real-secret")
        message = server.send_message.call_args[0][0]
        self.assertEqual((message["To"], message["From"]), ("avery@example.com", "alerts@example.com"))


if __name__ == "__main__":
    unittest.main()
