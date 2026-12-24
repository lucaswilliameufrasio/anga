#!/usr/bin/env node
// Generates the original 16x16 pixel avatars for the tide-house family
// scenario (Benedita, an elderly net maker, and Iara, a newborn) in the same
// flat "Costa clara" style as the other resident avatars.
// Usage: node apps/web/scripts/generate-family-avatars.mjs
import { writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const out = join(dirname(fileURLToPath(import.meta.url)), '../static/avatars');

const avatars = {
	benedita: {
		background: '#2f5d8a',
		rects: [
			[4, 2, 8, 2, '#d9d4cf'], // silver hair
			[3, 4, 10, 5, '#e2b48f'], // face
			[3, 4, 2, 3, '#d9d4cf'],
			[11, 4, 2, 3, '#d9d4cf'],
			[5, 6, 2, 1, '#1c1a2b'], // eyes with a wrinkle line
			[9, 6, 2, 1, '#1c1a2b'],
			[5, 5, 2, 1, '#c99a78'],
			[9, 5, 2, 1, '#c99a78'],
			[7, 8, 2, 1, '#a8564a'],
			[3, 9, 10, 3, '#4f8a6e'], // shawl
			[3, 9, 10, 1, '#9fd3c7'],
			[2, 12, 12, 4, '#4f8a6e'],
			[6, 12, 4, 1, '#ffd166'] // net-maker's pin
		]
	},
	iara: {
		background: '#ffb4a2',
		rects: [
			[6, 3, 4, 1, '#6b3e2e'], // a curl of hair
			[4, 4, 8, 6, '#f3c9a5'], // round face
			[5, 6, 1, 1, '#1c1a2b'],
			[10, 6, 1, 1, '#1c1a2b'],
			[4, 7, 2, 1, '#ff8f80'], // cheeks
			[10, 7, 2, 1, '#ff8f80'],
			[7, 8, 2, 1, '#b85c4e'],
			[3, 10, 10, 2, '#fff4e0'], // swaddle
			[2, 12, 12, 4, '#fff4e0'],
			[2, 12, 12, 1, '#9fd3c7']
		]
	}
};

for (const [id, avatar] of Object.entries(avatars)) {
	const body = avatar.rects
		.map(
			([x, y, width, height, fill]) =>
				`  <rect x="${x}" y="${y}" width="${width}" height="${height}" fill="${fill}"/>`
		)
		.join('\n');
	const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 16 16" shape-rendering="crispEdges">\n  <rect width="16" height="16" fill="${avatar.background}"/>\n${body}\n</svg>\n`;
	writeFileSync(join(out, `${id}.svg`), svg);
	console.log(`wrote ${id}.svg`);
}
