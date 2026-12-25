// Pure helpers for the Jandaia world map. No imports so `node --test` can load
// this file directly with native type stripping.

export type PlaceKind = 'home' | 'work' | 'market' | 'square' | 'other';
export type Goal = 'idle' | 'home' | 'schedule' | 'satiety' | 'energy' | 'scripted';
export type DayPhase = 'night' | 'morning' | 'afternoon' | 'evening';

export interface WorldPlace {
	place_id: string;
	title: string;
	kind: PlaceKind;
	x: number;
	y: number;
	restores: { satiety: number; energy: number };
}

export interface WorldResident {
	agent_id: string;
	home_id: string;
	x: number;
	y: number;
	place_id: string | null;
	destination_id: string | null;
	goal: Goal;
	scripted_to: string | null;
	hold_until: number | null;
	satiety: number;
	energy: number;
	/** Tick the current hunger episode began (only with `need_memories`). */
	hungry_since?: number | null;
	/** Tick the current exhaustion episode began (only with `need_memories`). */
	tired_since?: number | null;
}

/** Blocked rectangle of cells; present only when the world has obstacles. */
export interface WorldObstacle {
	x: number;
	y: number;
	width: number;
	height: number;
}

export interface WorldClock {
	day: number;
	hour: number;
	minute: number;
	phase: DayPhase;
}

export interface WorldSnapshot {
	width: number;
	height: number;
	start_minute: number;
	minutes_per_tick: number;
	places: WorldPlace[];
	residents: WorldResident[];
	clock: WorldClock;
	obstacles?: WorldObstacle[];
}

export interface WorldEventRow {
	tick: number;
	event_id: string;
	kind: string;
	payload: Record<string, unknown>;
}

export const WORLD_EVENT_KINDS = new Set(['need', 'relief', 'depart', 'arrive', 'move', 'block']);

export function isWorldSnapshot(value: unknown): value is WorldSnapshot {
	if (!value || typeof value !== 'object') return false;
	const world = value as Partial<WorldSnapshot>;
	return (
		Number.isInteger(world.width) &&
		Number.isInteger(world.height) &&
		Array.isArray(world.places) &&
		Array.isArray(world.residents) &&
		typeof world.clock === 'object' &&
		world.clock !== null
	);
}

export function formatClock(clock: WorldClock): string {
	return `${String(clock.hour).padStart(2, '0')}:${String(clock.minute).padStart(2, '0')}`;
}

/**
 * Road cells follow the engines' movement rule (X first, then Y) between
 * every pair of places, so the drawn paths are the ones residents walk.
 */
export function roadCells(places: WorldPlace[]): Set<string> {
	const cells = new Set<string>();
	for (const from of places) {
		for (const to of places) {
			if (from.place_id >= to.place_id) continue;
			let { x, y } = from;
			cells.add(`${x},${y}`);
			while (x !== to.x) {
				x += to.x > x ? 1 : -1;
				cells.add(`${x},${y}`);
			}
			while (y !== to.y) {
				y += to.y > y ? 1 : -1;
				cells.add(`${x},${y}`);
			}
		}
	}
	for (const place of places) cells.delete(`${place.x},${place.y}`);
	return cells;
}

export function residentById(
	world: WorldSnapshot | null,
	agentId: string
): WorldResident | undefined {
	return world?.residents.find((resident) => resident.agent_id === agentId);
}

export function placeById(world: WorldSnapshot | null, placeId: string | null) {
	if (!world || placeId === null) return undefined;
	return world.places.find((place) => place.place_id === placeId);
}

/** A `block` event has no single agent: it belongs to whoever sees it. */
function blockSeenBy(event: WorldEventRow, agentId: string): boolean {
	if (event.kind !== 'block') return false;
	const visible = event.payload.visible_to;
	return !Array.isArray(visible) || visible.includes(agentId);
}

/** World events involving one resident up to (and including) a tick, newest first. */
export function residentWorldEvents(
	events: WorldEventRow[],
	agentId: string,
	throughTick: number,
	limit = 8
): WorldEventRow[] {
	return events
		.filter(
			(event) =>
				event.tick <= throughTick &&
				WORLD_EVENT_KINDS.has(event.kind) &&
				(event.payload.agent === agentId || blockSeenBy(event, agentId))
		)
		.sort((left, right) => right.tick - left.tick || right.event_id.localeCompare(left.event_id))
		.slice(0, limit);
}

export interface ResidentComparison {
	agentId: string;
	left: WorldResident | undefined;
	right: WorldResident | undefined;
	sameCell: boolean;
	satietyDelta: number;
	energyDelta: number;
}

/** Per-resident difference between two world snapshots (right minus left). */
export function compareWorlds(
	left: WorldSnapshot | null,
	right: WorldSnapshot | null
): ResidentComparison[] {
	const ids = new Set<string>();
	for (const world of [left, right]) {
		for (const resident of world?.residents ?? []) ids.add(resident.agent_id);
	}
	return [...ids].sort().map((agentId) => {
		const a = residentById(left, agentId);
		const b = residentById(right, agentId);
		return {
			agentId,
			left: a,
			right: b,
			sameCell: a !== undefined && b !== undefined && a.x === b.x && a.y === b.y,
			satietyDelta: (b?.satiety ?? 0) - (a?.satiety ?? 0),
			energyDelta: (b?.energy ?? 0) - (a?.energy ?? 0)
		};
	});
}

/** First tick whose digests differ, or null when the sequences agree. */
export function firstDivergentTick(
	left: Array<string | null>,
	right: Array<string | null>
): number | null {
	const length = Math.min(left.length, right.length);
	for (let tick = 0; tick < length; tick += 1) {
		if (left[tick] !== right[tick]) return tick;
	}
	return null;
}

/** Interpolated resident position for smooth playback between two ticks. */
export function lerpPosition(
	from: { x: number; y: number } | undefined,
	to: { x: number; y: number },
	progress: number
): { x: number; y: number } {
	if (!from) return { x: to.x, y: to.y };
	const t = Math.min(1, Math.max(0, progress));
	return { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t };
}

export interface CameraView {
	scale: number;
	offsetX: number;
	offsetY: number;
}

/**
 * Camera for a `worldW`×`worldH` pixel map inside a viewport (integer scale
 * from 2× up, quarter steps below).
 * When following, zooms in one step and centres on the target, clamped to
 * the map edges.
 */
export function cameraFor(
	viewportW: number,
	viewportH: number,
	worldW: number,
	worldH: number,
	follow: { x: number; y: number } | null
): CameraView {
	const raw = Math.min(viewportW / worldW, viewportH / worldH);
	// Integer scales keep pixels crisp; below 2× quarter steps avoid a tiny map.
	const fit = raw >= 2 ? Math.floor(raw) : Math.max(0.5, Math.floor(raw * 4) / 4);
	const scale = follow ? Math.floor(fit) + 1 : fit;
	const mapW = worldW * scale;
	const mapH = worldH * scale;
	if (!follow) {
		return {
			scale,
			offsetX: Math.round((viewportW - mapW) / 2),
			offsetY: Math.round((viewportH - mapH) / 2)
		};
	}
	const clamp = (value: number, viewport: number, size: number) =>
		size <= viewport ? (viewport - size) / 2 : Math.min(0, Math.max(viewport - size, value));
	return {
		scale,
		offsetX: Math.round(clamp(viewportW / 2 - follow.x * scale, viewportW, mapW)),
		offsetY: Math.round(clamp(viewportH / 2 - follow.y * scale, viewportH, mapH))
	};
}

/**
 * Pixel anchor of each resident on a map with a one-tile water margin.
 * Residents sharing a cell are spread horizontally so all stay visible.
 */
export function residentPixelPositions(
	residents: WorldResident[],
	tile: number
): Map<string, { x: number; y: number }> {
	const groups = new Map<string, string[]>();
	for (const resident of residents) {
		const key = `${resident.x},${resident.y}`;
		groups.set(key, [...(groups.get(key) ?? []), resident.agent_id]);
	}
	const offsets = new Map<string, number>();
	for (const ids of groups.values()) {
		ids.forEach((id, index) => offsets.set(id, (index - (ids.length - 1) / 2) * 7));
	}
	const positions = new Map<string, { x: number; y: number }>();
	for (const resident of residents) {
		positions.set(resident.agent_id, {
			x: (resident.x + 1) * tile + tile / 2 + (offsets.get(resident.agent_id) ?? 0),
			y: (resident.y + 1) * tile + tile / 2
		});
	}
	return positions;
}

/** Stable fingerprint of residents' world state, used to find where two branches split. */
export function worldFingerprint(world: WorldSnapshot | null): string | null {
	if (!world) return null;
	return world.residents
		.map(
			(resident) =>
				`${resident.agent_id}:${resident.x},${resident.y}:${resident.place_id ?? '-'}:` +
				`${resident.goal}:${resident.satiety}:${resident.energy}`
		)
		.join('|');
}

// --- Obstacles and shortest paths -------------------------------------------
// Ports of engines/python/src/anga_python/world_path.py so the map draws the
// routes residents actually walk: 4-neighbour moves, ties east, west, south,
// north.

/** East, west, south, north: the engines' fixed tie-breaking order. */
const NEIGHBOURS: ReadonlyArray<readonly [number, number]> = [
	[1, 0],
	[-1, 0],
	[0, 1],
	[0, -1]
];

const cellKey = (x: number, y: number) => `${x},${y}`;

/** Every cell covered by an obstacle rectangle, as `"x,y"` keys. */
export function obstacleCells(obstacles: WorldObstacle[] | undefined): Set<string> {
	const cells = new Set<string>();
	for (const rect of obstacles ?? []) {
		for (let y = rect.y; y < rect.y + rect.height; y += 1) {
			for (let x = rect.x; x < rect.x + rect.width; x += 1) cells.add(cellKey(x, y));
		}
	}
	return cells;
}

/** Steps from every cell to `target` (-1 when blocked or cut off). */
export function distanceField(
	width: number,
	height: number,
	blocked: Set<string>,
	target: { x: number; y: number }
): Int32Array {
	const field = new Int32Array(width * height).fill(-1);
	if (blocked.has(cellKey(target.x, target.y))) return field;
	const queue = [target.y * width + target.x];
	field[queue[0]] = 0;
	for (let head = 0; head < queue.length; head += 1) {
		const index = queue[head];
		const x = index % width;
		const y = (index - x) / width;
		for (const [dx, dy] of NEIGHBOURS) {
			const nx = x + dx;
			const ny = y + dy;
			if (nx < 0 || ny < 0 || nx >= width || ny >= height) continue;
			const next = ny * width + nx;
			if (field[next] >= 0 || blocked.has(cellKey(nx, ny))) continue;
			field[next] = field[index] + 1;
			queue.push(next);
		}
	}
	return field;
}

/** One step toward the field's target, exactly like the engines' `next_cell`. */
function nextCell(
	field: Int32Array,
	width: number,
	height: number,
	from: { x: number; y: number },
	to: { x: number; y: number }
): { x: number; y: number } {
	let best: { x: number; y: number } | null = null;
	let bestValue = -1;
	for (const [dx, dy] of NEIGHBOURS) {
		const nx = from.x + dx;
		const ny = from.y + dy;
		if (nx < 0 || ny < 0 || nx >= width || ny >= height) continue;
		const value = field[ny * width + nx];
		if (value >= 0 && (best === null || value < bestValue)) {
			best = { x: nx, y: ny };
			bestValue = value;
		}
	}
	if (best) return best;
	if (from.x !== to.x) return { x: from.x + (to.x > from.x ? 1 : -1), y: from.y };
	return { x: from.x, y: from.y + (to.y > from.y ? 1 : -1) };
}

/**
 * Cells walked from `from` to `to` (both included) along the engines' shortest
 * path. Cut off from the target it steps X first, then Y, like the engines;
 * if that still does not arrive, it returns just the two end cells.
 */
export function cellRoute(
	width: number,
	height: number,
	blocked: Set<string>,
	from: { x: number; y: number },
	to: { x: number; y: number },
	field: Int32Array = distanceField(width, height, blocked, to)
): Array<{ x: number; y: number }> {
	const route = [{ x: from.x, y: from.y }];
	let here = route[0];
	for (let steps = 0; steps < width * height; steps += 1) {
		if (here.x === to.x && here.y === to.y) return route;
		here = nextCell(field, width, height, here, to);
		route.push(here);
	}
	return [
		{ x: from.x, y: from.y },
		{ x: to.x, y: to.y }
	];
}

/**
 * Road cells between every pair of places. Without obstacles this is the
 * legacy X-then-Y rule (`roadCells`), so worlds without obstacles draw exactly
 * as before. With obstacles the roads follow the engines' shortest paths
 * around the tick-0 obstacles and never cover a blocked cell.
 */
export function roadCellsAround(
	width: number,
	height: number,
	places: WorldPlace[],
	obstacles: WorldObstacle[] | undefined
): Set<string> {
	if (!obstacles?.length) return roadCells(places);
	const blocked = obstacleCells(obstacles);
	const cells = new Set<string>();
	for (const to of places) {
		const field = distanceField(width, height, blocked, to);
		for (const from of places) {
			if (from.place_id >= to.place_id) continue;
			for (const cell of cellRoute(width, height, blocked, from, to, field)) {
				if (!blocked.has(cellKey(cell.x, cell.y))) cells.add(cellKey(cell.x, cell.y));
			}
		}
	}
	for (const place of places) cells.delete(cellKey(place.x, place.y));
	return cells;
}

export type ObstacleTile = 'water' | 'barrier';

/**
 * How each blocked cell is drawn: obstacles already present at tick 0 are
 * water (a river or channel); cells closed later (a `block` event) are a
 * barrier.
 */
export function obstacleTiles(
	current: WorldObstacle[] | undefined,
	initial: WorldObstacle[] | undefined
): Map<string, ObstacleTile> {
	const original = obstacleCells(initial);
	const tiles = new Map<string, ObstacleTile>();
	for (const key of obstacleCells(current)) tiles.set(key, original.has(key) ? 'water' : 'barrier');
	return tiles;
}

/**
 * Footbridges: one open cell inside a straight channel of tick-0 water, with
 * two water cells (or the map edge) on each side. A gap in a north-south
 * channel is walked east-west (`ew`); a gap in an east-west channel is walked
 * north-south (`ns`). Land between two separate ponds is not a bridge.
 */
export function bridgeCells(
	initial: WorldObstacle[] | undefined,
	width: number,
	height: number
): Map<string, 'ew' | 'ns'> {
	const water = obstacleCells(initial);
	const wet = (x: number, y: number) =>
		x < 0 || y < 0 || x >= width || y >= height || water.has(cellKey(x, y));
	const bridges = new Map<string, 'ew' | 'ns'>();
	for (let y = 0; y < height; y += 1) {
		for (let x = 0; x < width; x += 1) {
			if (water.has(cellKey(x, y))) continue;
			const ns = water.has(cellKey(x, y - 1)) && water.has(cellKey(x, y + 1));
			if (ns && wet(x, y - 2) && wet(x, y + 2)) bridges.set(cellKey(x, y), 'ew');
			const we = water.has(cellKey(x - 1, y)) && water.has(cellKey(x + 1, y));
			if (we && wet(x - 2, y) && wet(x + 2, y)) bridges.set(cellKey(x, y), 'ns');
		}
	}
	return bridges;
}

/** Pixel centre of a world cell on a map with a one-tile margin. */
export function cellPixel(cell: { x: number; y: number }, tile: number): { x: number; y: number } {
	return { x: (cell.x + 1) * tile + tile / 2, y: (cell.y + 1) * tile + tile / 2 };
}

/** Nearest world cell of a pixel position (inverse of `cellPixel`). */
export function pixelCell(pos: { x: number; y: number }, tile: number): { x: number; y: number } {
	return {
		x: Math.round((pos.x - tile / 2) / tile) - 1,
		y: Math.round((pos.y - tile / 2) / tile) - 1
	};
}

/** Point at `progress` (0..1) of the way along a polyline, by length. */
export function alongPath(
	points: Array<{ x: number; y: number }>,
	progress: number
): { x: number; y: number } {
	const last = points[points.length - 1];
	if (points.length < 2) return { x: last.x, y: last.y };
	const lengths = points
		.slice(1)
		.map((point, index) => Math.hypot(point.x - points[index].x, point.y - points[index].y));
	const total = lengths.reduce((sum, value) => sum + value, 0);
	const t = Math.min(1, Math.max(0, progress));
	if (total === 0 || t === 1) return { x: last.x, y: last.y };
	let remaining = t * total;
	for (let index = 0; index < lengths.length; index += 1) {
		if (remaining <= lengths[index] && lengths[index] > 0) {
			return lerpPosition(points[index], points[index + 1], remaining / lengths[index]);
		}
		remaining -= lengths[index];
	}
	return { x: last.x, y: last.y };
}

// --- Need memories ----------------------------------------------------------

export interface NeedMemory {
	memoryId: string;
	kind: 'need' | 'relief';
	need: 'satiety' | 'energy';
	tick: number;
	text: string;
	evidence: string[];
	appraisal: string | null;
}

interface MemoryLike {
	memory_id: string;
	agent_id: string;
	text: string;
	created_tick: number;
}

/**
 * The resident's own need memories (`need_…` and `relief_…` ids written by
 * `world.need_memories`), newest first, with their evidence events and the
 * appraisal of the emotion they caused, if any.
 */
export function needMemories(
	snapshot: {
		memories?: MemoryLike[];
		memory_evidence?: Array<Record<string, unknown>>;
		emotions?: Array<Record<string, unknown>>;
	},
	agentId: string
): NeedMemory[] {
	const rows: NeedMemory[] = [];
	for (const memory of snapshot.memories ?? []) {
		if (memory.agent_id !== agentId) continue;
		const match = /^(need|relief)_.+_(satiety|energy)_\d+_/.exec(memory.memory_id);
		if (!match) continue;
		const evidence = (snapshot.memory_evidence ?? [])
			.filter((row) => row.memory_id === memory.memory_id && row.agent_id === agentId)
			.map((row) => String(row.event_id))
			.sort();
		const emotion = (snapshot.emotions ?? []).find(
			(row) => row.source_memory_id === memory.memory_id && row.agent_id === agentId
		);
		rows.push({
			memoryId: memory.memory_id,
			kind: match[1] as 'need' | 'relief',
			need: match[2] as 'satiety' | 'energy',
			tick: memory.created_tick,
			text: memory.text,
			evidence,
			appraisal: typeof emotion?.appraisal === 'string' ? emotion.appraisal : null
		});
	}
	return rows.sort(
		(left, right) => right.tick - left.tick || right.memoryId.localeCompare(left.memoryId)
	);
}
