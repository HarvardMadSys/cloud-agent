// The Command Executions section: what the agent ran, how each run ended and
// which programs it leaned on. Four kinds of number stay apart: a settled
// count with its own denominator, a summed duration labelled cumulative (not
// session wall time), a program count with its share, and a duration that
// exists only where the record carried or bracketed one.

export const commandExecutionsEn = {
  'executions.title': 'Command Executions',
  'executions.note': 'What the agent ran, from its recorded calls and results.',
  'executions.search': 'Filter commands…',
  'executions.searchLabel': 'Filter commands by text, working directory or program',
  'executions.programSearch': 'Filter programs…',
  'executions.programSearchLabel': 'Filter programs',
  'executions.filter': 'Show one kind of execution',
  'executions.filter.all': 'All',
  'executions.filter.failed': 'Failed',
  'executions.filter.slow': 'Slow',
  'executions.filter.background': 'Background',
  'executions.filter.slowTip': 'A command at or over {cutoff} is slow.',
  'executions.sort': 'Sort the list',
  'executions.sort.latest': 'Latest',
  'executions.sort.slowest': 'Slowest',
  'executions.sortTip': 'Newest first, or by measured duration (slowest first).',

  'executions.rail.summary': 'Summary',
  'executions.rail.summaryTip':
    'Cumulative totals over the executions this read covered, independent of the filters.',
  'executions.rail.settled': 'settled executions',
  'executions.rail.failed': 'failed',
  'executions.rail.failedTip': 'failed ÷ settled; running and unknown are not in the denominator.',
  'executions.rail.cumulative': 'cumulative duration',
  'executions.rail.cumulativeTip':
    'The sum of the durations actually available, not the session’s wall time.',
  'executions.rail.background': 'background',
  'executions.rail.programs': 'Programs · {count}',
  'executions.rail.programsScope':
    'Runs per program across the covered executions; the head after launchers, assignments and cd. Unresolvable heads group under shell.',
  'executions.rail.programTip': 'Filter the list to {name}',
  'executions.rail.programTipOn': 'Clear the {name} filter',
  'executions.rail.attention': 'Attention',
  'executions.rail.show': 'Details',
  'executions.rail.hide': 'Hide details',
  'executions.rail.slowest': 'Slowest',
  'executions.rail.failing': 'Failing',
  'executions.rail.repeats': 'Repeats',
  'executions.rail.bgRuns': 'Background',
  'executions.rail.noAttention': 'Nothing stands out in these executions.',

  'executions.status.running': 'Running',
  'executions.status.completed': 'Completed',
  'executions.status.failed': 'Failed',
  'executions.status.unknown': 'Unknown',
  'executions.status.unknownTip':
    'No result was recorded and the attempt is no longer running; the outcome is not known.',
  'executions.exit': 'exit {code}',
  'executions.toolError': 'tool error',
  'executions.noExit': 'no exit code recorded',
  'executions.background': 'background',
  'executions.superseded': 'From an attempt a retry replaced',
  'executions.turnAttempt': 'T{turn} · A{attempt}',
  'executions.turnAttemptTip': 'Turn {turn}, attempt {attempt} (a retry is another attempt).',
  'executions.duration.recorded': '{duration}',
  'executions.duration.events': '{duration}',
  'executions.duration.eventsTip':
    'Call to result as the platform received them; includes harness lag and can overstate parallel calls.',
  'executions.duration.none': 'no timing recorded',

  'executions.openStep': 'Open step',
  'executions.openTurn': 'Open turn',
  'executions.expand': 'Show {command}',
  'executions.collapse': 'Hide details',
  'executions.details.command': 'Command',
  'executions.details.cwd': 'Recorded working directory',
  'executions.details.result': 'Result',
  'executions.details.noOutput': 'The result carried no text output.',
  'executions.details.truncated':
    'The stored text is clipped; shorter text was kept, so this is not all of it.',
  'executions.details.loadFull': 'Load the full result',
  'executions.details.loadMore': 'Load more',
  'executions.details.loading': 'Loading…',
  'executions.details.loadFailed': 'The full result could not be loaded.',
  'executions.details.characters': '{count} characters',
  'executions.details.commandTruncated': 'The recorded command is longer than shown.',
  'executions.details.fields': 'Execution details',

  'executions.empty': 'No commands are recorded for this conversation yet.',
  'executions.noMatch': 'No commands match the current filters.',
  'executions.loadError': 'Command executions could not be read.',
  'executions.retry': 'Try again',
  'executions.coverage': 'Covering the newest {covered} of {total} recorded executions.',
  'executions.coverageAll': '{total} recorded executions.',
  'executions.coveragePartial':
    'Some results were not read within the bound, so a late outcome may be missing.',
  'executions.coverageCopied':
    '{count} fork-copied turns are another conversation’s commands and are not counted here.',
  'executions.unsupported':
    'Command format not recognized for: {runtimes}. Those executions are not shown.',
  'executions.page.showMore': 'Show more',
  'executions.page.range': 'Showing {from}–{to} of {total}.',
  'executions.page.more': '{count} more match.',
};
