# Angá web client

SvelteKit 3 + TypeScript + PixiJS client for **Jandaia** and **Angá Lab**,
themed with the Costa clara visual direction.

See the repository root `README.md` for setup (`make local` + `npm run build`
or `npm run dev`), environment variables and validation commands, and
`docs/design-system.md` for tokens and component rules.

```sh
npm ci
npm run check
npm run lint
npm test
npm run build
```

Local mode binds loopback only; server-mode OIDC configuration and the
membership file contract are documented in [../../docs/auth.md](../../docs/auth.md).
