import { isRecord, num, str } from '../model.ts';
import type {
	JsonRecord,
	PanelRow,
	PanelSection,
	PresenterContext,
	SubsystemPresenter
} from '../model.ts';

function records(value: unknown): JsonRecord[] {
	return Array.isArray(value) ? value.filter(isRecord) : [];
}

function ruleLabel(rule: string, ctx: PresenterContext): string {
	if (rule === 'tax_rate') return ctx.t('subsystemCivicsRuleTax');
	if (rule === 'fine') return ctx.t('subsystemCivicsRuleFine');
	return rule;
}

/** Tax rates are stored in permille; fines in currency units. */
function ruleValue(rule: string, value: unknown): string {
	return rule === 'tax_rate' ? `${num(value) / 10}%` : String(num(value));
}

function platform(item: JsonRecord, ctx: PresenterContext): string {
	const rule = str(item.rule);
	return rule
		? ctx.t('subsystemCivicsPlatform', {
				rule: ruleLabel(rule, ctx),
				value: ruleValue(rule, item.value)
			})
		: ctx.t('subsystemCivicsNoPlatform');
}

function names(value: unknown, ctx: PresenterContext): string {
	return Array.isArray(value)
		? value
				.filter((item): item is string => typeof item === 'string')
				.map((item) => ctx.agentName(item))
				.join(', ')
		: '';
}

const civics: SubsystemPresenter = {
	name: 'civics',
	titleKey: 'subsystemCivicsTitle',
	descriptionKey: 'subsystemCivicsDescription',
	sections(state, ctx) {
		const rules = isRecord(state.rules) ? state.rules : {};
		const holder = typeof state.holder === 'string' ? ctx.agentName(state.holder) : null;
		const sections: PanelSection[] = [
			{
				id: 'summary',
				title: ctx.t('subsystemSummary'),
				rows: [
					{
						id: 'holder',
						label: ctx.t('subsystemCivicsHolder'),
						value: holder ?? ctx.t('subsystemCivicsNoHolder'),
						tone: holder ? 'ok' : 'muted'
					},
					{
						id: 'tax',
						label: ctx.t('subsystemCivicsRuleTax'),
						value: ruleValue('tax_rate', rules.tax_rate)
					},
					{
						id: 'fine',
						label: ctx.t('subsystemCivicsRuleFine'),
						value: ruleValue('fine', rules.fine)
					},
					{
						id: 'offenses',
						label: ctx.t('subsystemCivicsOffenses'),
						value: String(num(state.offenses))
					},
					{
						id: 'levies',
						label: ctx.t('subsystemCivicsLevies'),
						value: String(num(state.levies))
					}
				]
			}
		];
		const candidates = records(state.candidates);
		if (candidates.length > 0) {
			sections.push({
				id: 'candidates',
				title: ctx.t('subsystemCivicsCandidates'),
				rows: candidates.map((item) => ({
					id: `candidate-${str(item.agent)}`,
					label: ctx.agentName(str(item.agent)),
					detail: platform(item, ctx)
				}))
			});
		}
		const elections = records(state.elections);
		const last = elections.at(-1);
		if (last) {
			const tally = records(last.tally);
			const total = tally.reduce((sum, item) => sum + num(item.votes), 0) + num(last.abstained);
			const rows: PanelRow[] = tally
				.slice()
				.sort((a, b) => num(b.votes) - num(a.votes))
				.map((item) => ({
					id: `votes-${str(item.candidate)}`,
					label: ctx.agentName(str(item.candidate)),
					value: ctx.t('subsystemCivicsVotes', { count: num(item.votes) }),
					meter: total > 0 ? num(item.votes) / total : 0,
					tone: item.candidate === last.winner ? 'ok' : undefined,
					detail: item.candidate === last.winner ? ctx.t('subsystemCivicsWinner') : undefined
				}));
			if (num(last.abstained) > 0) {
				rows.push({
					id: 'abstained',
					label: ctx.t('subsystemCivicsAbstained'),
					value: String(num(last.abstained)),
					tone: 'muted'
				});
			}
			if (last.tie_break === true) {
				rows.push({
					id: 'tie',
					label: ctx.t('subsystemCivicsTieBreak'),
					tone: 'warn'
				});
			}
			sections.push({
				id: 'election',
				title: ctx.t('subsystemCivicsElection', { tick: num(last.tick) }),
				rows
			});
		}
		const laws = records(state.laws);
		if (laws.length > 0) {
			sections.push({
				id: 'laws',
				title: ctx.t('subsystemCivicsLaws'),
				rows: laws.map((item, index) => {
					const rule = str(item.rule);
					return {
						id: `law-${index}`,
						label: `${ruleLabel(rule, ctx)} ${ruleValue(rule, item.previous)} → ${ruleValue(rule, item.value)}`,
						detail: ctx.t(
							item.passed === true ? 'subsystemCivicsLawPassed' : 'subsystemCivicsLawFailed',
							{ agent: ctx.agentName(str(item.proposer)), tick: num(item.tick) }
						),
						tone: item.passed === true ? 'ok' : 'muted'
					};
				})
			});
		}
		return sections;
	},
	eventLine(event, ctx) {
		const rule = str(event.rule);
		switch (event.kind) {
			case 'civics.candidacy':
				return ctx.t('subsystemCivicsCandidacyEvent', {
					agent: ctx.agentName(str(event.agent)),
					platform: platform(event, ctx)
				});
			case 'civics.campaign':
				return ctx.t('subsystemCivicsCampaignEvent', {
					agent: ctx.agentName(str(event.candidate)),
					audience: names(event.audience, ctx)
				});
			case 'civics.reach':
				return ctx.t('subsystemCivicsReachEvent', {
					agent: ctx.agentName(str(event.candidate)),
					gains:
						records(event.gains)
							.map(
								(gain) => `${ctx.agentName(str(gain.agent))} ${num(gain.before)}→${num(gain.after)}`
							)
							.join(' · ') || '—'
				});
			case 'civics.election':
				return ctx.t('subsystemCivicsElectionEvent');
			case 'civics.result': {
				const tally = records(event.tally)
					.map((item) => `${ctx.agentName(str(item.candidate))} ${num(item.votes)}`)
					.join(' · ');
				return typeof event.winner === 'string'
					? ctx.t('subsystemCivicsResultEvent', {
							agent: ctx.agentName(event.winner),
							tally
						})
					: ctx.t('subsystemCivicsNoWinner');
			}
			case 'civics.law':
				return ctx.t('subsystemCivicsLawEvent', {
					agent: ctx.agentName(str(event.proposer)),
					rule: ruleLabel(rule, ctx),
					value: ruleValue(rule, event.value)
				});
			case 'civics.law_result':
				return ctx.t(
					event.passed === true ? 'subsystemCivicsLawPassed' : 'subsystemCivicsLawFailed',
					{ agent: ctx.agentName(str(event.proposer)), tick: ctx.tick }
				);
			case 'civics.offense':
				return ctx.t('subsystemCivicsOffenseEvent', { agent: ctx.agentName(str(event.agent)) });
			case 'civics.tax':
				return ctx.t('subsystemCivicsTaxEvent', {
					rate: ruleValue('tax_rate', event.rate),
					total: records(event.levied).reduce((sum, item) => sum + num(item.amount), 0)
				});
			case 'civics.transfer':
				return ctx.t('subsystemCivicsTransferEvent', {
					from: ctx.agentName(str(event.from)),
					to: ctx.agentName(str(event.to)),
					amount: num(event.amount),
					requested: num(event.requested)
				});
			default:
				return null;
		}
	}
};

export default civics;
