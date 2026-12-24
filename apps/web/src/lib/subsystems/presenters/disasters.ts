import type { MessageKey } from '#lib/i18n';
import { num, str } from '../model.ts';
import type { JsonRecord, PanelRow, PresenterContext, SubsystemPresenter } from '../model.ts';

function records(value: unknown): JsonRecord[] {
	return Array.isArray(value)
		? value.filter((item): item is JsonRecord => typeof item === 'object' && item !== null)
		: [];
}

const HAZARDS: Record<string, MessageKey> = {
	storm: 'subsystemDisastersHazardStorm',
	flood: 'subsystemDisastersHazardFlood',
	fire: 'subsystemDisastersHazardFire'
};

function hazard(value: unknown, ctx: PresenterContext): string {
	const key = HAZARDS[str(value)];
	return key ? ctx.t(key) : str(value);
}

const disasters: SubsystemPresenter = {
	name: 'disasters',
	titleKey: 'subsystemDisastersTitle',
	descriptionKey: 'subsystemDisastersDescription',
	sections(state, ctx) {
		const sites: PanelRow[] = records(state.sites).map((item) => {
			const condition = num(item.condition);
			return {
				id: `site-${str(item.property_id)}`,
				label: str(item.property_id),
				value: `${condition}/1000`,
				meter: Math.max(0, Math.min(1, condition / 1000)),
				detail: ctx.t('subsystemDisastersSiteDetail', {
					zone: str(item.zone),
					damage: num(item.damage_total)
				}),
				tone: condition >= 1000 ? 'ok' : condition < 500 ? 'warn' : 'muted'
			};
		});
		const strikes: PanelRow[] = records(state.strikes)
			.filter((item) => num(item.tick) <= ctx.tick)
			.map((item, index) => ({
				id: `strike-${index}`,
				label: ctx.t('subsystemDisastersStrikeRow', {
					hazard: hazard(item.hazard, ctx),
					severity: num(item.severity)
				}),
				value:
					item.warned === true
						? ctx.t('subsystemDisastersWarned')
						: ctx.t('subsystemDisastersUnwarned'),
				detail: ctx.t('subsystemDisastersStrikeDetail', {
					tick: num(item.tick),
					sites: Array.isArray(item.sites) ? item.sites.map(String).join(', ') || '—' : '—'
				}),
				tone: item.warned === true ? 'ok' : 'warn'
			}));
		return [
			{
				id: 'summary',
				title: ctx.t('subsystemSummary'),
				rows: [
					{
						id: 'strikes',
						label: ctx.t('subsystemDisastersStrikes'),
						value: String(strikes.length)
					},
					{
						id: 'warnings',
						label: ctx.t('subsystemDisastersWarnings'),
						value: String(records(state.warnings).length)
					},
					{
						id: 'aid',
						label: ctx.t('subsystemDisastersAidGiven'),
						value: String(num(state.aid_given))
					}
				]
			},
			{ id: 'sites', title: ctx.t('subsystemDisastersSites'), rows: sites },
			{ id: 'strikes', title: ctx.t('subsystemDisastersStrikes'), rows: strikes }
		];
	},
	eventLine(event, ctx) {
		switch (event.kind) {
			case 'disasters.struck':
				return ctx.t('subsystemDisastersStruckEvent', {
					hazard: hazard(event.hazard, ctx),
					severity: num(event.severity),
					warned:
						event.warned === true
							? ctx.t('subsystemDisastersWarned')
							: ctx.t('subsystemDisastersUnwarned'),
					damage:
						records(event.damage)
							.map((item) => `${str(item.property_id)} −${num(item.loss)}`)
							.join(' · ') || '—'
				});
			case 'disasters.warning':
				return ctx.t('subsystemDisastersWarningEvent', {
					lookout: ctx.agentName(str(event.lookout)),
					hazard: hazard(event.hazard, ctx),
					tick: num(event.at_tick)
				});
			case 'disasters.strike':
				return ctx.t('subsystemDisastersStrikeEvent', { hazard: hazard(event.hazard, ctx) });
			case 'disasters.aid':
				return ctx.t('subsystemDisastersAidEvent', {
					from: ctx.agentName(str(event.from)),
					to: ctx.agentName(str(event.to)),
					amount: num(event.amount)
				});
			case 'disasters.transfer':
				return ctx.t('subsystemDisastersTransferEvent', {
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

export default disasters;
