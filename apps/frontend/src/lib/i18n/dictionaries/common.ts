export const commonEn = {
  'common.loading': 'Loading…',
  'common.about': 'About {name}',
  'common.moreInformation': 'More information',
  'common.retry': 'Retry',
  'common.opensInNewTab': '(opens in a new tab)',
  'common.refreshFailed': 'Refresh failed — showing the last successful read.',
  'common.failed': 'Something went wrong. Try again.',
  'common.partFailed': 'This part could not be loaded. Check your connection, or reload the page.',
  'common.networkError': 'Network error. Please check your connection.',
  // By the status of a response that is not JSON (`ERROR_MESSAGES`).
  'common.tooManyRequests': 'Too many requests. Please try again later',
  'common.timedOut': 'Request timeout. Please try again',
  'common.unavailable': 'Service temporarily unavailable. Please try again shortly',
  'common.serverError': 'Server error. Please try again in a moment',
  'common.unknownError': 'An unknown error occurred. Please try again',
  // Beside a table wider than its page.
  'common.nextColumns': 'Show the next columns',
  'common.remainingColumns': 'Show the remaining columns',
  'common.firstColumns': 'Back to the first columns',
  'integrations.refused.busy':
    'Earlier connection changes are still in progress. Nothing was changed. Try again in a minute.',
  'integrations.refused.connectBusy':
    'Earlier connection changes are still in progress. Nothing was changed. Start connecting again in a minute.',
  'integrations.refused.expired': 'The source-control authorization expired or is invalid.',
  'integrations.refused.failed':
    'The source-control authorization could not be completed. Please try again.',
} as const;
