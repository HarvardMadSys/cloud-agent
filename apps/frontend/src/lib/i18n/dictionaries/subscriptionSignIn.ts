// An agent on its owner's own vendor subscription: the new-task composer's
// mode for it, how its models read in the pickers, and the sign-in that runs
// the agent's own login in the chat's sandbox (the Terminal tab of the chat's
// workspace), the same sign-in offered on a turn that failed for want of it,
// and the sign-ins a deployment keeps for the owner's chats (Settings → Models).

export const subscriptionSignInEn = {
  'subscription.modeOffer': 'Have your own plan with an agent’s vendor?',
  'subscription.modeUse': 'Run on your own subscription',
  'subscription.modeTitle': 'Your own subscription',
  'subscription.modeDescription':
    'The agent runs on your own plan with its vendor, not on a model connection.',
  'subscription.modeDescriptionNamed':
    'The agent runs on your own plan with its vendor, not on {name}.',
  'subscription.modeSignInFirst':
    'You sign in before the agent starts: once you send, the chat opens on the agent’s own login in its Terminal tab, and your message runs as soon as you are signed in.',
  'subscription.modeSignInFirstNamed':
    'You sign in to {account} before {agent} starts: once you send, the chat opens on {agent}’s own login in its Terminal tab, and your message runs as soon as you are signed in.',
  'subscription.modeSignedIn':
    'Your {account} sign-in for {agent} is kept for your chats, so your message runs at once.',
  'subscription.modeLeave': 'Use a model connection instead',
  'subscription.modeLeaveNamed': 'Use {name} instead',
  'subscription.choice': '{model} · your {account} plan',
  'subscription.choiceUnknown': '{model} · your own subscription',
  'subscription.signIn': 'Sign in to {account}',
  'subscription.signInHint':
    'This chat runs {agent} on your own {account} plan. Sign in with {agent}’s own login, which runs here as this chat’s agent. The sign-in stays in this chat’s sandbox, and this service never receives it. It lasts while the sandbox runs: after the sandbox stops, sign in here again.',
  'subscription.signInHintKept':
    'This chat runs {agent} on your own {account} plan. Sign in with {agent}’s own login, which runs here as this chat’s agent. This service keeps the sign-in, encrypted, for your other chats: sign in once, and they start signed in too. To have it deleted, forget it under Settings → Models.',
  'subscription.signInClaude':
    'Open the link it prints, sign in to Claude, and paste the code Claude shows into the terminal.',
  'subscription.signInCodex':
    'Open the link it prints and enter the code it shows. If ChatGPT refuses, first allow device code sign-in in ChatGPT’s security settings.',
  'subscription.signInGrok':
    'Open the link it prints, sign in to Grok, and enter the code it shows.',
  'subscription.signInMuse':
    'Open the link it prints, sign in with your Meta account, and approve the code it shows.',
  'subscription.signInAntigravity':
    'Open the link it prints, sign in with your Google account, and paste the code Google shows into the terminal.',
  'subscription.startTitle': 'Sign in to {account} to start {agent}',
  'subscription.startRuns':
    'Finish signing in in the Terminal tab: your message runs as soon as you are signed in.',
  'subscription.failedTitle': '{agent} is not signed in to {account} in this chat',
  'subscription.failedResends': 'Sign in, and your message is sent again once you are signed in.',
  'subscription.failedSendAgain': 'Sign in, then send your message again.',
  'subscription.failedSendAgainFiles':
    'Sign in, then send your message again, attaching its files again.',
  'subscription.resendChanged':
    'You are signed in. Your message was not sent again: the conversation has moved on since it failed.',
  'subscription.resendFailed':
    'You are signed in, but your message could not be sent again. Send it again.',
  'subscription.keptTitle': 'Sign-ins kept for your chats',
  'subscription.keptDescription':
    'You signed in to these with an agent’s own login in one of your chats. This service keeps that sign-in, encrypted, so that your other chats on the agent start signed in. Forget one to have it deleted: each chat that still holds it drops it when its agent next starts, and you sign in there again.',
  'subscription.keptItem': '{agent} · your {account} plan',
  'subscription.keptForget': 'Forget',
  'subscription.keptForgetLabel': 'Forget your {account} sign-in for {agent}',
  'subscription.keptForgetFailed': 'The sign-in could not be forgotten. Try again.',
  'subscription.keptNone': 'No sign-ins are kept for your chats now.',
} as const;
