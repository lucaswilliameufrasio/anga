import type { RequestHandler } from './$types';
import { ANGA_PYTHON_URL, ANGA_RUST_URL } from '$app/env/private';
import { canAccessRun } from '#lib/server/membership.js';
import {
	filterCheckpointResponse,
	filterRunView,
	filterStreamResponse
} from '#lib/server/restrict.js';

const BASES: Record<string, string> = {
	python: ANGA_PYTHON_URL,
	rust: ANGA_RUST_URL
};

function jsonError(status: number, error: string): Response {
	return new Response(JSON.stringify({ error }), {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

function validPath(path: string): boolean {
	if (!path) return false;
	const segments = path.split('/');
	if (
		segments.some(
			(segment) => !/^[A-Za-z0-9._~-]+$/.test(segment) || segment === '.' || segment === '..'
		)
	) {
		return false;
	}
	return segments[0] === 'runs' || path === 'ready';
}

type ParticipantPath = {
	kind: 'state' | 'checkpoint' | 'stream' | 'command' | 'slot';
	runId: string;
};

function participantReadPath(path: string): ParticipantPath | null {
	const segments = path.split('/');
	if (segments[0] !== 'runs' || !segments[1]) return null;
	const runId = segments[1];
	if (segments.length === 3 && segments[2] === 'state') return { kind: 'state', runId };
	if (segments.length === 4 && segments[2] === 'checkpoints' && segments[3] === 'query') {
		return { kind: 'checkpoint', runId };
	}
	if (segments.length === 3 && segments[2] === 'stream') return { kind: 'stream', runId };
	if (segments.length === 3 && segments[2] === 'commands') return { kind: 'command', runId };
	if (
		segments.length === 4 &&
		segments[2] === 'slots' &&
		(segments[3] === 'claim' || segments[3] === 'release')
	) {
		return { kind: 'slot', runId };
	}
	return null;
}

async function forward(event: Parameters<RequestHandler>[0], method: 'GET' | 'POST') {
	const { engine, path } = event.params;
	const base = BASES[engine];
	if (!base) return jsonError(404, 'unknown_engine');
	if (!validPath(path)) return jsonError(400, 'invalid_path');

	const auth = event.locals.auth;
	if (!auth) return jsonError(401, 'unauthenticated');
	const participant = auth.mode === 'oidc' && auth.role === 'participant';
	let participantFilter: ParticipantPath | null = null;
	let agentId: string | null = null;

	if (participant) {
		if (auth.membership === null || auth.agentId === null) {
			return jsonError(403, 'not_member');
		}
		agentId = auth.agentId;
		if (method === 'GET') {
			if (path !== 'ready') return jsonError(405, 'method_not_allowed');
		} else {
			participantFilter = participantReadPath(path);
			if (!participantFilter) return jsonError(403, 'forbidden');
			if (!canAccessRun(auth.membership, participantFilter.runId)) {
				return jsonError(403, 'run_forbidden');
			}
		}
	}

	const headers = new Headers({ 'content-type': 'application/json' });
	let body: string | undefined;
	if (method === 'POST') {
		body = await event.request.text();
		if (body.length > 65536) {
			return jsonError(413, 'payload_too_large');
		}
		if (participant && participantFilter) {
			try {
				const parsed: unknown = JSON.parse(body);
				if (typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed)) {
					const record = parsed as { run_id?: unknown; agent_id?: unknown; controller?: unknown };
					if (typeof record.run_id === 'string' && record.run_id !== participantFilter.runId) {
						return jsonError(409, 'run_id_mismatch');
					}
					if (
						(participantFilter.kind === 'command' || participantFilter.kind === 'slot') &&
						agentId &&
						record.agent_id !== agentId
					) {
						return jsonError(403, 'agent_forbidden');
					}
					if (
						(participantFilter.kind === 'slot' || participantFilter.kind === 'command') &&
						auth.user?.sub
					) {
						// The server owns the slot controller identity; browser input cannot
						// claim, release or command through a slot for another account.
						record.controller = auth.user.sub;
						body = JSON.stringify(record);
					}
				}
			} catch {
				// Let the engine return its canonical 422 for malformed JSON.
			}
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
		return jsonError(503, 'engine_unavailable');
	}

	const text = await upstream.text();
	if (!upstream.ok) {
		return new Response(text, {
			status: upstream.status,
			headers: {
				'content-type': upstream.headers.get('content-type') ?? 'application/json',
				'cache-control': 'no-store'
			}
		});
	}

	if (participant && participantFilter && agentId) {
		let parsed: unknown;
		try {
			parsed = JSON.parse(text);
		} catch {
			return jsonError(502, 'invalid_engine_response');
		}
		if (participantFilter.kind === 'command' || participantFilter.kind === 'slot') {
			return new Response(JSON.stringify(parsed), {
				status: upstream.status,
				headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
			});
		}
		let filtered: unknown;
		if (participantFilter.kind === 'state') {
			filtered = filterRunView(parsed, agentId);
		} else if (participantFilter.kind === 'checkpoint') {
			filtered = filterCheckpointResponse(parsed, agentId);
		} else {
			filtered = filterStreamResponse(parsed, agentId);
		}
		return new Response(JSON.stringify(filtered), {
			status: upstream.status,
			headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
		});
	}

	return new Response(text, {
		status: upstream.status,
		headers: {
			'content-type': upstream.headers.get('content-type') ?? 'application/json',
			'cache-control': 'no-store'
		}
	});
}

export const POST: RequestHandler = (event) => forward(event, 'POST');

export const GET: RequestHandler = (event) => {
	if (event.params.path !== 'ready') {
		return jsonError(405, 'method_not_allowed');
	}
	return forward(event, 'GET');
};
