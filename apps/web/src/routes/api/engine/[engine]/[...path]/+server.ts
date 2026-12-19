import type { RequestHandler } from './$types';
import { ANGA_PYTHON_URL, ANGA_RUST_URL } from '$app/env/private';

const BASES: Record<string, string> = {
	python: ANGA_PYTHON_URL,
	rust: ANGA_RUST_URL
};

function validPath(path: string): boolean {
	if (!path) return false;
	const segments = path.split('/');
	if (segments.some((segment) => !/^[A-Za-z0-9._~-]+$/.test(segment))) {
		return false;
	}
	return segments[0] === 'runs' || path === 'ready';
}

async function forward(event: Parameters<RequestHandler>[0], method: 'GET' | 'POST') {
	const { engine, path } = event.params;
	const base = BASES[engine];
	if (!base) {
		return new Response(JSON.stringify({ error: 'unknown_engine' }), {
			status: 404,
			headers: { 'content-type': 'application/json' }
		});
	}
	if (!validPath(path)) {
		return new Response(JSON.stringify({ error: 'invalid_path' }), {
			status: 400,
			headers: { 'content-type': 'application/json' }
		});
	}

	const headers = new Headers({ 'content-type': 'application/json' });
	let body: string | undefined;
	if (method === 'POST') {
		body = await event.request.text();
		if (body.length > 65536) {
			return new Response(JSON.stringify({ error: 'payload_too_large' }), {
				status: 413,
				headers: { 'content-type': 'application/json' }
			});
		}
	}

	let upstream: Response;
	try {
		upstream = await fetch(`${base.replace(/\/+$/, '')}/${path}`, {
			method,
			headers,
			body,
			signal: AbortSignal.timeout(15000)
		});
	} catch {
		return new Response(JSON.stringify({ error: 'engine_unavailable' }), {
			status: 503,
			headers: { 'content-type': 'application/json' }
		});
	}

	const text = await upstream.text();
	return new Response(text, {
		status: upstream.status,
		headers: { 'content-type': upstream.headers.get('content-type') ?? 'application/json' }
	});
}

export const POST: RequestHandler = (event) => forward(event, 'POST');

export const GET: RequestHandler = (event) => {
	if (event.params.path !== 'ready') {
		return new Response(JSON.stringify({ error: 'method_not_allowed' }), {
			status: 405,
			headers: { 'content-type': 'application/json' }
		});
	}
	return forward(event, 'GET');
};
