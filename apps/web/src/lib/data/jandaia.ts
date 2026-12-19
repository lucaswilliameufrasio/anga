import type { MessageKey } from '#lib/i18n';
import type { BeliefValue, Provenance } from '#lib/engine/types';

export type ResidentId = 'carlos' | 'joao' | 'maria';

export interface Resident {
	id: ResidentId;
	name: string;
	roleKey: MessageKey;
	avatar: string;
	/** Scene coordinates in the 480×300 logical pixel-art frame. */
	x: number;
	y: number;
}

export const RESIDENTS: Resident[] = [
	{
		id: 'carlos',
		name: 'Carlos',
		roleKey: 'roleCarlos',
		avatar: '/avatars/carlos.png',
		x: 246,
		y: 214
	},
	{ id: 'joao', name: 'João', roleKey: 'roleJoao', avatar: '/avatars/joao.png', x: 168, y: 214 },
	{ id: 'maria', name: 'Maria', roleKey: 'roleMaria', avatar: '/avatars/maria.png', x: 302, y: 236 }
];

export const RESIDENT_IDS: ResidentId[] = ['carlos', 'joao', 'maria'];

export function isResidentId(value: string | null | undefined): value is ResidentId {
	return value === 'carlos' || value === 'joao' || value === 'maria';
}

export function residentById(id: string | null | undefined): Resident {
	return RESIDENTS.find((resident) => resident.id === id) ?? RESIDENTS[0];
}

export function residentName(id: string | null | undefined): string {
	return RESIDENTS.find((resident) => resident.id === id)?.name ?? id ?? '—';
}

export function provenanceKey(provenance: Provenance): MessageKey {
	if (provenance === 'direct') return 'provDirect';
	if (provenance === 'reported') return 'provReported';
	return 'provInferred';
}

export function beliefKey(value: BeliefValue): MessageKey {
	if (value === 'paid') return 'beliefPaid';
	if (value === 'open') return 'beliefOpen';
	if (value === 'overdue') return 'beliefOverdue';
	return 'beliefNone';
}

export function kindKey(kind: string): MessageKey {
	const keys: Record<string, MessageKey> = {
		episodic: 'kindEpisodic',
		social: 'kindSocial',
		semantic: 'kindSemantic',
		procedural: 'kindProcedural',
		emotional: 'kindEmotional',
		reflective: 'kindReflective',
		prospective: 'kindProspective',
		working: 'kindWorking'
	};
	return keys[kind] ?? 'kindMemory';
}
