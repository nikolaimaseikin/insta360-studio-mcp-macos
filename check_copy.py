"""Integration test: stage real Studio data strictly in an isolated temporary library."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import projects as s
import server


def main():
    source = next(p for p in s.files() if s.read(p)[0].get("autoCutSessionId"))
    project, revision = s.read(source)
    music = next(
        c["url"] for t in project["tracks"] if t["type"] == 2 for c in t["clips"]
    )
    plan = server.plan_reel(source.stem, "Local test", music)
    original_index = s.INDEX
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        target, index = base / "TimelineProject", base / "pro.insproj"
        target.mkdir()
        s.write_json(index, s.read(original_index)[0])
        with (
            patch.object(s, "INDEX", index),
            patch.object(s, "ROOT", target),
            patch.object(s, "status", return_value={"running": False}),
        ):
            draft = server.PLANS[plan["plan_id"]][1]
            draft["projectPath"] = str(target / draft["name"])
            for c in s.videos(draft):
                c["deep_track"]["save_path"] = str(
                    target / draft["name"] / draft["name"] / c["id"]
                )
            result = server.create_project_copy(plan["plan_id"], plan["name"])
            assert result["verified_on_disk"]
            p, _, file = s.load(result["project_id"])
            assert file.is_relative_to(base)
            assert all(
                Path(c["deep_track"]["save_path"], "deeptrack.db").is_file()
                for c in s.videos(p)
                if c["deep_track"]["deep_track_list"]
            )
            assert (
                sum(map(s.duration, s.videos(p)))
                == s.duration(p["tracks"][1]["clips"][0])
                == p["frames"]
            )
            print("Isolated copy verified", s.summary(p))
    assert s.read(source)[1] == revision, "Source changed during test"


if __name__ == "__main__":
    main()
