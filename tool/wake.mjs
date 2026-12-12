const MAX_SNOOZE_SECONDS = 7200;

export default function (pi) {
    pi.registerTool({
        name: 'wake',
        label: 'Wake',
        description: 'Control this conversation’s existing idle alarm. Use done when the agreed task is finished or blocked on approval, or snooze for a number of seconds while waiting. Neither extends the window. This does not end the current turn.',
        parameters: {
            type: 'object',
            properties: {
                action: { type: 'string', enum: ['done', 'snooze'] },
                seconds: { type: 'integer', minimum: 1, maximum: MAX_SNOOZE_SECONDS },
            },
            required: ['action'],
        },
        async execute(_id, { action, seconds }) {
            if (action !== 'done' && !(action === 'snooze' && Number.isInteger(seconds)
                && seconds >= 1 && seconds <= MAX_SNOOZE_SECONDS)) {
                throw Error(`Choose done or snooze with 1–${MAX_SNOOZE_SECONDS} seconds.`);
            }
            pi.appendEntry('limilink.wake', { action, seconds });
            return { content: [{ type: 'text', text: 'Alarm change requested.' }] };
        },
    });
}
