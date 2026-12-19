import itertools
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

import media
import projects as s
import server


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        root = home / "TimelineProject"
        self.pid, self.cid = s.uid(), s.uid()
        src = root / "Original"
        src.mkdir(parents=True)
        for obj, key, value in [
            (s, "ROOT", root),
            (s, "INDEX", home / "pro.insproj"),
            (s, "version", lambda: "6.1.2"),
            (s, "status", lambda: {"running": False}),
            (media, "ROOTS", [home]),
        ]:
            self.enterContext(patch.object(obj, key, value))
        self.video = home / "v.insv"
        self.video.write_bytes(b"fixture")
        self.song = home / "click.wav"
        with wave.open(str(self.song), "wb") as w:
            w.setparams((1, 2, 12000, 0, "NONE", "not compressed"))
            signal = np.zeros(12000 * 8, dtype="<i2")
            for pos in range(6000, len(signal), 6000):
                signal[pos : pos + 50] = 14000
            w.writeframes(signal.tobytes())
        db = src / src.name / self.cid / "deeptrack.db"
        db.parent.mkdir(parents=True)
        db.write_bytes(b"example")
        c = {
            "id": self.cid,
            "name": "video",
            "type": 1,
            "url": str(self.video),
            "fps": 30,
            "leftTrim": 5,
            "rightTrim": 15,
            "sourceFrames": 620,
            "source_total_frames": 620,
            "source_left_trim": 5,
            "source_right_trim": 15,
            "startFrame": 0,
            "aspect_ratio_info": {"support_aspect_ratios": [3, 8]},
            "audio_setting": {},
            "deep_track": {"save_path": str(db.parent), "deep_track_list": [{}]},
        }
        p = {
            "id": self.pid,
            "name": "Original",
            "fps": 30,
            "frames": 600,
            "aspectRatio": "16:9",
            "autoCutSessionId": "auto",
            "tracks": [{"type": 0, "clips": [c]}],
        }
        self.src = src / (self.pid + ".insproj")
        s.write_json(self.src, p)
        s.write_json(src / (self.pid + "_backup.insproj"), p)
        s.write_json(
            s.INDEX,
            {
                "projects": [
                    {"id": self.pid, "name": "Original", "projectPath": str(src)}
                ]
            },
        )
        self.addCleanup(server.PLANS.clear)

    def plan(self):
        return server.plan_reel(
            self.pid, "Тест 1", str(self.song), seconds=4, music_offset=1, min_gap=0.4
        )

    def test_accents(self):
        beats = server.analyze_music(str(self.song), 4, 1, 0.4)
        self.assertEqual(beats["frames"], list(range(0, 121, 15)))
        with self.assertRaises(ValueError):
            media.accents(np.zeros(24000), 30, 1)

    def test_new_copy(self):
        before, original = s.INDEX.read_bytes(), self.src.read_bytes()
        old_inode = s.INDEX.stat().st_ino
        plan = self.plan()
        self.assertEqual(len(server.list_projects()), 1)
        self.assertEqual(before, s.INDEX.read_bytes())
        out = server.create_project_copy(plan["plan_id"], plan["name"])
        self.assertTrue(out["verified_on_disk"])
        self.assertEqual(Path(out["index_backup"]).read_bytes(), before)
        self.assertNotEqual(Path(out["index_backup"]).stat().st_ino, old_inode)
        self.assertEqual(original, self.src.read_bytes())
        data = s.load(out["project_id"])[0]
        self.assertEqual((data["frames"], data["aspectRatio"]), (120, "9:16"))
        self.assertEqual(len(s.read(s.INDEX)[0]["projects"]), 2)
        self.assertNotIn("autoCutSessionId", data)
        self.assertEqual(data["tracks"][1]["clips"][0]["leftTrim"], 30)
        clips = s.videos(data)
        self.assertEqual([x["startFrame"] for x in clips], list(range(0, 120, 15)))
        self.assertEqual(len({x["id"] for x in clips}), len(clips))
        for c in clips:
            self.assertEqual(
                (Path(c["deep_track"]["save_path"]) / "deeptrack.db").read_bytes(),
                b"example",
            )
            self.assertEqual(s.duration(c), 15)
        with self.assertRaises(ValueError):
            self.plan()

    def test_running_unknown_and_stale(self):
        plan = self.plan()
        for state in [True, None]:
            with (
                patch.object(s, "status", return_value={"running": state}),
                self.assertRaises(RuntimeError),
            ):
                server.create_project_copy(plan["plan_id"], plan["name"])
        with self.assertRaises(ValueError):
            server.create_project_copy(plan["plan_id"], "wrong")
        self.src.write_bytes(self.src.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            server.create_project_copy(plan["plan_id"], plan["name"])
        self.assertEqual(len(list(s.files())), 1)

    def test_manual(self):
        cut = server.Cut(clip_id=self.cid, offset_frames=20, frames=30)
        plan = server.plan_reel(self.pid, "Вертикальный", cuts=[cut])
        self.assertEqual(plan["cuts"][0]["source_in"], 25)
        self.assertEqual(plan["seconds"], 1)
        for name in ["..", "../test", "Original", " "]:
            with self.assertRaises(ValueError):
                server.plan_reel(self.pid, name, cuts=[cut])
        with self.assertRaises(ValueError):
            server.plan_reel(
                self.pid, "Test", cuts=[server.Cut(clip_id=self.cid, frames=601)]
            )

    def test_outside_root(self):
        with self.assertRaises(ValueError):
            s.load("../Original")
        with self.assertRaises(ValueError):
            media.local("/etc/hosts", media.AUDIO)
        link = s.ROOT / "evil"
        link.symlink_to(self.src.parent)
        self.assertEqual(len(list(s.files())), 1)

    def test_bad_index(self):
        plan = self.plan()
        s.INDEX.write_text("{}")
        with self.assertRaises(ValueError):
            server.create_project_copy(plan["plan_id"], plan["name"])
        self.assertEqual(s.INDEX.read_text(), "{}")

    def test_accents_are_unique_and_spaced(self):
        samples = np.zeros(48000, dtype=np.float32)
        samples[3000::3000] = 1.0
        for fps in (1, 2, 30):
            beats = media.accents(samples, fps, 0.25)
            self.assertTrue(
                all(b - a >= fps * 0.25 for a, b in itertools.pairwise(beats))
            )

    def test_duplicate_and_malformed_projects(self):
        bad = s.ROOT / "Broken"
        bad.mkdir()
        s.write_json(
            bad / "bad.insproj", {"id": "bad", "fps": -1, "frames": 1, "tracks": []}
        )
        with patch.object(s, "files", wraps=s.files) as lookup:
            results = server.list_projects()
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(sum("error" in r for r in results), 1)
        s.write_json(bad / self.src.name, s.read(self.src)[0])
        self.assertTrue(all("error" in r for r in server.list_projects()))

    def test_wrong_registered_path(self):
        plan = self.plan()
        index = s.read(s.INDEX)[0]
        index["projects"][0]["projectPath"] = str(s.ROOT / "Other")
        s.INDEX.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "registered"):
            server.create_project_copy(plan["plan_id"], plan["name"])
        self.assertEqual(s.read(s.INDEX)[0], index)
        self.assertFalse((s.ROOT / plan["name"]).exists())

    def test_changed_album(self):
        plan = self.plan()
        s.write_json(self.src.parent / "project_album_info.data", {"version": 1})
        with self.assertRaisesRegex(ValueError, "Sources changed"):
            server.create_project_copy(plan["plan_id"], plan["name"])

    def test_mutation_during_stage(self):
        plan = self.plan()
        before = s.INDEX.read_bytes()
        stage = s.materialize

        def mutate(*args):
            result = stage(*args)
            self.video.write_bytes(b"updated footage")
            return result

        with (
            patch.object(s, "materialize", side_effect=mutate),
            self.assertRaises(ValueError),
        ):
            server.create_project_copy(plan["plan_id"], plan["name"])
        self.assertEqual(s.INDEX.read_bytes(), before)
        self.assertFalse((s.ROOT / plan["name"]).exists())

    def test_expired_plan(self):
        plan = self.plan()
        created = server.PLANS[plan["plan_id"]][0]
        with (
            patch("server.time.monotonic", return_value=created + 901),
            self.assertRaises(ValueError),
        ):
            server.create_project_copy(plan["plan_id"], plan["name"])

    def test_long_clip_is_reserved_when_first_fit_fails(self):
        p = s.load(self.pid)[0]
        short = dict(
            s.videos(p)[0], id=s.uid(), sourceFrames=50, source_total_frames=50
        )
        p["tracks"][0]["clips"].append(short)
        cuts = s.select(p, [0, 30, 630])
        self.assertEqual([x["clip_id"] for x in cuts], [short["id"], self.cid])
        self.assertEqual([x["frames"] for x in cuts], [30, 600])


if __name__ == "__main__":
    unittest.main()
