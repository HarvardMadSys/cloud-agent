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
  // How it came out.
  'step.edits.one': '{count} edit',
  'step.edits.other': '{count} edits',
  'step.editsFailed': '{edits}, {failed} failed: {reason}',
  'step.lines.one': '{count} line',
  'step.lines.other': '{count} lines',
  'step.files.one': '{count} file',
  'step.files.other': '{count} files',
  'step.inBackground': 'Started in the background',
  'step.running': 'Running',
  'step.exitCode': 'Exit code {code}',

  // An open step (`steps/StepRow.tsx`).
  'step.evidence': 'Details of {title}',
  'step.showEarlier': 'Show {count} earlier lines',
  'step.showAllLines': 'Show all {count} lines',
  'step.showOtherEdits.one': 'Show the other edit',
  'step.showOtherEdits.other': 'Show the other {count} edits',
  'step.showLess': 'Show less',
  'step.inTrajectory': 'Open in Trajectory',

  // A stretch of work as Compact's one line (`steps/WorkStretch.tsx`).
  'stretch.steps.one': '{count} step',
  'stretch.steps.other': '{count} steps',
  'stretch.failed': '{steps}, {failed} failed',
  'stretch.recovered': '{steps}, {failed} failed and recovered',
  'stretch.liveAfter': '{status}, after {steps}',
  'stretch.notes': 'Agent notes',

  'reasoning.open': 'Agent reasoning: {line}',
});
