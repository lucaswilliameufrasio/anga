<script lang="ts">
	import { onMount } from 'svelte';
	import type { Application, Sprite, Texture } from 'pixi.js';

	let host: HTMLDivElement;
	let canvas: HTMLCanvasElement;

	onMount(() => {
		let disposed = false;
		let app: Application | undefined;
		let sprite: Sprite | undefined;
		let observer: ResizeObserver | undefined;

		const layout = () => {
			if (!sprite) return;
			const width = host.clientWidth || 1;
			const height = host.clientHeight || 1;
			const scale = Math.max(width / 1440, height / 900);
			sprite.scale.set(scale);
			sprite.x = (width - 1440 * scale) / 2;
			sprite.y = (height - 900 * scale) / 2;
		};

		void (async () => {
			try {
				const PIXI = await import('pixi.js');
				if (disposed) return;
				const instance = new PIXI.Application();
				await instance.init({
					canvas,
					resizeTo: host,
					backgroundAlpha: 0,
					antialias: false,
					autoDensity: true,
					resolution: Math.min(window.devicePixelRatio || 1, 2)
				});
				if (disposed) {
					instance.destroy({ removeView: false }, { children: true });
					return;
				}
				const texture = await PIXI.Assets.load<Texture>('/scenes/jandaia-costa-clara.png');
				if (disposed) {
					instance.destroy({ removeView: false }, { children: true });
					return;
				}
				try {
					texture.source.scaleMode = 'nearest';
				} catch {
					// Older Pixi builds may expose scaleMode elsewhere; the CSS
					// fallback image still preserves crisp pixels.
				}
				const sceneSprite = new PIXI.Sprite(texture);
				instance.stage.addChild(sceneSprite);
				sprite = sceneSprite;
				layout();
				observer = new ResizeObserver(layout);
				observer.observe(host);
				app = instance;
			} catch (error) {
				console.warn('PixiJS scene unavailable; keeping the image fallback.', error);
			}
		})();

		return () => {
			disposed = true;
			observer?.disconnect();
			observer = undefined;
			sprite = undefined;
			app?.destroy({ removeView: false }, { children: true });
			app = undefined;
		};
	});
</script>

<div class="scene" bind:this={host} aria-hidden="true">
	<img class="fallback" src="/scenes/jandaia-costa-clara.png" alt="" />
	<canvas class="pixi-canvas" bind:this={canvas}></canvas>
</div>

<style>
	.scene {
		position: absolute;
		inset: 0;
		overflow: hidden;
		background: var(--scene-base);
	}

	.fallback {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		object-fit: cover;
		object-position: center;
		image-rendering: pixelated;
		user-select: none;
		pointer-events: none;
	}

	.pixi-canvas {
		position: absolute;
		inset: 0;
		width: 100% !important;
		height: 100% !important;
		display: block;
		pointer-events: none;
	}
</style>
