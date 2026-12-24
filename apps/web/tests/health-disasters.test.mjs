import assert from 'node:assert/strict';
import test from 'node:test';
import { buildSubsystemPanels } from '../src/lib/subsystems/model.ts';
import health from '../src/lib/subsystems/presenters/health.ts';
import disasters from '../src/lib/subsystems/presenters/disasters.ts';
import { en, ptBR } from '../src/lib/i18n.ts';
import { SCENARIOS } from '../src/lib/data/scenarios.ts';

const names = { tomas: 'Tomás', bia: 'Bia', ines: 'Inês', caua: 'Cauã', rui: 'Rui', vito: 'Vito' };
const ctx = (tick) => ({
	t: (key, vars) => (vars ? `${key}:${JSON.stringify(vars)}` : key),
	hasKey: () => false,
	agentName: (id) => names[id] ?? id,
	tick
});

test('health presenter orders cases and explains each one', () => {
	const state = {
		infections: 2,
		recoveries: 1,
		cases: [
			{
				agent: 'ines',
				status: 'recovered',
				severity: 0,
				progress: 0,
				needed: 0,
				source: null,
				place: null,
				resting_until: 0,
				cared: 0,
				missed_work: 0
			},
			{
				agent: 'tomas',
				status: 'recovered',
				severity: 2,
				progress: 12,
				needed: 9,
				source: null,
				place: null,
				resting_until: 0,
				cared: 2,
				missed_work: 1
			},
			{
				agent: 'bia',
				status: 'sick',
				severity: 3,
				progress: 3,
				needed: 12,
				source: 'tomas',
				place: 'tomas_house',
				resting_until: 9,
				cared: 0,
				missed_work: 0
			}
		]
	};
	const sections = health.sections(state, ctx(6));
	assert.deepEqual(
		sections[0].rows.map((row) => row.value),
		['2', '1']
	);
	const rows = sections[1].rows;
	assert.deepEqual(
		rows.map((row) => row.label),
		['Bia', 'Inês', 'Tomás']
	);
	assert.equal(rows[0].value, 'subsystemHealthStatusSick');
	assert.equal(rows[0].tone, 'warn');
	assert.equal(rows[0].meter, 0.25);
	assert.match(rows[0].detail, /subsystemHealthSource.*Tomás.*tomas_house/);
	assert.match(rows[0].detail, /subsystemHealthResting/);
	assert.equal(rows[1].value, 'subsystemHealthStatusImmune');
	assert.match(rows[2].detail, /"progress":9,"needed":9/);
	assert.match(rows[2].detail, /subsystemHealthMissedWork/);
});

test('health event lines cover scripted and derived kinds', () => {
	const c = ctx(9);
	assert.match(health.eventLine({ kind: 'health.ill', agent: 'tomas', severity: 2 }, c), /Tomás/);
	assert.match(
		health.eventLine(
			{
				kind: 'health.cared',
				caregiver: 'ines',
				patient: 'tomas',
				progress: 4,
				needed: 9,
				caregiver_exposed: true
			},
			c
		),
		/subsystemHealthCaregiverExposed/
	);
	assert.match(
		health.eventLine(
			{
				kind: 'health.exposed',
				exposures: [{ agent: 'bia', source: 'tomas', place: 'tomas_house' }]
			},
			c
		),
		/Tomás → Bia/
	);
	assert.match(
		health.eventLine(
			{ kind: 'health.absence', employee: 'tomas', employer: 'caua', docked: 10 },
			c
		),
		/"docked":10/
	);
	assert.equal(health.eventLine({ kind: 'health.unknown' }, c), null);
});

test('disasters presenter lists sites, strikes up to the tick and event lines', () => {
	const state = {
		aid_given: 50,
		sites: [
			{ property_id: 'rui_hut', zone: 'shore', condition: 300, damage_total: 180 },
			{ property_id: 'naza_room', zone: 'village', condition: 1000, damage_total: 0 }
		],
		strikes: [
			{ hazard: 'storm', tick: 6, severity: 2, warned: true, sites: ['rui_hut'] },
			{ hazard: 'flood', tick: 8, severity: 3, warned: false, sites: ['rui_hut'] }
		],
		warnings: [{ hazard: 'storm', tick: 6, issued: 4 }]
	};
	const sections = disasters.sections(state, ctx(7));
	assert.deepEqual(
		sections[0].rows.map((row) => row.value),
		['1', '1', '50']
	);
	assert.equal(sections[1].rows[0].tone, 'warn');
	assert.equal(sections[1].rows[1].tone, 'ok');
	assert.equal(sections[2].rows.length, 1);
	assert.equal(sections[2].rows[0].value, 'subsystemDisastersWarned');
	const c = ctx(8);
	assert.match(
		disasters.eventLine(
			{ kind: 'disasters.warning', lookout: 'vito', hazard: 'storm', at_tick: 6 },
			c
		),
		/Vito.*subsystemDisastersHazardStorm.*"tick":6/
	);
	assert.match(
		disasters.eventLine(
			{
				kind: 'disasters.struck',
				hazard: 'flood',
				severity: 3,
				warned: false,
				damage: [{ property_id: 'rui_hut', loss: 120 }]
			},
			c
		),
		/rui_hut −120/
	);
	assert.match(
		disasters.eventLine({ kind: 'disasters.aid', from: 'vito', to: 'rui', amount: 40 }, c),
		/Vito/
	);
	assert.equal(disasters.eventLine({ kind: 'message' }, c), null);
});

test('panels and catalog entries are wired for both scenarios', () => {
	const panels = buildSubsystemPanels({
		declared: ['health'],
		disabled: [],
		states: { health: { infections: 0, recoveries: 0, cases: [] } },
		events: [],
		presenters: { health },
		ctx: ctx(0)
	});
	assert.equal(panels[0].title, 'subsystemHealthTitle');
	assert.deepEqual(SCENARIOS['harbor-fever'].subsystems, ['health']);
	assert.deepEqual(SCENARIOS['storm-season'].subsystems, ['disasters']);
	for (const key of Object.keys(ptBR).filter((item) =>
		/Health|Disasters|HarborFever|StormSeason/.test(item)
	)) {
		assert.ok(en[key], `missing EN text for ${key}`);
	}
});
