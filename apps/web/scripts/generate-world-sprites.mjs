#!/usr/bin/env node
// Generates the original "quay block" pixel-art spritesheet used by the
// Jandaia world map (terrain, buildings, residents and the river, footbridge
// and barrier pieces for world obstacles), plus avatars for the quay-days
// residents. Everything is
// drawn programmatically from rectangles and a seeded generator, so the output
// is reproducible and contains no third-party art.
//
// Usage: node scripts/generate-world-sprites.mjs
// Frame coordinates must match src/lib/world/sprites.ts.

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateSync } from 'node:zlib';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const WIDTH = 128;
const HEIGHT = 96;
const pixels = new Uint8Array(WIDTH * HEIGHT * 4);

function hex(color) {
	const value = Number.parseInt(color.slice(1), 16);
	return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

function px(x, y, color) {
	if (x < 0 || y < 0 || x >= WIDTH || y >= HEIGHT) return;
	const [r, g, b] = hex(color);
	const index = (y * WIDTH + x) * 4;
	pixels[index] = r;
	pixels[index + 1] = g;
	pixels[index + 2] = b;
	pixels[index + 3] = 255;
}

function rect(x, y, w, h, color) {
	for (let dy = 0; dy < h; dy += 1) {
		for (let dx = 0; dx < w; dx += 1) px(x + dx, y + dy, color);
	}
}

let seed = 20261221;
function random() {
	seed = (Math.imul(seed, 1103515245) + 12345) >>> 0;
	return seed / 4294967296;
}

function speckle(x, y, w, h, base, accents, density) {
	rect(x, y, w, h, base);
	for (let dy = 0; dy < h; dy += 1) {
		for (let dx = 0; dx < w; dx += 1) {
			if (random() < density) px(x + dx, y + dy, accents[Math.floor(random() * accents.length)]);
		}
	}
}

const C = {
	sea: '#0e6e77',
	seaLight: '#168a92',
	foam: '#7fe3d8',
	sand: '#e3b25f',
	sandDark: '#c8923f',
	grass: '#4f9d4a',
	grassLight: '#6cbf55',
	grassDark: '#3b7d3a',
	flower: '#ff7a59',
	path: '#b9875a',
	pathDark: '#9a6b43',
	plank: '#8a5a35',
	plankDark: '#6a4227',
	outline: '#1c1a2b',
	wall: '#f2e6d0',
	wallShade: '#d8c4a4',
	roofCoral: '#e2553d',
	roofCoralDark: '#a93b2b',
	roofTeal: '#2a9d8f',
	roofTealDark: '#1d6f66',
	window: '#4fd1c5',
	door: '#6a4227',
	stone: '#9aa4b1',
	stoneDark: '#6f7987',
	lantern: '#ffd166',
	awningA: '#ff7a59',
	awningB: '#fff4e0',
	skin: '#f0c29c',
	skinDark: '#c98d66',
	hairDark: '#2a1b2e',
	hairBrown: '#5c331f'
};

// Row 0: 16x16 terrain tiles.
function water(x, frame) {
	speckle(x, 0, 16, 16, C.sea, [C.seaLight], 0.18);
	for (let i = 0; i < 3; i += 1) {
		const wx = x + ((i * 5 + frame * 3) % 13);
		const wy = 3 + i * 5;
		rect(wx, wy, 3, 1, C.foam);
	}
}
water(0, 0);
water(16, 1);
speckle(32, 0, 16, 16, C.sand, [C.sandDark], 0.14);
speckle(48, 0, 16, 16, C.grass, [C.grassLight, C.grassDark], 0.22);
speckle(64, 0, 16, 16, C.grass, [C.grassLight, C.grassDark], 0.22);
for (const [fx, fy] of [
	[3, 4],
	[11, 9],
	[6, 12]
]) {
	px(64 + fx, fy, C.flower);
	px(64 + fx + 1, fy, '#ffd166');
}
speckle(80, 0, 16, 16, C.path, [C.pathDark], 0.2);
rect(96, 0, 16, 16, C.plank);
for (let row = 0; row < 16; row += 4) rect(96, row + 3, 16, 1, C.plankDark);
px(99, 1, C.plankDark);
px(107, 9, C.plankDark);
// Shoreline: sand over water.
speckle(112, 0, 16, 16, C.sea, [C.seaLight], 0.15);
rect(112, 0, 16, 6, C.sand);
for (let dx = 0; dx < 16; dx += 2) px(112 + dx, 6, C.foam);

// Buildings: 32x32 frames.
function shadow(x, y) {
	rect(x + 3, y + 29, 26, 2, '#2c5d2e');
}

function house(x, y, roof, roofDark) {
	shadow(x, y);
	rect(x + 5, y + 14, 22, 15, C.wall);
	rect(x + 5, y + 25, 22, 4, C.wallShade);
	for (let row = 0; row < 10; row += 1) {
		rect(x + 3 + Math.floor(row / 2), y + 4 + row, 26 - row, 1, row % 3 === 2 ? roofDark : roof);
	}
	rect(x + 3, y + 13, 26, 1, roofDark);
	rect(x + 9, y + 17, 4, 4, C.window);
	rect(x + 9, y + 17, 4, 1, C.outline);
	rect(x + 19, y + 20, 5, 9, C.door);
	px(x + 22, y + 24, C.lantern);
	rect(x + 22, y + 2, 3, 5, C.stoneDark);
}
house(0, 16, C.roofCoral, C.roofCoralDark);

// Market: striped awning stall with goods.
shadow(32, 16);
rect(36, 20, 24, 3, C.plankDark);
for (let i = 0; i < 6; i += 1) rect(36 + i * 4, 23, 4, 5, i % 2 === 0 ? C.awningA : C.awningB);
for (let i = 0; i < 6; i += 1) px(37 + i * 4, 28, i % 2 === 0 ? C.roofCoralDark : C.wallShade);
rect(37, 28, 2, 16 - 2, C.plankDark);
rect(57, 28, 2, 16 - 2, C.plankDark);
rect(38, 36, 20, 6, C.plank);
rect(38, 36, 20, 1, C.plankDark);
for (const [gx, color] of [
	[40, '#ffd166'],
	[44, '#ff7a59'],
	[48, '#9be564'],
	[52, '#4fd1c5']
]) {
	rect(gx, 34, 3, 2, color);
}

// Work: dock shed with teal roof and crates.
house(64, 16, C.roofTeal, C.roofTealDark);
rect(66, 38, 6, 6, C.plank);
rect(66, 38, 6, 1, C.plankDark);
rect(68, 40, 2, 2, C.plankDark);

// Square: stone plaza with a lantern post and a fountain.
speckle(98, 20, 28, 24, C.stone, [C.stoneDark], 0.16);
rect(98, 20, 28, 1, C.stoneDark);
rect(98, 43, 28, 1, C.stoneDark);
rect(106, 28, 12, 10, C.stoneDark);
rect(108, 30, 8, 6, C.sea);
rect(111, 29, 2, 3, C.foam);
rect(122, 22, 2, 14, C.outline);
rect(121, 21, 4, 3, C.lantern);

// Other: small hut.
house(0, 48, C.roofTeal, C.roofTealDark);

// Residents: 16x16, two walking frames (rows y=48 and y=64).
function resident(x, y, palette, frame) {
	const { hair, top, bottom, accent } = palette;
	rect(x + 5, y + 1, 6, 3, hair);
	rect(x + 5, y + 4, 6, 4, C.skin);
	px(x + 6, y + 5, C.outline);
	px(x + 9, y + 5, C.outline);
	rect(x + 5, y + 7, 6, 1, C.skinDark);
	rect(x + 4, y + 8, 8, 4, top);
	rect(x + 4, y + 8, 8, 1, accent);
	rect(x + 3, y + 9, 1, 3, C.skin);
	rect(x + 12, y + 9, 1, 3, C.skin);
	const left = frame === 0 ? 0 : 1;
	rect(x + 5, y + 12, 2, 3 - left, bottom);
	rect(x + 9, y + 12, 2, 2 + left, bottom);
	rect(x + 5, y + 15 - left, 2, 1, C.outline);
	rect(x + 9, y + 14 + left, 2, 1, C.outline);
}

const residents = [
	{ hair: C.hairDark, top: '#2a9d8f', bottom: '#264653', accent: '#ffd166' },
	{ hair: C.hairBrown, top: '#f4f1ea', bottom: '#3d3a4b', accent: '#e2553d' },
	{ hair: C.hairDark, top: '#ff7a59', bottom: '#5b3a6e', accent: '#ffd166' },
	{ hair: '#7a5230', top: '#4f9d4a', bottom: '#3d3a4b', accent: '#fff4e0' }
];
residents.forEach((palette, index) => {
	resident(32 + index * 16, 48, palette, 0);
	resident(32 + index * 16, 64, palette, 1);
});

// Footbridge residents: two more palettes in the free columns of the resident
// rows (x 96 and 112). Drawn after everything above, so earlier frames keep
// their exact pixels.
const footbridgeResidents = [
	{ hair: C.hairBrown, top: '#3a86c8', bottom: '#264653', accent: '#fff4e0' },
	{ hair: C.hairDark, top: '#f4a261', bottom: '#5b3a6e', accent: '#fff4e0' }
];
footbridgeResidents.forEach((palette, index) => {
	resident(96 + index * 16, 48, palette, 0);
	resident(96 + index * 16, 64, palette, 1);
});

// Row y=80: river pieces for world obstacles.
// Banks are transparent overlays laid on a water tile wherever the next cell
// is land: a sand lip and a line of foam.
function bank(x, side) {
	for (let i = 0; i < 16; i += 1) {
		const lip = 3 + (i % 5 === 0 ? 1 : 0);
		for (let d = 0; d < lip; d += 1) {
			const color = d === lip - 1 ? C.sandDark : C.sand;
			if (side === 'n') px(x + i, 80 + d, color);
			if (side === 's') px(x + i, 95 - d, color);
			if (side === 'w') px(x + d, 80 + i, color);
			if (side === 'e') px(x + 15 - d, 80 + i, color);
		}
		if (i % 2 === 0) {
			if (side === 'n') px(x + i, 80 + lip, C.foam);
			if (side === 's') px(x + i, 95 - lip, C.foam);
			if (side === 'w') px(x + lip, 80 + i, C.foam);
			if (side === 'e') px(x + 15 - lip, 80 + i, C.foam);
		}
	}
}
bank(0, 'n');
bank(16, 's');
bank(32, 'w');
bank(48, 'e');

// Footbridges over open water: a plank deck with rails. `ew` is walked
// east-west (boards run north-south), `ns` is walked north-south.
function bridge(x, walk) {
	speckle(x, 80, 16, 16, C.sea, [C.seaLight], 0.18);
	for (let a = 0; a < 16; a += 1) {
		for (let b = 3; b < 13; b += 1) {
			const seam = a % 4 === 3;
			const color = seam ? C.plankDark : C.plank;
			if (walk === 'ew') px(x + a, 80 + b, color);
			else px(x + b, 80 + a, color);
		}
		const rail = a % 5 === 0 ? C.outline : C.plankDark;
		if (walk === 'ew') {
			px(x + a, 82, rail);
			px(x + a, 93, rail);
		} else {
			px(x + 2, 80 + a, rail);
			px(x + 13, 80 + a, rail);
		}
	}
}
bridge(64, 'ew');
bridge(80, 'ns');

// Closed-crossing barrier (transparent overlay): two posts, a striped bar
// and a small warning board.
rect(98, 85, 2, 9, C.outline);
rect(108, 85, 2, 9, C.outline);
for (let i = 0; i < 14; i += 1)
	rect(97 + i, 86, 1, 3, Math.floor(i / 2) % 2 === 0 ? C.roofCoral : C.awningB);
rect(97, 89, 14, 1, C.roofCoralDark);
rect(101, 81, 6, 4, C.lantern);
rect(101, 81, 6, 1, C.outline);
px(104, 82, C.outline);
px(104, 83, C.outline);

function crc32(buffer) {
	let crc = 0xffffffff;
	for (const byte of buffer) {
		crc ^= byte;
		for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (0xedb88320 & -(crc & 1));
	}
	return (crc ^ 0xffffffff) >>> 0;
}

function chunk(type, data) {
	const length = Buffer.alloc(4);
	length.writeUInt32BE(data.length);
	const body = Buffer.concat([Buffer.from(type, 'ascii'), data]);
	const crc = Buffer.alloc(4);
	crc.writeUInt32BE(crc32(body));
	return Buffer.concat([length, body, crc]);
}

function png(width, height, rgba) {
	const header = Buffer.alloc(13);
	header.writeUInt32BE(width, 0);
	header.writeUInt32BE(height, 4);
	header[8] = 8;
	header[9] = 6;
	const raw = Buffer.alloc((width * 4 + 1) * height);
	for (let y = 0; y < height; y += 1) {
		raw[y * (width * 4 + 1)] = 0;
		Buffer.from(rgba.buffer, y * width * 4, width * 4).copy(raw, y * (width * 4 + 1) + 1);
	}
	return Buffer.concat([
		Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
		chunk('IHDR', header),
		chunk('IDAT', deflateSync(raw, { level: 9 })),
		chunk('IEND', Buffer.alloc(0))
	]);
}

const spritePath = join(root, 'static/sprites/quay-block.png');
mkdirSync(dirname(spritePath), { recursive: true });
writeFileSync(spritePath, png(WIDTH, HEIGHT, pixels));

// Avatars (16x16 SVG portraits in the same style as the other residents).
function avatar(background, palette) {
	const { hair, top, accent } = palette;
	return `<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 16 16" shape-rendering="crispEdges">
  <rect width="16" height="16" fill="${background}"/>
  <rect x="4" y="2" width="8" height="2" fill="${hair}"/>
  <rect x="3" y="4" width="10" height="5" fill="${C.skin}"/>
  <rect x="3" y="4" width="2" height="4" fill="${hair}"/>
  <rect x="11" y="4" width="2" height="4" fill="${hair}"/>
  <rect x="6" y="6" width="1" height="1" fill="${C.outline}"/>
  <rect x="9" y="6" width="1" height="1" fill="${C.outline}"/>
  <rect x="7" y="8" width="2" height="1" fill="#b85c4e"/>
  <rect x="3" y="9" width="10" height="3" fill="${top}"/>
  <rect x="3" y="9" width="10" height="1" fill="${accent}"/>
  <rect x="2" y="12" width="12" height="4" fill="${top}"/>
</svg>
`;
}

const avatars = [
	['rosa', '#0e6e77', residents[0]],
	['davi', '#a93b2b', residents[1]],
	['noemi', '#1d6f66', residents[2]]
];
for (const [id, background, palette] of avatars) {
	writeFileSync(join(root, `static/avatars/${id}.svg`), avatar(background, palette));
}
console.log(`wrote ${spritePath} and ${avatars.length} avatars`);
