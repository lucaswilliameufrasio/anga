/** Most memories the engines return per request. */
export const MAX_RANKED = 100;

/**
 * Order search results by likeness to the query. The engines order by what the
 * resident would recall, where importance and emotion can outweigh the query,
 * so one memory may lead every search; that position is kept as `recall`.
 *
 * @template {{ memory_id: string, similarity: number }} T
 * @param {T[]} memories in engine order
 * @param {number} count
 * @returns {Array<T & { recall: number }>}
 */
export function closestMemories(memories, count) {
	return memories
		.map((memory, index) => ({ ...memory, recall: index + 1 }))
		.sort((a, b) => b.similarity - a.similarity || a.recall - b.recall)
		.slice(0, count);
}
