// What the first turn of the owner's first conversation says, and never says
// again: what the run's milestones mean (`conversation/StatusRows.tsx`), and
// that the first pull request is ready (`job-detail/RunOutcome.tsx`). The
// Getting started checklist is in `./gettingStarted.ts`.

export const firstRunEn = {
  'firstRun.started':
    'The agent runs in the cloud and keeps going if you close this page. A blue dot appears next to the task when it finishes.',
  'firstRun.preparing':
    'Creating an isolated sandbox for this task. The first run is slower; later runs reuse it.',
  'firstRun.checkedOut':
    'Your repository is cloned into the sandbox. The agent only edits this copy.',
  'firstRun.workspaceCreated':
    'The sandbox starts from an empty folder. Nothing is cloned, and nothing is published.',
  'firstRun.doneTitle': 'Your first pull request is ready',
  'firstRun.doneBody':
    'Review it on GitHub; merging is up to you. Want changes? Reply below and ask the agent to push them to the PR.',
};
