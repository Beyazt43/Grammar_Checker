from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
from threading import Event
import unittest
from unittest.mock import Mock, patch

from grammar_checker.launcher_services import StartupCancelled, StartupError, _healthy, _ready, _stop, launch_services


class LauncherTest(unittest.TestCase):
    def test_wait_requires_expected_response_and_sends_token(self):
        child = Mock(poll=Mock(return_value=None))
        cancel = Event()
        with patch("grammar_checker.launcher_services.HTTPConnection") as http:
            response = http.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = json.dumps({"status": "ok"}).encode()
            _ready(child, "API", 12345, "/health", cancel, _healthy, "session-token")
            http.assert_called_once_with("127.0.0.1", 12345, timeout=0.75)
            http.return_value.request.assert_called_once_with("GET", "/health", headers={"Authorization": "Bearer session-token"})
            http.return_value.close.assert_called_once()

    def test_cancel_and_exited_process_do_not_connect(self):
        cancel = Event()
        with patch("grammar_checker.launcher_services.HTTPConnection") as http:
            with self.assertRaisesRegex(StartupError, "exit code 7"):
                _ready(Mock(poll=Mock(return_value=7)), "API", 12345, "/health", cancel, _healthy)
            cancel.set()
            with self.assertRaises(StartupCancelled):
                _ready(Mock(), "API", 12345, "/health", cancel, _healthy)
            http.assert_not_called()

    def test_launch_without_qwen_owns_only_languagetool_and_api(self):
        with (ExitStack() as stack,
              patch("grammar_checker.launcher_services.find_spec", return_value=True),
              patch("grammar_checker.launcher_services._require", side_effect=lambda path, _: path),
              patch("grammar_checker.launcher_services._available_ports", return_value=[11223, 11224]) as ports,
              patch("grammar_checker.launcher_services._ready") as ready,
              patch("grammar_checker.launcher_services.subprocess.Popen") as popen):
            child = popen.return_value
            child.poll.return_value = None
            session = launch_services(stack, Path("project"), False, Event(), Mock())
            self.assertEqual(session.port, 11224)
            ports.assert_called_once_with(2)
            self.assertEqual(popen.call_count, 2)
            self.assertEqual(ready.call_count, 2)
            self.assertNotIn("GRAMMAR_API_TOKEN", popen.call_args_list[0].kwargs["env"])
            self.assertEqual(popen.call_args_list[1].kwargs["env"]["GRAMMAR_API_TOKEN"], session.token)
            self.assertNotIn("LM_API_TOKEN", popen.call_args_list[1].kwargs["env"])
            self.assertIn("http://127.0.0.1:11223", popen.call_args_list[1].args[0])
            self.assertNotIn(session.token, repr(session))
            stack.close()
            self.assertEqual(child.terminate.call_count, 2)

    def test_default_qwen_failure_cleans_up_and_preserves_languagetool(self):
        close_qwen = Mock()

        def fail(qwen_stack, project, port, cancel, env):
            qwen_stack.callback(close_qwen)
            raise StartupError("Qwen did not start")

        with (ExitStack() as stack,
              patch("grammar_checker.launcher_services.find_spec", return_value=True),
              patch("grammar_checker.launcher_services._require", side_effect=lambda path, _: path),
              patch("grammar_checker.launcher_services._available_ports", return_value=[11223, 11224, 11225]),
              patch("grammar_checker.launcher_services._ready"),
              patch("grammar_checker.launcher_services._launch_qwen", side_effect=fail) as qwen,
              patch("grammar_checker.launcher_services.subprocess.Popen") as popen):
            session = launch_services(stack, Path("project"), None, Event(), Mock())
            qwen.assert_called_once()
            close_qwen.assert_called_once()
            self.assertEqual(popen.call_count, 2)
            self.assertNotIn("--llm", popen.call_args_list[1].args[0])
            self.assertIn("LanguageTool is available", session.notice)

    def test_child_which_does_not_exit_after_terminate_is_killed(self):
        child = Mock(poll=Mock(return_value=None))
        child.wait.side_effect = [subprocess.TimeoutExpired("worker", 5), 0]
        _stop(child)
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        self.assertEqual(child.wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
