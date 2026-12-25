<script lang="ts">
	import { onMount } from 'svelte';
	import type { Application, Container, Graphics, Sprite, Texture } from 'pixi.js';
	import {
		alongPath,
		bridgeCells,
		cameraFor,
		cellPixel,
		cellRoute,
		lerpPosition,
		obstacleCells,
		obstacleTiles,
		pixelCell,
		residentPixelPositions,
		roadCellsAround,
		type WorldObstacle,
		type WorldSnapshot
	} from '#lib/world/model';
	import {
		BUILDINGS,
		RIVER,
		SPRITE_SHEET,
		TILE,
		TILES,
		residentFrames,
		type Frame
	} from '#lib/world/sprites';

	interface Hotspot {
		id: string;
		left: number;
		top: number;
	}

	interface Props {
		world: WorldSnapshot | null;
		/** Obstacles at tick 0: water; cells closed later are drawn as barriers. */
		initialObstacles?: WorldObstacle[];
		selectedId: string;
		follow: boolean;
		names: Record<string, string>;
		label: string;
		selectLabel: (name: string) => string;
		onSelect: (id: string) => void;
		onUnavailable?: () => void;
	}

	let {
		world,
		initialObstacles,
		selectedId,
		follow,
		names,
		label,
		selectLabel,
		onSelect,
		onUnavailable
	}: Props = $props();

	let host: HTMLDivElement;
	let canvas: HTMLCanvasElement;
	let hotspots = $state<Hotspot[]>([]);
	let ready = $state(false);

	// Mutable renderer state shared between Svelte effects and the Pixi ticker.
	const scene: {
		pixi?: typeof import('pixi.js');
		app?: Application;
		sheet?: Texture;
		frames: Map<string, Texture>;
		root?: Container;
		ground?: Container;
		buildings?: Container;
		people?: Container;
		ring?: Graphics;
		shade?: Graphics;
		sprites: Map<string, Sprite>;
		from: Map<string, { x: number; y: number }>;
		/** Pixel polyline per resident around obstacles (only when the world has any). */
		routes: Map<string, Array<{ x: number; y: number }>>;
		shown: Map<string, { x: number; y: number }>;
		target?: WorldSnapshot;
		layoutKey: string;
		started: number;
		reduced: boolean;
		elapsed: number;
	} = {
		frames: new Map(),
		sprites: new Map(),
		from: new Map(),
		routes: new Map(),
		shown: new Map(),
		layoutKey: '',
		started: 0,
		reduced: false,
		elapsed: 0
	};

	const MOVE_MS = 420;

	function texture(frame: Frame): Texture | undefined {
		const { pixi, sheet } = scene;
		if (!pixi || !sheet) return undefined;
		const key = `${frame.x},${frame.y},${frame.w},${frame.h}`;
		let cached = scene.frames.get(key);
		if (!cached) {
			cached = new pixi.Texture({
				source: sheet.source,
				frame: new pixi.Rectangle(frame.x, frame.y, frame.w, frame.h)
			});
			scene.frames.set(key, cached);
		}
		return cached;
	}

	/** Pixel centre of a world cell (the map has a one-tile water margin). */
	function cellCentre(x: number, y: number) {
		return cellPixel({ x, y }, TILE);
	}

	function targetPositions(next: WorldSnapshot) {
		return residentPixelPositions(next.residents, TILE);
	}

	function buildStatic(next: WorldSnapshot) {
		const { pixi, ground, buildings } = scene;
		if (!pixi || !ground || !buildings) return;
		const initial = initialObstacles ?? next.obstacles;
		const key = JSON.stringify([next.width, next.height, next.places, next.obstacles, initial]);
		if (key === scene.layoutKey) return;
		scene.layoutKey = key;
		ground.removeChildren().forEach((child) => child.destroy());
		buildings.removeChildren().forEach((child) => child.destroy());
		// Roads follow the shortest paths around the tick-0 obstacles, so a
		// closed footbridge still shows the road that used to cross it.
		const roads = roadCellsAround(next.width, next.height, next.places, initial);
		const blocked = obstacleTiles(next.obstacles, initial);
		const bridges = bridgeCells(initial, next.width, next.height);
		const inside = (x: number, y: number) => x >= 0 && y >= 0 && x < next.width && y < next.height;
		const addTile = (frame: Frame, column: number, row: number, label: string) => {
			const tex = texture(frame);
			if (!pixi || !tex) return;
			const tile = new pixi.Sprite(tex);
			tile.x = column * TILE;
			tile.y = row * TILE;
			tile.label = label;
			ground.addChild(tile);
		};
		const docks = new Set(
			next.places.filter((place) => place.kind === 'work').map((place) => `${place.x},${place.y}`)
		);
		const columns = next.width + 2;
		const rows = next.height + 2;
		for (let row = 0; row < rows; row += 1) {
			for (let column = 0; column < columns; column += 1) {
				const x = column - 1;
				const y = row - 1;
				const edge = column === 0 || row === 0 || column === columns - 1 || row === rows - 1;
				const cell = `${x},${y}`;
				const bridge = bridges.get(cell);
				if (!edge && (bridge || blocked.has(cell))) {
					if (bridge) {
						addTile(RIVER.bridge[bridge], column, row, 'ground');
					} else if (blocked.get(cell) === 'water') {
						addTile(TILES.water[0], column, row, 'water');
						// Banks on every side that is open land inside the map.
						for (const [side, dx, dy] of [
							['n', 0, -1],
							['s', 0, 1],
							['w', -1, 0],
							['e', 1, 0]
						] as const) {
							const near = `${x + dx},${y + dy}`;
							if (inside(x + dx, y + dy) && blocked.get(near) !== 'water' && !bridges.has(near)) {
								addTile(RIVER.bank[side], column, row, 'ground');
							}
						}
					} else {
						addTile(roads.has(cell) ? TILES.path : TILES.grass, column, row, 'ground');
					}
					if (blocked.get(cell) === 'barrier') addTile(RIVER.barrier, column, row, 'ground');
					continue;
				}
				let frame: Frame;
				if (edge) {
					frame =
						row === rows - 1 && column > 0 && column < columns - 1 ? TILES.shore : TILES.water[0];
				} else if (docks.has(`${x},${y}`)) {
					frame = TILES.plank;
				} else if (roads.has(`${x},${y}`)) {
					frame = TILES.path;
				} else if (y === next.height - 1) {
					frame = TILES.sand;
				} else {
					frame = (x * 7 + y * 13) % 11 === 0 ? TILES.grassFlower : TILES.grass;
				}
				const tex = texture(frame);
				if (!tex) continue;
				const tile = new pixi.Sprite(tex);
				tile.x = column * TILE;
				tile.y = row * TILE;
				tile.label = edge && frame === TILES.water[0] ? 'water' : 'ground';
				ground.addChild(tile);
			}
		}
		const ordered = [...next.places].sort((left, right) => left.y - right.y || left.x - right.x);
		for (const place of ordered) {
			const tex = texture(BUILDINGS[place.kind] ?? BUILDINGS.other);
			if (!tex) continue;
			const sprite = new pixi.Sprite(tex);
			const centre = cellCentre(place.x, place.y);
			sprite.x = centre.x - 16;
			sprite.y = centre.y - 26;
			buildings.addChild(sprite);
		}
	}

	function syncResidents(next: WorldSnapshot) {
		const { pixi, people } = scene;
		if (!pixi || !people) return;
		const targets = targetPositions(next);
		const blocked = obstacleCells(next.obstacles);
		scene.routes.clear();
		for (const resident of next.residents) {
			let sprite = scene.sprites.get(resident.agent_id);
			if (!sprite) {
				const tex = texture(residentFrames(resident.agent_id)[0]);
				if (!tex) continue;
				sprite = new pixi.Sprite(tex);
				sprite.anchor.set(0.5, 0.85);
				people.addChild(sprite);
				scene.sprites.set(resident.agent_id, sprite);
			}
			const goal = targets.get(resident.agent_id)!;
			const from = scene.shown.get(resident.agent_id) ?? goal;
			scene.from.set(resident.agent_id, from);
			// With obstacles a straight slide could cross the river: walk the
			// engines' shortest path cell by cell instead.
			if (blocked.size > 0) {
				const start = pixelCell(from, TILE);
				if (start.x !== resident.x || start.y !== resident.y) {
					const cells = cellRoute(next.width, next.height, blocked, start, resident);
					scene.routes.set(resident.agent_id, [
						from,
						...cells.slice(1, -1).map((cell) => cellPixel(cell, TILE)),
						goal
					]);
				}
			}
		}
		scene.target = next;
		scene.started = performance.now();
	}

	function shadeFor(next: WorldSnapshot): { color: number; alpha: number } {
		switch (next.clock.phase) {
			case 'night':
				return { color: 0x0b1a3a, alpha: 0.42 };
			case 'evening':
				return next.clock.hour >= 21
					? { color: 0x0b1a3a, alpha: 0.3 }
					: { color: 0x5b2a4a, alpha: 0.14 };
			default:
				return { color: 0x000000, alpha: 0 };
		}
	}

	function frameUpdate() {
		const { app, root, ring, shade, target } = scene;
		if (!app || !root || !ring || !shade || !target) return;
		const now = performance.now();
		const progress = scene.reduced ? 1 : Math.min(1, (now - scene.started) / MOVE_MS);
		const targets = targetPositions(target);
		const worldW = (target.width + 2) * TILE;
		const worldH = (target.height + 2) * TILE;
		let selectedPos: { x: number; y: number } | null = null;
		for (const resident of target.residents) {
			const sprite = scene.sprites.get(resident.agent_id);
			const goal = targets.get(resident.agent_id);
			if (!sprite || !goal) continue;
			const route = scene.routes.get(resident.agent_id);
			const pos = route
				? alongPath(route, progress)
				: lerpPosition(scene.from.get(resident.agent_id), goal, progress);
			scene.shown.set(resident.agent_id, pos);
			sprite.x = Math.round(pos.x);
			sprite.y = Math.round(pos.y);
			const moving = progress < 1 && (pos.x !== goal.x || pos.y !== goal.y);
			const frames = residentFrames(resident.agent_id);
			const tex = texture(frames[moving && Math.floor(now / 140) % 2 === 1 ? 1 : 0]);
			if (tex && sprite.texture !== tex) sprite.texture = tex;
			sprite.alpha = resident.place_id === null && !moving ? 0.92 : 1;
			if (resident.agent_id === selectedId) selectedPos = pos;
		}
		scene.people?.children.sort((left, right) => left.y - right.y);
		ring.clear();
		if (selectedPos) {
			ring
				.ellipse(Math.round(selectedPos.x), Math.round(selectedPos.y) + 1, 8, 3.5)
				.stroke({ color: 0xff7a59, width: 1.5, alpha: 1 })
				.ellipse(Math.round(selectedPos.x), Math.round(selectedPos.y) + 1, 6, 2.5)
				.fill({ color: 0xff7a59, alpha: 0.25 });
		}
		const tint = shadeFor(target);
		shade.clear();
		if (tint.alpha > 0)
			shade.rect(0, 0, worldW, worldH).fill({ color: tint.color, alpha: tint.alpha });
		const view = cameraFor(
			host.clientWidth || 1,
			host.clientHeight || 1,
			worldW,
			worldH,
			follow && selectedPos ? selectedPos : null
		);
		root.scale.set(view.scale);
		root.x = view.offsetX;
		root.y = view.offsetY;
		if (!scene.reduced) {
			scene.elapsed += app.ticker.deltaMS;
			const water = texture(TILES.water[Math.floor(scene.elapsed / 700) % 2]);
			if (water) {
				for (const tile of scene.ground?.children ?? []) {
					if (tile.label === 'water') (tile as Sprite).texture = water;
				}
			}
		}
		const next: Hotspot[] = [];
		for (const [id, pos] of scene.shown) {
			next.push({
				id,
				left: view.offsetX + pos.x * view.scale,
				top: view.offsetY + (pos.y - 5) * view.scale
			});
		}
		if (
			next.length !== hotspots.length ||
			next.some(
				(item, index) =>
					Math.abs(item.left - hotspots[index].left) > 0.5 ||
					Math.abs(item.top - hotspots[index].top) > 0.5
			)
		) {
			hotspots = next;
		}
	}

	onMount(() => {
		let disposed = false;
		scene.reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
		void (async () => {
			try {
				const PIXI = await import('pixi.js');
				if (disposed) return;
				const app = new PIXI.Application();
				await app.init({
					canvas,
					resizeTo: host,
					backgroundColor: 0x0e6e77,
					antialias: false,
					roundPixels: true,
					autoDensity: true,
					resolution: Math.min(window.devicePixelRatio || 1, 2)
				});
				if (disposed) {
					app.destroy({ removeView: false }, { children: true });
					return;
				}
				const sheet = await PIXI.Assets.load<Texture>(SPRITE_SHEET);
				if (disposed) {
					app.destroy({ removeView: false }, { children: true });
					return;
				}
				sheet.source.scaleMode = 'nearest';
				scene.pixi = PIXI;
				scene.app = app;
				scene.sheet = sheet;
				scene.root = new PIXI.Container();
				scene.ground = new PIXI.Container();
				scene.buildings = new PIXI.Container();
				scene.ring = new PIXI.Graphics();
				scene.people = new PIXI.Container();
				scene.shade = new PIXI.Graphics();
				scene.root.addChild(scene.ground, scene.buildings, scene.ring, scene.people, scene.shade);
				app.stage.addChild(scene.root);
				app.ticker.add(frameUpdate);
				ready = true;
			} catch (error) {
				console.warn('PixiJS world map unavailable.', error);
				onUnavailable?.();
			}
		})();
		return () => {
			disposed = true;
			scene.app?.ticker.remove(frameUpdate);
			scene.app?.destroy({ removeView: false }, { children: true });
			for (const tex of scene.frames.values()) tex.destroy();
			scene.frames.clear();
			scene.sprites.clear();
			scene.app = undefined;
		};
	});

	$effect(() => {
		if (!ready || !world) return;
		buildStatic(world);
		syncResidents(world);
	});
</script>

<div class="world-map" bind:this={host} role="group" aria-label={label}>
	<canvas bind:this={canvas}></canvas>
	{#each hotspots as spot (spot.id)}
		<button
			class={`hotspot${spot.id === selectedId ? ' selected' : ''}`}
			type="button"
			style={`left:${spot.left}px;top:${spot.top}px`}
			aria-label={selectLabel(names[spot.id] ?? spot.id)}
			aria-pressed={spot.id === selectedId}
			onclick={() => onSelect(spot.id)}
		>
			{#if spot.id === selectedId}
				<span class="tag">{names[spot.id] ?? spot.id}</span>
			{/if}
		</button>
	{/each}
</div>

<style>
	.world-map {
		position: absolute;
		inset: 0;
		overflow: hidden;
		background: var(--scene-base);
	}

	canvas {
		position: absolute;
		inset: 0;
		width: 100% !important;
		height: 100% !important;
		display: block;
		image-rendering: pixelated;
	}

	.hotspot {
		position: absolute;
		width: 44px;
		height: 44px;
		transform: translate(-50%, -50%);
		border: 0;
		border-radius: 50%;
		background: transparent;
		cursor: pointer;
	}

	.hotspot:hover {
		background: rgba(255, 255, 255, 0.12);
	}

	.tag {
		position: absolute;
		left: 50%;
		bottom: calc(100% - 2px);
		transform: translateX(-50%);
		padding: 3px 8px;
		border-radius: var(--radius-chip);
		background: var(--panel);
		border: 1px solid var(--border);
		color: var(--text);
		font: 600 11px var(--font-ui);
		white-space: nowrap;
		pointer-events: none;
	}
</style>
