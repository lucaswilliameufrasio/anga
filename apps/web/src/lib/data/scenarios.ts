import type { MessageKey } from '#lib/i18n';

export interface ScenarioAgentSpec {
	id: string;
	name: string;
	roleKey: MessageKey;
	avatar: string;
}

export interface ScenarioSpec {
	id: string;
	nameKey: MessageKey;
	spatial: boolean;
	seed: number;
	lastTick: number;
	branches: string[];
	defaultBranch: string;
	responderAgentId: string;
	agents: ScenarioAgentSpec[];
	/** Society subsystems declared by the scenario file (Phase 16). */
	subsystems?: string[];
}

export const SCENARIOS: Record<string, ScenarioSpec> = {
	'forgotten-debt': {
		id: 'forgotten-debt',
		nameKey: 'scenarioForgottenDebt',
		spatial: true,
		seed: 42,
		lastTick: 10,
		branches: ['receipt', 'rumor'],
		defaultBranch: 'receipt',
		responderAgentId: 'carlos',
		agents: [
			{ id: 'carlos', name: 'Carlos', roleKey: 'roleCarlos', avatar: '/avatars/carlos.png' },
			{ id: 'joao', name: 'João', roleKey: 'roleJoao', avatar: '/avatars/joao.png' },
			{ id: 'maria', name: 'Maria', roleKey: 'roleMaria', avatar: '/avatars/maria.png' }
		]
	},
	'escrow-relay': {
		id: 'escrow-relay',
		nameKey: 'scenarioEscrowRelay',
		spatial: false,
		seed: 11,
		lastTick: 8,
		branches: ['settled', 'delayed'],
		defaultBranch: 'settled',
		responderAgentId: 'ada',
		agents: [
			{ id: 'ada', name: 'Ada', roleKey: 'roleAda', avatar: '/avatars/ada.svg' },
			{ id: 'bruno', name: 'Bruno', roleKey: 'roleBruno', avatar: '/avatars/bruno.svg' },
			{ id: 'cora', name: 'Cora', roleKey: 'roleCora', avatar: '/avatars/cora.svg' }
		]
	},
	'harbor-works': {
		id: 'harbor-works',
		nameKey: 'scenarioHarborWorks',
		spatial: false,
		seed: 77,
		lastTick: 8,
		branches: ['steady', 'layoff'],
		defaultBranch: 'steady',
		responderAgentId: 'ines',
		agents: [
			{ id: 'ines', name: 'Inês', roleKey: 'roleInes', avatar: '/avatars/ines.svg' },
			{ id: 'tomas', name: 'Tomás', roleKey: 'roleTomas', avatar: '/avatars/tomas.svg' },
			{ id: 'lia', name: 'Lia', roleKey: 'roleLia', avatar: '/avatars/lia.svg' }
		]
	},
	'quay-days': {
		id: 'quay-days',
		nameKey: 'scenarioQuayDays',
		spatial: false,
		seed: 11,
		lastTick: 30,
		branches: ['ordinary', 'festival'],
		defaultBranch: 'ordinary',
		responderAgentId: 'davi',
		agents: [
			{ id: 'rosa', name: 'Rosa', roleKey: 'roleRosa', avatar: '/avatars/rosa.svg' },
			{ id: 'davi', name: 'Davi', roleKey: 'roleDavi', avatar: '/avatars/davi.svg' },
			{ id: 'noemi', name: 'Noemi', roleKey: 'roleNoemi', avatar: '/avatars/noemi.svg' }
		]
	},
	footbridge: {
		id: 'footbridge',
		nameKey: 'scenarioFootbridge',
		spatial: false,
		seed: 23,
		lastTick: 24,
		branches: ['open', 'closed'],
		defaultBranch: 'open',
		responderAgentId: 'caua',
		agents: [
			{ id: 'caua', name: 'Cauã', roleKey: 'roleCauaBuilder', avatar: '/avatars/caua.svg' },
			{ id: 'bia', name: 'Bia', roleKey: 'roleBiaCook', avatar: '/avatars/bia.svg' }
		]
	},
	'evening-school': {
		id: 'evening-school',
		nameKey: 'scenarioEveningSchool',
		spatial: false,
		seed: 16,
		lastTick: 24,
		branches: ['weekly', 'lapsed'],
		defaultBranch: 'weekly',
		responderAgentId: 'noemi',
		subsystems: ['education', 'residency'],
		agents: [
			{ id: 'noemi', name: 'Noemi', roleKey: 'roleNoemiTeacher', avatar: '/avatars/noemi.svg' },
			{ id: 'rosa', name: 'Rosa', roleKey: 'roleRosaLearner', avatar: '/avatars/rosa.svg' },
			{ id: 'davi', name: 'Davi', roleKey: 'roleDaviLearner', avatar: '/avatars/davi.svg' },
			{ id: 'lia', name: 'Lia', roleKey: 'roleLiaNewcomer', avatar: '/avatars/lia.svg' }
		]
	},
	'tide-house': {
		id: 'tide-house',
		nameKey: 'scenarioTideHouse',
		spatial: false,
		seed: 13,
		lastTick: 24,
		branches: ['wedding', 'single'],
		defaultBranch: 'wedding',
		responderAgentId: 'rosa',
		subsystems: ['family'],
		agents: [
			{
				id: 'benedita',
				name: 'Benedita',
				roleKey: 'roleBeneditaElder',
				avatar: '/avatars/benedita.svg'
			},
			{ id: 'tomas', name: 'Tomás', roleKey: 'roleTomasCompanion', avatar: '/avatars/tomas.svg' },
			{ id: 'rosa', name: 'Rosa', roleKey: 'roleRosaDaughter', avatar: '/avatars/rosa.svg' },
			{ id: 'davi', name: 'Davi', roleKey: 'roleDaviNetMender', avatar: '/avatars/davi.svg' },
			{ id: 'iara', name: 'Iara', roleKey: 'roleIaraNewborn', avatar: '/avatars/iara.svg' },
			{ id: 'noemi', name: 'Noemi', roleKey: 'roleNoemiGrocer', avatar: '/avatars/noemi.svg' }
		]
	},
	'harbor-vote': {
		id: 'harbor-vote',
		nameKey: 'scenarioHarborVote',
		spatial: false,
		seed: 21,
		lastTick: 20,
		branches: ['pier-rally', 'market-talk'],
		defaultBranch: 'pier-rally',
		responderAgentId: 'ines',
		subsystems: ['civics'],
		agents: [
			{ id: 'ines', name: 'Inês', roleKey: 'roleInesClerk', avatar: '/avatars/ines.svg' },
			{ id: 'tomas', name: 'Tomás', roleKey: 'roleTomasCandidate', avatar: '/avatars/tomas.svg' },
			{ id: 'lia', name: 'Lia', roleKey: 'roleLiaCandidate', avatar: '/avatars/lia.svg' },
			{ id: 'ada', name: 'Ada', roleKey: 'roleAdaTrader', avatar: '/avatars/ada.svg' },
			{ id: 'bruno', name: 'Bruno', roleKey: 'roleBrunoDeckhand', avatar: '/avatars/bruno.svg' },
			{ id: 'cora', name: 'Cora', roleKey: 'roleCoraPilot', avatar: '/avatars/cora.svg' }
		]
	},
	'net-rumor': {
		id: 'net-rumor',
		nameKey: 'scenarioNetRumor',
		spatial: false,
		seed: 33,
		lastTick: 16,
		branches: ['corrected', 'unchecked'],
		defaultBranch: 'corrected',
		responderAgentId: 'noemi',
		subsystems: ['reputation'],
		agents: [
			{ id: 'bruno', name: 'Bruno', roleKey: 'roleBrunoMender', avatar: '/avatars/bruno.svg' },
			{ id: 'noemi', name: 'Noemi', roleKey: 'roleNoemiWitness', avatar: '/avatars/noemi.svg' },
			{ id: 'cora', name: 'Cora', roleKey: 'roleCoraGossip', avatar: '/avatars/cora.svg' },
			{ id: 'rosa', name: 'Rosa', roleKey: 'roleRosaOwner', avatar: '/avatars/rosa.svg' },
			{ id: 'davi', name: 'Davi', roleKey: 'roleDaviCook', avatar: '/avatars/davi.svg' },
			{ id: 'ada', name: 'Ada', roleKey: 'roleAdaBuyer', avatar: '/avatars/ada.svg' }
		]
	},
	'lantern-tide': {
		id: 'lantern-tide',
		nameKey: 'scenarioLanternTide',
		spatial: false,
		seed: 44,
		lastTick: 20,
		branches: ['open-walks', 'kept-apart'],
		defaultBranch: 'open-walks',
		responderAgentId: 'davi',
		subsystems: ['culture'],
		agents: [
			{ id: 'rosa', name: 'Rosa', roleKey: 'roleRosaElder', avatar: '/avatars/rosa.svg' },
			{ id: 'davi', name: 'Davi', roleKey: 'roleDaviGuide', avatar: '/avatars/davi.svg' },
			{ id: 'noemi', name: 'Noemi', roleKey: 'roleNoemiSeeker', avatar: '/avatars/noemi.svg' },
			{ id: 'tomas', name: 'Tomás', roleKey: 'roleTomasWary', avatar: '/avatars/tomas.svg' },
			{ id: 'ines', name: 'Inês', roleKey: 'roleInesWalker', avatar: '/avatars/ines.svg' },
			{ id: 'lia', name: 'Lia', roleKey: 'roleLiaShy', avatar: '/avatars/lia.svg' }
		]
	},
	'harbor-fever': {
		id: 'harbor-fever',
		nameKey: 'scenarioHarborFever',
		spatial: false,
		seed: 23,
		lastTick: 24,
		branches: ['rest', 'work'],
		defaultBranch: 'rest',
		responderAgentId: 'ines',
		subsystems: ['health'],
		agents: [
			{ id: 'tomas', name: 'Tomás', roleKey: 'roleTomasSailor', avatar: '/avatars/tomas.svg' },
			{ id: 'bia', name: 'Bia', roleKey: 'roleBiaNets', avatar: '/avatars/bia.svg' },
			{ id: 'caua', name: 'Cauã', roleKey: 'roleCauaBoat', avatar: '/avatars/caua.svg' },
			{ id: 'lara', name: 'Lara', roleKey: 'roleLaraDeckhand', avatar: '/avatars/lara.svg' },
			{ id: 'ines', name: 'Inês', roleKey: 'roleInesHealer', avatar: '/avatars/ines.svg' }
		]
	},
	'storm-season': {
		id: 'storm-season',
		nameKey: 'scenarioStormSeason',
		spatial: false,
		seed: 173,
		lastTick: 24,
		branches: ['alone', 'neighbours'],
		defaultBranch: 'alone',
		responderAgentId: 'vito',
		subsystems: ['disasters'],
		agents: [
			{ id: 'rui', name: 'Rui', roleKey: 'roleRuiFisher', avatar: '/avatars/rui.svg' },
			{ id: 'ceci', name: 'Ceci', roleKey: 'roleCeciDeckhand', avatar: '/avatars/ceci.svg' },
			{ id: 'naza', name: 'Naza', roleKey: 'roleNazaShop', avatar: '/avatars/naza.svg' },
			{
				id: 'joao',
				name: 'João',
				roleKey: 'roleJoaoCarpenter',
				avatar: '/avatars/joao-carpenter.svg'
			},
			{ id: 'vito', name: 'Vito', roleKey: 'roleVitoLookout', avatar: '/avatars/vito.svg' }
		]
	},
	'town-year': {
		id: 'town-year',
		nameKey: 'scenarioTownYear',
		spatial: false,
		seed: 19,
		lastTick: 24,
		branches: ['neighbours', 'strangers'],
		defaultBranch: 'neighbours',
		responderAgentId: 'noemi',
		subsystems: [
			'civics',
			'culture',
			'disasters',
			'education',
			'family',
			'health',
			'reputation',
			'residency'
		],
		agents: [
			{
				id: 'benedita',
				name: 'Benedita',
				roleKey: 'roleBeneditaElder',
				avatar: '/avatars/benedita.svg'
			},
			{ id: 'rosa', name: 'Rosa', roleKey: 'roleRosaDaughter', avatar: '/avatars/rosa.svg' },
			{ id: 'davi', name: 'Davi', roleKey: 'roleDaviNetMender', avatar: '/avatars/davi.svg' },
			{ id: 'iara', name: 'Iara', roleKey: 'roleIaraNewborn', avatar: '/avatars/iara.svg' },
			{ id: 'noemi', name: 'Noemi', roleKey: 'roleNoemiTownTeacher', avatar: '/avatars/noemi.svg' },
			{ id: 'ines', name: 'Inês', roleKey: 'roleInesTownClerk', avatar: '/avatars/ines.svg' },
			{
				id: 'tomas',
				name: 'Tomás',
				roleKey: 'roleTomasTownCandidate',
				avatar: '/avatars/tomas.svg'
			},
			{
				id: 'joao',
				name: 'João',
				roleKey: 'roleJoaoCarpenter',
				avatar: '/avatars/joao-carpenter.svg'
			},
			{ id: 'lia', name: 'Lia', roleKey: 'roleLiaTownNewcomer', avatar: '/avatars/lia.svg' }
		]
	}
};

export const SCENARIO_IDS = Object.keys(SCENARIOS);
export const DEFAULT_SCENARIO_ID = 'forgotten-debt';

export function scenarioSpec(id: string | null | undefined): ScenarioSpec {
	return SCENARIOS[id ?? ''] ?? SCENARIOS[DEFAULT_SCENARIO_ID];
}

export function isScenarioId(value: string | null | undefined): value is string {
	return typeof value === 'string' && value in SCENARIOS;
}

export interface AgentDisplay {
	id: string;
	name: string;
	roleKey: MessageKey | null;
	role: string | null;
	avatar: string;
}

export function scenarioAgents(
	scenarioId: string | null | undefined,
	agentIds: string[] = []
): AgentDisplay[] {
	const spec = scenarioSpec(scenarioId);
	const agents: AgentDisplay[] = spec.agents.map((agent) => ({
		id: agent.id,
		name: agent.name,
		roleKey: agent.roleKey,
		role: null,
		avatar: agent.avatar
	}));
	for (const id of agentIds) {
		if (agents.some((agent) => agent.id === id)) continue;
		agents.push({
			id,
			name: id.charAt(0).toUpperCase() + id.slice(1),
			roleKey: null,
			role: null,
			avatar: '/avatars/generic.svg'
		});
	}
	return agents;
}
