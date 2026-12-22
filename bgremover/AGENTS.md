# Agent instructions

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. Project-specific rules below are additive and do not weaken the shared authorization, safety or security requirements.

@../.agents/shared/instructions.md

## Project-specific instructions

Add project constraints, architecture, commands and decisions here. This entry point remains project-owned.

- Only `npm ci` and `npm run setup` can use the network. The browser app and the CLI must work offline. Do not add CDN addresses.
- Do not commit `web/vendor/` or `web/models/`. Setup creates them.
- To change the model, change the revision and the SHA-256 values in `scripts/setup.mjs`.
- Test: `npm test`.
