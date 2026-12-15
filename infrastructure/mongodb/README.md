# MongoDB Infrastructure Notes

Combined WS uses **MongoDB** as its sole primary database (`AGENTS.md` Section 7, `ADR-001`).

- **Local development** uses the pinned `mongodb/mongodb-atlas-local:8.3.11` image with `mongod` and `mongot` in a single-node replica set. Compose uses the image's built-in health check for both processes. Search index readiness is checked separately. [Atlas Local Docker guide](https://www.mongodb.com/docs/atlas/cli/current/atlas-cli-deploy-docker/) · [Image versions](https://hub.docker.com/r/mongodb/mongodb-atlas-local)
- **Self-managed deployments** need an explicitly qualified search configuration, version, and topology. The loopback MongoDB server installed on a workstation is a separate environment.
- **Migrations and indexes** live in `scripts/migrations/` and `scripts/indexes/`. The supported deployment and verification gates are in the [database decision](../../docs/DECISIONS.md#mongodb-deployment-compatibility).
