import type { RequestHandler } from './$types';
import { ANGA_EMBEDDINGS_URL } from '$app/env/private';

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

/** Whether the optional bge-m3 server answers, so the Lab only offers what works. */
export const GET: RequestHandler = async (event) => {
	const auth = event.locals.auth;
	if (!auth) return json({ error: 'unauthenticated' }, 401);
	if (auth.role === 'participant') return json({ error: 'forbidden' }, 403);
	if (!ANGA_EMBEDDINGS_URL) return json({ available: false });
	try {
		const response = await fetch(`${ANGA_EMBEDDINGS_URL.replace(/\/+$/, '')}/health`, {
			signal: AbortSignal.timeout(2000)
		});
		await response.body?.cancel();
		return json({ available: response.ok });
	} catch {
		return json({ available: false });
	}
};
