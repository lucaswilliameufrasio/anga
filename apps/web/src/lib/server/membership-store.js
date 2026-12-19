import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { isValidSub, normalizeMemberEntry, resolveMembership } from './membership.js';

/**
 * @typedef {import('./config.js').AuthConfig} AuthConfig
 * @typedef {import('./membership.js').Membership} Membership
 * @typedef {{sub: string} & Membership} MemberRecord
 */

const TABLE = `CREATE TABLE IF NOT EXISTS members (
	sub TEXT PRIMARY KEY,
	role TEXT NOT NULL CHECK (role IN ('evaluator', 'participant')),
	agent_id TEXT,
	runs TEXT NOT NULL DEFAULT '[]'
)`;

/**
 * @param {string} file
 * @returns {Record<string, unknown>}
 */
function loadFileMembers(file) {
	let raw;
	try {
		raw = fs.readFileSync(file, 'utf8');
	} catch (error) {
		if (/** @type {NodeJS.ErrnoException} */ (error).code === 'ENOENT') return {};
		throw error;
	}
	const parsed = /** @type {unknown} */ (JSON.parse(raw));
	if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
		throw new Error('invalid membership file');
	}
	const members = /** @type {{members?: unknown}} */ (parsed).members;
	if (typeof members !== 'object' || members === null || Array.isArray(members)) {
		throw new Error('invalid membership file');
	}
	return /** @type {Record<string, unknown>} */ (members);
}

/**
 * @param {string} file
 * @param {Record<string, unknown>} members
 */
function writeFileMembers(file, members) {
	const dir = path.dirname(file);
	fs.mkdirSync(dir, { recursive: true });
	/** @type {Record<string, unknown>} */
	const sorted = {};
	for (const sub of Object.keys(members).sort()) sorted[sub] = members[sub];
	const tmp = `${file}.tmp-${process.pid}-${Date.now()}`;
	fs.writeFileSync(tmp, `${JSON.stringify({ members: sorted }, null, 2)}\n`, { mode: 0o600 });
	try {
		fs.renameSync(tmp, file);
	} catch (error) {
		try {
			fs.unlinkSync(tmp);
		} catch {
			// best effort cleanup
		}
		throw error;
	}
}

/**
 * @param {string} file
 */
function openDatabase(file) {
	fs.mkdirSync(path.dirname(file), { recursive: true });
	const db = new DatabaseSync(file);
	db.exec('PRAGMA journal_mode = WAL;');
	db.exec(TABLE);
	try {
		fs.chmodSync(file, 0o600);
	} catch {
		// permissions may not be changeable on every filesystem
	}
	return db;
}

/**
 * @param {unknown} raw
 * @returns {unknown[] | null}
 */
function parseRuns(raw) {
	if (raw === null || raw === undefined) return [];
	if (typeof raw !== 'string') return null;
	try {
		const parsed = /** @type {unknown} */ (JSON.parse(raw));
		return Array.isArray(parsed) ? parsed : null;
	} catch {
		return null;
	}
}

/**
 * @param {AuthConfig} config
 * @returns {'file' | 'sqlite' | null}
 */
export function storeKind(config) {
	if (!config.enabled) return null;
	if (config.membershipDb) return 'sqlite';
	if (config.membershipFile) return 'file';
	return null;
}

/**
 * Resolve a subject using the configured store (SQLite database when
 * ANGA_MEMBERSHIP_DB is set, otherwise the JSON file). The store is read on
 * every call so membership changes apply immediately.
 *
 * @param {AuthConfig} config
 * @param {string} sub
 * @returns {Membership | null}
 */
export function resolveMembershipFromConfig(config, sub) {
	if (!isValidSub(sub)) return null;
	if (config.membershipDb) {
		let db;
		try {
			db = openDatabase(config.membershipDb);
			const rawRow = /** @type {unknown} */ (
				db.prepare('SELECT role, agent_id, runs FROM members WHERE sub = ?').get(sub)
			);
			if (typeof rawRow !== 'object' || rawRow === null) return null;
			const row = /** @type {{role?: unknown, agent_id?: unknown, runs?: unknown}} */ (rawRow);
			const runs = parseRuns(row.runs);
			if (runs === null) return null;
			return normalizeMemberEntry({
				role: row.role,
				agentId: row.agent_id ?? undefined,
				runs
			});
		} catch {
			return null;
		} finally {
			db?.close();
		}
	}
	return resolveMembership(config.membershipFile, sub);
}

/**
 * @param {AuthConfig} config
 * @returns {MemberRecord[]}
 */
export function listMembers(config) {
	if (config.membershipDb) {
		const db = openDatabase(config.membershipDb);
		try {
			const rawRows = /** @type {unknown} */ (
				db.prepare('SELECT sub, role, agent_id, runs FROM members ORDER BY sub').all()
			);
			/** @type {MemberRecord[]} */
			const result = [];
			if (!Array.isArray(rawRows)) return result;
			for (const rawRow of /** @type {unknown[]} */ (rawRows)) {
				if (typeof rawRow !== 'object' || rawRow === null) continue;
				const row =
					/** @type {{sub?: unknown, role?: unknown, agent_id?: unknown, runs?: unknown}} */ (
						rawRow
					);
				if (typeof row.sub !== 'string') continue;
				const parsedRuns = parseRuns(row.runs);
				if (parsedRuns === null) continue;
				const member = normalizeMemberEntry({
					role: row.role,
					agentId: row.agent_id ?? undefined,
					runs: parsedRuns
				});
				if (member) result.push({ sub: row.sub, ...member });
			}
			return result;
		} finally {
			db.close();
		}
	}
	const members = loadFileMembers(config.membershipFile);
	/** @type {MemberRecord[]} */
	const result = [];
	for (const [sub, raw] of Object.entries(members)) {
		const member = normalizeMemberEntry(raw);
		if (member) result.push({ sub, ...member });
	}
	result.sort((left, right) => left.sub.localeCompare(right.sub));
	return result;
}

/**
 * @param {AuthConfig} config
 * @param {string} sub
 * @returns {MemberRecord | null}
 */
export function getMember(config, sub) {
	if (!isValidSub(sub)) return null;
	return listMembers(config).find((member) => member.sub === sub) ?? null;
}

/**
 * @param {AuthConfig} config
 * @param {string} sub
 * @param {unknown} entry
 * @returns {MemberRecord}
 */
export function upsertMember(config, sub, entry) {
	if (!isValidSub(sub)) throw new Error('invalid_sub');
	const normalized = normalizeMemberEntry(entry);
	if (!normalized) throw new Error('invalid_member');
	if (config.membershipDb) {
		const db = openDatabase(config.membershipDb);
		try {
			db.prepare(
				`INSERT INTO members (sub, role, agent_id, runs) VALUES (?, ?, ?, ?)
				 ON CONFLICT(sub) DO UPDATE SET role = excluded.role, agent_id = excluded.agent_id, runs = excluded.runs`
			).run(
				sub,
				normalized.role,
				normalized.role === 'participant' ? normalized.agentId : null,
				normalized.role === 'participant' ? JSON.stringify(normalized.runs) : '[]'
			);
		} finally {
			db.close();
		}
		return { sub, ...normalized };
	}
	const members = loadFileMembers(config.membershipFile);
	members[sub] =
		normalized.role === 'participant'
			? { role: 'participant', agentId: normalized.agentId, runs: normalized.runs }
			: { role: 'evaluator' };
	writeFileMembers(config.membershipFile, members);
	return { sub, ...normalized };
}

/**
 * @param {AuthConfig} config
 * @param {string} sub
 * @returns {boolean}
 */
export function deleteMember(config, sub) {
	if (!isValidSub(sub)) return false;
	if (config.membershipDb) {
		const db = openDatabase(config.membershipDb);
		try {
			const result = db.prepare('DELETE FROM members WHERE sub = ?').run(sub);
			return Number(result.changes) > 0;
		} finally {
			db.close();
		}
	}
	const members = loadFileMembers(config.membershipFile);
	if (!(sub in members)) return false;
	delete members[sub];
	writeFileMembers(config.membershipFile, members);
	return true;
}
