/**
 * Presenter discovery: every `./presenters/<name>.ts` default export is
 * registered automatically, so a new subsystem adds a file here (plus its
 * i18n keys) without editing shared Lab code.
 */
import type { SubsystemPresenter } from './model.ts';

const modules = import.meta.glob<{ default: SubsystemPresenter }>('./presenters/*.ts', {
	eager: true
});

export const PRESENTERS: Record<string, SubsystemPresenter> = Object.fromEntries(
	Object.values(modules).map((module) => [module.default.name, module.default])
);
