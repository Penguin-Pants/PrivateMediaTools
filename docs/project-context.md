# Project context

- Name: Private Media Tools
- Purpose and users: local media tools for the owner, in one repository
- Tier and rationale: unassigned
- Status and current focus: all five tools are here. They came from separate repositories. The launcher makes job folders. The tools do not open jobs yet.
- Scope / non-goals: each tool keeps its own folder and works independently. The move does not merge the tools into one app.
- Stack and commands: different for each tool. See the README.md in the tool folder. Run commands from that folder.
- Key paths: `launcher/`, `design/`, `docs/job-format.md`, `local-video-pixelator/`, `bulk-speed-pixelator/`, `frame-extractor/`, `bgremover/`, `red-light-corrector/`
- Shared checks: `python3 scripts/validate-skills.py` and `python3 -m unittest discover -s tests -p 'test_shared_skills.py' -v`
- Look: use `design/README.md` for each screen. Dark only. The launcher and the tools use it. `scripts/sync-design.py` keeps the copies in the tools equal.
- Constraints: process media on the user's computer. Never commit personal photos, videos or location data.
