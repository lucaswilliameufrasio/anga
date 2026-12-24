import { num, str } from '../model.ts';
import type { MessageKey } from '#lib/i18n';
import type { JsonRecord, PanelRow, SubsystemPresenter } from '../model.ts';

function records(value: unknown): JsonRecord[] {
	return Array.isArray(value)
		? value.filter((item): item is JsonRecord => typeof item === 'object' && item !== null)
		: [];
}

const STATUS: Record<string, MessageKey> = {
	exposed: 'subsystemHealthStatusExposed',
	sick: 'subsystemHealthStatusSick',
	recovered: 'subsystemHealthStatusRecovered'
};

const ORDER: Record<string, number> = { sick: 0, exposed: 1, recovered: 2 };

const health: SubsystemPresenter = {
	name: 'health',
	titleKey: 'subsystemHealthTitle',
	descriptionKey: 'subsystemHealthDescription',
	sections(state, ctx) {
		const cases = records(state.cases).sort(
			(a, b) =>
				(ORDER[str(a.status)] ?? 3) - (ORDER[str(b.status)] ?? 3) ||
				str(a.agent).localeCompare(str(b.agent))
		);
		const rows: PanelRow[] = cases.map((item) => {
			const status = str(item.status);
			const severity = num(item.severity);
			const immune = status === 'recovered' && severity === 0;
			const details: string[] = [];
			if (!immune) {
				details.push(
					ctx.t('subsystemHealthCaseDetail', {
						severity,
						progress: Math.min(num(item.progress), num(item.needed)),
						needed: num(item.needed)
					})
				);
			}
			if (typeof item.source === 'string' && typeof item.place === 'string') {
				details.push(
					ctx.t('subsystemHealthSource', {
						source: ctx.agentName(item.source),
						place: item.place
					})
				);
			}
			if (num(item.resting_until) >= ctx.tick && status !== 'recovered') {
				details.push(ctx.t('subsystemHealthResting', { tick: num(item.resting_until) }));
			}
			if (num(item.cared) > 0) {
				details.push(ctx.t('subsystemHealthCared', { count: num(item.cared) }));
			}
			if (num(item.missed_work) > 0) {
				details.push(ctx.t('subsystemHealthMissedWork', { count: num(item.missed_work) }));
			}
			const needed = num(item.needed);
			return {
				id: `case-${str(item.agent)}`,
				label: ctx.agentName(str(item.agent)),
				value: immune
					? ctx.t('subsystemHealthStatusImmune')
					: ctx.t(STATUS[status] ?? 'subsystemHealthStatusSick'),
				detail: details.join(' · ') || undefined,
				meter:
					status === 'sick' && needed > 0
						? Math.max(0, Math.min(1, num(item.progress) / needed))
						: null,
				tone: status === 'sick' ? 'warn' : status === 'exposed' ? 'muted' : 'ok'
			};
		});
		return [
			{
				id: 'summary',
				title: ctx.t('subsystemSummary'),
				rows: [
					{
						id: 'infections',
						label: ctx.t('subsystemHealthInfections'),
						value: String(num(state.infections))
					},
					{
						id: 'recoveries',
						label: ctx.t('subsystemHealthRecoveries'),
						value: String(num(state.recoveries))
					}
				]
			},
			{ id: 'cases', title: ctx.t('subsystemHealthCases'), rows }
		];
	},
	eventLine(event, ctx) {
		const agent = ctx.agentName(str(event.agent));
		switch (event.kind) {
			case 'health.infect':
				return ctx.t('subsystemHealthInfectEvent', { agent });
			case 'health.rest':
				return ctx.t('subsystemHealthRestEvent', { agent, until: num(event.until) });
			case 'health.care':
				return ctx.t('subsystemHealthCareEvent', {
					caregiver: ctx.agentName(str(event.caregiver)),
					patient: ctx.agentName(str(event.patient))
				});
			case 'health.cared': {
				const line = ctx.t('subsystemHealthCaredEvent', {
					caregiver: ctx.agentName(str(event.caregiver)),
					patient: ctx.agentName(str(event.patient)),
					progress: Math.min(num(event.progress), num(event.needed)),
					needed: num(event.needed)
				});
				return event.caregiver_exposed === true
					? `${line} · ${ctx.t('subsystemHealthCaregiverExposed')}`
					: line;
			}
			case 'health.ill':
				return ctx.t('subsystemHealthIllEvent', { agent, severity: num(event.severity) });
			case 'health.recovered':
				return ctx.t('subsystemHealthRecoveredEvent', { agent });
			case 'health.exposed':
				return ctx.t('subsystemHealthExposedEvent', {
					list: records(event.exposures)
						.map((item) => `${ctx.agentName(str(item.source))} → ${ctx.agentName(str(item.agent))}`)
						.join(' · ')
				});
			case 'health.absence':
				return ctx.t('subsystemHealthAbsenceEvent', {
					employee: ctx.agentName(str(event.employee)),
					employer: ctx.agentName(str(event.employer)),
					docked: num(event.docked)
				});
			case 'health.transfer':
				return ctx.t('subsystemHealthTransferEvent', {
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

export default health;
