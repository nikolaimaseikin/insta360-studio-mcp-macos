"""Read Studio 6.1 timelines. Build new standard projects from private copies only."""

import copy
import fcntl
import hashlib
import itertools
import json
import math
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

import media

APP = Path("/Applications/Insta360 Studio.app")
ROOT = (
    Path(
        os.environ.get(
            "INSTA360_PROJECTS",
            Path.home() / "Documents/Insta360/Studio/TimelineProject",
        )
    )
    .expanduser()
    .resolve()
)
INDEX = (
    Path.home() / "Library/Application Support/Insta360/Insta360 Studio/nle/pro.insproj"
)
HELPER = Path(__file__).parent / ".bin/studio"
ASPECTS = {"9:16": 3, "16:9": 8}


def native(command):
    if not HELPER.is_file():
        return {"error": "Native helper unavailable. Run setup.sh."}
    return json.loads(subprocess.check_output([str(HELPER), command], timeout=10))


def version():
    if APP.exists():
        with (APP / "Contents/Info.plist").open("rb") as f:
            return plistlib.load(f)["CFBundleShortVersionString"]


def files():
    for path in sorted(ROOT.glob("*/*.insproj")):
        if (
            path.is_symlink()
            or path.parent.is_symlink()
            or path.stem.endswith("_backup")
        ):
            continue
        yield path


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024**2:
        raise ValueError("Unexpected project file")
    raw = path.read_bytes()
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise TypeError("Expected a JSON object")
    return obj, hashlib.sha256(raw).hexdigest()


def load(project_id):
    candidates = [p for p in files() if p.stem == project_id]
    if len(candidates) != 1:
        raise ValueError("Unknown or ambiguous project_id. Call list_projects.")
    return load_path(candidates[0])


def load_path(path):
    p, revision = read(path)
    fps = p.get("fps")
    if (
        p.get("id") != path.stem
        or not isinstance(p.get("tracks"), list)
        or type(fps) not in (int, float)
        or not 1 <= fps <= 240
        or not math.isfinite(fps)
        or type(p.get("frames")) is not int
        or p["frames"] < 0
        or not all(
            isinstance(t, dict) and isinstance(t.get("clips"), list)
            for t in p["tracks"]
        )
    ):
        raise ValueError("Unknown Studio project schema")
    return p, revision, path


def summary(p):
    return {
        "project_id": p["id"],
        "name": p["name"],
        "aspect": p["aspectRatio"],
        "fps": p["fps"],
        "frames": p["frames"],
        "seconds": round(p["frames"] / p["fps"], 3),
        "auto_edit": bool(p.get("autoCutSessionId")),
        "modified": p.get("lastModifiedTime"),
        "tracks": [
            {
                "type": t["type"],
                "clips": len(t["clips"]),
                "transitions": len(t.get("transitions", [])),
            }
            for t in p["tracks"]
        ],
    }


def duration(c):
    return c["sourceFrames"] - c["leftTrim"] - c["rightTrim"]


def videos(p):
    return [
        c
        for t in p["tracks"]
        if t["type"] == 0
        for c in t["clips"]
        if c.get("type") == 1
    ]


def clip_by_id(p, clip_id):
    found = [c for c in videos(p) if c["id"] == clip_id]
    if len(found) != 1:
        raise ValueError("Unknown or ambiguous video clip. Refresh timeline_overview.")
    return found[0]


def overview(p, revision, offset=0, limit=80):
    if not 1 <= limit <= 200 or offset < 0:
        raise ValueError("Invalid page")
    entries = []
    for t in p["tracks"]:
        for c in t["clips"]:
            entries.append(
                {
                    "track": t["type"],
                    "clip_id": c["id"],
                    "name": c.get("name"),
                    "start": c["startFrame"],
                    "frames": duration(c),
                    "source_in": c.get("source_left_trim"),
                    "path": c.get("url"),
                    "speed_curve": bool(c.get("play_rate_track")),
                    "deep_track": bool(c.get("deep_track", {}).get("deep_track_list")),
                }
            )
    return dict(
        **summary(p),
        revision=revision,
        total=len(entries),
        clips=entries[offset : offset + limit],
    )


def simple(c, fps):
    return (
        c["fps"] == fps
        and not c.get("play_rate_track")
        and c.get("default_factor", 1) == 1
        and c.get("source_total_frames") == c["sourceFrames"]
        and c.get("source_left_trim") == c["leftTrim"]
        and c.get("source_right_trim") == c["rightTrim"]
    )


def select(p, points):
    # Prefer Studio's ordering, spreading cuts over the available highlights.
    usable = [c for c in videos(p) if simple(c, p["fps"])]
    if not usable:
        raise ValueError("No constant-speed main-track clips")
    sizes = [b - a for a, b in itertools.pairwise(points)]
    if not 1 <= len(sizes) <= 300 or min(sizes) <= 0:
        raise ValueError(
            "Use 1–300 positive cuts. Increase min_gap or shorten the music."
        )
    order = range(len(sizes))
    # If chronological allocation exhausted long clips too early, retry longest cuts first.
    for allocation in (order, sorted(order, key=sizes.__getitem__, reverse=True)):
        used = {c["id"]: 0 for c in usable}
        assigned = {}
        for i in allocation:
            target = i * (len(usable) - 1) / max(1, len(sizes) - 1)
            options = [
                (used[c["id"]] > 0, abs(j - target), j, c["id"])
                for j, c in enumerate(usable)
                if duration(c) - used[c["id"]] >= sizes[i]
            ]
            if not options:
                break
            key = min(options)[-1]
            assigned[i] = key
            used[key] += sizes[i]
        else:
            break
    if len(assigned) != len(sizes):
        raise ValueError(
            "No allocation found. Try shorter music, smaller min_gap or manual cuts."
        )
    cuts = []
    # When a long recording is used repeatedly, sample across it, not just the first seconds.
    consumed = {}
    for i, n in enumerate(sizes):
        key = assigned[i]
        avail = duration(clip_by_id(p, key))
        start = consumed.get(key, 0)
        offset = start + round((avail - used[key]) * (start + n / 2) / used[key])
        cuts.append({"clip_id": key, "offset_frames": offset, "frames": n})
        consumed[key] = start + n
    return cuts


def trim(c, start, left, n):
    right = c["sourceFrames"] - left - n
    if n <= 0 or min(start, left, right) < 0:
        raise ValueError("Cut outside source")
    c.update(
        startFrame=start,
        leftTrim=left,
        rightTrim=right,
        source_left_trim=left,
        source_right_trim=right,
    )


def uid():
    return str(uuid.uuid4())


def audio_track(path, total, start, n, fps, ratio):
    length = round(total * fps)
    c = {
        "id": uid(),
        "type": 2,
        "subtype": 0,
        "name": path.name,
        "url": str(path),
        "online": False,
        "fps": fps,
        "ratio": ratio,
        "sourceFrames": length,
        "source_total_frames": length,
        "default_factor": 1,
        "play_rate_track": {},
        "resourceId": "",
        "srcId": "",
        "audio_setting": {
            "currentVolume": 100,
            "currentFadeIn": 0,
            "currentFadeOut": 0,
            "enableDenoise": False,
            "audioDetached": False,
            "enableMixing": False,
        },
    }
    trim(c, 0, start, n)
    return {
        "id": uid(),
        "clips": [c],
        "audible": True,
        "locked": False,
        "visible": True,
        "type": 2,
        "z": -1,
        "transitions": [],
    }


def make_draft(p, source, name, aspect, cuts, music=None):
    if (
        not re.fullmatch(r"[\w -]{1,70}", name)
        or not name.strip()
        or name != name.strip()
    ):
        raise ValueError("Name must contain 1–70 letters, digits, spaces, - or _")
    if p.get("isPanoramic") or p["fps"] <= 0 or not 1 <= len(cuts) <= 300:
        raise ValueError("Expected a reframed timeline and 1–300 cuts")
    ratio = ASPECTS[aspect]
    now = datetime.now().strftime("%Y.%m.%d %H:%M:%S")
    out = ROOT / name
    if out.exists():
        raise ValueError("Choose a new project name")
    draft = {
        k: copy.deepcopy(v)
        for k, v in p.items()
        if not k.startswith("autoCut") and k != "tracks"
    }
    track = {
        "id": uid(),
        "type": 0,
        "z": 0,
        "locked": False,
        "audible": not music,
        "visible": True,
        "clips": [],
        "transitions": [],
    }
    draft.update(
        id=uid(),
        name=name,
        projectPath=str(out),
        aspectRatio=aspect,
        tracks=[track],
        creationTime=now,
        lastModifiedTime=now,
        modifiedRevision="0",
        autoCutRevision="0",
        projectBusinessType=0,
        markTrimIn=0,
        markTrimVisible=False,
    )
    dbs = {}
    cursor = 0
    for cut in cuts:
        c = copy.deepcopy(clip_by_id(p, cut["clip_id"]))
        n, shift = cut["frames"], cut["offset_frames"]
        if not simple(c, p["fps"]) or shift < 0 or shift + n > duration(c):
            raise ValueError("Unsupported speed or cut outside selected clip")
        c["url"] = str(media.local(c["url"], media.VIDEO))
        info = c["aspect_ratio_info"]
        if ratio not in info.get("support_aspect_ratios", []):
            raise ValueError("Clip cannot use requested aspect ratio")
        info.update(currentAspectRatio=str(ratio), current_aspect_ratio=ratio)
        orig = c["id"]
        c.update(id=uid(), ratio=ratio, autocutBusinessId="", autocutHashId="")
        trim(c, cursor, c["leftTrim"] + shift, n)
        deep = c["deep_track"]
        if deep.get("deep_track_list"):
            db = source.parent / source.parent.name / orig / "deeptrack.db"
            if (
                str(uuid.UUID(orig)) != orig
                or not db.resolve().is_relative_to(source.parent)
                or not db.is_file()
                or db.is_symlink()
                or db.stat().st_size > 128 * 1024**2
            ):
                raise ValueError("Deep Track data missing or unsafe")
            dbs[c["id"]] = db
        deep.update(
            save_path=str(out / name / c["id"]), cache_path="", original_clip_id=""
        )
        if music:
            c["audio_setting"]["currentVolume"] = 0
        track["clips"].append(c)
        cursor += n
    if music:
        draft["tracks"].append(audio_track(*music, cursor, p["fps"], ratio))
    else:
        draft["tracks"].append(
            {
                "id": uid(),
                "type": 2,
                "z": -1,
                "locked": False,
                "audible": True,
                "visible": True,
                "clips": [],
                "transitions": [],
            }
        )
    draft.update(frames=cursor, markTrimEnd=cursor)
    return draft, dbs


def write_json(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())


def materialize(folder, draft, dbs, source):
    """Populate only a new private directory, never write through original paths."""
    album = source.parent / "project_album_info.data"
    if album.exists():
        write_json(folder / album.name, read(album)[0])
    for key, db in dbs.items():
        dest = folder / draft["name"] / key
        dest.mkdir(parents=True)
        shutil.copyfile(db, dest / "deeptrack.db")
    path = folder / (draft["id"] + ".insproj")
    write_json(path, draft)
    if read(path)[0] != draft:
        raise ValueError("Verification failed")
    return path


def status():
    state = native("status")
    check = subprocess.run(
        ["/usr/bin/pgrep", "-x", "studio-main"],
        check=False,
        capture_output=True,
        timeout=4,
    )
    if check.returncode == 0:
        state["running"] = True
    elif check.returncode != 1 or check.stderr or state.get("running") is not False:
        state["running"] = None
    return state


def offline():
    if version() != "6.1.2" or status().get("running") is not False:
        raise RuntimeError(
            "Fully quit Studio first. Library write supported only for 6.1.2."
        )


def stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size


def inputs(draft, dbs, source):
    paths = {
        source,
        *dbs.values(),
        *(Path(c["url"]) for t in draft["tracks"] for c in t["clips"]),
    }
    album = source.parent / "project_album_info.data"
    if album.exists() or album.is_symlink():
        paths.add(album)
    if any(p.is_symlink() or p.resolve() != p for p in paths):
        raise ValueError("Source path changed or unresolved link")
    return {path: stamp(path) for path in paths}


def add_new(draft, dbs, source, revision, expected):
    """Optional offline registration. The original timeline is never opened for writing."""
    offline()
    with INDEX.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(os.fstat(lock.fileno()), INDEX.stat()):
            raise RuntimeError("Library changed")
        return _publish(draft, dbs, source, revision, expected)


def _publish(draft, dbs, source, revision, expected):
    out = ROOT / draft["name"]
    index, before = read(INDEX)
    if not isinstance(index.get("projects"), list) or out.exists() or out.is_symlink():
        raise ValueError("Unknown library or duplicate destination")
    registered = [x for x in index["projects"] if x["id"] == source.stem]
    if (
        len(registered) != 1
        or not registered[0].get("projectPath")
        or Path(registered[0]["projectPath"]).resolve() != source.parent
    ):
        raise ValueError(
            "Source must match exactly one registered Studio project and folder"
        )
    if out != Path(draft["projectPath"]) or inputs(draft, dbs, source) != expected:
        raise ValueError("Project paths or sources changed. Inspect again.")
    if any(x["name"].casefold() == draft["name"].casefold() for x in index["projects"]):
        raise ValueError("Name already registered")
    index["projects"].append(
        {
            k: v
            for k, v in draft.items()
            if k not in ("tracks", "modifiedRevision", "autoCutRevision")
        }
    )
    backup = INDEX.with_name("pro.insproj." + draft["id"] + ".bak")
    with (
        tempfile.TemporaryDirectory(dir=ROOT) as temp,
        tempfile.TemporaryDirectory(dir=INDEX.parent) as tmp,
    ):
        folder = Path(temp) / "new"
        folder.mkdir()
        path = materialize(folder, draft, dbs, source)
        new_index = Path(tmp) / INDEX.name
        write_json(new_index, index)
        os.chmod(new_index, INDEX.stat().st_mode & 0o777)
        offline()
        if read(source)[1] != revision or read(INDEX)[1] != before or out.exists():
            raise ValueError("Project or library changed. Inspect again.")
        # Preserve independent bytes even if another process still holds the old index open.
        with INDEX.open("rb") as src, backup.open("xb") as dst:
            os.fchmod(dst.fileno(), 0o600)
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        if read(backup)[1] != before or inputs(draft, dbs, source) != expected:
            raise ValueError("Library or source changed while staging")
        out.mkdir(mode=0o700)
        try:
            for child in folder.iterdir():
                child.rename(out / child.name)
            offline()
            if (
                read(INDEX)[1] != before
                or inputs(draft, dbs, source) != expected
                or read(source)[1] != revision
            ):
                raise ValueError("Library or source changed")
            os.replace(new_index, INDEX)
        except Exception as exc:
            # Leave any unpublished files available for inspection rather than deleting user data.
            raise RuntimeError(
                f"Unpublished draft at {out}. Check index and {backup}."
            ) from exc
    return {
        "path": str(out / path.name),
        "index_backup": str(backup),
        "project_id": draft["id"],
        "verified_on_disk": read(out / path.name)[0] == draft
        and read(INDEX)[0] == index,
    }
