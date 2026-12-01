// Context events, the workspace panel and `/context`, and the insights'
// search, projects, heatmap and composition.
//
// Two kinds of number never share a label: recorded content is an estimate
// from stored characters, each item counted once; the provider's request
// input is exact as reported, summed over requests, so kept text counts again
// for every request that carried it.

export const contextParityEn = {
  'context.events': 'Context events',
  'context.events.note':
    'What entered, left or changed the context, from the platform’s and the agent CLIs’ own records. A size appears only where the record carries one; a rise or drop in size on its own is not an event.',
  'context.events.filter': 'Show events of one kind',
  'context.events.all': 'All',
  'context.events.kind.injection': 'Injections',
  'context.events.kind.compaction': 'Compactions',
  'context.events.kind.prune': 'Prunes',
  'context.events.kind.model_switch': 'Model switches',
  'context.events.kind.mode': 'Mode changes',
  'context.events.one.injection': 'Injection',
  'context.events.one.compaction': 'Compaction',
  'context.events.one.prune': 'Prune',
  'context.events.one.model_switch': 'Model switch',
  'context.events.one.mode': 'Mode change',
  'context.events.none': 'No context events are recorded for this conversation.',
  'context.events.noneOfKind': 'None of this kind are recorded.',
  'context.events.showEarlier': 'Show {count} earlier',
  'context.events.omitted': '{count} more events are counted but not listed.',
  'context.events.superseded': 'From an attempt that was retried; not counted.',
  'context.events.copied': 'Copied with the turn this conversation was forked from.',
  'context.events.trigger': 'Trigger: {trigger}',
  'context.events.showInTrend': 'Show in trend',
  'context.events.showInTrendTip': 'Select request {index} on the trend and in the browser',
  'context.events.cliSizes': 'The CLI reported {before} → {after} tokens',
  'context.events.cliBefore': 'The CLI reported {before} tokens before',
  'context.events.noSizes': 'The CLI reported no sizes.',
  'context.events.change': '{from} → {to}',
  'context.events.changeTo': 'Now {to}',
  'context.events.items': 'Items: {count}',
  'context.events.estimate': '≈{tokens} tokens, estimated from {chars} characters',
  'context.events.chars': '{chars} characters',
  'context.events.unsized': 'Its size is not visible to the platform',
  'context.events.mode.plan_entered': 'Entered plan mode',
  'context.events.mode.plan_exit_requested': 'Asked to leave plan mode',
  'context.events.coverage': 'What each agent can show',
  'context.events.support.partly': 'Partly',
  'context.events.support.not': 'Not shown',
  'context.events.source.platform_attachments': 'Platform: attached files',
  'context.events.source.platform_memory': 'Platform: memory',
  'context.events.source.platform_skills': 'Platform: skills',
  'context.events.source.platform_ssh_servers': 'Platform: SSH servers',
  'context.events.source.platform_sandbox_browser': 'Platform: sandbox browser',
  'context.events.source.platform_sandbox_incidents': 'Platform: sandbox incidents',
  'context.events.source.platform_goal': 'Platform: goal',
  'context.events.source.platform_plugins': 'Platform: plugins',
  'context.events.source.claude_user_line': 'Claude Code',
  'context.events.source.pi_custom_message': 'pi extension',
  'context.events.source.server_synthetic_part': 'Agent server',
  'context.events.source.kilo_prune': 'Kilo',
  'context.events.source.opencode_prune': 'OpenCode',
  'context.events.source.cli_compact_boundary': 'Agent CLI',
  'context.events.source.codex_context_compaction': 'Codex',
  'context.events.source.codex_thread_compacted': 'Codex',
  'context.events.source.pi_compaction_raw': 'pi',
  'context.events.source.opencode_session_compacted': 'Agent server',
  'context.events.source.turn_settings': 'Turn settings',
  'context.events.source.request_usage': 'Request usage',
  'context.events.source.claude_init': 'Claude Code start-up',
  'context.events.source.claude_plan_tool': 'Claude Code plan tool',
  'context.events.reason.since_this_release':
    'Recorded for runs from this release on; earlier runs have none.',
  'context.events.reason.claude_plan_tools':
    'Plan-mode tool calls and the start-up mode only; a mode switched inside the CLI is not on its stream.',
  'context.events.reason.platform_only':
    'Only what the platform adds; the CLI writes nothing it injects on its stream.',
  'context.events.reason.platform_fixed_mode':
    'The platform runs it in one mode, and its stream has no mode record.',
  'context.events.reason.no_native_record': 'Its stream has no record of this.',
  'context.events.reason.claude_microcompact_unrecorded':
    'Claude Code clears old tool results inside the CLI and writes no record of it.',
  'context.events.reason.opencode_prune_off':
    'OpenCode prunes only when its config enables it, and the platform’s does not.',
  'context.events.reason.kilo_payload_limit_only':
    'Prunes before an oversized request are seen; one after a turn ends may not be.',
  'context.events.reason.turn_settings': 'Between turns, from the platform’s turn settings.',
  'context.events.reason.per_request': 'From the model each request reported.',
  'context.events.reason.unknown_runtime': 'Not checked for this agent.',

  'commands.context': 'Context',
  'commands.contextHint': 'Open this conversation’s Context tab; nothing is sent',
  'context.command.title': 'Context',
  'context.command.noConversation':
    'There is no context yet: it is recorded from this conversation’s first model request on.',
  'context.command.insights': 'Context insights in Settings compare your earlier conversations.',
  'context.command.openInsights': 'Open Context insights',
  'context.command.close': 'Close',

  'contextRequest.search': 'Search these entries',
  'contextRequest.searchPlaceholder': 'Name or text',
  'contextRequest.order': 'Order',
  'contextRequest.order.largest': 'Largest first',
  'contextRequest.order.transcript': 'Transcript order',
  'contextRequest.category.turn_prompts': 'Turn prompts',
  'contextRequest.category.platform_context': 'Platform context',

  'contextInsights.search': 'Search conversations',
  'contextInsights.searchPlaceholder': 'Title or repository',
  'contextInsights.project': 'Project',
  'contextInsights.project.all': 'All projects',
  'contextInsights.project.none': 'No repository',
  'contextInsights.project.count': '{name} ({count})',
  'contextInsights.groupBy': 'Group by project',
  'contextInsights.groups.note':
    'Each project over the whole range and search; open one to list its conversations.',
  'contextInsights.group.summary':
    '{conversations} conversations · {turns} turns · {requests} requests · {compactions} compactions',
  'contextInsights.group.peak': 'largest request {tokens}',
  'contextInsights.group.open': 'List conversations',
  'contextInsights.filters.day': '{day} (UTC)',
  'contextInsights.filters.clearDay': 'Show every day',
  'contextInsights.filters.clear': 'Clear filters',
  'contextInsights.filters.matching': '{count} conversations match',
  'contextInsights.heatmap': 'Activity by day',
  'contextInsights.heatmap.note':
    'One cell per UTC day, darker with more turns. Select a day to list the conversations with turns on it.',
  'contextInsights.heatmap.cell':
    '{day}: {tokens} input tokens over {requests} requests, in {turns} turns across {conversations} conversations, {compactions} compactions',
  'contextInsights.heatmap.cellTokens': '{tokens} tokens',
  'contextInsights.heatmap.cellTokensUnknown': 'Token total not collected',
  'contextInsights.heatmap.empty': '{day}: no turns',
  'contextInsights.heatmap.less': 'Fewer turns',
  'contextInsights.heatmap.more': 'More',
  'contextInsights.heatmap.window':
    'Weeks {from} – {to} of the range are shown; the totals cover all of it.',
  'contextInsights.heatmap.earlier': 'Earlier weeks',
  'contextInsights.heatmap.later': 'Later weeks',
  'contextInsights.composition': 'Composition',
  'contextInsights.composition.recorded': 'Recorded content (estimate)',
  'contextInsights.composition.recordedNote':
    'Every stored item counted once: turn prompts, what the platform added, answers, reasoning, tool calls and results, compaction summaries and text the CLI injected. Estimated from characters. CLI system prompts and tool definitions are never stored, so no category stands for them. This is not billed usage: the tokens and cache hit providers reported are in History above.',
  'contextInsights.composition.total': '≈{tokens} tokens recorded',
  'contextInsights.composition.coverage': '{profiled} of {turns} turns read',
  'contextInsights.composition.truncated':
    '{count} turns have clipped records and are undercounted',
  'contextInsights.composition.none': 'Nothing recorded yet for these conversations.',
  'contextInsights.row.recorded': '≈{tokens} recorded',
} as const;
