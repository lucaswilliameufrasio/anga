import { defineEnvVars } from '@sveltejs/kit/env';

export const variables = defineEnvVars({
	ANGA_PYTHON_URL: {
		description: 'Loopback base URL of the Python engine used by the SvelteKit proxy.',
		schema: (value) => value ?? 'http://127.0.0.1:8101'
	},
	ANGA_RUST_URL: {
		description: 'Loopback base URL of the Rust engine used by the SvelteKit proxy.',
		schema: (value) => value ?? 'http://127.0.0.1:8102'
	},
	ANGA_EMBEDDINGS_URL: {
		description: 'Base URL of the optional bge-m3 server; empty hides semantic runs in the Lab.',
		schema: (value) => value ?? ''
	},
	PUBLIC_PYTHON_WS_URL: {
		public: true,
		description: 'Browser-facing WebSocket base URL for the Python engine.',
		schema: (value) => value ?? ''
	},
	PUBLIC_RUST_WS_URL: {
		public: true,
		description: 'Browser-facing WebSocket base URL for the Rust engine.',
		schema: (value) => value ?? ''
	}
});
