export default function (pi) {
    pi.registerTool({
        name: 'early_reply',
        label: 'Early reply',
        description: 'Send a short chat reply now and keep working. Use for meaningful progress or a useful partial answer, not private reasoning. Give the final answer normally.',
        parameters: {
            type: 'object',
            properties: { text: { type: 'string', minLength: 1, maxLength: 4000 } },
            required: ['text'],
        },
        async execute(_id, { text }) {
            pi.appendEntry('limilink.early_reply', { text });
            return { content: [{ type: 'text', text: 'Sent to chat.' }] };
        },
    });
}
