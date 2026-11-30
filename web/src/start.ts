import { createMiddleware, createStart } from "@tanstack/react-start";

// The guard module is server-only, so it is imported lazily inside the
// server handler instead of at module scope.
const authGate = createMiddleware({ type: "request" }).server(
	async ({ request, pathname, handlerType, next }) => {
		const { authGateResponse } = await import("#/lib/auth-gate.server");
		const blocked = await authGateResponse({
			request,
			pathname,
			handlerType,
		});
		if (blocked) return blocked;
		return next();
	},
);

export const startInstance = createStart(() => ({
	requestMiddleware: [authGate],
}));
