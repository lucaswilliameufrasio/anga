import http from 'node:http';
import https from 'node:https';
import process from 'node:process';
import { handler } from './build/handler.js';

const ENGINES = {
	python: new URL(process.env.ANGA_PYTHON_URL ?? 'http://127.0.0.1:8101'),
	rust: new URL(process.env.ANGA_RUST_URL ?? 'http://127.0.0.1:8102')
};

const WS_ROUTE = /^\/api\/ws\/(python|rust)(\/runs\/[A-Za-z0-9._~-]+\/stream\/ws)$/;
const upgradedSockets = new Set();

function rejectUpgrade(socket, status, reason) {
	if (socket.destroyed) return;
	socket.write(`HTTP/1.1 ${status} ${reason}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`);
	socket.destroy();
}

function responseHead(statusCode, statusMessage, headers) {
	let out = `HTTP/1.1 ${statusCode} ${statusMessage ?? ''}\r\n`;
	for (const [key, value] of Object.entries(headers)) {
		if (value === undefined) continue;
		if (Array.isArray(value)) {
			for (const item of value) out += `${key}: ${item}\r\n`;
		} else {
			out += `${key}: ${value}\r\n`;
		}
	}
	return `${out}\r\n`;
}

const server = http.createServer((req, res) => {
	handler(req, res);
});

server.on('upgrade', (req, socket, head) => {
	upgradedSockets.add(socket);
	socket.on('close', () => upgradedSockets.delete(socket));
	socket.on('error', () => upgradedSockets.delete(socket));

	let url;
	try {
		url = new URL(req.url ?? '/', 'http://localhost');
	} catch {
		rejectUpgrade(socket, 400, 'Bad Request');
		return;
	}
	const match = WS_ROUTE.exec(url.pathname);
	if (!match) {
		rejectUpgrade(socket, 404, 'Not Found');
		return;
	}
	const target = ENGINES[match[1]];
	const transport = target.protocol === 'https:' ? https : http;
	const headers = { ...req.headers, host: target.host };
	delete headers.origin;

	const upstream = transport.request({
		protocol: target.protocol,
		hostname: target.hostname,
		port: target.port || undefined,
		path: `${match[2]}${url.search}`,
		method: req.method ?? 'GET',
		headers
	});

	upstream.on('upgrade', (response, upstreamSocket, upstreamHead) => {
		if (socket.destroyed || upstreamSocket.destroyed) {
			upstreamSocket.destroy();
			socket.destroy();
			return;
		}
		socket.write(
			responseHead(response.statusCode ?? 101, response.statusMessage, response.headers)
		);
		if (upstreamHead?.length) socket.write(upstreamHead);
		if (head?.length) upstreamSocket.write(head);
		upstreamSocket.pipe(socket);
		socket.pipe(upstreamSocket);
		const close = () => {
			upstreamSocket.destroy();
			socket.destroy();
		};
		upstreamSocket.on('error', close);
		socket.on('error', close);
		upstreamSocket.on('close', close);
		socket.on('close', close);
	});

	upstream.on('response', (response) => {
		rejectUpgrade(
			socket,
			502,
			`Upstream returned ${response.statusCode ?? 'non-upgrade'} instead of 101`
		);
		response.resume();
	});
	upstream.on('error', () => rejectUpgrade(socket, 503, 'Engine unavailable'));
	socket.on('error', () => upstream.destroy());
	upstream.end();
});

const port = Number(process.env.PORT ?? 3000);
const host = process.env.HOST ?? '0.0.0.0';
server.listen(port, host, () => {
	console.log(`Listening on http://${host}:${port}`);
});

let closing = false;
function shutdown() {
	if (closing) return;
	closing = true;
	for (const socket of upgradedSockets) socket.destroy();
	server.closeAllConnections?.();
	server.close(() => process.exit(0));
	setTimeout(() => process.exit(0), 3000).unref();
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
