"""Only temporary files and mocked process/browser calls; never opens a window."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from travelai.adapters import reader_sessions as sessions
from travelai.adapters import session_worker


XHS = "https://www.xiaohongshu.com/explore/0123456789abcdef01234567?xsec_token=fixture-only"
DP = "https://www.dianping.com/hangzhou/ch10/g117"


def cookie(domain, name="fixture-auth", value="not-a-real-cookie"):
    return {"name": name, "value": value, "domain": domain, "path": "/", "expires": -1,
            "httpOnly": True, "secure": True, "sameSite": "Lax"}


def state(domain=".xiaohongshu.com", value="not-a-real-cookie"):
    return {"cookies": [cookie(domain, value=value)], "origins": [
        {"origin": "https://www"+domain, "localStorage": [{"name": "fixture", "value": "synthetic"}]}]}


class ReaderSessionTests(unittest.TestCase):
    def setUp(self):
        # Keep atomic-rename fixtures on the workspace volume. The Windows app's
        # virtualized sandbox TEMP does not support os.replace reliably.
        self.directory = tempfile.TemporaryDirectory(prefix=".session-test-", dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.directory.cleanup)
        root = patch.object(sessions, "SESSION_ROOT", Path(self.directory.name))
        root.start()
        self.addCleanup(root.stop)
        processes = patch.object(sessions, "_PROCESSES", {})
        processes.start()
        self.addCleanup(processes.stop)

    def metadata(self, platform="xiaohongshu", **extra):
        now = 1_800_000_000.
        meta = {"instance": "fixture-instance", "open": True, "started_at": now-5,
                "expires_at": now-5+sessions.TTL_SECONDS, "heartbeat_at": now-1}
        meta.update(extra)
        sessions._write_meta(platform, meta)
        return now

    def test_empty_status_has_exact_public_shape(self):
        result = sessions.session_status()
        self.assertEqual(set(result), {"xiaohongshu", "dianping"})
        self.assertEqual(result["xiaohongshu"], {"open": False, "saved": False, "updated_at": None})

    def test_fresh_heartbeat_reports_open_without_state(self):
        now = self.metadata()
        with patch.object(sessions, "time", return_value=now):
            status = sessions.session_status()["xiaohongshu"]
        self.assertTrue(status["open"])
        self.assertFalse(status["saved"])

    def test_stale_or_expired_heartbeat_does_not_report_open(self):
        now = self.metadata(heartbeat_at=1_800_000_000.-sessions.HEARTBEAT_SECONDS-1)
        with patch.object(sessions, "time", return_value=now):
            self.assertFalse(sessions.session_status()["xiaohongshu"]["open"])
        self.metadata(expires_at=now-1)
        with patch.object(sessions, "time", return_value=now):
            self.assertFalse(sessions.session_status()["xiaohongshu"]["open"])

    def test_finished_owned_process_overrides_recent_heartbeat(self):
        now = self.metadata()
        process = MagicMock()
        process.poll.return_value = 0
        sessions._PROCESSES["xiaohongshu"] = process
        with patch.object(sessions, "time", return_value=now):
            self.assertFalse(sessions.session_status()["xiaohongshu"]["open"])

    def test_saved_is_file_presence_not_login_or_open(self):
        sessions.save_snapshot("xiaohongshu", {"cookies": [], "origins": []})
        status = sessions.session_status()["xiaohongshu"]
        self.assertTrue(status["saved"])
        self.assertFalse(status["open"])
        self.assertIsNotNone(datetime.fromisoformat(status["updated_at"]))

    def test_public_status_never_includes_storage_values(self):
        sessions.save_snapshot("xiaohongshu", state(value="FIXTURE_PRIVATE_VALUE"))
        public = sessions.session_status()
        self.assertNotIn("FIXTURE_PRIVATE_VALUE", json.dumps(public))
        self.assertEqual(set(public["xiaohongshu"]), {"open", "saved", "updated_at"})

    def test_cookie_filter_preserves_only_corresponding_platform(self):
        data = {"cookies": [cookie(".xiaohongshu.com"), cookie(".dianping.com"),
                            cookie(".meituan.com"), cookie(".xiaohongshu.com.attacker.invalid")], "origins": []}
        self.assertEqual([item["domain"] for item in sessions.filter_storage_state("xiaohongshu", data)["cookies"]], [".xiaohongshu.com"])
        self.assertEqual({item["domain"] for item in sessions.filter_storage_state("dianping", data)["cookies"]}, {".dianping.com", ".meituan.com"})

    def test_origins_filter_allows_dianping_verification_and_refuses_other_storage(self):
        data = {"cookies": [], "origins": [{"origin": origin, "localStorage": [{"name": "key", "value": "fixture"}]} for origin in
            ("https://www.dianping.com", "https://verify.meituan.com", "https://attacker.invalid", "http://localhost", "https://www.dianping.com.attacker.invalid")]}
        result = sessions.filter_storage_state("dianping", data)
        self.assertEqual({item["origin"] for item in result["origins"]}, {"https://www.dianping.com", "https://verify.meituan.com"})

    def test_state_snapshot_is_atomic_and_unchanged_values_do_not_rewrite(self):
        with patch.object(sessions, "_atomic_write", wraps=sessions._atomic_write) as write:
            self.assertTrue(sessions.save_snapshot("xiaohongshu", state()))
            self.assertFalse(sessions.save_snapshot("xiaohongshu", state()))
            self.assertEqual(write.call_count, 1)
        self.assertFalse(list(Path(self.directory.name).rglob("*.tmp")))

    def test_order_only_changes_do_not_rewrite_snapshot(self):
        data = {"cookies": [cookie(".xiaohongshu.com", "a"), cookie(".xiaohongshu.com", "b")], "origins": []}
        sessions.save_snapshot("xiaohongshu", data)
        data["cookies"].reverse()
        self.assertFalse(sessions.save_snapshot("xiaohongshu", data))

    def test_state_paths_and_generations_are_platform_scoped(self):
        before = sessions.session_generation([XHS, DP, "https://unrelated.invalid/"])
        self.assertEqual(before, (("dianping", 0, 0), ("xiaohongshu", 0, 0)))
        self.assertIsNone(sessions.state_path(XHS))
        sessions.save_snapshot("xiaohongshu", state())
        self.assertEqual(sessions.state_path(XHS).name, "state.json")
        after = sessions.session_generation([XHS, XHS, DP])
        self.assertNotEqual(before, after)
        self.assertIsNone(sessions.state_path(DP))

    def test_cache_generation_changes_when_saved_state_changes(self):
        sessions.save_snapshot("xiaohongshu", state())
        before = sessions.session_generation([XHS])
        sessions.save_snapshot("xiaohongshu", state(value="different-fixture-value"))
        self.assertNotEqual(before, sessions.session_generation([XHS]))

    def test_open_session_spawns_hidden_helper_and_sends_url_via_stdin(self):
        process = MagicMock()
        process.poll.return_value = None
        with (patch.object(sessions.subprocess, "Popen", return_value=process) as launch,
              patch.object(sessions, "_python", return_value="isolated-python"),
              patch.object(sessions, "_worker_environment", return_value={"PYTHONUTF8": "1"})):
            result = sessions.open_session("xiaohongshu", XHS)
        args, options = launch.call_args
        self.assertEqual(args[0][0], "isolated-python")
        self.assertTrue(args[0][1].endswith("session_worker.py"))
        self.assertNotIn(XHS, args[0])
        self.assertEqual(options["stdout"], sessions.subprocess.DEVNULL)
        self.assertEqual(options["stderr"], sessions.subprocess.DEVNULL)
        payload = json.loads(process.stdin.write.call_args.args[0])
        self.assertEqual(payload["url"], XHS)
        self.assertEqual(payload["platform"], "xiaohongshu")
        self.assertEqual(payload["expires_at"]-payload["started_at"], sessions.TTL_SECONDS)
        self.assertIn("message", result)
        self.assertNotIn("url", result)

    def test_double_click_does_not_open_two_pending_windows(self):
        process = MagicMock()
        process.poll.return_value = None
        with patch.object(sessions.subprocess, "Popen", return_value=process) as launch:
            sessions.open_session("xiaohongshu", XHS)
            sessions.open_session("xiaohongshu", XHS)
        self.assertEqual(launch.call_count, 1)

    def test_active_window_is_not_relaunched(self):
        now = self.metadata()
        with patch.object(sessions, "time", return_value=now), patch.object(sessions.subprocess, "Popen") as launch:
            self.assertTrue(sessions.open_session("xiaohongshu", XHS)["open"])
        launch.assert_not_called()

    def test_bad_platform_and_cross_platform_urls_never_spawn(self):
        with patch.object(sessions.subprocess, "Popen") as launch:
            for platform, url in (("invalid", XHS), ("xiaohongshu", DP), ("dianping", "http://127.0.0.1/"),
                                  ("dianping", "https://dianping.com.attacker.invalid/")):
                with self.subTest(platform=platform, url=url), self.assertRaises(ValueError):
                    sessions.open_session(platform, url)
        launch.assert_not_called()

    def test_spawn_failure_raises_safe_runtime_error_for_api_503(self):
        with patch.object(sessions.subprocess, "Popen", side_effect=OSError("sensitive fixture detail")):
            with self.assertRaises(RuntimeError):
                sessions.open_session("dianping", DP)
        result = sessions.session_status()["dianping"]
        self.assertFalse(result["open"])
        self.assertNotIn("sensitive fixture detail", json.dumps(result))

    def test_old_helper_cannot_heartbeat_new_lease(self):
        self.metadata(instance="new-instance")
        self.assertFalse(sessions.heartbeat("xiaohongshu", "old-instance", opened=True))
        self.assertEqual(sessions._meta("xiaohongshu")["instance"], "new-instance")

    def test_malformed_saved_state_does_not_return_unfiltered_data(self):
        sessions._atomic_write(sessions._directory("xiaohongshu")/"state.json", b'{"cookies":{},"origins":"wrong"}')
        self.assertEqual(sessions.load_snapshot("xiaohongshu"), {"cookies": [], "origins": []})

    def test_expired_worker_does_not_open_any_browser(self):
        self.metadata(instance="fixture-instance")
        with patch.object(session_worker, "time", return_value=100), patch.object(session_worker, "PublicProxy") as proxy:
            session_worker.run({"platform": "xiaohongshu", "url": XHS,
                                "instance": "fixture-instance", "expires_at": 99})
        proxy.assert_not_called()

    def test_dianping_share_short_url_is_an_allowed_initial_target(self):
        process = MagicMock()
        process.poll.return_value = None
        with patch.object(sessions.subprocess, "Popen", return_value=process):
            sessions.open_session("dianping", "https://dpurl.cn/fixture123")
        payload = json.loads(process.stdin.write.call_args.args[0])
        self.assertEqual(payload["url"], "https://dpurl.cn/fixture123")

    def test_unknown_metadata_error_is_not_exposed(self):
        self.metadata(open=False, error="untrusted-private-detail")
        self.assertNotIn("message", sessions.session_status()["xiaohongshu"])


if __name__ == "__main__":
    unittest.main()
