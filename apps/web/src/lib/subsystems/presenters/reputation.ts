import { isRecord, num, str } from '../model.ts';
import type { MessageKey } from '#lib/i18n';
import type { JsonRecord, PanelSection, PresenterContext, SubsystemPresenter } from '../model.ts';

const OUTCOMES: Record<string, MessageKey> = {
	adopted: 'subsystemReputationOutcomeAdopted',
	reinforced: 'subsystemReputationOutcomeReinforced',
	replaced: 'subsystemReputationOutcomeReplaced',
	corrected: 'subsystemReputationOutcomeCorrected',
	doubted: 'subsystemReputationOutcomeDoubted',
	dismissed: 'subsystemReputationOutcomeDismissed',
	confirmed: 'subsystemReputationOutcomeConfirmed',
	denied: 'subsystemReputationOutcomeDenied'
};

function records(value: unknown): JsonRecord[] {
	return Array.isArray(value) ? value.filter(isRecord) : [];
}

function outcome(value: unknown, ctx: PresenterContext): string {
	const key = OUTCOMES[str(value)];
	return key ? ctx.t(key) : str(value);
}

function claim(item: JsonRecord, ctx: PresenterContext): string {
	return `${ctx.agentName(str(item.subject))} · ${str(item.predicate)}: ${str(item.value)}`;
}

function scoreRows(items: JsonRecord[], prefix: string, ctx: PresenterContext) {
	return items.map((item) => ({
		id: `${prefix}-${str(item.agent)}`,
		label: ctx.agentName(str(item.agent)),
		value: `${num(item.value)}/1000`,
		meter: Math.max(0, Math.min(1, num(item.value) / 1000)),
		tone: num(item.value) < 500 ? ('warn' as const) : undefined
	}));
}

const reputation: SubsystemPresenter = {
	name: 'reputation',
	titleKey: 'subsystemReputationTitle',
	descriptionKey: 'subsystemReputationDescription',
	sections(state, ctx) {
		const sections: PanelSection[] = [
			{
				id: 'summary',
				title: ctx.t('subsystemSummary'),
				rows: [
					{ id: 'lies', label: ctx.t('subsystemReputationLies'), value: String(num(state.lies)) },
					{
						id: 'corrections',
						label: ctx.t('subsystemReputationCorrections'),
						value: String(num(state.corrections))
					},
					{
						id: 'dismissals',
						label: ctx.t('subsystemReputationDismissals'),
						value: String(num(state.dismissals))
					}
				]
			},
			{
				id: 'standing',
				title: ctx.t('subsystemReputationStanding'),
				rows: scoreRows(records(state.standing), 'standing', ctx)
			},
			{
				id: 'credibility',
				title: ctx.t('subsystemReputationCredibility'),
				rows: scoreRows(records(state.credibility), 'credibility', ctx)
			}
		];
		const beliefs = records(state.beliefs);
		if (beliefs.length > 0) {
			sections.push({
				id: 'beliefs',
				title: ctx.t('subsystemReputationBeliefs'),
				rows: beliefs.map((item, index) => ({
					id: `belief-${index}`,
					label: `${ctx.agentName(str(item.agent))} → ${claim(item, ctx)}`,
					value: `${num(item.confidence)}/1000`,
					meter: Math.max(0, Math.min(1, num(item.confidence) / 1000)),
					detail:
						item.source === 'direct'
							? ctx.t('subsystemReputationDirect')
							: ctx.t('subsystemReputationHearsay', {
									from: ctx.agentName(str(item.heard_from)),
									hops: num(item.hops)
								}),
					tone: item.source === 'direct' ? ('ok' as const) : undefined
				}))
			});
		}
		return sections;
	},
	eventLine(event, ctx) {
		switch (event.kind) {
			case 'reputation.witness':
				return ctx.t('subsystemReputationWitnessEvent', {
					names: Array.isArray(event.witnesses)
						? event.witnesses.map((item) => ctx.agentName(str(item))).join(', ')
						: '',
					claim: claim(event, ctx)
				});
			case 'reputation.witnessed':
				return null;
			case 'reputation.tell':
				return ctx.t('subsystemReputationTellEvent', {
					speaker: ctx.agentName(str(event.speaker)),
					claim: claim(event, ctx)
				});
			case 'reputation.heard': {
				const parts = records(event.outcomes).map(
					(item) => `${ctx.agentName(str(item.agent))}: ${outcome(item.outcome, ctx)}`
				);
				const line = ctx.t('subsystemReputationHeardEvent', {
					speaker: ctx.agentName(str(event.speaker)),
					outcomes: parts.join(' · ') || '—'
				});
				return event.lie === true ? `${line} (${ctx.t('subsystemReputationLie')})` : line;
			}
			case 'reputation.gossip': {
				const line = ctx.t('subsystemReputationGossipEvent', {
					speaker: ctx.agentName(str(event.speaker)),
					listener: ctx.agentName(str(event.listener)),
					claim: claim(event, ctx),
					outcome: outcome(event.outcome, ctx)
				});
				return event.distorted === true
					? `${line} (${ctx.t('subsystemReputationDistorted')})`
					: line;
			}
			default:
				return null;
		}
	}
};

export default reputation;
