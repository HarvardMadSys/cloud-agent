// A conversation's Context view, the Usage page's Context insights, and the
// ranges they share with the usage history.
//
// The words keep four kinds of number apart, as the server does: what an
// agent CLI reported for one request, the latest of those (never the live
// window), a window the CLI reported, and an estimate from stored text.

import { commandExecutionsEn } from './commandExecutions';
import { contextDashboardEn } from './contextDashboard';
import { filesEn } from './files';
import { contextParityEn } from './contextParity';
import { contextRequestEn } from './contextRequest';

export const contextEn = {
  ...contextRequestEn,
  ...commandExecutionsEn,
  ...contextParityEn,
  ...contextDashboardEn,
  ...filesEn,
  'usage.range.label': 'Range',
  'usage.range.today': 'Today',
  'usage.range.7d': 'Last 7 days',
  'usage.range.30d': 'Last 30 days',
  'usage.range.all': 'All time',
  'usage.range.span': '{since} – {until}, in UTC days.',
  'usage.range.allSince': 'Everything since {since}, the first UTC day with a run or container.',
  'usage.range.allEmpty': 'Everything recorded — nothing yet.',
  'usage.range.scope': 'Range for History and Context insights',
  'usage.range.scopeNote': 'Containers above are live and not limited to this range.',
  'usage.range.bucket.day': 'One bar per day.',
  'usage.range.bucket.week': 'One bar per week, Monday to Sunday.',
  'usage.range.bucket.month': 'One bar per calendar month.',
  'usage.chart.byWeek': '{metric} by week',
  'usage.chart.byMonth': '{metric} by month',
  'usage.chart.soFar': 'so far',
  'usage.error.tooLarge': 'This usage is too large to sum. Choose a shorter range.',
  'usage.error.unavailable': 'Usage could not be read right now. Try again.',
  'usage.error.responseTooLarge': 'This usage is too large to send. Choose a shorter range.',

  'contextInsights.title': 'Context insights',
  'contextInsights.description':
    'How large each task’s context got and when it was compacted, over the range above. Open one to see every request.',
  'contextInsights.sort': 'Sort by',
  'contextInsights.sort.recent': 'Latest activity',
  'contextInsights.sort.peak': 'Largest context',
  'contextInsights.sort.compactions': 'Most compactions',
  'contextInsights.sort.requests': 'Most requests',
  'contextInsights.conversations': 'Tasks',
  'contextInsights.conversationsObserved': '{count} with request sizes recorded',
  'contextInsights.requests': 'Model requests',
  'contextInsights.requestsSubagent': '+{count} by subagents',
  'contextInsights.compactions': 'Compactions',
  'contextInsights.compactionsDetail': 'Reported by agent CLIs',
  'contextInsights.peak': 'Largest request',
  'contextInsights.peakDetail': 'Input tokens of one request',
  'contextInsights.col.conversation': 'Task',
  'contextInsights.col.context': 'Largest · latest request',
  'contextInsights.col.compactions': 'Compactions',
  'contextInsights.col.requests': 'Requests',
  'contextInsights.col.cache': 'Cache hit',
  'contextInsights.ofWindow': 'of a {window} window',
  'contextInsights.windowNotReported': 'Window not reported',
  'contextInsights.notObserved': 'No request sizes recorded',
  'contextInsights.turns': 'Runs in range: {count}',
  'contextInsights.lastTurn': 'last {when}',
  'contextInsights.partlyProfiled': 'Attempts read so far: {profiled} of {attempts}',
  'contextInsights.pending':
    'Attempts still to read: {count}. Numbers and order can change. This page refreshes by itself.',
  'contextInsights.pendingCapped':
    'Attempts still to read: more than {count}. Numbers and order can change. This page refreshes by itself.',
  'contextInsights.empty': 'No task has runs in this range.',
  'contextInsights.deleted':
    'Runs in deleted tasks, counted in the usage above but not listed: {count}.',
  'contextInsights.showMore': 'Show more',
  'contextInsights.semantics':
    'Sizes are the input tokens of single model requests as each agent CLI reported them — not how full a window is now. Cache hit is the share of the input tokens the agents reported that was read from cache, summed on the server; a dash means not recorded.',

  'context.loading': 'Loading context…',
  'context.loadError': 'Could not load this task’s context.',
  'context.retry': 'Try again',
  'context.notFound': 'This task has no context to show.',
  'context.compactedAfter':
    'The CLI compacted the context after this request, so the window now holds less than shown.',
  'context.turnActive':
    'The latest run is still in progress; newer requests appear as they finish.',
  'context.live': 'Live occupancy',
  'context.liveNotCollected': 'Not collected',
  'context.liveDetail': 'No agent CLI here streams how full its window is right now.',
  'context.peak': 'Largest request',
  'context.peakDetail': 'Run {turn}',
  'context.requests': 'Model requests',
  'context.requestsDetail': '{count} more by subagents, in their own contexts',
  'context.point': 'Request {index} · run {turn} · {tokens}',
  'context.delta': '{delta} from the previous request',
  'context.cacheSplit': '{read} cached · {write} written · {uncached} uncached',
  'context.output': '{tokens} output',
  'context.openStep': 'Open step',
  'context.openTurn': 'Open run',
  'context.compactionTurn': 'Run {turn}',
  'context.trigger.auto': 'Automatic',
  'context.trigger.manual': 'Manual',
  'context.trigger.threshold': 'At the threshold',
  'context.trigger.overflow': 'On overflow',
  'context.trigger.unknown': 'Trigger not reported',
  'context.compactionObserved': 'Requests observed around it: {before} → {after}',
  'context.compactionUnknownOutcome':
    'Stored before outcomes were recorded: whether it finished is not known.',
  'context.change.afterCompaction': 'after a compaction',
  'context.empty': 'No model request sizes are recorded for this task.',
} as const;
