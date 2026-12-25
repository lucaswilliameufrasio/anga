// Loopback stand-in for the optional bge-m3 server (tests only). Vectors hash
// words after mapping a few synonyms, so a paraphrase can match on purpose.
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';

/** @type {Record<string, string>} */
const SYNONYMS = { quitou: 'received', pagou: 'received', dinheiro: 'units', money: 'units' };

/** @param {string} text */
function vector(text) {
	const values = new Array(1024).fill(0);
	for (const word of text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []) {
		const digest = createHash('sha256')
			.update(SYNONYMS[word] ?? word)
			.digest();
		values[digest.readUInt16BE(0) % 1024] += 1;
	}
	const norm = Math.hypot(...values) || 1;
	return values.map((value) => value / norm);
}

createServer((request, response) => {
	let raw = '';
	request.on('data', (chunk) => (raw += chunk));
	request.on('end', () => {
		response.setHeader('content-type', 'application/json');
		if (request.url === '/health') return response.end('{"status":"ok"}');
		if (request.url !== '/v1/embeddings') return response.writeHead(404).end('{}');
		const { input, model } = JSON.parse(raw);
		const data = [input].flat().map((text, index) => ({ index, embedding: vector(text) }));
		response.end(
			JSON.stringify({ object: 'list', model, data, usage: { prompt_tokens: 1, total_tokens: 1 } })
		);
	});
}).listen(Number(process.env.PORT), '127.0.0.1');
