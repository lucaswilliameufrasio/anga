import assert from 'node:assert/strict';
import test from 'node:test';
import family from '../src/lib/subsystems/presenters/family.ts';

const names = { benedita: 'Benedita', tomas: 'Tomás', rosa: 'Rosa', davi: 'Davi', iara: 'Iara' };
const ctx = {
	t: (key, vars) => (vars ? `${key}:${JSON.stringify(vars)}` : key),
	hasKey: () => false,
	agentName: (id) => names[id] ?? id,
	tick: 24
};

const state = {
	people: [
		{ agent: 'benedita', age: 80, born_tick: null, died_tick: 16 },
		{ agent: 'iara', age: 3, born_tick: 10, died_tick: null },
		{ agent: 'rosa', age: 40, born_tick: null, died_tick: null }
	],
	partners: [{ a: 'davi', b: 'rosa', since: 0 }],
	kin: [{ parent: 'benedita', child: 'rosa' }],
	households: [
		{ id: 'casa_rosa', members: ['davi', 'iara', 'rosa'], paid: 84, shortfall: 0 },
		{ id: 'quarto_tomas', members: ['tomas'], paid: 14, shortfall: 34 },
		{ id: 'casa_benedita', members: [], paid: 18, shortfall: 0 }
	],
	births: 1,
	deaths: 1,
	estates: [
		{
			agent: 'benedita',
			tick: 16,
			estate: 354,
			debts: [{ loan_id: 'loan_mare', lender: 'noemi', paid: 120, status: 'settled' }],
			forgiven: [],
			heirs: [{ agent: 'rosa', amount: 234 }],
			properties: [{ property_id: 'casa_mare', to: 'rosa' }],
			vacated: [],
			unclaimed: 0
		}
	]
};

test('family presenter shows people, couples, households and estates', () => {
	const sections = family.sections(state, ctx);
	assert.deepEqual(
		sections.map((section) => section.id),
		['summary', 'people', 'couples', 'households', 'estates']
	);
	assert.deepEqual(
		sections[0].rows.map((row) => row.value),
		['1', '1', '1']
	);
	const [benedita, iara] = sections[1].rows;
	assert.equal(benedita.tone, 'muted');
	assert.match(benedita.detail, /subsystemFamilyDied:\{"tick":16\}/);
	assert.equal(iara.tone, 'ok');
	assert.equal(sections[2].rows[0].label, 'Davi & Rosa');
	const homes = sections[3].rows;
	assert.equal(homes[0].value, 'Davi, Iara, Rosa');
	assert.equal(homes[1].tone, 'warn');
	assert.equal(homes[2].value, 'subsystemFamilyEmptyHome');
	const estate = sections[4].rows[0];
	assert.equal(estate.value, '354');
	assert.match(estate.detail, /Rosa 234/);
	assert.match(estate.detail, /subsystemFamilyPropertyTo/);
	assert.match(estate.detail, /subsystemFamilyDebtSettled/);
});

test('family presenter event lines', () => {
	assert.equal(
		family.eventLine({ kind: 'family.partner', a: 'benedita', b: 'tomas' }, ctx),
		'subsystemFamilyPartnerEvent:{"a":"Benedita","b":"Tomás"}'
	);
	assert.equal(
		family.eventLine({ kind: 'family.birth', child: 'iara', parents: ['davi', 'rosa'] }, ctx),
		'subsystemFamilyBirthEvent:{"child":"Iara","parents":"Davi, Rosa"}'
	);
	assert.equal(
		family.eventLine({ kind: 'family.death', agent: 'benedita', age: 80 }, ctx),
		'subsystemFamilyNaturalDeath:{"agent":"Benedita","age":80}'
	);
	assert.equal(
		family.eventLine({ kind: 'family.death', agent: 'benedita' }, ctx),
		'subsystemFamilyDeathEvent:{"agent":"Benedita"}'
	);
	assert.match(
		family.eventLine({ kind: 'family.estate', ...state.estates[0] }, ctx),
		/subsystemFamilyEstateEvent/
	);
	assert.match(
		family.eventLine(
			{ kind: 'family.shortfall', household: 'quarto_tomas', shortfall: 2, cost: 8 },
			ctx
		),
		/quarto_tomas/
	);
	assert.equal(family.eventLine({ kind: 'family.unknown' }, ctx), null);
});
