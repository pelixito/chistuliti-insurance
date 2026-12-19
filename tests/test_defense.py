import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from policy_analysis import defense


class DemoTests(unittest.TestCase):
    def test_missing_tunnel_and_executable_in_demo_folder(self):
        with TemporaryDirectory() as tmp, patch("shutil.which", return_value=None):
            root = Path(tmp)
            with self.assertRaisesRegex(SystemExit, "cloudflared"):
                defense.tunnel_path(root)
            path = root / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
            path.touch(mode=0o700)
            self.assertEqual(defense.tunnel_path(root), str(path))

    def test_demo_start_and_stop_with_simulated_tunnel(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=False), (
            patch.object(defense, "STATE_ROOT", Path(tmp))
        ), patch("sys.argv", ["defense"]), patch("shutil.which", return_value="cloudflared"), (
            patch("subprocess.Popen")
        ) as spawn, patch.object(defense, "make_server") as make:
            (Path(tmp) / ".data/public-corpus").mkdir(parents=True)
            os.environ.pop("INSURANCE_DOCUMENTS_ROOT", None)
            os.environ["GIGACHAT_CREDENTIALS"] = "mock"
            proc = spawn.return_value.__enter__.return_value
            proc.stdout = iter(["https://test-host.trycloudflare.com"])
            proc.poll.return_value = 0
            server = make.return_value.__enter__.return_value
            server.server_port = 1234
            defense.main()
            self.assertEqual(server.public_host, "test-host.trycloudflare.com")
            self.assertFalse(server.share_examples)
            self.assertEqual(make.call_args.kwargs["database_path"], Path(tmp) / ".data/defense/accounts.sqlite3")
            self.assertEqual(Path(os.environ["INSURANCE_DOCUMENTS_ROOT"]), Path(tmp) / ".data/public-corpus")
            self.assertNotIn("GIGACHAT_CREDENTIALS", spawn.call_args.kwargs["env"])
            self.assertEqual((Path(tmp) / ".data/defense/url.txt").read_text(), "")
            proc.terminate.assert_called_once()
