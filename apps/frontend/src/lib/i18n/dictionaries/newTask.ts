// The New task page (`composer/TaskComposer.tsx`): its heading and placeholder,
// the project picker, branch, agent and Run, the three steps shown on a first
// visit, and the notice that asks for repository access
// (`composer/ConnectSourceControl.tsx`). Choosing a model is in
// `./modelSelection.ts`, and a conversation's own composer in `./composer.ts`.

export const newTaskEn = {
  'composer.heading': 'What shall we build?',
  // Under the heading for a returning reader; a first visit's line says more.
  'composer.subheading': 'Describe it. The agent does the work in its own sandbox.',
  'composer.subheadingFirstVisit':
    'Describe a task. The agent works on a copy of your repository in an isolated sandbox, and opens a pull request when you ask.',
  'composer.subheadingTemporary':
    'Describe a task. The agent works in an isolated sandbox that starts empty.',
  'composer.placeholder': 'Describe a task',
  'composer.repository': 'Project',
  'composer.repositoryPlaceholder': 'Select project',
  'composer.repositorySearch': 'Search repositories…',
  'composer.repositoryEmpty': 'No repositories yet.',
  'composer.repositoryNoMatch': 'Nothing matches “{query}”.',
  'composer.repositoryMissing': 'A repository appears here once the GitHub App has access to it.',
  'composer.repositoryCreate': 'Create on GitHub',
  'composer.repositoryConfigure': 'Configure repository access',
  'composer.repositoryRefresh': 'Refresh',
  'composer.repositoryRefreshing': 'Refreshing…',
  'composer.repositoryUnavailable':
    '{repo} is not available to you. Choose another repository, or configure repository access.',
  'composer.chooseRepository': 'Choose a project first',
  'composer.branch': 'Branch',
  'composer.agent': 'Agent',
  'composer.run': 'Run',
  'composer.starting': 'Starting…',
  'composer.runTitle': 'Run — ⏎ to send, ⇧⏎ for a new line',
  'composer.keyboardHint': 'Enter to run · Shift + Enter for a new line',
  'composer.workflowRepository': 'Choose a repository and branch, or Scratch for an empty sandbox.',
  'composer.workflowAgent': 'Select the coding agent and model you want to work with.',
  'composer.workflowReviewTitle': 'Review',
  'composer.workflowReview': 'Follow progress, review the changes, and continue the task.',
  'composer.loadConfigFailed': 'could not load config',
  'composer.startFailed': 'could not start the task',

  'connect.titleTemporarilyUnavailable': 'GitHub is temporarily unavailable',
  'connect.titleRepositories': 'Give the GitHub App access to a repository',
  'connect.bodyRepositories':
    'GitHub is connected. Choose which repositories — your own or an organization’s — the agent may work on.',
  'connect.actionRepositories': 'Configure repository access',
  'connect.leaving': 'Opening GitHub…',
  'connect.bodyTemporarilyUnavailable':
    'Repository access will come back on its own. Try again in a minute.',
};
