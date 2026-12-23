import { num, str } from '../model.ts';
import type { JsonRecord, PanelRow, SubsystemPresenter } from '../model.ts';

function records(value: unknown): JsonRecord[] {
	return Array.isArray(value)
		? value.filter((item): item is JsonRecord => typeof item === 'object' && item !== null)
		: [];
}

const residency: SubsystemPresenter = {
	name: 'residency',
	titleKey: 'subsystemResidencyTitle',
	descriptionKey: 'subsystemResidencyDescription',
	sections(state, ctx) {
		const arrivals: PanelRow[] = records(state.arrivals).map((item, index) => ({
			id: `arrival-${index}`,
			label: ctx.agentName(str(item.agent)),
			detail: ctx.t('subsystemResidencyArrived', { tick: num(item.tick) }),
			tone: 'ok'
		}));
		const departures: PanelRow[] = records(state.departures).map((item, index) => ({
			id: `departure-${index}`,
			label: ctx.agentName(str(item.agent)),
			detail:
				typeof item.heir === 'string'
					? `${ctx.t('subsystemResidencyDeparted', { tick: num(item.tick) })} · ${ctx.t(
							'subsystemResidencyHeir',
							{ heir: ctx.agentName(item.heir), amount: num(item.amount) }
						)}`
					: ctx.t('subsystemResidencyDeparted', { tick: num(item.tick) }),
			tone: 'muted'
		}));
		return [
			{ id: 'arrivals', title: ctx.t('subsystemResidencyArrivals'), rows: arrivals },
			{ id: 'departures', title: ctx.t('subsystemResidencyDepartures'), rows: departures }
		];
	},
	eventLine(event, ctx) {
		const agent = ctx.agentName(str(event.agent));
		if (event.kind === 'residency.arrive') return ctx.t('subsystemResidencyArriveEvent', { agent });
		if (event.kind === 'residency.depart') return ctx.t('subsystemResidencyDepartEvent', { agent });
		return null;
	}
};

export default residency;
