import { english } from '../english';

// "Recorded" is an estimate from stored text; "observed" and "reported" are what a provider
// reported.

export const contextDashboardEn = english({
  'dashboard.selected': 'Request details',
  'dashboard.selected.providerTip':
    'As the provider reported this request: the cache split is billing, not more content.',
  'dashboard.browser.noMatch': 'No item in this category matches.',
  'dashboard.notRecorded': 'not recorded',
  'dashboard.notRecordedTip':
    'Every request carries it, but nothing measured it for these runs: they ran before the request meter, or on the provider’s own host. It has no share here.',
  'dashboard.cat.system_prompt': 'System prompt',
  'dashboard.cat.tool_schemas': 'Tool schemas',
  'dashboard.cat.user': 'User messages',
  'dashboard.cat.inject': 'Injected context',
  'dashboard.cat.skill': 'Skills',
  'dashboard.cat.summary': 'Compaction summary',
  'dashboard.cat.assistant': 'Answers',
  'dashboard.cat.reasoning': 'Reasoning',
  'dashboard.cat.tool_calls': 'Tool calls',
  'dashboard.cat.tool_results': 'Tool results',
  'dashboard.cat.other': 'Other',
  'dashboard.cat.folded': 'Earlier items (folded)',

  'dashboard.tokens.title': 'Token stats',
  'dashboard.tokens.basis': 'What the total counts',
  'dashboard.tokens.recorded': 'Estimated',
  'dashboard.tokens.recordedTip':
    'Stored text by category, each item once, and the system prompt and tool schemas the latest run’s requests sent, estimated from characters.',
  'dashboard.tokens.provider': 'Reported',
  'dashboard.tokens.providerTip':
    'The input and output the agents reported for every run, summed: the same counts as each run’s usage line. Text the task kept counts again in each request.',
  'dashboard.tokens.recordedSub': 'estimated',
  'dashboard.tokens.providerSub': 'reported',
  'dashboard.tokens.items': '{count} items',
  'dashboard.tokens.recordedNote': 'It is not a bill and not what a request sent.',
  'dashboard.tokens.runsRead': 'Runs read: {read} of {turns}',
  'dashboard.tokens.runsReadLow': 'Runs read: {read} of {turns}; estimate is low',
  'dashboard.tokens.providerNote.one': 'As reported over {count} run',
  'dashboard.tokens.providerNote.other': 'As reported over {count} runs',
  'dashboard.tokens.unreported':
    'This task’s agent does not report token counts, so none are shown.',
  'dashboard.tokens.notReported': 'Not reported',
  'dashboard.tokens.truncated': 'Some stored records were clipped, so the estimate is low.',
  'dashboard.tokens.input': 'Input',
  'dashboard.tokens.uncached': 'Input, not cached',
  'dashboard.tokens.cacheRead': 'Cache read',
  'dashboard.tokens.cacheWrite': 'Cache write',
  'dashboard.tokens.output': 'Output (with reasoning)',
  'dashboard.tokens.cacheHit': 'Cache hit {pct}',
  'dashboard.tokens.cacheHitTip': 'Cache reads over all reported input, summed over every run.',
  'dashboard.tokens.speed': '{rate} tok/s',
  'dashboard.tokens.speedTip': 'Output tokens per second of model time.',
  'dashboard.tokens.none': 'Nothing recorded yet.',
  'dashboard.tokens.failed': 'Could not load the reported totals. Trying again shortly.',

  'dashboard.timing.title': 'Timing stats',
  'dashboard.timing.elapsed': 'elapsed',
  'dashboard.timing.reasoning': 'Thinking',
  'dashboard.timing.text': 'Answers',
  'dashboard.timing.toolarg': 'Tool args',
  'dashboard.timing.tools': 'Tool runs',
  'dashboard.timing.unsplit': 'Model + harness',
  'dashboard.timing.overhead': 'Start-up and wrap-up',
  'dashboard.timing.overheadTip':
    'Each run’s time before its first recorded event and after its last. Elapsed counts it; the other slices do not.',
  'dashboard.timing.unsplitTip':
    'Model + harness: time outside tool runs, while the model worked on a request or the agent program around it (the harness) did its own work. No record splits the two.',
  'dashboard.timing.noBlocks': 'Only Claude Code streams block times, from this release on.',
  'dashboard.timing.strip': 'Execution time in order',
  'dashboard.timing.stripBounded': 'The longest stretches are drawn; short ones are left out.',
  'dashboard.timing.counts': '{executions} · {tools}',
  'dashboard.timing.unpaired': '{count} calls had no result and no time.',
  'dashboard.timing.untimed': '{count} without a time',
  'dashboard.timing.empty': 'No timed events yet.',

  'dashboard.window.latest': 'What the agent sees now',
  'dashboard.window.selected': 'Selected request',
  'dashboard.window.tokens': 'tokens',
  'dashboard.window.observedNote':
    'Input of that request as the provider reported it, cache reads and writes included; not the live window.',
  'dashboard.window.free': '{free} left in the reported window',
  'dashboard.window.noSize':
    'The provider did not report how large this request’s input was, so no share is shown.',
  'dashboard.window.noWindow': 'The window size was not reported, so no share is shown.',
  'dashboard.window.beforeCompaction': 'Last request before the compaction',
  'dashboard.window.parts': 'Parts, estimated',
  'dashboard.window.partsOf': 'Parts of request {index} · run {turn}, estimated',
  'dashboard.window.compactedShort': 'Compacted since; it now holds less.',
  'dashboard.window.nearFullShort': '{pct} of the window used; compaction may follow.',
  'dashboard.window.uncoveredShort': 'Rest of the input, not itemized',
  'dashboard.window.uncovered':
    'The part of the reported input that no record itemizes: here the system prompt and tool schemas, which nothing measured for this run, and text that was stored clipped. It is drawn without a size.',
  'dashboard.window.uncoveredMeasured':
    'The part of the reported input that no record itemizes: text that was stored clipped, runs a fork copied, and the error of the estimate. It is drawn without a size.',
  'dashboard.window.estimate':
    'They add up to {estimate}, estimated from the text’s size. The provider reported {observed} for the whole request.',
  'dashboard.window.estimateAlone':
    'They add up to {estimate}, estimated from the text’s size. The provider reported no size for the whole request.',
  'dashboard.window.exceeds':
    'They add up to {estimate}, estimated from the text’s size, more than the {observed} the provider reported: the estimate is rough, or the CLI sent less than was stored.',
  'dashboard.window.noRecorded': 'No recorded composition for this request.',
  'dashboard.window.nextLead': 'Next request',
  'dashboard.window.next':
    'If the conversation continues, it sends these parts again, with this request’s reply and what came after it, unless the agent compacts the conversation first. Nothing records the next request itself.',
  'dashboard.window.nearFull':
    '{pct} of the reported window is in use. If the conversation continues, the agent may compact it close to the limit: it replaces earlier turns with a summary, and their details leave the context.',
  'dashboard.window.showLatest': 'Show the latest request',

  'dashboard.trend.title': 'Context trend',
  'dashboard.trend.granularity': 'Per request or per run',
  'dashboard.trend.step': 'Step',
  'dashboard.trend.turn': 'Run',
  'dashboard.trend.mode': 'Totals or changes',
  'dashboard.trend.total': 'Total',
  'dashboard.trend.delta': 'Delta',
  'dashboard.trend.view': 'Areas or items',
  'dashboard.trend.areas': 'Areas',
  'dashboard.trend.areasTip':
    'Areas: the stored text each request carried, stacked by category (an estimate). The line is the input the provider reported.',
  'dashboard.trend.deltaTip':
    'Delta: how much each request’s stored text grew or shrank since the one before. The drop at a compaction runs off the plot, so that the other changes stay visible.',
  'dashboard.trend.dnaTip':
    'DNA: each request drawn as the stored items it carried, in order, one band per item. The same item lines up from request to request, so you can see what each one added.',
  'dashboard.trend.dnaDisabled':
    'DNA shows single requests (Step), up to {max} at a time: turn Overview off and keep the shown range within that many.',
  'dashboard.trend.extras': 'Overlay',
  'dashboard.trend.noOverlay': 'Tokens',
  'dashboard.trend.duration': 'Duration',
  'dashboard.trend.durationTip':
    'The step time between events, on a scale of its own under the chart.',
  'dashboard.trend.durationLegend': 'Step time',
  'dashboard.trend.adaptive': 'Adaptive',
  'dashboard.trend.adaptiveTip':
    'Adaptive scale: fit the height to the requests shown, so small changes stay visible. Off, one scale covers the whole task.',
  'dashboard.trend.advanced': 'Advanced',
  'dashboard.trend.advancedInUse': 'Advanced ({count} on)',
  'dashboard.trend.overview': 'Overview',
  'dashboard.trend.overviewTip':
    'Fit the whole task in the plot. Turning Overview off restores the range you were browsing.',
  'dashboard.trend.aria': 'Context chart. Columns: {count}. Left and right arrows choose one.',
  'dashboard.trend.tipStep': 'Request {index} · run {turn}',
  'dashboard.trend.tipTurn': 'Run {turn} · Requests {requests}',
  'dashboard.trend.observed': 'observed',
  'dashboard.trend.noCategories': 'No recorded categories for this request.',
  'dashboard.trend.stepTime': 'Step time {ms} (events)',
  'dashboard.trend.noDuration': 'No duration recorded.',
  'dashboard.trend.observedLegend': 'Observed input (reported)',
  'dashboard.trend.missing': '{count} without categories (gaps)',
  'dashboard.trend.unsized': '{count} without a reported size (gaps in the line)',
  'dashboard.trend.dnaLoading': 'Reading items…',
  'dashboard.trend.dnaNote': 'Items are recorded estimates.',
  'dashboard.trend.window': 'Showing {from}–{to} of {count}',
  'dashboard.trend.note': 'A rise or drop alone is not an event.',
  'dashboard.trend.gapTip':
    'The hatched part of the reported input is in no area: the system prompt and tool schemas, text that was stored clipped, runs a fork copied, and the error of the estimate.',
  'dashboard.trend.windowLegend': 'Context window',
  'dashboard.trend.jumps': 'Largest jumps',
  'dashboard.trend.jumpMostly': 'mostly {category}',
  'dashboard.trend.windowAbove': 'Context window, above this scale',
  'dashboard.trend.windowTip':
    'The dashed line is the window the agent reported with these requests. A window over ten times the largest request is left above the plot, and Adaptive leaves it out of the scale.',

  'dashboard.browser.title': 'Context browser',
  'dashboard.browser.sources': 'Sources, exclusions and the CLI’s own account',
  'dashboard.browser.base': 'Compare with the previous',
  'dashboard.browser.versus': 'vs previous',
  'dashboard.browser.column.part': 'Part',
  'dashboard.browser.column.change': 'Change',
  'dashboard.browser.column.tokens': 'Tokens',
  'dashboard.browser.column.share': 'Share',
  'dashboard.browser.smaller': '{count} smaller parts',
  'dashboard.browser.fewer': 'Show fewer parts',
  'dashboard.browser.largest': 'Largest items',
  'dashboard.browser.clipped': '{count} stored clipped',
  'dashboard.browser.previous': 'Previous request',
  'dashboard.browser.next': 'Next request',
  'dashboard.browser.request': 'Request {index} · run {turn}',
  'dashboard.browser.platform':
    '{tokens} of this is text the platform added around the runs’ prompts (attached files, memories, skills, SSH servers, sandbox notes, the goal), estimated from the text’s size when each run started. That text is not stored, so it has no items here.',
  'dashboard.browser.dna': 'Items of this request in order',
  'dashboard.browser.dnaTip':
    'Each stored item this request carried, in order (recorded estimates).',
  'dashboard.browser.added': '{count} new since the compared request',
  'dashboard.browser.new': 'new',
  'dashboard.browser.prefix.measuredTip':
    'Estimated from its size in characters as the request was sent, ahead of the messages; its text is not stored.',
  'dashboard.browser.prefix.systemMeasured':
    '{chars} characters in {parts} parts, measured as the request was sent.',
  'dashboard.browser.prefix.systemMeasuredOne':
    '{chars} characters in one part, measured as the request was sent.',
  'dashboard.browser.prefix.systemNoText':
    'The platform records only the system prompt’s size, never its text, so the text cannot be shown here.',
  'dashboard.browser.prefix.tools': '{count} tools',
  'dashboard.browser.prefix.toolList': 'Tool schemas by size',
  'dashboard.browser.prefix.omitted': '{count} smaller tools are not listed.',
  'dashboard.browser.prefix.othersShort': 'Not shown: other prefixes ({count})',
  'dashboard.browser.prefix.others':
    'This run’s requests also sent other prefixes (delegated agents, titles), not shown here: {count}.',
});
