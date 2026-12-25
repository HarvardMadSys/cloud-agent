export const subscriptionSignInEn = {
  'subscription.plan': 'Your {account} plan',
  'subscription.own': 'Your own plan',
  'subscription.planOnly': 'Runs only on your own {account} plan',
  'subscription.signInAction': 'Sign in',
  'subscription.perTaskSignIn': 'Per-task sign-in',
  'subscription.signedIn': 'Signed in',
  'subscription.planKept':
    'Signed in: your tasks start with the sign-in kept from an earlier sign-in.',
  'subscription.planOnce':
    'Sign in once here or in a task’s Terminal tab. Your later tasks then start signed in.',
  'subscription.planEach':
    'Per-task sign-in: to follow vendor terms, credentials stay in each task’s sandbox memory only. Sign in after you send.',
  'subscription.planUnknown':
    'If {agent} is not signed in yet, you sign in before it starts, in the task’s Terminal tab.',
  'subscription.modeSignInFirst': 'After you send, sign in on the task’s Terminal tab.',
  'subscription.modeSignInFirstNamed':
    'After you send, sign in to {account} on the task’s Terminal tab.',
  'subscription.modeSignInOrAfterNamed': 'or after you send on the task’s Terminal tab.',
  'subscription.modeSignInOnce': 'Sign in once and your later tasks on {agent} start signed in.',
  'subscription.modeSignInEach':
    'Each {agent} task signs in on its own; credentials never leave the task’s sandbox.',
  'subscription.modeSignedIn': 'Signed in to {account}',
  'subscription.modeLeave': 'Use a model connection instead',
  'subscription.modeLeaveNamed': 'Use {name} instead',
  'subscription.choice': '{model} · your {account} plan',
  'subscription.choiceUnknown': '{model} · your own subscription',
  'subscription.signIn': 'Sign in to {account}',
  'conversation.state.signIn': 'Waiting for sign-in',
  'subscription.startTitle': 'Sign in to {account} to start {agent}',
  'subscription.startRuns':
    'Finish signing in in the Terminal tab: your message runs as soon as you are signed in.',
  'subscription.failedTitle': '{agent} is not signed in to {account} in this task',
  'subscription.failedResends': 'Sign in, and your message is sent again once you are signed in.',
  'subscription.failedSendAgain': 'Sign in, then send your message again.',
  'subscription.failedSendAgainFiles':
    'Sign in, then send your message again, attaching its files again.',
  'subscription.resendChanged':
    'You are signed in. Your message was not sent again: the task has moved on since it failed.',
  'subscription.resendFailed':
    'You are signed in, but your message could not be sent again. Send it again.',
} as const;
