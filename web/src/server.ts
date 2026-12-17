import handler, { createServerEntry } from "@tanstack/react-start/server-entry";

/**
 * Compress dynamic responses (SSR pages, API routes, server functions).
 * Nitro's `compressPublicAssets` only covers static files, and without this
 * the map JSON left the server at 4 MB uncompressed. Streaming gzip keeps
 * the time-to-first-byte of streamed SSR intact.
 */

const MIN_SIZE_HINT = 1024;
const COMPRESSIBLE =
	/^(?:text\/(?!event-stream)|application\/(?:json|javascript|xml|xhtml\+xml)|image\/svg)/i;

function acceptsGzip(header: string | null): boolean {
	return header !== null && /\bgzip\b/i.test(header);
}

async function compress(
	request: Request,
	response: Response,
): Promise<Response> {
	if (request.method === "HEAD" || !response.body) return response;
	if (response.status < 200 || response.status >= 300) return response;
	if (response.headers.has("content-encoding")) return response;
	if (!COMPRESSIBLE.test(response.headers.get("content-type") ?? "")) {
		return response;
	}
	if (!acceptsGzip(request.headers.get("accept-encoding"))) return response;
	const length = Number(response.headers.get("content-length") ?? Number.NaN);
	if (Number.isFinite(length) && length < MIN_SIZE_HINT) return response;

	const headers = new Headers(response.headers);
	headers.set("content-encoding", "gzip");
	headers.delete("content-length");
	headers.append("vary", "accept-encoding");
	return new Response(
		response.body.pipeThrough(new CompressionStream("gzip")),
		{
			status: response.status,
			statusText: response.statusText,
			headers,
		},
	);
}

export default createServerEntry({
	async fetch(request, opts) {
		const response = await handler.fetch(request, opts);
		return compress(request, response);
	},
});
