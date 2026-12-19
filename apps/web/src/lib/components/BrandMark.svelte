<script lang="ts">
	let { size = 22 }: { size?: number } = $props();
</script>

<svg
	class="logo-mark"
	width={size}
	height={size}
	viewBox="0 0 8 8"
	shape-rendering="crispEdges"
	aria-hidden="true"
>
	<rect x="0" y="0" width="5" height="5" fill="var(--accent)" />
	<rect x="5" y="2" width="3" height="3" fill="var(--accent-2)" />
	<rect x="2" y="5" width="3" height="3" fill="var(--text)" />
	<rect x="5" y="5" width="1" height="1" fill="var(--accent)" />
</svg>

<style>
	.logo-mark {
		flex: none;
		image-rendering: pixelated;
	}
</style>
