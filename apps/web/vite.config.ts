import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

const pythonUrl = process.env.ANGA_PYTHON_URL ?? 'http://127.0.0.1:8101';
const rustUrl = process.env.ANGA_RUST_URL ?? 'http://127.0.0.1:8102';

export default defineConfig({
	server: {
		proxy: {
			'/api/ws/python': {
				target: pythonUrl,
				ws: true,
				rewrite: (path) => path.replace(/^\/api\/ws\/python/, '')
			},
			'/api/ws/rust': {
				target: rustUrl,
				ws: true,
				rewrite: (path) => path.replace(/^\/api\/ws\/rust/, '')
			}
		}
	},
	plugins: [
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			// Self-hosted web app ships with the monorepo; desktop shell reuses the client later.
			adapter: adapter()
		})
	]
});
