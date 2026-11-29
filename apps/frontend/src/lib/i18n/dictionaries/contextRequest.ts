// One request's composition in the Context view. The words keep three things
// apart: the provider's reported input, the CLI's own account of its context,
// and stored content reconstructed in transcript order.

export const contextRequestEn = {
  'contextRequest.title': 'What this request carried',
  'contextRequest.loading': 'Reading this request…',
  'contextRequest.error': 'Could not read this request’s composition.',
  'contextRequest.noEvent': 'This request has no stored event to anchor its composition.',
  'contextRequest.provider': 'Reported input',
  'contextRequest.providerDetail':
    '{read} read from cache · {write} written to cache · {uncached} uncached. The cache split is how this input was billed, not more content.',
  'contextRequest.native': 'The CLI’s own account',
  'contextRequest.native.turnStart':
    'Read when turn {turn} started: what this request was sent with, as the CLI’s server listed it.',
  'contextRequest.native.turnStartLater':
    'Read when turn {turn} started, before this request. Requests of this turn since then: {count}; what they added is not in it.',
  'contextRequest.native.turnStartCompacted':
    'A compaction later in this turn replaced part of what is listed here.',
  'contextRequest.native.estimate': 'Sizes estimated from the text the CLI listed.',
  'contextRequest.native.namesOnly':
    'Named by Claude Code when turn {turn} started. It reports sizes only when asked, and answering costs token-counting calls to the model provider while the conversation waits, so the platform does not ask.',
  'contextRequest.native.named': '{count} named',
  'contextRequest.native.mcpServers': 'MCP servers: {servers}',
  'contextRequest.native.notExposed': 'Not exposed by this CLI',
  'contextRequest.native.not_collected':
    'No CLI account for this turn: it ran before collection began, or the read did not finish while the turn ran.',
  'contextRequest.native.not_settled':
    'No CLI account: this attempt was retried, failed or was cancelled before the read arrived.',
  'contextRequest.native.pending':
    'The CLI’s server is read as the turn starts; the read has not arrived yet.',
  'contextRequest.native.not_offered':
    '{runtime} offers no supported way to read its context, so only the reconstruction below is available.',
  'contextRequest.native.not_offered.pi':
    'pi answers questions about its context only over this conversation’s own channel, so the platform does not ask and a turn never waits for it. Only the reconstruction below is available.',
  'contextRequest.native.failed': 'The CLI’s account could not be read ({status}).',
  'contextRequest.native.omitted': '{count} smaller items are not listed; the totals include them.',
  'contextRequest.reconstructed': 'Reconstructed from the stored conversation',
  'contextRequest.reconstructed.note':
    'Stored content in the order it was recorded, selected for this request. It is not the assembled request: what the CLI adds itself (system prompt, tool definitions, instructions) is not here, stored previews can be clipped, and sizes are estimates.',
  'contextRequest.reconstructed.total': '≈{tokens} estimated from stored text',
  'contextRequest.reconstructed.boundary': 'Starts after the compaction in turn {turn}.',
  'contextRequest.reconstructed.preserve':
    'The CLI can keep some recent messages through a compaction; they are counted as compacted here, so this can show less than the request carried.',
  'contextRequest.excluded': 'Not counted',
  'contextRequest.excluded.compacted': 'Before the compaction: {count}',
  'contextRequest.excluded.superseded_attempts': 'From retried attempts: {count}',
  'contextRequest.excluded.subagent': 'In subagents’ own contexts: {count}',
  'contextRequest.excluded.this_request_output': 'This request’s own reply: {count}',
  'contextRequest.copied':
    'Turns copied from the original conversation: {count}. The CLI carries them; they are stored with that conversation.',
  'contextRequest.capped': 'Only the most recent stored items were read.',
  'contextRequest.filter': 'Show',
  'contextRequest.filter.all': 'All',
  'contextRequest.entry.prompt': 'Turn {turn} prompt',
  'contextRequest.entry.turn': 'turn {turn}',
  'contextRequest.entry.clipped': 'clipped',
  'contextRequest.entry.show': 'Show content',
  'contextRequest.entry.hide': 'Hide content',
  'contextRequest.entry.more': 'Load more',
  'contextRequest.entry.loading': 'Loading…',
  'contextRequest.entry.of': '{shown} of {total} characters',
  'contextRequest.entry.storedClipped': 'This is the clipped preview the platform stored.',
  'contextRequest.category.system_prompt': 'System prompt',
  'contextRequest.category.tool_definitions': 'Tool definitions',
  'contextRequest.category.mcp_tools': 'MCP tools',
  'contextRequest.category.instructions': 'Instructions and memory files',
  'contextRequest.category.skills': 'Skills',
  'contextRequest.category.agents': 'Agent definitions',
  'contextRequest.category.injected': 'Injected context',
  'contextRequest.category.compaction_summary': 'Compaction summary',
  'contextRequest.category.user_messages': 'User messages',
  'contextRequest.category.assistant': 'Answers',
  'contextRequest.category.reasoning': 'Reasoning',
  'contextRequest.category.tool_calls': 'Tool calls',
  'contextRequest.category.tool_results': 'Tool results',
  'contextRequest.category.messages': 'Messages',
  'contextRequest.category.other': 'Other',
} as const;
