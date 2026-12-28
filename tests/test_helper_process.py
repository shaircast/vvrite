import sys
import unittest
from unittest.mock import patch

from vvrite import helper_process

TRACKER = "from multiprocessing.resource_tracker import main;main(6)"
FLAGS = ["vvrite", "-B", "-S", "-I"]


class TestHelperProcess(unittest.TestCase):
    def run_with(self, argv, frozen=True):
        with patch.object(sys, "frozen", frozen, create=True), \
                patch("multiprocessing.resource_tracker.main") as tracker:
            try:
                helper_process.run_if_requested(argv)
            except SystemExit:
                return tracker, True
            return tracker, False

    def test_runs_the_tracker_python_asks_for_and_exits(self):
        tracker, exited = self.run_with([*FLAGS, "-c", TRACKER])
        tracker.assert_called_once_with(6)
        self.assertTrue(exited)

    def test_matches_the_command_of_this_python(self):
        from multiprocessing import resource_tracker
        with patch("multiprocessing.util.spawnv_passfds", return_value=1) as spawn, \
                patch("signal.pthread_sigmask"):
            tracker = resource_tracker.ResourceTracker()
            tracker.ensure_running()
        self.addCleanup(__import__("os").close, tracker._fd)
        command = [str(part) for part in spawn.call_args.args[1]]
        started, exited = self.run_with(command)
        started.assert_called_once()
        self.assertTrue(exited)

    def test_other_code_is_never_run(self):
        for command in (TRACKER + ";print(1)", TRACKER + "\nprint(1)", TRACKER + "\n",
                        "from multiprocessing.resource_tracker import main;main(6 or print(1))",
                        "from multiprocessing.forkserver import main;main(6)", "print(1)"):
            with self.subTest(command=command):
                tracker, exited = self.run_with([*FLAGS, "-c", command])
                tracker.assert_not_called()
                self.assertFalse(exited)

    def test_ordinary_launches_continue(self):
        for argv in (["vvrite"], ["vvrite", "-model_id", "x"], [TRACKER],
                     ["vvrite", "--multiprocessing-fork", "tracker_fd=6"]):
            with self.subTest(argv=argv):
                self.assertFalse(self.run_with(argv)[1])
        self.assertFalse(self.run_with([*FLAGS, "-c", TRACKER], frozen=False)[1])


if __name__ == "__main__":
    unittest.main()
