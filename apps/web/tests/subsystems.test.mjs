import assert from 'node:assert/strict';
import test from 'node:test';
import {
	buildSubsystemPanels,
	genericEventLine,
	genericSections,
	subsystemNames
} from '../src/lib/subsystems/model.ts';
import education from '../src/lib/subsystems/presenters/education.ts';
import residency from '../src/lib/subsystems/presenters/residency.ts';

const names = { noemi: 'Noemi', rosa: 'Rosa', lia: 'Lia' };
const ctx = {
	t: (key, vars) => (vars ? `${key}:${JSON.stringify(vars)}` : key),
	hasKey: (key) => key === 'subsystem_known_title',
	agentName: (id) => names[id] ?? id,
	tick: 5
};

const educationState = {
	lessons: 1,
	skills: [
		{ agent: 'noemi', topic: 'letters', level: 900, practice: 0, last_tick: 3 },
		{ agent: 'rosa', topic: 'letters', level: 175, practice: 1, last_tick: 3 }
	]
};

const events = [
	{
		tick: 3,
		event_id: 'l1',
		kind: 'education.lesson',
		payload: {
			id: 'l1',
			kind: 'education.lesson',
			teacher: 'noemi',
			learners: ['rosa'],
			topic: 'letters'
		}
	},
	{
		tick: 3,
		event_id: 'l1_progress',
		kind: 'education.progress',
		payload: {
			id: 'l1_progress',
			kind: 'education.progress',
			topic: 'letters',
			gains: [{ agent: 'rosa', before: 100, after: 175, distracted: true }],
			skipped: ['lia']
		}
	},
	{ tick: 9, event_id: 'later', kind: 'education.forgot', payload: { kind: 'education.forgot' } },
	{ tick: 2, event_id: 'msg', kind: 'message', payload: { kind: 'message' } }
];

test('panel lists declared, enabled and disabled subsystems in order', () => {
	assert.deepEqual(
		subsystemNames({
			declared: ['education', 'residency'],
			disabled: ['residency'],
			states: { education: {}, known: {} }
		}),
		['education', 'residency', 'known']
	);
});

test('presenter sections, events up to the tick and the disabled control', () => {
	const panels = buildSubsystemPanels({
		declared: ['education', 'residency'],
		disabled: ['residency'],
		states: { education: educationState },
		events,
		presenters: { education, residency },
		ctx
	});
	assert.equal(panels.length, 2);
	const [edu, res] = panels;
	assert.equal(edu.title, 'subsystemEducationTitle');
	assert.equal(edu.enabled, true);
	const topic = edu.sections.find((section) => section.id === 'topic-letters');
	assert.deepEqual(
		topic.rows.map((row) => [row.label, row.value, row.meter]),
		[
			['Noemi', '900/1000', 0.9],
			['Rosa', '175/1000', 0.175]
		]
	);
	assert.deepEqual(
		edu.events.map((event) => event.id),
		['l1_progress', 'l1']
	);
	assert.match(edu.events[0].line, /Rosa 100→175 \(subsystemEducationDistracted\)/);
	assert.match(edu.events[0].line, /subsystemEducationSkipped/);
	assert.equal(res.enabled, false);
	assert.deepEqual(res.sections, []);
	assert.deepEqual(res.events, []);
});

test('generic fallback renders unknown subsystems from data alone', () => {
	const panels = buildSubsystemPanels({
		declared: [],
		disabled: [],
		states: { known: { level: 3, cases: [{ agent: 'rosa', severity: 2 }] } },
		events: [
			{
				tick: 1,
				event_id: 'k1',
				kind: 'known.outbreak',
				payload: { id: 'k1', kind: 'known.outbreak', agent: 'rosa', severity: 2 }
			}
		],
		presenters: {},
		ctx
	});
	assert.equal(panels[0].title, 'subsystem_known_title');
	assert.deepEqual(
		panels[0].sections.map((section) => section.id),
		['summary', 'cases']
	);
	assert.equal(panels[0].sections[1].rows[0].label, 'Rosa');
	assert.equal(panels[0].sections[1].rows[0].detail, 'severity: 2');
	assert.equal(panels[0].events[0].line, 'outbreak · agent: Rosa · severity: 2');
	assert.deepEqual(genericSections({}, ctx), []);
	assert.equal(genericEventLine({ kind: 'x.y', text: 'Hello' }, ctx), 'y · Hello');
});

test('residency presenter shows arrivals and heirs', () => {
	const sections = residency.sections(
		{
			arrivals: [{ agent: 'lia', tick: 9 }],
			departures: [{ agent: 'rosa', tick: 12, heir: 'noemi', amount: 50 }]
		},
		ctx
	);
	assert.equal(sections[0].rows[0].label, 'Lia');
	assert.match(sections[1].rows[0].detail, /subsystemResidencyHeir/);
	assert.equal(
		residency.eventLine({ kind: 'residency.arrive', agent: 'lia' }, ctx),
		'subsystemResidencyArriveEvent:{"agent":"Lia"}'
	);
});
