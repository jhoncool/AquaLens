"""The offline default, explicit CLI selection and full-file export need no real login."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import analyze
import astra
import whole


class TransportTests(unittest.TestCase):
    def ask(self):
        pictures = [Image.new("RGB", (64, 64), c) for c in ("red", "green")]
        return analyze.ask("Grade these.", "No file paths.", pictures, lambda row: row.get("data"))

    def test_default_local_no_implicit_cloud_fallback(self):
        with patch.dict(os.environ, {}, clear=True), patch("astra.complete") as cli, \
                patch("analyze.local_reply", return_value='{"data":"ok"}') as local:
            self.assertEqual(self.ask(), "ok")
            local.side_effect = RuntimeError()
            with self.assertRaises(RuntimeError):
                self.ask()
            cli.assert_not_called()
            os.environ["AQUALENS_AGENT"] = "unknown"
            with self.assertRaises(ValueError):
                self.ask()
            cli.assert_not_called()

    def test_astra_is_opt_in_and_only_receives_images_and_text(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            # Stand-in executable inspects the real arguments, stdin and temporary files.
            cli = folder/"test codex"
            cli.write_text(f"#!{sys.executable}\n" + """
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
images = [args[i+1] for i,a in enumerate(args) if a == "--image"]
result = dict(args=args, images=images, prompt=sys.stdin.read(), folder=str(Path.cwd()),
              files=sorted(x.name for x in Path.cwd().iterdir()),
              unrelated=os.environ.get("PRIVATE_TOKEN"))
Path(args[args.index("--output-last-message")+1]).write_text(json.dumps(dict(data=result)))
print("do not parse this log")
""")
            cli.chmod(0o700)
            with patch.dict(os.environ, dict(AQUALENS_CODEX_CLI=str(cli), AQUALENS_AGENT=astra.MODEL,
                                             PRIVATE_TOKEN="do not forward")), \
                    patch("analyze.local_reply") as local:
                data = self.ask()
                local.assert_not_called()
            args = data["args"]
            self.assertEqual(args[0], "exec")
            self.assertEqual(args[args.index("--model")+1], "gpt-6.3-astra")
            self.assertEqual(args[args.index("--sandbox")+1], "read-only")
            for flag in ("--ephemeral", "--ignore-user-config", "shell_tool", "apps",
                         "plugins", "hooks", 'web_search="disabled"'):
                self.assertIn(flag, args)
            self.assertEqual(data["images"], ["frames-0.jpg", "frames-1.jpg"])
            self.assertEqual(data["files"], data["images"])
            self.assertIn("Grade these.", data["prompt"])
            self.assertNotIn("Grade these.", args)
            self.assertIsNone(data["unrelated"])
            self.assertFalse(Path(data["folder"]).exists())

    def test_missing_codex_does_not_try_another_agent(self):
        with patch.dict(os.environ, dict(AQUALENS_CODEX_CLI="/missing/cli",
                                         AQUALENS_AGENT=astra.MODEL)), \
                patch("analyze.local_reply") as local, self.assertRaises(FileNotFoundError):
            self.ask()
        local.assert_not_called()

    def test_cancel_stops_own_process_group_and_cleans_frames(self):
        cli = Mock(pid=87000)
        cli.communicate.side_effect = SystemExit(143)
        cli.poll.return_value = None
        with patch.dict(os.environ, dict(AQUALENS_AGENT=astra.MODEL)), \
                patch("astra.executable", return_value=Path("/test/cli")), \
                patch("astra.sp.Popen", return_value=cli) as popen, \
                patch("astra.os.killpg") as cancel, self.assertRaises(SystemExit):
            self.ask()
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        cancel.assert_called_once_with(cli.pid, astra.signal.SIGTERM)
        self.assertFalse(popen.call_args.kwargs["cwd"].exists())


class FullVideoTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source, self.dest = self.root/"input.mov", self.root/"copy.mp4"
        self.source.write_bytes(b"original")

    def test_never_overwrites_or_analyzes_existing_files(self):
        self.dest.write_bytes(b"existing")
        with patch("whole.analyze") as agent:
            for path in (self.source, self.dest):
                with self.assertRaises(ValueError):
                    whole.correct(self.source, 32., path, "Trim", "hevc")
            agent.assert_not_called()
        self.assertEqual(self.dest.read_bytes(), b"existing")

    def test_untrimmed_track_copy_then_aac_fallback(self):
        commands = []
        def run(args, **kw):
            commands.append(args)
            if args[0] == "Trim":
                self.assertEqual(args[1:3], ["--full", self.source])
                self.assertEqual(json.loads(kw["input"]), dict(amount=.5, curve=[dict(at=7.)]))
                args[3].write_bytes(b"video")
            else:
                self.assertIn("1:a?", args)
                self.assertEqual(args[args.index("-c:v")+1], "copy")
                for flag in ("-r", "-ss", "-t", "-vf", "-af", "-an"):
                    self.assertNotIn(flag, args)
                if args[args.index("-c:a")+1] == "copy":
                    return subprocess.CompletedProcess(args, 1)
                args[-1].write_bytes(b"muxed")
            return subprocess.CompletedProcess(args, 0)
        grade = dict(amount=.5, curve=[dict(at=7.)], stamp="crop", zones={"focus": "reef"})
        with patch("whole.analyze", return_value=grade) as agent, \
                patch("whole.subprocess.run", side_effect=run):
            whole.correct(self.source, 18., self.dest, "Trim", "h264", "automatic")
        agent.assert_called_once_with(str(self.source), 18.)
        self.assertEqual([args[args.index("-c:a")+1] for args in commands[1:]], ["copy", "aac"])
        self.assertEqual(self.dest.read_bytes(), b"muxed")
        self.assertEqual(self.source.read_bytes(), b"original")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.dest})

    def test_optional_color_strength_preserves_timing_and_light(self):
        for look, amount in (("automatic", .5), ("gentle", .34), ("vivid", .56)):
            grade = dict(amount=.5, warmth=.15, contrast=.2, detail=.23,
                         curve=[dict(at=1.5, scale=.8)], light=dict(dim=.4))
            with self.subTest(look=look), patch("whole.analyze", return_value=grade) as agent, \
                    patch("whole.subprocess.run", side_effect=SystemExit(143)) as render, \
                    self.assertRaises(SystemExit):
                whole.correct(self.source, 14., self.dest, "Trim", "hevc", look)
            agent.assert_called_once_with(str(self.source), 14.)
            settings = json.loads(render.call_args.kwargs["input"])
            self.assertAlmostEqual(settings["amount"], amount)
            self.assertEqual(settings["curve"], grade["curve"])
            self.assertEqual(settings["light"], grade["light"])
            self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_reef_looks_share_local_curve_without_agent_or_stacked_masks(self):
        from survey import Probe
        points = [Probe(t, [5, 75, 21, 43, 84, 87, 121, 0, 0]) for t in (0., 1.)]
        settings = []
        for look in ("reefSoft", "reefVivid", None):
            with self.subTest(look=look), patch("whole.survey", return_value=(points, [])), \
                    patch("whole.analyze") as agent, patch("whole.local_color") as zones, \
                    patch("whole.subprocess.run", side_effect=SystemExit(143)) as render, \
                    self.assertRaises(SystemExit):
                whole.correct(self.source, 2., self.dest, "Trim", "hevc", *([look] if look else []))
            agent.assert_not_called()
            zones.assert_not_called()
            grade = json.loads(render.call_args.kwargs["input"])
            self.assertEqual(grade.pop("reefLook"), look or "reefVivid")
            self.assertEqual(grade.pop("vividFilm"), look != "reefSoft")
            self.assertNotIn("tracks", grade)
            self.assertGreater(grade["light"]["blue"], .15)
            self.assertEqual([k["at"] for k in grade["curve"]], [0., 1.])
            settings.append(grade)
        self.assertEqual(settings[0], settings[1])
        self.assertEqual(settings[1], settings[2])

    def test_cancel_leaves_original_and_no_partial_file(self):
        with patch("whole.analyze", return_value={}), \
                patch("whole.subprocess.run", side_effect=SystemExit(143)), self.assertRaises(SystemExit):
            whole.correct(self.source, 14., self.dest, "Trim", "hevc", "automatic")
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
