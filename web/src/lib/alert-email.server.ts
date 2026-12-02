/**
 * Minimal SMTP client for alert emails.
 *
 * The project intentionally ships no mail dependency, so this module speaks
 * just enough SMTP for transactional delivery: EHLO, optional STARTTLS,
 * AUTH PLAIN/LOGIN, MAIL FROM/RCPT TO, DATA and QUIT. Messages are
 * multipart/alternative with base64 UTF-8 parts, which keeps Polish
 * diacritics and the 998-octet line limit safe without quoted-printable.
 */

import { randomUUID } from "node:crypto";
import { isIP, connect as netConnect, type Socket } from "node:net";
import { hostname } from "node:os";
import { StringDecoder } from "node:string_decoder";
import { connect as tlsConnect } from "node:tls";

const SMTP_TIMEOUT_MS = 20_000;
const CRLF = "\r\n";

export type SmtpConfig = {
	host: string;
	port: number;
	secure: boolean;
	user: string | null;
	password: string | null;
	from: string;
};

export type AlertEmailMessage = {
	to: string;
	subject: string;
	text: string;
	html: string;
};

export type MimeMessageInput = {
	from: string;
	to: string;
	subject: string;
	text: string;
	html: string;
	date?: Date;
};

type SmtpReply = {
	code: number;
	lines: string[];
};

type LineWaiter = {
	resolve: (line: string) => void;
	reject: (error: Error) => void;
};

function envValue(name: string): string | null {
	const value = process.env[name]?.trim();
	return value ? value : null;
}

function userAsFrom(user: string | null): string | null {
	return user?.includes("@") ? user : null;
}

function parsePort(raw: string | null): number {
	if (!raw) return 587;
	const port = Number.parseInt(raw, 10);
	return Number.isInteger(port) && port > 0 && port < 65_536 ? port : 587;
}

function parseBoolean(raw: string | null): boolean | null {
	if (raw === null) return null;
	const value = raw.toLowerCase();
	if (["1", "true", "yes", "on"].includes(value)) return true;
	if (["0", "false", "no", "off"].includes(value)) return false;
	return null;
}

function readSmtpConfig(): SmtpConfig | null {
	const host = envValue("SMTP_HOST");
	const user = envValue("SMTP_USER");
	const from = envValue("SMTP_FROM") ?? userAsFrom(user);
	if (!host || !from) return null;

	const port = parsePort(envValue("SMTP_PORT"));
	const secure = parseBoolean(envValue("SMTP_SECURE")) ?? port === 465;

	return {
		host,
		port,
		secure,
		user,
		password: envValue("SMTP_PASSWORD"),
		from,
	};
}

/** True when enough SMTP configuration exists to attempt delivery. */
export function smtpConfigured(): boolean {
	const host = envValue("SMTP_HOST");
	const from = envValue("SMTP_FROM") ?? userAsFrom(envValue("SMTP_USER"));
	return Boolean(host && from);
}

class SmtpSession {
	private socket: Socket;
	private buffer = "";
	private decoder = new StringDecoder("utf8");
	private lines: string[] = [];
	private waiters: LineWaiter[] = [];
	private failure: Error | null = null;

	constructor(socket: Socket) {
		this.socket = socket;
		this.attach(socket);
	}

	private attach(socket: Socket): void {
		socket.setTimeout(SMTP_TIMEOUT_MS);
		socket.on("data", this.onData);
		socket.on("error", this.onError);
		socket.on("close", this.onClose);
		socket.on("timeout", this.onTimeout);
	}

	private detach(socket: Socket): void {
		socket.off("data", this.onData);
		socket.off("error", this.onError);
		socket.off("close", this.onClose);
		socket.off("timeout", this.onTimeout);
	}

	private onData = (chunk: Buffer | string): void => {
		this.buffer +=
			typeof chunk === "string" ? chunk : this.decoder.write(chunk);
		for (;;) {
			const end = this.buffer.indexOf(CRLF);
			if (end < 0) break;
			const line = this.buffer.slice(0, end);
			this.buffer = this.buffer.slice(end + CRLF.length);
			this.deliver(line);
		}
		if (this.buffer.length > 1_000_000) {
			this.fail(new Error("SMTP response exceeded the line buffer limit"));
		}
	};

	private onError = (error: Error): void => {
		this.fail(error);
	};

	private onClose = (): void => {
		if (!this.failure) {
			this.fail(new Error("SMTP connection closed unexpectedly"));
		}
	};

	private onTimeout = (): void => {
		this.fail(new Error("SMTP connection timed out"));
		this.socket.destroy();
	};

	private deliver(line: string): void {
		const waiter = this.waiters.shift();
		if (waiter) waiter.resolve(line);
		else this.lines.push(line);
	}

	private fail(error: Error): void {
		if (this.failure) return;
		this.failure = error;
		const waiters = this.waiters.splice(0);
		for (const waiter of waiters) waiter.reject(error);
	}

	private nextLine(): Promise<string> {
		const line = this.lines.shift();
		if (line !== undefined) return Promise.resolve(line);
		if (this.failure) return Promise.reject(this.failure);
		return new Promise<string>((resolve, reject) => {
			this.waiters.push({ resolve, reject });
		});
	}

	async readReply(): Promise<SmtpReply> {
		let line = await this.nextLine();
		if (!/^\d{3}/.test(line)) {
			throw new Error(`Malformed SMTP response: ${line}`);
		}
		const code = Number.parseInt(line.slice(0, 3), 10);
		const lines = [line];
		while (line.length > 3 && line[3] === "-") {
			line = await this.nextLine();
			lines.push(line);
		}
		return { code, lines };
	}

	async expect(codes: number[], context: string): Promise<SmtpReply> {
		const reply = await this.readReply();
		if (!codes.includes(reply.code)) {
			throw new Error(
				`SMTP ${context} failed: ${reply.code} ${reply.lines.join(" ")}`,
			);
		}
		return reply;
	}

	async writeLine(line: string): Promise<void> {
		await this.writeRaw(`${line}${CRLF}`);
	}

	async writeRaw(data: string): Promise<void> {
		if (this.failure) throw this.failure;
		await new Promise<void>((resolve, reject) => {
			this.socket.write(data, "utf8", (error) => {
				if (error) reject(error);
				else resolve();
			});
		});
	}

	async upgradeToTls(host: string): Promise<void> {
		const plain = this.socket;
		this.detach(plain);
		this.buffer = "";
		this.decoder = new StringDecoder("utf8");
		this.lines = [];

		const secure = tlsConnect({
			socket: plain,
			servername: tlsServerName(host),
		});
		await new Promise<void>((resolve, reject) => {
			const cleanup = (): void => {
				secure.off("secureConnect", onSecure);
				secure.off("error", onError);
				secure.off("timeout", onTimeout);
			};
			const onSecure = (): void => {
				cleanup();
				resolve();
			};
			const onError = (error: Error): void => {
				cleanup();
				reject(error);
			};
			const onTimeout = (): void => {
				cleanup();
				secure.destroy();
				reject(new Error("SMTP TLS handshake timed out"));
			};
			secure.once("secureConnect", onSecure);
			secure.once("error", onError);
			secure.once("timeout", onTimeout);
			secure.setTimeout(SMTP_TIMEOUT_MS);
		});

		this.socket = secure;
		this.buffer = "";
		this.lines = [];
		this.attach(secure);
	}

	close(): void {
		this.detach(this.socket);
		this.fail(new Error("SMTP session closed"));
		this.socket.on("error", () => {
			// Closing a broken socket must not surface as an unhandled error.
		});
		this.socket.end();
		this.socket.destroy();
	}
}

function assertHeaderSafe(value: string, label: string): void {
	if (/[\r\n\0]/.test(value)) {
		throw new Error(`Invalid ${label} header: line breaks are not allowed`);
	}
}

function extractAddress(value: string): string {
	const trimmed = value.trim();
	assertHeaderSafe(trimmed, "address");
	const match = /<([^<>]+)>/.exec(trimmed);
	const address = (match?.[1] ?? trimmed).trim();
	if (!/^[^\s@<>]+@[^\s@<>]+$/.test(address)) {
		throw new Error(`Invalid email address: ${trimmed}`);
	}
	return address;
}

function encodeHeaderValue(value: string): string {
	const clean = value.replace(/[\r\n\0]+/g, " ").trim();
	if (/^[\x20-\x7e]*$/.test(clean)) return clean;
	return `=?UTF-8?B?${Buffer.from(clean, "utf8").toString("base64")}?=`;
}

function formatFromHeader(raw: string): string {
	assertHeaderSafe(raw, "From");
	const trimmed = raw.trim();
	const match = /^(.*)<([^<>]+)>\s*$/.exec(trimmed);
	if (!match) return extractAddress(trimmed);

	const name = match[1].trim().replace(/^"(.*)"$/, "$1");
	const address = extractAddress(match[2]);
	if (!name) return address;
	const display = /^[\x20-\x7e]*$/.test(name)
		? `"${name.replace(/(["\\])/g, "\\$1")}"`
		: encodeHeaderValue(name);
	return `${display} <${address}>`;
}

function base64Lines(value: string): string {
	const encoded = Buffer.from(value, "utf8").toString("base64");
	return encoded.replace(/(.{76})/g, `$1${CRLF}`);
}

/**
 * Build a complete RFC 5322 multipart/alternative message. Exported so the
 * MIME layout can be inspected without opening an SMTP connection.
 */
export function buildMimeMessage(input: MimeMessageInput): string {
	assertHeaderSafe(input.subject, "Subject");
	const from = formatFromHeader(input.from);
	const to = extractAddress(input.to);
	const boundary = `=_plaszczaki_${randomUUID().replace(/-/g, "")}`;
	const domain = extractAddress(input.from).split("@")[1] ?? "localhost";
	const date = input.date ?? new Date();

	const lines = [
		`From: ${from}`,
		`To: ${to}`,
		`Subject: ${encodeHeaderValue(input.subject)}`,
		`Date: ${date.toUTCString()}`,
		`Message-ID: <${randomUUID()}@${domain}>`,
		"MIME-Version: 1.0",
		`Content-Type: multipart/alternative; boundary="${boundary}"`,
		"",
		`--${boundary}`,
		"Content-Type: text/plain; charset=utf-8",
		"Content-Transfer-Encoding: base64",
		"",
		base64Lines(input.text),
		`--${boundary}`,
		"Content-Type: text/html; charset=utf-8",
		"Content-Transfer-Encoding: base64",
		"",
		base64Lines(input.html),
		`--${boundary}--`,
		"",
	];

	return lines.join(CRLF);
}

function prepareData(message: string): string {
	const normalized = message.replace(/\r\n/g, "\n").replace(/\n/g, CRLF);
	const stuffed = normalized
		.split(CRLF)
		.map((line) => (line.startsWith(".") ? `.${line}` : line))
		.join(CRLF);
	const terminated = stuffed.endsWith(CRLF) ? stuffed : `${stuffed}${CRLF}`;
	return `${terminated}.${CRLF}`;
}

function ehloName(): string {
	const name = hostname().replace(/[^A-Za-z0-9.-]/g, "");
	return name || "localhost";
}

function tlsServerName(host: string): string | undefined {
	// Node rejects an IP literal as SNI; certificates still validate the IP.
	return isIP(host) === 0 ? host : undefined;
}

function createSocket(config: SmtpConfig): Socket {
	if (config.secure) {
		return tlsConnect({
			host: config.host,
			port: config.port,
			servername: tlsServerName(config.host),
		});
	}
	return netConnect({ host: config.host, port: config.port });
}

async function sayEhlo(session: SmtpSession): Promise<string[]> {
	await session.writeLine(`EHLO ${ehloName()}`);
	const reply = await session.expect([250], "EHLO");
	return reply.lines.slice(1).map((line) => line.slice(4).trim().toUpperCase());
}

async function authenticate(
	session: SmtpSession,
	user: string,
	password: string,
): Promise<void> {
	const token = Buffer.from(`\0${user}\0${password}`, "utf8").toString(
		"base64",
	);
	await session.writeLine(`AUTH PLAIN ${token}`);
	const reply = await session.readReply();
	if (reply.code === 235) return;

	if ([500, 501, 502, 504].includes(reply.code)) {
		await session.writeLine("AUTH LOGIN");
		await session.expect([334], "AUTH LOGIN");
		await session.writeLine(Buffer.from(user, "utf8").toString("base64"));
		await session.expect([334], "AUTH LOGIN username");
		await session.writeLine(Buffer.from(password, "utf8").toString("base64"));
		const login = await session.readReply();
		if (login.code === 235) return;
		throw new Error(
			`SMTP authentication failed: ${login.code} ${login.lines.join(" ")}`,
		);
	}

	throw new Error(
		`SMTP authentication failed: ${reply.code} ${reply.lines.join(" ")}`,
	);
}

/**
 * Deliver one message over SMTP. Throws on configuration, transport or
 * protocol errors so the worker can record the attempt.
 */
export async function sendAlertEmail(
	message: AlertEmailMessage,
): Promise<void> {
	const config = readSmtpConfig();
	if (!config) {
		throw new Error(
			"SMTP is not configured (set SMTP_HOST and SMTP_FROM/SMTP_USER)",
		);
	}

	const from = extractAddress(config.from);
	const to = extractAddress(message.to);
	const mime = buildMimeMessage({
		from: config.from,
		to,
		subject: message.subject,
		text: message.text,
		html: message.html,
	});

	const session = new SmtpSession(createSocket(config));
	try {
		await session.expect([220], "server greeting");
		const capabilities = await sayEhlo(session);

		if (!config.secure && capabilities.includes("STARTTLS")) {
			await session.writeLine("STARTTLS");
			await session.expect([220], "STARTTLS");
			await session.upgradeToTls(config.host);
			await sayEhlo(session);
		}

		if (config.user) {
			await authenticate(session, config.user, config.password ?? "");
		}

		await session.writeLine(`MAIL FROM:<${from}>`);
		await session.expect([250, 251], "MAIL FROM");
		await session.writeLine(`RCPT TO:<${to}>`);
		await session.expect([250, 251], "RCPT TO");
		await session.writeLine("DATA");
		await session.expect([354], "DATA");
		await session.writeRaw(prepareData(mime));
		await session.expect([250], "message body");

		try {
			await session.writeLine("QUIT");
			await session.expect([221], "QUIT");
		} catch {
			// The message was already accepted; a missing QUIT is not fatal.
		}
	} finally {
		session.close();
	}
}
