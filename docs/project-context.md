# Project context

- Name: Private Media Tools
- Purpose and users: local media tools for the owner, in one repository
- Tier and rationale: unassigned
- Status and current focus: all tools are here. The first five came from separate repositories. The others started here. The launcher makes job folders and gives the selected job to each tool.
- Scope / non-goals: each tool keeps its own folder and works independently. The move does not merge the tools into one app.
- Stack and commands: different for each tool. See the README.md in the tool folder. Run commands from that folder.
- Key paths: `launcher/`, `design/`, `docs/job-format.md`, `job-format/` (shared job code), `sorter/`, `local-video-pixelator/`, `bulk-speed-pixelator/`, `frame-extractor/`, `bgremover/`, `red-light-corrector/`, `final-check/`, `batch-watermark/`
- Shared checks: `python3 scripts/validate-skills.py` and `python3 -m unittest discover -s tests -p 'test_shared_skills.py' -v`
- GitHub tests: on Windows, in pull requests only. A tool is tested when its files change. A second push does not repeat a test that passed with the same files. The rules are in `AGENTS.md`.
- Look: use `design/README.md` for each screen. Dark only. The launcher and the tools use it. `scripts/sync-design.py` keeps the copies in the tools equal. It does the same for the shared job code.
- Constraints: process media on the user's computer. Never commit personal photos, videos or location data.
