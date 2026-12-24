import { humanize, isRecord, num, str } from '../model.ts';
import type { MessageKey } from '#lib/i18n';
import type { JsonRecord, PanelSection, PresenterContext, SubsystemPresenter } from '../model.ts';

const OUTCOMES: Record<string, MessageKey> = {
	renewed: 'subsystemCultureOutcomeRenewed',
	welcomed: 'subsystemCultureOutcomeWelcomed',
	adopted: 'subsystemCultureOutcomeAdopted',
	converted: 'subsystemCultureOutcomeConverted',
	uneasy: 'subsystemCultureOutcomeUneasy'
};

function records(value: unknown): JsonRecord[] {
	return Array.isArray(value) ? value.filter(isRecord) : [];
}

/** Invented faith and tradition IDs get optional localized names. */
function label(kind: 'faith' | 'tradition', id: string, ctx: PresenterContext): string {
	const key = `subsystem_culture_${kind}_${id}`;
	return ctx.hasKey(key) ? ctx.t(key) : humanize(id);
}

function meter(value: unknown): number {
	return Math.max(0, Math.min(1, num(value) / 1000));
}

const culture: SubsystemPresenter = {
	name: 'culture',
	titleKey: 'subsystemCultureTitle',
	descriptionKey: 'subsystemCultureDescription',
	sections(state, ctx) {
		const residents = records(state.residents);
		const adoptions = records(state.adoptions);
		const sections: PanelSection[] = [
			{
				id: 'summary',
				title: ctx.t('subsystemSummary'),
				rows: [
					{
						id: 'gatherings',
						label: ctx.t('subsystemCultureGatherings'),
						value: String(num(state.gatherings))
					},
					{
						id: 'adoptions',
						label: ctx.t('subsystemCultureAdoptions'),
						value: String(adoptions.length)
					}
				]
			}
		];
		const faiths = [
			...new Set(
				residents
					.map((item) => item.faith)
					.filter((faith): faith is string => typeof faith === 'string')
			)
		].sort();
		for (const faith of faiths) {
			sections.push({
				id: `faith-${faith}`,
				title: ctx.t('subsystemCultureFaith', { faith: label('faith', faith, ctx) }),
				rows: residents
					.filter((item) => item.faith === faith)
					.sort((a, b) => num(b.devotion) - num(a.devotion))
					.map((item) => ({
						id: `${faith}-${str(item.agent)}`,
						label: ctx.agentName(str(item.agent)),
						value: `${num(item.devotion)}/1000`,
						meter: meter(item.devotion),
						detail: ctx.t('subsystemCultureDevotion')
					}))
			});
		}
		const seekers = residents.filter((item) => typeof item.faith !== 'string');
		if (seekers.length > 0) {
			sections.push({
				id: 'no-faith',
				title: ctx.t('subsystemCultureNoFaith'),
				rows: seekers.map((item) => ({
					id: `none-${str(item.agent)}`,
					label: ctx.agentName(str(item.agent)),
					detail:
						records(item.exposure)
							.map((entry) =>
								ctx.t('subsystemCultureExposure', {
									faith: label('faith', str(entry.faith), ctx),
									value: num(entry.value)
								})
							)
							.join(' · ') || undefined,
					tone: 'muted' as const
				}))
			});
		}
		sections.push({
			id: 'tolerance',
			title: ctx.t('subsystemCultureTolerance'),
			rows: residents.map((item) => ({
				id: `tolerance-${str(item.agent)}`,
				label: ctx.agentName(str(item.agent)),
				value: `${num(item.tolerance)}/1000`,
				meter: meter(item.tolerance)
			}))
		});
		return sections;
	},
	eventLine(event, ctx) {
		switch (event.kind) {
			case 'culture.gathering':
				return ctx.t('subsystemCultureGatheringEvent', {
					host: ctx.agentName(str(event.host)),
					tradition: label('tradition', str(event.tradition), ctx)
				});
			case 'culture.attendance': {
				if (event.cancelled === true) return ctx.t('subsystemCultureCancelled');
				const parts = records(event.outcomes).map((item) => {
					const key = OUTCOMES[str(item.outcome)];
					return `${ctx.agentName(str(item.agent))}: ${key ? ctx.t(key) : str(item.outcome)}`;
				});
				return ctx.t('subsystemCultureAttendanceEvent', {
					faith: label('faith', str(event.faith), ctx),
					outcomes: parts.join(' · ') || '—'
				});
			}
			case 'culture.faded':
				return ctx.t('subsystemCultureFadedEvent', {
					changes: records(event.changes)
						.map(
							(item) => `${ctx.agentName(str(item.agent))} ${num(item.before)}→${num(item.after)}`
						)
						.join(' · ')
				});
			default:
				return null;
		}
	}
};

export default culture;
