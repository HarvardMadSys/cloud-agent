// Getting started: the sidebar's row, the checklist under the new-task box and
// the Getting started settings page (`agents/GettingStartedSteps.tsx`). A step
// that leaves for GitHub says first what GitHub will be asked and why; keep
// those sentences in step with what the GitHub App and the GitHub relay allow
// (`cloud_agent/source_control/github_relay_policy.py`). `{app_name}` is the
// deployment's name.

export const gettingStartedEn = {
  'gettingStarted.title': 'Getting started',
  'gettingStarted.progress': '{done}/{total}',
  'gettingStarted.skip': 'Skip',
  'gettingStarted.hidden': 'Hidden. Bring it back in Settings.',
  'gettingStarted.undo': 'Undo',
  'gettingStarted.model': 'Connect a model',
  'gettingStarted.connect': 'Connect GitHub',
  'gettingStarted.repository': 'Grant a repository',
  'gettingStarted.firstTask': 'Run your first task',
  'gettingStarted.stepDone': '{step}, done',
  'gettingStarted.connectAbout':
    'Authorize {app_name} on GitHub so that agents can push branches and open pull requests as you, only in the repository each task works on.',
  'gettingStarted.repositoryAbout':
    'Choose on GitHub which repositories, your own or an organization’s, {app_name} may work on. You can change the choice there at any time.',
  'gettingStarted.continueToGitHub': 'Continue to GitHub',
};
