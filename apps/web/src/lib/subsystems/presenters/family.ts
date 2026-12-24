import { num, str } from '../model.ts';
import type { JsonRecord, PanelRow, PresenterContext, SubsystemPresenter } from '../model.ts';

function records(value: unknown): JsonRecord[] {
	return Array.isArray(value)
		? value.filter((item): item is JsonRecord => typeof item === 'object' && item !== null)
		: [];
}

function names(value: unknown, ctx: PresenterContext): string {
	return Array.isArray(value)
		? value
				.filter((item): item is string => typeof item === 'string')
				.map((item) => ctx.agentName(item))
				.join(', ')
		: '';
}

function heirsLine(estate: JsonRecord, ctx: PresenterContext): string {
	const heirs = records(estate.heirs)
		.map((item) => `${ctx.agentName(str(item.agent))} ${num(item.amount)}`)
		.join(', ');
	const parts: string[] = [
		heirs
			? ctx.t('subsystemFamilyHeirs', { heirs })
			: ctx.t('subsystemFamilyUnclaimed', { amount: num(estate.unclaimed) })
	];
	for (const item of records(estate.properties)) {
		parts.push(
			ctx.t('subsystemFamilyPropertyTo', {
				property: str(item.property_id),
				heir: ctx.agentName(str(item.to))
			})
		);
	}
	for (const debt of records(estate.debts)) {
		parts.push(
			ctx.t(
				debt.status === 'settled' ? 'subsystemFamilyDebtSettled' : 'subsystemFamilyDebtCancelled',
				{ loan: str(debt.loan_id), amount: num(debt.paid) }
			)
		);
	}
	return parts.join(' · ');
}

const family: SubsystemPresenter = {
	name: 'family',
	titleKey: 'subsystemFamilyTitle',
	descriptionKey: 'subsystemFamilyDescription',
	sections(state, ctx) {
		const partners = records(state.partners);
		const summary: PanelRow[] = [
			{ id: 'births', label: ctx.t('subsystemFamilyBirths'), value: String(num(state.births)) },
			{ id: 'deaths', label: ctx.t('subsystemFamilyDeaths'), value: String(num(state.deaths)) },
			{ id: 'couples', label: ctx.t('subsystemFamilyCouples'), value: String(partners.length) }
		];
		const people: PanelRow[] = records(state.people).map((item) => {
			const died = typeof item.died_tick === 'number';
			const born = typeof item.born_tick === 'number';
			const detail = died
				? ctx.t('subsystemFamilyDied', { tick: num(item.died_tick) })
				: born
					? ctx.t('subsystemFamilyBorn', { tick: num(item.born_tick) })
					: undefined;
			return {
				id: `person-${str(item.agent)}`,
				label: ctx.agentName(str(item.agent)),
				value: typeof item.age === 'number' ? ctx.t('subsystemFamilyAge', { age: item.age }) : '—',
				detail,
				tone: died ? 'muted' : born ? 'ok' : undefined
			};
		});
		const couples: PanelRow[] = partners.map((item) => ({
			id: `couple-${str(item.a)}-${str(item.b)}`,
			label: `${ctx.agentName(str(item.a))} & ${ctx.agentName(str(item.b))}`,
			detail: ctx.t('subsystemFamilySince', { tick: num(item.since) })
		}));
		const households: PanelRow[] = records(state.households).map((item) => {
			const shortfall = num(item.shortfall);
			const members = names(item.members, ctx);
			return {
				id: `household-${str(item.id)}`,
				label: str(item.id),
				value: members || ctx.t('subsystemFamilyEmptyHome'),
				detail: ctx.t('subsystemFamilyExpenses', { paid: num(item.paid), shortfall }),
				tone: shortfall > 0 ? 'warn' : members ? undefined : 'muted'
			};
		});
		const estates: PanelRow[] = records(state.estates).map((item) => ({
			id: `estate-${str(item.agent)}`,
			label: ctx.agentName(str(item.agent)),
			value: String(num(item.estate)),
			detail: heirsLine(item, ctx)
		}));
		return [
			{ id: 'summary', title: ctx.t('subsystemSummary'), rows: summary },
			{ id: 'people', title: ctx.t('subsystemFamilyPeople'), rows: people },
			{ id: 'couples', title: ctx.t('subsystemFamilyCouples'), rows: couples },
			{ id: 'households', title: ctx.t('subsystemFamilyHouseholds'), rows: households },
			{ id: 'estates', title: ctx.t('subsystemFamilyEstates'), rows: estates }
		];
	},
	eventLine(event, ctx) {
		switch (event.kind) {
			case 'family.partner':
				return ctx.t('subsystemFamilyPartnerEvent', {
					a: ctx.agentName(str(event.a)),
					b: ctx.agentName(str(event.b))
				});
			case 'family.separate':
				return ctx.t('subsystemFamilySeparateEvent', {
					a: ctx.agentName(str(event.a)),
					b: ctx.agentName(str(event.b))
				});
			case 'family.birth':
				return ctx.t('subsystemFamilyBirthEvent', {
					child: ctx.agentName(str(event.child)),
					parents: names(event.parents, ctx)
				});
			case 'family.death':
				return typeof event.age === 'number'
					? ctx.t('subsystemFamilyNaturalDeath', {
							agent: ctx.agentName(str(event.agent)),
							age: event.age
						})
					: ctx.t('subsystemFamilyDeathEvent', { agent: ctx.agentName(str(event.agent)) });
			case 'family.estate':
				return ctx.t('subsystemFamilyEstateEvent', {
					agent: ctx.agentName(str(event.agent)),
					detail: heirsLine(event, ctx)
				});
			case 'family.shortfall':
				return ctx.t('subsystemFamilyShortfallEvent', {
					household: str(event.household),
					shortfall: num(event.shortfall),
					cost: num(event.cost)
				});
			case 'family.transfer':
				return ctx.t('subsystemFamilyTransferEvent', {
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

export default family;
