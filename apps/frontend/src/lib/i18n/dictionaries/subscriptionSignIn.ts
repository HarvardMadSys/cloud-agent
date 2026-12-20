// An agent on its owner's own vendor subscription: the new-task composer's
// mode for it (the plan's section of the Model menu, its badge and the line
// under the controls), how its models read in the pickers, and the sign-in
// that runs the agent's own login in the chat's sandbox (the Terminal tab of
// the chat's workspace), the same sign-in offered on a turn that failed for
// want of it, and the sign-ins a deployment keeps for the owner's chats
// (Settings → Models).

export const subscriptionSignInEn = {
  'subscription.plan': 'Your {account} plan',
  'subscription.own': 'Your own plan',
  'subscription.planNote': 'Sign in from the chat’s Terminal tab once it starts.',
  'subscription.planOnly': 'Runs only on your own {account} plan',
  'subscription.modeDescription':
    'The agent runs on your own plan with its vendor, not on a model connection. Once the chat starts, sign in from its Terminal tab with the agent’s own login.',
  'subscription.modeDescriptionNamed':
    'The agent runs on your own plan with its vendor, not on {name}. Once the chat starts, sign in from its Terminal tab with the agent’s own login.',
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
