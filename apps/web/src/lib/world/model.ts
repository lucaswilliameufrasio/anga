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
}

export interface WorldEventRow {
	tick: number;
	event_id: string;
	kind: string;
	payload: Record<string, unknown>;
}

export const WORLD_EVENT_KINDS = new Set(['need', 'depart', 'arrive', 'move']);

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
				event.payload.agent === agentId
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
