/**
 * Generic, data-driven view model for society subsystems (Phase 16).
 *
 * The Lab panel renders any subsystem from its snapshot state
 * (`snapshot.subsystems[name]`) and its namespaced events (`<name>.<kind>`).
 * A per-subsystem presenter file in `./presenters/<name>.ts` may refine the
 * title, sections and event lines; without one the generic fallback below is
 * used. Kept free of Vite-only APIs so `node --test` can import it.
 */
import type { MessageKey } from '#lib/i18n';

export type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string;

export interface PresenterContext {
	t: Translate;
	/** True when `key` exists in the i18n dictionaries. */
	hasKey: (key: string) => key is MessageKey;
	agentName: (id: string) => string;
	tick: number;
}

export interface PanelRow {
	id: string;
	label: string;
	value?: string;
	detail?: string;
	/** Optional 0..1 meter rendered as a bar. */
	meter?: number | null;
	tone?: 'ok' | 'warn' | 'muted';
}

export interface PanelSection {
	id: string;
	title: string;
	rows: PanelRow[];
}

export type JsonRecord = Record<string, unknown>;

export interface SubsystemPresenter {
	name: string;
	titleKey?: MessageKey;
	descriptionKey?: MessageKey;
	sections?: (state: JsonRecord, ctx: PresenterContext) => PanelSection[];
	/** Return null to fall back to the generic line. */
	eventLine?: (event: JsonRecord, ctx: PresenterContext) => string | null;
}

export interface SubsystemEventRow {
	id: string;
	tick: number;
	kind: string;
	line: string;
}

export interface SubsystemPanelModel {
	name: string;
	title: string;
	description: string | null;
	enabled: boolean;
	sections: PanelSection[];
	events: SubsystemEventRow[];
}

export interface SnapshotEventLike {
	tick: number;
	event_id: string;
	kind: string;
	payload: JsonRecord;
}

const EVENT_NOISE = new Set([
	'id',
	'kind',
	'tick',
	'visible_to',
	'actor',
	'origin',
	'intervention_id',
	'source'
]);
const AGENT_FIELDS = new Set(['agent', 'agent_id', 'teacher', 'heir', 'speaker', 'from', 'to']);

/** String field or '' (presenters read untyped JSON). */
export function str(value: unknown): string {
	return typeof value === 'string' ? value : typeof value === 'number' ? String(value) : '';
}

/** Integer field or 0. */
export function num(value: unknown): number {
	return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

export function isRecord(value: unknown): value is JsonRecord {
	return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function humanize(key: string): string {
	const text = key.replaceAll('_', ' ');
	return text.charAt(0).toUpperCase() + text.slice(1);
}

function scalarText(key: string, value: unknown, ctx: PresenterContext): string {
	if (typeof value === 'string') return AGENT_FIELDS.has(key) ? ctx.agentName(value) : value;
	if (typeof value === 'number' || typeof value === 'boolean') return String(value);
	if (value === null || value === undefined) return '—';
	if (Array.isArray(value) && value.every((item) => typeof item === 'string')) {
		return value.map((item) => (AGENT_FIELDS.has(key) ? ctx.agentName(item) : item)).join(', ');
	}
	return JSON.stringify(value);
}

/** Generic sections: scalars become a summary, arrays of objects become tables. */
export function genericSections(state: JsonRecord, ctx: PresenterContext): PanelSection[] {
	const summary: PanelRow[] = [];
	const sections: PanelSection[] = [];
	for (const key of Object.keys(state).sort()) {
		const value = state[key];
		if (Array.isArray(value) && value.some(isRecord)) {
			const rows = value.filter(isRecord).map((item, index) => {
				const entries = Object.entries(item);
				const labelEntry = entries.find(([field]) => AGENT_FIELDS.has(field)) ?? entries[0];
				const label = labelEntry ? scalarText(labelEntry[0], labelEntry[1], ctx) : `#${index}`;
				const detail = entries
					.filter((entry) => entry !== labelEntry)
					.map(([field, fieldValue]) => `${field}: ${scalarText(field, fieldValue, ctx)}`)
					.join(' · ');
				return { id: `${key}-${index}`, label, detail };
			});
			sections.push({ id: key, title: humanize(key), rows });
		} else {
			summary.push({ id: key, label: humanize(key), value: scalarText(key, value, ctx) });
		}
	}
	return summary.length > 0
		? [{ id: 'summary', title: ctx.t('subsystemSummary'), rows: summary }, ...sections]
		: sections;
}

export function genericEventLine(event: JsonRecord, ctx: PresenterContext): string {
	const kind = typeof event.kind === 'string' ? event.kind : '';
	const short = kind.includes('.') ? kind.slice(kind.indexOf('.') + 1) : kind;
	if (typeof event.text === 'string' && event.text.trim()) return `${short} · ${event.text}`;
	const fields = Object.entries(event)
		.filter(([key, value]) => !EVENT_NOISE.has(key) && key !== 'text' && !isRecord(value))
		.map(([key, value]) => `${key}: ${scalarText(key, value, ctx)}`);
	return fields.length > 0 ? `${short} · ${fields.join(' · ')}` : short;
}

export interface PanelInput {
	/** Subsystems declared by the scenario (display order). */
	declared: string[];
	/** Run view `disabled_subsystems`. */
	disabled: string[];
	/** Snapshot `subsystems` (enabled subsystems only). */
	states: Record<string, unknown>;
	events: SnapshotEventLike[];
	presenters: Record<string, SubsystemPresenter>;
	ctx: PresenterContext;
	eventLimit?: number;
}

export function subsystemNames(input: Pick<PanelInput, 'declared' | 'disabled' | 'states'>) {
	const names = [...input.declared];
	for (const name of [...Object.keys(input.states).sort(), ...input.disabled]) {
		if (!names.includes(name)) names.push(name);
	}
	return names;
}

export function buildSubsystemPanels(input: PanelInput): SubsystemPanelModel[] {
	const { ctx } = input;
	const limit = input.eventLimit ?? 6;
	return subsystemNames(input).map((name) => {
		const presenter = input.presenters[name];
		const enabled = !input.disabled.includes(name);
		const rawState = input.states[name];
		const state = isRecord(rawState) ? rawState : null;
		const genericTitle = `subsystem_${name}_title`;
		const title = presenter?.titleKey
			? ctx.t(presenter.titleKey)
			: ctx.hasKey(genericTitle)
				? ctx.t(genericTitle)
				: humanize(name);
		const description = presenter?.descriptionKey ? ctx.t(presenter.descriptionKey) : null;
		const sections =
			enabled && state ? (presenter?.sections?.(state, ctx) ?? genericSections(state, ctx)) : [];
		const events = enabled
			? input.events
					.filter((event) => event.kind.startsWith(`${name}.`) && event.tick <= ctx.tick)
					.slice(-limit)
					.reverse()
					.map((event) => ({
						id: event.event_id,
						tick: event.tick,
						kind: event.kind,
						line: presenter?.eventLine?.(event.payload, ctx) ?? genericEventLine(event.payload, ctx)
					}))
			: [];
		return { name, title, description, enabled, sections, events };
	});
}
