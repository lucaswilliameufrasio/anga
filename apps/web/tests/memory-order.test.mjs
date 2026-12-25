import assert from 'node:assert/strict';
import test from 'node:test';
import { closestMemories } from '../src/lib/engine/memory-order.js';

test('search orders by likeness and keeps the recall position', () => {
	const engineOrder = [
		{ memory_id: 'important', similarity: 0.6 },
		{ memory_id: 'closest', similarity: 0.9 },
		{ memory_id: 'tie', similarity: 0.6 }
	];
	assert.deepEqual(
		closestMemories(engineOrder, 2).map((item) => [item.memory_id, item.recall]),
		[
			['closest', 2],
			['important', 1]
		]
	);
	assert.equal(engineOrder[0].memory_id, 'important');
});
