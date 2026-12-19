// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
import type { AuthContext } from '#lib/server/types.js';

declare global {
	namespace App {
		interface Locals {
			auth?: AuthContext;
		}
	}
}

export {};
