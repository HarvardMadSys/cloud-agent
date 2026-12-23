import { english } from '../english';

export const chatStepsEn = english({
  // What a step did (`steps/stepReading.ts`).
  'step.run': 'Run {command}',
  'step.read': 'Read {file}',
  'step.list': 'List {file}',
  'step.create': 'Create {file}',
  'step.write': 'Write {file}',
  'step.edit': 'Edit {file}',
  'step.delete': 'Delete {file}',
  'step.search': 'Search for {query}',
  'step.fetch': 'Fetch {url}',
  'step.webSearch': 'Search the web for {query}',
  'step.ask': 'Ask “{question}”',
  'step.askSeveral': 'Ask {count} questions',
  'step.chosen': 'chosen',
  // How it came out.
  'step.edits.one': '{count} edit',
  'step.edits.other': '{count} edits',
  'step.editsFailed': '{edits}, {failed} failed: {reason}',
  'step.lines.one': '{count} line',
  'step.lines.other': '{count} lines',
  'step.files.one': '{count} file',
  'step.files.other': '{count} files',
  'step.firstLines.one': 'First line',
  'step.firstLines.other': 'First {count} lines',
  'step.firstFiles.one': 'First file',
  'step.firstFiles.other': 'First {count} files',
  'step.firstResults.one': 'First result',
  'step.firstResults.other': 'First {count} results',
  'step.testsPassed': '{count} passed',
  'step.testsFailed': '{count} failed',
  'step.testsMixed': '{failed} failed, {passed} passed',
  'step.inBackground': 'Started in the background',
  'step.backgroundFinished': 'Finished in the background',
  'step.backgroundFailed': 'Failed in the background',
  'step.backgroundStopped': 'Stopped in the background',
  'step.running': 'Running',
  'step.exitCode': 'Exit code {code}',

  // An open step (`steps/StepRow.tsx`).
  'step.subagentTool': 'Subagent tool',
  'step.delegatedBy': 'Delegated by {id}',
  'step.evidence': 'Details of {title}',
  'step.showEarlier': 'Show {count} earlier lines',
  'step.showAllLines': 'Show all {count} lines',
  'step.showStoredLines': 'Show all {count} stored lines',
  'step.showOtherEdits.one': 'Show the other edit',
  'step.showOtherEdits.other': 'Show the other {count} edits',
  'step.showLess': 'Show less',
  'step.editNumber': 'Edit {number} of {count}',
  'step.outputCut': 'The stored output was cut short. This is not all of it.',
  'step.inTrajectory': 'Open in Trajectory',
  'step.inTrajectoryOf': 'Open in Trajectory: {title}',

  // The last line of a long group of steps (`steps/StepGroup.tsx`).
  'group.more.one': '{count} more step',
  'group.more.other': '{count} more steps',
  'group.failed': '{count} failed',
  'group.fewer': 'Show fewer steps',

  // A stretch of work as Compact's one line (`steps/WorkStretch.tsx`).
  'stretch.steps.one': '{count} step',
  'stretch.steps.other': '{count} steps',
  'stretch.failed': '{steps}, {failed} failed',
  'stretch.recovered': '{steps}, {failed} failed and recovered',
  'stretch.liveAfter': '{status}, after {steps}',
  'stretch.notes': 'Agent notes',

  // A subagent's row (`steps/SubagentStep.tsx`).
  'subagentStep.background': 'Started in the background',

  'reasoning.open': 'Agent reasoning: {line}',
});
