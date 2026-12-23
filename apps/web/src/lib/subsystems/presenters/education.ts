import { num, str } from '../model.ts';
import type { JsonRecord, PanelSection, PresenterContext, SubsystemPresenter } from '../model.ts';

interface SkillRecord {
	agent: string;
	topic: string;
	level: number;
	practice: number;
	last_tick: number;
}

function skills(state: JsonRecord): SkillRecord[] {
	const raw = Array.isArray(state.skills) ? state.skills : [];
	return raw.filter(
		(item): item is SkillRecord =>
			typeof item === 'object' &&
			item !== null &&
			typeof (item as SkillRecord).agent === 'string' &&
			typeof (item as SkillRecord).topic === 'string' &&
			typeof (item as SkillRecord).level === 'number'
	);
}

function names(value: unknown, ctx: PresenterContext): string {
	return Array.isArray(value)
		? value
				.filter((item): item is string => typeof item === 'string')
				.map((item) => ctx.agentName(item))
				.join(', ')
		: '';
}

const education: SubsystemPresenter = {
	name: 'education',
	titleKey: 'subsystemEducationTitle',
	descriptionKey: 'subsystemEducationDescription',
	sections(state, ctx) {
		const records = skills(state);
		const topics = [...new Set(records.map((record) => record.topic))].sort();
		const sections: PanelSection[] = [
			{
				id: 'lessons',
				title: ctx.t('subsystemSummary'),
				rows: [
					{
						id: 'lessons',
						label: ctx.t('subsystemEducationLessons'),
						value: String(typeof state.lessons === 'number' ? state.lessons : 0)
					}
				]
			}
		];
		for (const topic of topics) {
			sections.push({
				id: `topic-${topic}`,
				title: ctx.t('subsystemEducationTopic', { topic }),
				rows: records
					.filter((record) => record.topic === topic)
					.sort((a, b) => b.level - a.level || a.agent.localeCompare(b.agent))
					.map((record) => ({
						id: `${record.agent}-${topic}`,
						label: ctx.agentName(record.agent),
						value: `${record.level}/1000`,
						meter: Math.max(0, Math.min(1, record.level / 1000)),
						detail: ctx.t('subsystemEducationPractice', {
							count: record.practice,
							tick: record.last_tick
						})
					}))
			});
		}
		return sections;
	},
	eventLine(event, ctx) {
		const topic = typeof event.topic === 'string' ? event.topic : '';
		switch (event.kind) {
			case 'education.lesson':
				return ctx.t('subsystemEducationLesson', {
					teacher: ctx.agentName(str(event.teacher)),
					topic,
					learners: names(event.learners, ctx)
				});
			case 'education.practice':
				return ctx.t('subsystemEducationPracticeEvent', {
					agent: ctx.agentName(str(event.agent)),
					topic
				});
			case 'education.progress': {
				const gains = Array.isArray(event.gains) ? event.gains : [];
				const parts = gains.map((gain: JsonRecord) => {
					const base = `${ctx.agentName(str(gain.agent))} ${num(gain.before)}→${num(gain.after)}`;
					return gain.distracted ? `${base} (${ctx.t('subsystemEducationDistracted')})` : base;
				});
				const skipped = names(event.skipped, ctx);
				if (skipped) parts.push(ctx.t('subsystemEducationSkipped', { names: skipped }));
				return ctx.t('subsystemEducationProgress', {
					topic,
					gains: parts.join(' · ') || '—'
				});
			}
			case 'education.forgot': {
				const losses = Array.isArray(event.losses) ? event.losses : [];
				return ctx.t('subsystemEducationForgot', {
					losses: losses
						.map(
							(loss: JsonRecord) =>
								`${ctx.agentName(str(loss.agent))} ${str(loss.topic)} ${num(loss.before)}→${num(loss.after)}`
						)
						.join(' · ')
				});
			}
			default:
				return null;
		}
	}
};

export default education;
