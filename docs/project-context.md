# Project context

- Name: Private Media Tools
- Purpose and users: local media tools for the owner, in one repository
- Tier and rationale: unassigned
- Status and current focus: the tools are moving here from separate repositories. Bulk Speed Pixelator is not moved yet.
- Scope / non-goals: each tool keeps its own folder and works independently. The move does not merge the tools into one app.
- Stack and commands: different for each tool. See the README.md in the tool folder. Run commands from that folder.
- Key paths: `local-video-pixelator/`, `frame-extractor/`, `bgremover/`, `red-light-corrector/`
- Shared checks: `python3 scripts/validate-skills.py` and `python3 -m unittest discover -s tests -p 'test_shared_skills.py' -v`
- Constraints: process media on the user's computer. Never commit personal photos, videos or location data.
