import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {
	AUTH_TX_COOKIE,
	SESSION_COOKIE,
	clearCookie,
	decryptRefreshToken,
	encryptRefreshToken,
	parseCookies,
	sanitizeReturnTo,
	serializeCookie,
	signToken,
	verifyToken
} from '../src/lib/server/session.js';
import { canAccessRun, resolveMembership } from '../src/lib/server/membership.js';
import {
	deleteMember,
	getMember,
	listMembers,
	resolveMembershipFromConfig,
	storeKind,
	upsertMember
} from '../src/lib/server/membership-store.js';
import {
	filterCheckpointResponse,
	filterRunView,
	filterSnapshot,
	filterStreamEntry,
	filterStreamFrame,
	filterStreamResponse
} from '../src/lib/server/restrict.js';
import {
	authenticate,
	isAllowedOrigin,
	isLoopbackHost,
	isLoopbackHostname
} from '../src/lib/server/auth.js';
import { AuthConfigError, getAuthConfig } from '../src/lib/server/config.js';
import { forgetRefresh, refreshTokenSetOnce } from '../src/lib/server/refresh.js';

const SECRET = 'test-session-secret-at-least-32-characters-long';

function tempJson(contents) {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'anga-auth-'));
	const file = path.join(dir, 'members.json');
	fs.writeFileSync(file, JSON.stringify(contents));
	return file;
}

function withEnv(values, run) {
	const previous = new Map();
	for (const key of Object.keys(values)) {
		previous.set(key, process.env[key]);
		if (values[key] === undefined) {
			delete process.env[key];
		} else {
			process.env[key] = values[key];
		}
	}
	try {
		return run();
	} finally {
		for (const [key, value] of previous) {
			if (value === undefined) delete process.env[key];
			else process.env[key] = value;
		}
	}
}

test('signed tokens verify, reject tampering and expiry', () => {
	const now = Math.floor(Date.now() / 1000);
	const token = signToken({ sub: 'user-1', exp: now + 60 }, SECRET);
	assert.deepEqual(verifyToken(token, SECRET), { sub: 'user-1', exp: now + 60 });
	assert.equal(verifyToken(`${token}x`, SECRET), null);
	assert.equal(verifyToken(token, `${SECRET}-other`), null);
	const expired = signToken({ sub: 'user-1', exp: now - 1 }, SECRET);
	assert.equal(verifyToken(expired, SECRET), null);
	assert.equal(verifyToken(undefined, SECRET), null);
});

test('returnTo is restricted to local absolute paths', () => {
	assert.equal(sanitizeReturnTo('/lab?engine=rust&tick=3'), '/lab?engine=rust&tick=3');
	assert.equal(sanitizeReturnTo('//evil.example/x'), '/');
	assert.equal(sanitizeReturnTo('https://evil.example/x'), '/');
	assert.equal(sanitizeReturnTo('/\\evil.example'), '/');
	assert.equal(sanitizeReturnTo('/lab\r\nSet-Cookie: x=1'), '/');
	assert.equal(sanitizeReturnTo('/auth/callback?code=x'), '/');
	assert.equal(sanitizeReturnTo(null), '/');
});

test('session cookies serialize and parse with attributes', () => {
	const cookie = serializeCookie('anga_session', 'a.b', {
		path: '/',
		httpOnly: true,
		sameSite: 'Lax',
		secure: true,
		maxAge: 120
	});
	assert.match(cookie, /HttpOnly/);
	assert.match(cookie, /Secure/);
	assert.match(cookie, /SameSite=Lax/);
	assert.match(cookie, /Max-Age=120/);
	assert.deepEqual(parseCookies(`${SESSION_COOKIE}=a%2Eb; other=1`), {
		anga_session: 'a.b',
		other: '1'
	});
	assert.match(clearCookie(AUTH_TX_COOKIE, '/auth', false), /Max-Age=0/);
});

test('membership maps subjects to roles, bound resident and explicit runs', () => {
	const file = tempJson({
		members: {
			'eval-sub': { role: 'evaluator' },
			'part-sub': {
				role: 'participant',
				agentId: 'carlos',
				runs: ['fd-receipt-py', 'fd-receipt-py', 'live-rumor-py-abc']
			},
			'no-runs': { role: 'participant', agentId: 'joao' },
			'bad-agent': { role: 'participant', agentId: 'Carlos!', runs: [] },
			'bad-runs': { role: 'participant', agentId: 'maria', runs: ['../escape'] },
			'bad-role': { role: 'admin' }
		}
	});

	const evaluator = resolveMembership(file, 'eval-sub');
	assert.deepEqual(evaluator, { role: 'evaluator', agentId: null, runs: null });
	assert.equal(canAccessRun(evaluator, 'any-run'), true);

	const participant = resolveMembership(file, 'part-sub');
	assert.deepEqual(participant, {
		role: 'participant',
		agentId: 'carlos',
		runs: ['fd-receipt-py', 'live-rumor-py-abc']
	});
	assert.equal(canAccessRun(participant, 'fd-receipt-py'), true);
	assert.equal(canAccessRun(participant, 'live-rumor-py-abc'), true);
	assert.equal(canAccessRun(participant, 'fd-rumor-py'), false);

	assert.equal(resolveMembership(file, 'no-runs'), null);
	assert.equal(resolveMembership(file, 'bad-agent'), null);
	assert.equal(resolveMembership(file, 'bad-runs'), null);
	assert.equal(resolveMembership(file, 'bad-role'), null);
	assert.equal(resolveMembership(file, 'unknown'), null);
	assert.equal(resolveMembership('/nonexistent/members.json', 'eval-sub'), null);
	assert.equal(resolveMembership(undefined, 'eval-sub'), null);
});

function sampleSnapshot() {
	return {
		version: 1,
		scenario: 'forgotten-debt',
		branch: 'rumor',
		seed: 42,
		ticks_per_day: 1,
		tick: 3,
		agents: [
			{ agent_id: 'carlos', balance: 10000, persona: 'Careful lender.' },
			{ agent_id: 'joao', balance: 2000, persona: 'Borrower.' },
			{ agent_id: 'maria', balance: 10000, persona: 'Neighbor.' }
		],
		perceptions: [
			{ agent_id: 'carlos', event_id: 'loan', tick: 1 },
			{ agent_id: 'joao', event_id: 'loan', tick: 1 }
		],
		memories: [
			{ memory_id: 'm-carlos', agent_id: 'carlos', text: 'I lent joao.' },
			{ memory_id: 'm-joao', agent_id: 'joao', text: 'I owe carlos.' },
			{ memory_id: 'm-maria', agent_id: 'maria', text: 'Carlos has money.' }
		],
		memory_evidence: [
			{ memory_id: 'm-carlos', agent_id: 'carlos', event_id: 'loan' },
			{ memory_id: 'm-joao', agent_id: 'joao', event_id: 'loan' }
		],
		memory_unpins: [{ memory_id: 'm-joao', agent_id: 'joao', unpinned_tick: 4 }],
		beliefs: [
			{ agent_id: 'carlos', subject_id: 'joao', predicate: 'loan_status', value: 'open' },
			{ agent_id: 'maria', subject_id: 'joao', predicate: 'loan_status', value: 'paid' }
		],
		relationships: [
			{ agent_id: 'carlos', target_id: 'joao', trust: 0.5 },
			{ agent_id: 'joao', target_id: 'carlos', trust: 0.7 }
		],
		profiles: [
			{ agent_id: 'carlos', openness: 0.4 },
			{ agent_id: 'maria', openness: 0.8 }
		],
		emotions: [
			{ agent_id: 'carlos', appraisal: 'threat', intensity: 0.2 },
			{ agent_id: 'maria', appraisal: 'joy', intensity: 0.9 }
		],
		reflection_sources: [
			{ memory_id: 'r-1', agent_id: 'carlos', supporting_memory_id: 'm-carlos' }
		],
		model_profiles: [
			{ agent_id: 'carlos', provider: 'local-policy-v1', model: 'local-policy-v1' },
			{ agent_id: 'maria', provider: 'openai-compatible', model: 'question-model' }
		],
		events: [
			{
				seq: 1,
				tick: 1,
				event_id: 'loan',
				kind: 'lend',
				payload: {
					id: 'loan',
					kind: 'lend',
					from: 'carlos',
					to: 'joao',
					amount: 2000,
					visible_to: ['carlos', 'joao']
				}
			},
			{
				seq: 2,
				tick: 2,
				event_id: 'hat',
				kind: 'observation',
				payload: {
					id: 'hat',
					kind: 'observation',
					text: 'private to carlos',
					visible_to: ['carlos']
				}
			},
			{
				seq: 3,
				tick: 2,
				event_id: 'public',
				kind: 'observation',
				payload: { id: 'public', kind: 'observation', text: 'public event' }
			},
			{
				seq: 4,
				tick: 3,
				event_id: 'reply_question_carlos',
				kind: 'dialogue',
				payload: {
					id: 'reply_question_carlos',
					kind: 'dialogue',
					speaker: 'carlos',
					to: 'maria',
					text: 'Still overdue.',
					action: 'say',
					provider: 'local-policy-v1',
					model: 'local-policy-v1',
					request_digest: 'secret-digest',
					evidence_memory_ids: ['m-carlos'],
					usage: { input_tokens: 10, output_tokens: 4 }
				}
			},
			{
				seq: 5,
				tick: 3,
				event_id: 'reply_question_maria',
				kind: 'dialogue',
				payload: {
					id: 'reply_question_maria',
					kind: 'dialogue',
					speaker: 'maria',
					to: 'joao',
					text: 'Did you pay?',
					action: 'say'
				}
			}
		]
	};
}

test('participant snapshot hides subsystem states', () => {
	const filtered = filterSnapshot(
		{ ...sampleSnapshot(), subsystems: { education: { lessons: 1, skills: [] } } },
		'carlos'
	);
	assert.equal('subsystems' in filtered, false);
});

test('participant snapshot removes foreign resident rows and evaluator data', () => {
	const filtered = filterSnapshot(sampleSnapshot(), 'carlos');
	assert.deepEqual(
		filtered.agents.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(
		filtered.perceptions.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(
		filtered.memories.map((row) => row.memory_id),
		['m-carlos']
	);
	assert.deepEqual(
		filtered.memory_evidence.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(filtered.memory_unpins, []);
	assert.deepEqual(
		filtered.beliefs.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(
		filtered.relationships.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(
		filtered.profiles.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(
		filtered.emotions.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(
		filtered.reflection_sources.map((row) => row.agent_id),
		['carlos']
	);
	assert.deepEqual(filtered.model_profiles, []);
	assert.deepEqual(
		filtered.events.map((row) => row.event_id),
		['loan', 'hat', 'public', 'reply_question_carlos']
	);

	const dialogue = filtered.events.find((row) => row.kind === 'dialogue');
	assert.deepEqual(Object.keys(dialogue.payload).sort(), [
		'action',
		'id',
		'kind',
		'speaker',
		'text',
		'to'
	]);

	const maria = filterSnapshot(sampleSnapshot(), 'maria');
	assert.deepEqual(
		maria.memories.map((row) => row.memory_id),
		['m-maria']
	);
	assert.deepEqual(
		maria.events.map((row) => row.event_id),
		['public', 'reply_question_carlos', 'reply_question_maria']
	);
	assert.equal(JSON.stringify(maria).includes('secret-digest'), false);
	assert.equal(JSON.stringify(maria).includes('private to carlos'), false);
	assert.equal(JSON.stringify(maria).includes('local-policy-v1'), false);
});

test('run state and checkpoint projections expose only the participant view', () => {
	const run = {
		version: 1,
		run_id: 'fd-receipt-py',
		scenario: 'forgotten-debt',
		branch: 'receipt',
		seed: 42,
		ticks_per_day: 1,
		last_tick: 10,
		current_tick: 10,
		completed: true,
		parent_run_id: null,
		fork_tick: null,
		agents: [
			{ agent_id: 'carlos', balance: 10000, persona: 'p' },
			{ agent_id: 'joao', balance: 0, persona: 'q' }
		]
	};
	const filteredRun = filterRunView(run, 'carlos');
	assert.deepEqual(
		filteredRun.agents.map((row) => row.agent_id),
		['carlos']
	);
	assert.equal(filteredRun.run_id, 'fd-receipt-py');

	const checkpoint = filterCheckpointResponse(
		{
			version: 1,
			run_id: 'fd-receipt-py',
			tick: 10,
			state_digest: 'abc123',
			snapshot: sampleSnapshot()
		},
		'carlos'
	);
	assert.equal(checkpoint.state_digest, null);
	assert.equal(checkpoint.snapshot.tick, 3);
	assert.deepEqual(
		checkpoint.snapshot.memories.map((row) => row.memory_id),
		['m-carlos']
	);
});

test('stream projection filters entries but preserves pagination cursors', () => {
	const entries = [
		{
			version: 1,
			run_id: 'r',
			seq: 1,
			tick: 0,
			kind: 'checkpoint',
			payload: { tick: 0, state_digest: 'x' }
		},
		{
			version: 1,
			run_id: 'r',
			seq: 2,
			tick: 1,
			kind: 'event',
			payload: { id: 'loan', kind: 'lend', visible_to: ['carlos', 'joao'] }
		},
		{
			version: 1,
			run_id: 'r',
			seq: 3,
			tick: 1,
			kind: 'event',
			payload: { id: 'private', kind: 'observation', visible_to: ['maria'] }
		},
		{
			version: 1,
			run_id: 'r',
			seq: 4,
			tick: 2,
			kind: 'dialogue',
			payload: {
				id: 'd1',
				kind: 'dialogue',
				speaker: 'maria',
				to: 'joao',
				text: 'hi',
				provider: 'secret'
			}
		},
		{
			version: 1,
			run_id: 'r',
			seq: 5,
			tick: 2,
			kind: 'dialogue',
			payload: {
				id: 'd2',
				kind: 'dialogue',
				speaker: 'carlos',
				to: 'maria',
				text: 'hello',
				provider: 'secret',
				usage: { input_tokens: 1 }
			}
		},
		{
			version: 1,
			run_id: 'r',
			seq: 6,
			tick: 3,
			kind: 'maintenance',
			payload: { tick: 3, retired: ['m-foreign'] }
		}
	];

	assert.equal(filterStreamEntry(entries[0], 'carlos'), null);
	assert.equal(filterStreamEntry(entries[2], 'carlos'), null);
	assert.equal(filterStreamEntry(entries[5], 'carlos'), null);
	assert.equal(filterStreamEntry(entries[3], 'carlos'), null);
	const dialogue = filterStreamEntry(entries[4], 'carlos');
	assert.equal(dialogue.payload.provider, undefined);
	assert.equal(dialogue.payload.usage, undefined);
	assert.equal(dialogue.seq, 5);

	const response = filterStreamResponse(
		{ version: 1, run_id: 'r', after_seq: 0, next_seq: 6, has_more: true, entries },
		'carlos'
	);
	assert.equal(response.next_seq, 6);
	assert.equal(response.has_more, true);
	assert.deepEqual(
		response.entries.map((entry) => entry.seq),
		[2, 5]
	);

	const ready = { version: 1, run_id: 'r', type: 'ready', after_seq: 0 };
	assert.deepEqual(filterStreamFrame(ready, 'carlos'), ready);
	const frame = filterStreamFrame(
		{ version: 1, run_id: 'r', type: 'entries', after_seq: 0, next_seq: 6, entries },
		'carlos'
	);
	assert.equal(frame.next_seq, 6);
	assert.deepEqual(
		frame.entries.map((entry) => entry.seq),
		[2, 5]
	);
});

test('participant projections keep only own slot and hide intervention metadata', () => {
	const run = {
		version: 1,
		run_id: 'r',
		scenario: 'harbor-works',
		branch: 'steady',
		seed: 77,
		ticks_per_day: 1,
		last_tick: 8,
		current_tick: 2,
		completed: false,
		parent_run_id: 'parent',
		fork_tick: 2,
		intervention: { id: 'iv', actor: 'admin', origin: 'lab', event: { tick: 3 } },
		agents: [
			{ agent_id: 'tomas', balance: 500, persona: 'p' },
			{ agent_id: 'ines', balance: 5600, persona: 'q' }
		],
		slots: [
			{ agent_id: 'tomas', controller: 'part-1', claimed_tick: 1 },
			{ agent_id: 'ines', controller: 'part-2', claimed_tick: 2 }
		]
	};
	const filteredRun = filterRunView(run, 'tomas');
	assert.deepEqual(filteredRun.agents, [{ agent_id: 'tomas', balance: 500, persona: 'p' }]);
	assert.deepEqual(filteredRun.slots, [
		{ agent_id: 'tomas', controller: 'part-1', claimed_tick: 1 }
	]);
	assert.equal(filteredRun.intervention, null);

	const snapshot = filterSnapshot(
		{
			...run,
			jobs: [{ job_id: 'baker', employer_id: 'ines', employee_id: 'tomas' }],
			properties: [{ property_id: 'cart', title: 'Cart', owner_id: 'tomas' }],
			slots: run.slots,
			memories: [],
			beliefs: [],
			relationships: [],
			perceptions: [],
			memory_evidence: [],
			memory_unpins: [],
			profiles: [],
			emotions: [],
			reflection_sources: [],
			events: []
		},
		'tomas'
	);
	assert.deepEqual(snapshot.jobs, [{ job_id: 'baker', employer_id: 'ines', employee_id: 'tomas' }]);
	assert.deepEqual(snapshot.properties, [
		{ property_id: 'cart', title: 'Cart', owner_id: 'tomas' }
	]);
	assert.deepEqual(snapshot.slots, [{ agent_id: 'tomas', controller: 'part-1', claimed_tick: 1 }]);
	assert.equal(snapshot.intervention, null);

	const ownSlot = filterStreamEntry(
		{
			version: 1,
			run_id: 'r',
			seq: 3,
			tick: 2,
			kind: 'event',
			payload: { id: 'slot_claim_tomas_1', kind: 'slot_claim', agent_id: 'tomas' }
		},
		'tomas'
	);
	assert.equal(ownSlot.payload.kind, 'slot_claim');
	assert.equal(
		filterStreamEntry(
			{
				version: 1,
				run_id: 'r',
				seq: 4,
				tick: 2,
				kind: 'event',
				payload: { id: 'slot_claim_ines_2', kind: 'slot_claim', agent_id: 'ines' }
			},
			'tomas'
		),
		null
	);
});

test('origin and loopback helpers enforce local and OIDC boundaries', () => {
	assert.equal(isLoopbackHostname('127.0.0.1'), true);
	assert.equal(isLoopbackHostname('localhost'), true);
	assert.equal(isLoopbackHostname('::1'), true);
	assert.equal(isLoopbackHostname('0.0.0.0'), false);
	assert.equal(isLoopbackHostname('anga.example'), false);
	assert.equal(isLoopbackHost('127.0.0.1:3000'), true);
	assert.equal(isLoopbackHost('[::1]:3000'), true);
	assert.equal(isLoopbackHost('anga.example:3000'), false);

	assert.equal(isAllowedOrigin(undefined, '127.0.0.1:3000'), true);
	assert.equal(isAllowedOrigin('http://127.0.0.1:3000', '127.0.0.1:3000'), true);
	assert.equal(isAllowedOrigin('https://evil.example', '127.0.0.1:3000'), false);
	assert.equal(
		isAllowedOrigin('https://anga.example', '127.0.0.1:3000', 'https://anga.example'),
		true
	);
	assert.equal(
		isAllowedOrigin('http://anga.example', '127.0.0.1:3000', 'https://anga.example'),
		false
	);
});

test('refresh tokens are encrypted, authenticated and expire', () => {
	const now = Math.floor(Date.now() / 1000);
	const encrypted = encryptRefreshToken(
		{ token: 'refresh-token-value', sub: 'user-1', exp: now + 600 },
		SECRET
	);
	assert.notEqual(encrypted, 'refresh-token-value');
	assert.equal(encrypted.includes('refresh-token-value'), false);
	assert.deepEqual(decryptRefreshToken(encrypted, SECRET), {
		token: 'refresh-token-value',
		sub: 'user-1',
		exp: now + 600
	});
	assert.equal(decryptRefreshToken(`${encrypted}x`, SECRET), null);
	assert.equal(decryptRefreshToken(encrypted, `${SECRET}-other`), null);
	const expired = encryptRefreshToken({ token: 't', sub: 'user-1', exp: now - 1 }, SECRET);
	assert.equal(decryptRefreshToken(expired, SECRET), null);
	assert.equal(decryptRefreshToken(undefined, SECRET), null);
});

test('membership store supports JSON file and SQLite backends', () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'anga-store-'));
	const file = path.join(dir, 'members.json');
	const db = path.join(dir, 'members.sqlite');
	for (const kind of ['file', 'sqlite']) {
		const config = {
			enabled: true,
			membershipFile: kind === 'file' ? file : '',
			membershipDb: kind === 'sqlite' ? db : ''
		};
		assert.equal(storeKind(config), kind);
		assert.deepEqual(listMembers(config), []);
		upsertMember(config, 'sub-eval', { role: 'evaluator' });
		upsertMember(config, 'sub-part', {
			role: 'participant',
			agentId: 'carlos',
			runs: ['fd-receipt-py', 'fd-receipt-py']
		});
		assert.deepEqual(resolveMembershipFromConfig(config, 'sub-part'), {
			role: 'participant',
			agentId: 'carlos',
			runs: ['fd-receipt-py']
		});
		assert.equal(resolveMembershipFromConfig(config, 'sub-eval')?.role, 'evaluator');
		assert.equal(resolveMembershipFromConfig(config, 'unknown'), null);
		assert.deepEqual(
			listMembers(config).map((member) => member.sub),
			['sub-eval', 'sub-part']
		);
		upsertMember(config, 'sub-part', {
			role: 'participant',
			agentId: 'joao',
			runs: ['fd-rumor-py']
		});
		assert.deepEqual(getMember(config, 'sub-part')?.runs, ['fd-rumor-py']);
		assert.throws(
			() => upsertMember(config, 'sub-bad', { role: 'participant', agentId: 'Bad!', runs: [] }),
			/invalid_member/
		);
		assert.throws(() => upsertMember(config, 'bad sub', { role: 'evaluator' }), /invalid_sub/);
		assert.equal(deleteMember(config, 'sub-eval'), true);
		assert.equal(deleteMember(config, 'sub-eval'), false);
		assert.equal(resolveMembershipFromConfig(config, 'sub-eval'), null);
	}
	assert.equal(fs.statSync(file).mode & 0o777, 0o600);
	const stored = JSON.parse(fs.readFileSync(file, 'utf8'));
	assert.deepEqual(stored.members['sub-part'], {
		role: 'participant',
		agentId: 'joao',
		runs: ['fd-rumor-py']
	});
});

test('authenticate resolves signed session and current membership', () => {
	const file = tempJson({
		members: {
			'user-eval': { role: 'evaluator' },
			'user-part': { role: 'participant', agentId: 'carlos', runs: ['fd-receipt-py'] },
			revoked: null
		}
	});
	const config = {
		enabled: true,
		issuer: 'https://idp.example',
		clientId: 'client',
		clientSecret: 'secret',
		redirectUri: 'https://anga.example/auth/callback',
		sessionSecret: SECRET,
		membershipFile: file,
		scopes: 'openid profile email',
		origin: 'https://anga.example'
	};
	const now = Math.floor(Date.now() / 1000);
	const session = (sub, exp = now + 600) =>
		`${SESSION_COOKIE}=${encodeURIComponent(signToken({ sub, email: `${sub}@example.com`, email_verified: true, name: 'Test', iat: now, exp }, SECRET))}`;

	const evaluator = authenticate(session('user-eval'), config);
	assert.equal(evaluator.ok, true);
	assert.equal(evaluator.context.mode, 'oidc');
	assert.equal(evaluator.context.role, 'evaluator');
	assert.equal(evaluator.context.agentId, null);
	assert.equal(evaluator.context.user.email, 'user-eval@example.com');
	assert.equal(evaluator.context.user.mfa, false);

	const mfaSession = `${SESSION_COOKIE}=${encodeURIComponent(signToken({ sub: 'user-eval', email: 'user-eval@example.com', email_verified: true, name: 'Test', mfa: true, iat: now, exp: now + 600 }, SECRET))}`;
	const elevated = authenticate(mfaSession, config);
	assert.equal(elevated.ok, true);
	assert.equal(elevated.context.user.mfa, true);

	const participant = authenticate(session('user-part'), config);
	assert.equal(participant.ok, true);
	assert.equal(participant.context.role, 'participant');
	assert.equal(participant.context.agentId, 'carlos');
	assert.deepEqual(participant.context.membership.runs, ['fd-receipt-py']);
	assert.equal(canAccessRun(participant.context.membership, 'fd-receipt-py'), true);
	assert.equal(canAccessRun(participant.context.membership, 'fd-rumor-py'), false);

	assert.deepEqual(authenticate(undefined, config), { ok: false, reason: 'unauthenticated' });
	assert.deepEqual(authenticate(session('user-part', now - 5), config), {
		ok: false,
		reason: 'unauthenticated'
	});
	assert.deepEqual(authenticate(session('unknown'), config), {
		ok: false,
		reason: 'not_member'
	});
	assert.deepEqual(authenticate(session('revoked'), config), {
		ok: false,
		reason: 'not_member'
	});
});

test('config parsing defaults to local mode and validates OIDC variables', () => {
	withEnv(
		{
			AUTH_MODE: undefined,
			OIDC_ISSUER: undefined,
			OIDC_CLIENT_ID: undefined,
			OIDC_CLIENT_SECRET: undefined,
			OIDC_REDIRECT_URI: undefined,
			SESSION_SECRET: undefined,
			ANGA_MEMBERSHIP_FILE: undefined,
			ORIGIN: undefined
		},
		() => {
			const config = getAuthConfig();
			assert.equal(config.enabled, false);
			const local = authenticate('anga_session=whatever', config);
			assert.equal(local.ok, true);
			assert.equal(local.context.mode, 'local');
			assert.equal(local.context.role, 'evaluator');
		}
	);

	withEnv(
		{
			AUTH_MODE: 'oidc',
			OIDC_ISSUER: 'https://idp.example',
			OIDC_CLIENT_ID: undefined,
			OIDC_CLIENT_SECRET: undefined,
			OIDC_REDIRECT_URI: 'https://anga.example/auth/callback',
			SESSION_SECRET: 'short',
			ANGA_MEMBERSHIP_FILE: '/tmp/members.json',
			ORIGIN: 'https://anga.example'
		},
		() => {
			assert.throws(() => getAuthConfig(), AuthConfigError);
		}
	);

	withEnv(
		{
			AUTH_MODE: 'oidc',
			OIDC_ISSUER: 'https://idp.example',
			OIDC_CLIENT_ID: 'client',
			OIDC_CLIENT_SECRET: 'secret',
			OIDC_REDIRECT_URI: 'https://anga.example/auth/callback',
			SESSION_SECRET: SECRET,
			ANGA_MEMBERSHIP_FILE: '',
			ANGA_MEMBERSHIP_DB: '/tmp/members.sqlite',
			ORIGIN: 'https://anga.example'
		},
		() => {
			const config = getAuthConfig();
			assert.equal(config.enabled, true);
			assert.equal(config.membershipDb, '/tmp/members.sqlite');
			assert.equal(config.membershipFile, '');
		}
	);

	withEnv(
		{
			AUTH_MODE: 'oidc',
			OIDC_ISSUER: 'https://idp.example/',
			OIDC_CLIENT_ID: 'client',
			OIDC_CLIENT_SECRET: 'secret',
			OIDC_REDIRECT_URI: 'https://anga.example/auth/callback',
			SESSION_SECRET: SECRET,
			ANGA_MEMBERSHIP_FILE: '/tmp/members.json',
			ANGA_MEMBERSHIP_DB: '',
			ORIGIN: 'https://anga.example/'
		},
		() => {
			const config = getAuthConfig();
			assert.equal(config.enabled, true);
			assert.equal(config.issuer, 'https://idp.example');
			assert.equal(config.origin, 'https://anga.example');
			assert.equal(config.scopes, 'openid profile email');
		}
	);
});

test('refresh exchanges are shared in flight and for a short grace period', async () => {
	let calls = 0;
	/** @type {(value: any) => void} */
	let release = () => {};
	const tokens = { accessToken: 'a', idToken: 'i', refreshToken: 'token-2' };
	const slow = async () => {
		calls += 1;
		return await new Promise((resolve) => {
			release = resolve;
		});
	};
	const fast = async () => {
		calls += 1;
		return tokens;
	};
	const config = { issuer: 'https://issuer.example' };
	const first = refreshTokenSetOnce(config, 'token-1', slow, 40);
	const second = refreshTokenSetOnce(config, 'token-1', slow, 40);
	assert.equal(calls, 1);
	release(tokens);
	assert.deepEqual(await first, tokens);
	assert.deepEqual(await second, tokens);
	assert.deepEqual(await refreshTokenSetOnce(config, 'token-1', fast, 40), tokens);
	assert.equal(calls, 1);
	await new Promise((resolve) => setTimeout(resolve, 80));
	await refreshTokenSetOnce(config, 'token-1', fast, 0);
	assert.equal(calls, 2);
});

test('failed refreshes are not kept and sign-out forgets the rotation chain', async () => {
	const config = { issuer: 'https://issuer.example' };
	let calls = 0;
	await assert.rejects(
		refreshTokenSetOnce(config, 'chain-1', async () => {
			calls += 1;
			throw new Error('issuer down');
		})
	);
	/** @param {string} next */
	const rotate = (next) => async () => {
		calls += 1;
		return { accessToken: 'a', idToken: 'i', refreshToken: next };
	};
	await refreshTokenSetOnce(config, 'chain-1', rotate('chain-2'));
	await refreshTokenSetOnce(config, 'chain-2', rotate('chain-3'));
	assert.equal(calls, 3);
	forgetRefresh(config, 'chain-3');
	await refreshTokenSetOnce(config, 'chain-1', rotate('x-1'), 0);
	await refreshTokenSetOnce(config, 'chain-2', rotate('x-2'), 0);
	assert.equal(calls, 5);
});
