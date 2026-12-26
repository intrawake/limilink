// Background providers register this public host hook at session_start.
// Unlike activity telemetry, it includes results queued for delivery to Pi.
const registry = Symbol.for('@agegr/pi-web/session-liveness/v1');

export default function (pi) {
    if (process.env.PI_SUBAGENT_CHILD === '1' || globalThis[registry]) return;
    const providers = new Set();
    globalThis[registry] = {
        version: 1,
        register(provider) {
            providers.add(provider);
            return () => providers.delete(provider);
        },
    };

    let held = false, timer;
    function check(ctx) {
        const manager = ctx.sessionManager;
        const live = [...providers].some(p => p.sessionId === manager.getSessionId()
            && p.sessionFile === manager.getSessionFile()
            && p.isActive());
        if (live !== held) {
            held = live;
            ctx.ui.setStatus('limilink.background', live ? 'active' : undefined);
        }
        // A quiet run can release its hold without starting another turn.
        if (live) timer = setTimeout(() => check(ctx), 2000).unref();
    }
    pi.on('agent_start', () => clearTimeout(timer));
    pi.on('agent_settled', (_, ctx) => {
        clearTimeout(timer);
        check(ctx);
    });
    pi.on('session_shutdown', () => {
        clearTimeout(timer);
        delete globalThis[registry];
    });
}
