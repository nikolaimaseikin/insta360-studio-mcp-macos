# Insta360 Studio MCP for macOS

[Русская документация](README.ru.md) · [MIT license](LICENSE)

Inspect saved Insta360 Studio timelines, preview raw camera footage and plan a vertical or landscape cut to your own music from Codex or another MCP client. The server runs locally over stdio. It uses Python for projects and media, and a small Swift helper for macOS.

**Unofficial and experimental.** Tested with Studio 6.1.2 on Apple Silicon and Insta360 X6 footage. Reading and planning work without changing the library. Creating a project copy writes to Studio's private library index. That operation has been tested in an isolated library only. Opening and rendering the generated project in Studio still need verification.

## Install for Codex

Install Xcode Command Line Tools, [uv](https://docs.astral.sh/uv/) and the Codex CLI. Run these commands in Terminal.

```sh
git clone https://github.com/nikolaimaseikin/insta360-studio-mcp-macos.git
cd insta360-studio-mcp-macos
zsh install.sh
codex mcp get insta360-studio
```

The installer creates a separate copy under `~/.insta360-studio-bridge`, installs locked dependencies with Python 3.12, builds the Swift helper, runs tests and registers the server. It stops if the installation or Codex entry already exists. Start a new chat after installation. Use `codex mcp remove insta360-studio` to unregister the server. The files remain on disk.

For **other stdio clients**, run `zsh setup.sh` in the checkout. Use the absolute path to `.venv/bin/python` as the command with the absolute path to `server.py` as its only argument. This setup also works for development without registering a server.

## Try it

> List my saved Studio projects. Inspect the vertical project and show a frame from each of its first three video clips.

> Use the highlights from my Auto Edit project to plan a 15-second 9:16 reel called Travel 15. Use ~/Music/track.mp3 from 20 seconds in. Keep cuts at least 0.8 seconds apart. Show the plan before saving anything.

Use a project where Studio has already selected highlights. The planner detects audio transients and distributes cuts across available footage. It does not interpret scenes or guarantee a cut on every musical beat.

| Tool | What it does |
|---|---|
| `studio_status` | Check Studio version, process state and Accessibility access |
| `list_projects` | Find saved projects with IDs, duration, frame rate and aspect ratio |
| `timeline_overview` | Inspect tracks, clip IDs, source in-points and Deep Track flags in pages |
| `media_info` | Read stream metadata and find adjacent LRV proxies |
| `preview_frame` | Return a JPEG from a proxy or a selected lens, before Studio effects and stabilization |
| `analyze_music` | Find accent boundaries in a local WAV or MP3 |
| `plan_reel` | Build an in-memory plan from a track or explicit frame ranges |
| `create_project_copy` | Register a new draft in the library after approval, with Studio closed |
| `open_media` | Ask macOS to open a project source in Studio |
| `studio_controls` | Read named controls from the Studio window |
| `studio_dialog` | Press Import or My Projects in the foreground window, in English or Russian |

## Editing model

- Only saved state is visible. The server reads `.insproj` files in `~/Documents/Insta360/Studio/TimelineProject`. Set `INSTA360_PROJECTS` to override that root. The library index remains at the standard macOS location.
- Use constant-speed main-track clips. Choose 9:16 or 16:9. Music windows span 1–180 seconds, with a minimum gap of 0.25–8 seconds and up to 300 cuts per plan.
- For manual selection, pass `cuts` such as `[{"clip_id":"ID from timeline_overview","offset_frames":30,"frames":60}]`. Offsets start at the clip's current in-point. Explicit cuts override automatic selection and duration. Supplying music mutes camera audio.
- Drafts keep existing view parameters and copy available Deep Track databases. They exclude original music, transitions and overlay tracks. Check the framing, tracking and audio in Studio. The server does not run Auto Frame, generate new tracking data, export video or send edits to Resolve.

## Write safety and recovery

**Back up your library first.** Save and quit Studio with ⌘Q before creating a fresh plan for writing. Keep it closed until the operation completes. Review the proposed cuts and approve the new name before calling `create_project_copy` with the returned `plan_id` and matching `confirm_name`. The client is responsible for obtaining approval. The last five plans live in the current server process for up to 15 minutes each.

Writes require Studio 6.1.2, a confirmed offline state, an unused name and an unambiguous source in the index. The server stages a new folder, backs up the old index and replaces the index file atomically. It leaves original footage in place. The folder and index are separate operations. An interruption can leave an unregistered folder.

Keep the returned `index_backup` path. Before restoring, quit Studio and preserve the current index at `~/Library/Application Support/Insta360/Insta360 Studio/nle/pro.insproj`. Restoring an older index hides projects added since that backup. Inspect both versions if you have made other changes.

## Privacy and permissions

Use trusted local projects and media. The server reads media under Documents, Desktop, Movies, Music, Pictures and Downloads in your home folder and under `/Volumes`. macOS may ask for access to these locations. Only the two window-control tools need Accessibility access. The helper is built at `.bin/studio`.

The server opens no network listener. Tool results, including local paths, file names and requested frames, go to your MCP client and may be sent to its model provider. Redact private information before sharing logs or issue reports.

## Tests

```sh
zsh setup.sh
.venv/bin/python -m unittest -v
```

The unit tests use temporary fixtures. Setup also checks the stdio handshake and lists local projects. For optional integration tests with an existing Auto Edit project, connected source footage and at least 15 seconds of local music, run the following.

```sh
.venv/bin/python smoke.py --media
.venv/bin/python check_copy.py
```

The second command stages and verifies a project in a temporary library. It does not open Studio or change your real index.
