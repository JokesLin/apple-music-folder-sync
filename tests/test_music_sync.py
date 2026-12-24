#!/usr/bin/env python3
"""Unit tests for apple-music-folder-sync.py without touching Apple Music."""

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parent.parent / "apple-music-folder-sync.py"
SPEC = importlib.util.spec_from_file_location("music_sync", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class MusicSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "music"
        self.state = Path(self.tmp.name) / "state"
        self.root.mkdir()
        (self.root / "Folk").mkdir()
        (self.root / "Jazz").mkdir()
        (self.root / "root-song.mp3").write_bytes(b"a" * 100)
        (self.root / "Folk/morning.MP3").write_bytes(b"b" * 200)
        (self.root / "Jazz/night.mp3").write_bytes(b"c" * 300)
        (self.root / "Jazz/readme.txt").write_text("ignore me", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_scan_music_recursive_and_filters_mp3(self):
        rows = MODULE.scan_music(self.root)
        rels = [r[0] for r in rows]
        self.assertEqual(rels, ["Folk/morning.MP3", "Jazz/night.mp3", "root-song.mp3"])

    def test_subdir_and_playlist_name_custom_prefix(self):
        self.assertIsNone(MODULE.subdir_of("root-song.mp3"))
        self.assertEqual(MODULE.subdir_of("Folk/morning.MP3"), "Folk")
        self.assertEqual(
            MODULE.playlist_name("Folk", prefix="Sync·", all_pl="Sync·All"),
            "Sync·Folk",
        )
        self.assertEqual(
            MODULE.playlist_name(None, prefix="Sync·", all_pl="Sync·All"),
            "Sync·All",
        )

    def test_diff_detects_new_changed_and_gone(self):
        rows = MODULE.scan_music(self.root)
        state = {
            "version": 1,
            "files": {
                "Folk/morning.MP3": {"size": 999, "mtime": rows[0][3]},
                "root-song.mp3": {"size": rows[2][2], "mtime": rows[2][3]},
                "Old/deleted.mp3": {"size": 10, "mtime": 1},
            },
        }
        new, changed, gone = MODULE.diff(rows, state)
        self.assertEqual([r[0] for r in new], ["Jazz/night.mp3"])
        self.assertEqual([r[0] for r in changed], ["Folk/morning.MP3"])
        self.assertEqual(gone, ["Old/deleted.mp3"])

    def test_state_atomic_roundtrip(self):
        MODULE.configure(state_dir=self.state)
        sample = {"version": 1, "files": {"a.mp3": {"size": 12, "mtime": 34, "ts": 56}}}
        MODULE.save_state(sample)
        self.assertEqual(MODULE.load_state(), sample)

    def test_norm_and_osa_esc(self):
        self.assertEqual(MODULE.norm("Song Name (Live Ver.) - Acoustic!"), "songnameacoustic")
        self.assertEqual(MODULE.osa_esc('a\\b"c'), 'a\\\\b\\"c')

    def test_cli_status_and_list(self):
        r_status = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--root",
                str(self.root),
                "--prefix",
                "My·",
                "--state-dir",
                str(self.state),
                "status",
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(r_status.returncode, 0, r_status.stderr)
        self.assertIn("当前 3 个 mp3", r_status.stdout)
        self.assertIn("My·<子目录名>", r_status.stdout)

        r_list = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--root",
                str(self.root),
                "--state-dir",
                str(self.state),
                "list",
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(r_list.returncode, 0, r_list.stderr)
        self.assertIn("+ Folk/morning.MP3", r_list.stdout)
        self.assertIn("+ Jazz/night.mp3", r_list.stdout)
        self.assertIn("+ root-song.mp3", r_list.stdout)


if __name__ == "__main__":
    unittest.main()
