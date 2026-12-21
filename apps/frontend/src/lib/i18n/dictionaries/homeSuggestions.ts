// The home page's suggestions for the next request (`UserHomeInsights`): the
// panel, and each suggestion the server makes, worded here from its id and
// count so that it reads in the reader's language. The server words them in
// English (`cloud_agent/insights/work_insights.py`); keep the two in step. A
// suggestion's `starter` is what its chip puts in the task box, for the owner
// to finish.

export const homeSuggestionsEn = {
  'home.suggestions.title': 'Suggestions for your next request',
  'home.suggestions.description':
    'Practical ways to improve your requests, based on your recent activity across projects.',
  'home.suggestions.loading': 'Loading your suggestions…',
  'home.suggestions.error': 'Could not load your suggestions. You can still start a task.',
  'home.suggestions.empty': 'Suggestions will appear when your activity provides enough context.',
  'home.suggestions.retry': 'Retry suggestions',
  // A suggestion's chip describes itself with its reason and its advice.
  'home.suggestion.tip': '{reason} {action}',
  // What a chip the page does not know yet puts in the box: its title.
  'home.suggestion.starter': '{title}: ',
  'home.suggestion.acceptanceChecks.title': 'Make success explicit',
  'home.suggestion.acceptanceChecks.reason.one':
    '{count} recent change request did not include clear success checks.',
  'home.suggestion.acceptanceChecks.reason.other':
    '{count} recent change requests did not include clear success checks.',
  'home.suggestion.acceptanceChecks.action':
    'Include the expected behavior and one edge case in your next change request.',
  'home.suggestion.acceptanceChecks.starter': 'Expected behavior: ',
  'home.suggestion.verification.title': 'Ask for verification',
  'home.suggestion.verification.reason.one':
    '{count} recent change request did not mention verification.',
  'home.suggestion.verification.reason.other':
    '{count} recent change requests did not mention verification.',
  'home.suggestion.verification.action':
    'Name the relevant test or check command and ask the agent to report its result.',
  'home.suggestion.verification.starter': 'Verify with: ',
  'home.suggestion.reproduction.title': 'Include a failure reproduction',
  'home.suggestion.reproduction.reason.one':
    '{count} recent request mentioned failures without reproduction steps.',
  'home.suggestion.reproduction.reason.other':
    '{count} recent requests mentioned failures without reproduction steps.',
  'home.suggestion.reproduction.action':
    'Provide the triggering input, steps to reproduce, and expected versus actual behavior.',
  'home.suggestion.reproduction.starter': 'Steps to reproduce: ',
  'home.suggestion.reviewScope.title': 'Give reviews a clear scope',
  'home.suggestion.reviewScope.reason.one':
    'You requested reviews or audits in {count} recent message.',
  'home.suggestion.reviewScope.reason.other':
    'You requested reviews or audits in {count} recent messages.',
  'home.suggestion.reviewScope.action':
    'Name the files or pull request and the risks you want the review to examine.',
  'home.suggestion.reviewScope.starter': 'Review scope: ',
};
