import assert from 'node:assert/strict';
import test from 'node:test';
import {
	filterCheckpointResponse,
	filterSnapshot,
	filterStreamEntry
} from '../src/lib/server/restrict.js';

/** Model policies, budgets and usage are evaluator metadata. */

function snapshotWithPolicy() {
	return {
		version: 1,
		run_id: 'fd-receipt-py',
		tick: 3,
		agents: [{ agent_id: 'carlos' }, { agent_id: 'maria' }],
		model_profiles: [
			{
				agent_id: 'carlos',
				provider: 'openai-compatible',
				model: 'fake-model',
				mode: 'record',
				cassette_id: 'cas-1'
			}
		],
		model_policy: {
			budget: { call_limit: 5, token_limit: 100 },
			agents: [{ agent_id: 'carlos', call_limit: 2, token_limit: null }]
		},
		model_context: { revision: 'context-v1', token_limit: 2000 },
		events: [
			{
				seq: 1,
				tick: 3,
				payload: {
					id: 'd1',
					kind: 'dialogue',
					tick: 3,
					speaker: 'carlos',
					to: 'maria',
					text: 'Paguei.',
					provider: 'openai-compatible',
					usage: { input_tokens: 10, output_tokens: 5 },
					budget_exhausted: true
				}
			}
		]
	};
}

test('participant snapshots drop the model policy and profiles', () => {
	const filtered = filterSnapshot(snapshotWithPolicy(), 'maria');
	assert.equal('model_policy' in filtered, false);
	assert.equal('model_context' in filtered, false);
	assert.deepEqual(filtered.model_profiles, []);
});

test('participant checkpoints drop the model policy', () => {
	const filtered = filterCheckpointResponse(
		{ version: 1, tick: 3, state_digest: 'abc', snapshot: snapshotWithPolicy() },
		'carlos'
	);
	assert.equal(filtered.state_digest, null);
	assert.equal('model_policy' in filtered.snapshot, false);
});

test('participant dialogues drop budget and usage metadata', () => {
	const [event] = filterSnapshot(snapshotWithPolicy(), 'maria').events;
	assert.equal(event.payload.text, 'Paguei.');
	assert.equal('budget_exhausted' in event.payload, false);
	assert.equal('provider' in event.payload, false);
	assert.equal('usage' in event.payload, false);

	const entry = filterStreamEntry(
		{ seq: 7, kind: 'dialogue', payload: snapshotWithPolicy().events[0].payload },
		'carlos'
	);
	assert.equal(entry.payload.speaker, 'carlos');
	assert.equal('budget_exhausted' in entry.payload, false);
});
