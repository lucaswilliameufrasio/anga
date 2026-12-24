import assert from 'node:assert/strict';
import test from 'node:test';
import { buildSubsystemPanels } from '../src/lib/subsystems/model.ts';
import civics from '../src/lib/subsystems/presenters/civics.ts';
import culture from '../src/lib/subsystems/presenters/culture.ts';
import reputation from '../src/lib/subsystems/presenters/reputation.ts';

const names = { tomas: 'Tomás', lia: 'Lia', ines: 'Inês', noemi: 'Noemi', bruno: 'Bruno' };
const known = new Set(['subsystem_culture_faith_lantern_path']);
const ctx = {
	t: (key, vars) => (vars ? `${key}:${JSON.stringify(vars)}` : key),
	hasKey: (key) => known.has(key),
	agentName: (id) => names[id] ?? id,
	tick: 20
};

function panel(name, presenter, state, events = []) {
	return buildSubsystemPanels({
		declared: [name],
		disabled: [],
		states: { [name]: state },
		events,
		presenters: { [name]: presenter },
		ctx
	})[0];
}

test('civics presenter shows the holder, rules, tally and laws', () => {
	const model = panel(
		'civics',
		civics,
		{
			holder: 'tomas',
			rules: { tax_rate: 120, fine: 15 },
			candidates: [],
			elections: [
				{
					id: 'v',
					tick: 10,
					winner: 'tomas',
					tally: [
						{ candidate: 'lia', votes: 2 },
						{ candidate: 'tomas', votes: 4 }
					],
					abstained: 0,
					tie_break: true
				}
			],
			laws: [
				{
					id: 'v_platform',
					tick: 10,
					proposer: 'tomas',
					rule: 'tax_rate',
					value: 120,
					previous: 50,
					passed: true
				}
			],
			offenses: 3,
			levies: 5
		},
		[
			{
				tick: 10,
				event_id: 'v_result',
				kind: 'civics.result',
				payload: {
					kind: 'civics.result',
					winner: 'tomas',
					tally: [{ candidate: 'tomas', votes: 4 }]
				}
			}
		]
	);
	assert.equal(model.title, 'subsystemCivicsTitle');
	const summary = model.sections[0].rows;
	assert.equal(summary.find((row) => row.id === 'holder').value, 'Tomás');
	assert.equal(summary.find((row) => row.id === 'tax').value, '12%');
	const election = model.sections.find((section) => section.id === 'election');
	assert.deepEqual(
		election.rows.map((row) => row.id),
		['votes-tomas', 'votes-lia', 'tie']
	);
	assert.equal(election.rows[0].tone, 'ok');
	const laws = model.sections.find((section) => section.id === 'laws');
	assert.match(laws.rows[0].label, /5% → 12%/);
	assert.match(model.events[0].line, /subsystemCivicsResultEvent.*Tomás/);
});

test('reputation presenter separates direct beliefs from hearsay', () => {
	const model = panel(
		'reputation',
		reputation,
		{
			beliefs: [
				{
					agent: 'noemi',
					subject: 'bruno',
					predicate: 'nets',
					value: 'returned',
					confidence: 900,
					source: 'direct',
					hops: 0
				},
				{
					agent: 'lia',
					subject: 'bruno',
					predicate: 'nets',
					value: 'stole',
					confidence: 540,
					source: 'reported',
					heard_from: 'ines',
					hops: 1
				}
			],
			credibility: [{ agent: 'ines', value: 400 }],
			standing: [{ agent: 'bruno', value: 388 }],
			lies: 2,
			corrections: 0,
			dismissals: 1
		},
		[
			{
				tick: 6,
				event_id: 'g',
				kind: 'reputation.gossip',
				payload: {
					kind: 'reputation.gossip',
					speaker: 'ines',
					listener: 'noemi',
					subject: 'bruno',
					predicate: 'nets',
					value: 'sold',
					distorted: true,
					outcome: 'dismissed'
				}
			}
		]
	);
	const beliefs = model.sections.find((section) => section.id === 'beliefs').rows;
	assert.equal(beliefs[0].detail, 'subsystemReputationDirect');
	assert.match(beliefs[1].detail, /subsystemReputationHearsay.*Inês/);
	const standing = model.sections.find((section) => section.id === 'standing').rows;
	assert.equal(standing[0].tone, 'warn');
	assert.match(model.events[0].line, /subsystemReputationOutcomeDismissed/);
	assert.match(model.events[0].line, /subsystemReputationDistorted/);
});

test('culture presenter groups residents by faith with localized names', () => {
	const model = panel(
		'culture',
		culture,
		{
			residents: [
				{
					agent: 'noemi',
					faith: 'lantern_path',
					devotion: 300,
					tolerance: 850,
					last_tick: 14,
					exposure: []
				},
				{
					agent: 'lia',
					faith: null,
					devotion: 0,
					tolerance: 550,
					last_tick: 0,
					exposure: [{ faith: 'lantern_path', value: 198 }]
				}
			],
			gatherings: 6,
			adoptions: [{ agent: 'noemi', faith: 'lantern_path', previous: null, tick: 14 }],
			lapses: []
		},
		[
			{
				tick: 14,
				event_id: 'w_attendance',
				kind: 'culture.attendance',
				payload: {
					kind: 'culture.attendance',
					faith: 'lantern_path',
					cancelled: false,
					outcomes: [{ agent: 'noemi', outcome: 'adopted' }]
				}
			}
		]
	);
	const faith = model.sections.find((section) => section.id === 'faith-lantern_path');
	assert.match(faith.title, /subsystem_culture_faith_lantern_path/);
	const none = model.sections.find((section) => section.id === 'no-faith');
	assert.match(none.rows[0].detail, /subsystemCultureExposure/);
	assert.match(model.events[0].line, /subsystemCultureOutcomeAdopted/);
});
