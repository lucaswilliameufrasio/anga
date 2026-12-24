import http from 'node:http';
import https from 'node:https';
import process from 'node:process';
import { handler } from './build/handler.js';
import { AuthConfigError, getAuthConfig } from './src/lib/server/config.js';
import {
	authenticate,
	isAllowedOrigin,
	isLoopbackHost,
	isLoopbackHostname
} from './src/lib/server/auth.js';
import { canAccessRun } from './src/lib/server/membership.js';
import { filterStreamFrame } from './src/lib/server/restrict.js';

let config;
try {
	config = getAuthConfig();
} catch (error) {
	const message = error instanceof AuthConfigError ? error.message : String(error);
	console.error(`Invalid authentication configuration: ${message}`);
	process.exit(1);
}
if (!config.enabled) {
	const host = process.env.HOST ?? '127.0.0.1';
	// ANGA_LOCAL_CONTAINER=1: the distribution Compose file binds inside its
	// container and publishes the port on host loopback only; the loopback
	// Host-header check below still applies to every request.
	if (!isLoopbackHostname(host) && process.env.ANGA_LOCAL_CONTAINER !== '1') {
		console.error(
			`Local mode (AUTH_MODE=local) must bind to a loopback HOST, received "${host}". Set AUTH_MODE=oidc to serve remote clients.`
		);
		process.exit(1);
	}
} else if (!config.origin) {
	console.error('OIDC mode requires ORIGIN (the public web origin) for origin checks.');
	process.exit(1);
}

const ENGINES = {
	python: new URL(process.env.ANGA_PYTHON_URL ?? 'http://127.0.0.1:8101'),
	rust: new URL(process.env.ANGA_RUST_URL ?? 'http://127.0.0.1:8102')
};

const WS_ROUTE = /^\/api\/ws\/(python|rust)\/runs\/([A-Za-z0-9._~-]+)\/stream\/ws$/;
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

/**
 * Encode an unmasked server-to-client WebSocket frame.
 */
function encodeFrame(opcode, payload, fin = true) {
	let header;
	if (payload.length < 126) {
		header = Buffer.alloc(2);
		header[1] = payload.length;
	} else if (payload.length < 65536) {
		header = Buffer.alloc(4);
		header[1] = 126;
		header.writeUInt16BE(payload.length, 2);
	} else {
		header = Buffer.alloc(10);
		header[1] = 127;
		header.writeBigUInt64BE(BigInt(payload.length), 2);
	}
	header[0] = (fin ? 0x80 : 0) | opcode;
	return Buffer.concat([header, payload]);
}

/**
 * Parse upstream WebSocket frames and rewrite JSON text frames through the
 * participant projection while preserving fragmentation and control frames.
 */
class ParticipantFrameFilter {
	constructor(agentId, write) {
		this.agentId = agentId;
		this.write = write;
		this.buffer = Buffer.alloc(0);
		this.fragments = [];
		this.fragmentOpcode = 0;
		this.closed = false;
	}

	push(chunk) {
		if (this.closed || !chunk?.length) return;
		this.buffer = this.buffer.length ? Buffer.concat([this.buffer, chunk]) : chunk;
		for (;;) {
			if (this.buffer.length < 2) return;
			const first = this.buffer[0];
			const second = this.buffer[1];
			const fin = (first & 0x80) !== 0;
			const opcode = first & 0x0f;
			const masked = (second & 0x80) !== 0;
			let length = second & 0x7f;
			let offset = 2;
			if (length === 126) {
				if (this.buffer.length < 4) return;
				length = this.buffer.readUInt16BE(2);
				offset = 4;
			} else if (length === 127) {
				if (this.buffer.length < 10) return;
				const bigLength = this.buffer.readBigUInt64BE(2);
				if (bigLength > 16n * 1024n * 1024n) {
					this.closed = true;
					return;
				}
				length = Number(bigLength);
				offset = 10;
			}
			let mask;
			if (masked) {
				if (this.buffer.length < offset + 4) return;
				mask = this.buffer.subarray(offset, offset + 4);
				offset += 4;
			}
			if (this.buffer.length < offset + length) return;
			const payloadView = this.buffer.subarray(offset, offset + length);
			this.buffer = this.buffer.subarray(offset + length);
			const payload = masked ? Buffer.from(payloadView) : payloadView;
			if (masked && mask) {
				for (let index = 0; index < payload.length; index += 1) {
					payload[index] ^= mask[index % 4];
				}
			}
			this.frame(fin, opcode, payload);
		}
	}

	frame(fin, opcode, payload) {
		if (opcode === 0x8) {
			this.closed = true;
			this.write(encodeFrame(opcode, payload, true));
			return;
		}
		if (opcode === 0x9 || opcode === 0xa) {
			this.write(encodeFrame(opcode, payload, true));
			return;
		}
		if (opcode === 0x1 || opcode === 0x2) {
			this.fragmentOpcode = opcode;
			this.fragments = [payload];
		} else if (opcode === 0x0) {
			this.fragments.push(payload);
		} else {
			return;
		}
		if (!fin) return;
		const fullOpcode = this.fragmentOpcode;
		const fullPayload = Buffer.concat(this.fragments);
		this.fragments = [];
		if (fullOpcode !== 0x1) {
			this.write(encodeFrame(fullOpcode, fullPayload, true));
			return;
		}
		let output = fullPayload;
		const text = fullPayload.toString('utf8');
		if (text !== 'pong') {
			try {
				const parsed = JSON.parse(text);
				const filtered = filterStreamFrame(parsed, this.agentId);
				output = Buffer.from(JSON.stringify(filtered), 'utf8');
			} catch {
				output = fullPayload;
			}
		}
		this.write(encodeFrame(0x1, output, true));
	}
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
	const engine = match[1];
	const runId = match[2];
	const hostHeader = req.headers.host;

	if (!config.enabled && !isLoopbackHost(hostHeader)) {
		rejectUpgrade(socket, 403, 'Forbidden');
		return;
	}
	if (!isAllowedOrigin(req.headers.origin, hostHeader, config.origin || undefined)) {
		rejectUpgrade(socket, 403, 'Forbidden');
		return;
	}
	const auth = authenticate(config.enabled ? req.headers.cookie : null, config);
	if (!auth.ok) {
		rejectUpgrade(
			socket,
			auth.reason === 'not_member' ? 403 : 401,
			auth.reason === 'not_member' ? 'Forbidden' : 'Unauthorized'
		);
		return;
	}
	let participantAgentId = null;
	if (auth.context.mode === 'oidc' && auth.context.role === 'participant') {
		if (
			auth.context.membership === null ||
			auth.context.agentId === null ||
			!canAccessRun(auth.context.membership, runId)
		) {
			rejectUpgrade(socket, 403, 'Forbidden');
			return;
		}
		participantAgentId = auth.context.agentId;
	}

	const target = ENGINES[engine];
	const transport = target.protocol === 'https:' ? https : http;
	const headers = { ...req.headers, host: target.host };
	delete headers.origin;
	delete headers.cookie;
	delete headers.authorization;
	// Participant views inspect and rewrite server frames, so keep the upstream
	// stream uncompressed. Non-participant streams also stay simple and portable.
	delete headers['sec-websocket-extensions'];

	const upstream = transport.request({
		protocol: target.protocol,
		hostname: target.hostname,
		port: target.port || undefined,
		path: `/runs/${runId}/stream/ws${url.search}`,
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
		if (head?.length) upstreamSocket.write(head);
		socket.pipe(upstreamSocket);
		if (participantAgentId) {
			const filter = new ParticipantFrameFilter(participantAgentId, (frame) => {
				if (!socket.destroyed) socket.write(frame);
			});
			upstreamSocket.on('data', (chunk) => {
				filter.push(chunk);
				if (filter.closed) {
					upstreamSocket.destroy();
					socket.destroy();
				}
			});
			if (upstreamHead?.length) filter.push(upstreamHead);
		} else {
			upstreamSocket.pipe(socket);
			if (upstreamHead?.length) socket.write(upstreamHead);
		}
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
const host = process.env.HOST ?? '127.0.0.1';
server.listen(port, host, () => {
	console.log(`Listening on http://${host}:${port} (${config.enabled ? 'oidc' : 'local'} mode)`);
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
