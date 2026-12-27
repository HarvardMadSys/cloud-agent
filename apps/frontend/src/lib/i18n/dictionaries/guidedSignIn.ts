import { english } from '../english';

export const guidedSignInEn = english({
  'subscription.signInHint':
    '{agent} uses your {account} plan. Your sign-in lasts until the sandbox stops and this service never receives it.',
  'subscription.signInHintKept':
    'The official {agent} CLI runs in an isolated sandbox. Your sign-in is encrypted. You can forget it under Settings → Models.',
  'subscription.signInKept': 'The sign-in is kept, encrypted, for your other tasks.',
  'subscription.signInOther': 'Follow the steps the terminal shows.',
  'subscription.signInClaude':
    'Open the link the terminal shows, sign in to Claude, and paste the code Claude gives you into the terminal.',
  'subscription.signInCodex':
    'Open the link the terminal shows and enter its code. If ChatGPT refuses, first allow device code sign-in in ChatGPT’s security settings.',
  'subscription.signInGrok':
    'Open the link the terminal shows, sign in to Grok, and enter the code from the terminal.',
  'subscription.signInMuse':
    'Open the link the terminal shows, sign in with your Meta account, and approve the code.',
  'subscription.signInAntigravity':
    'Open the link the terminal shows, sign in with your Google account, and paste the code Google gives you into the terminal.',
  'subscription.guidedDialogSubtitle': 'Connect {agent} to your {account} plan for future tasks.',
  'subscription.guidedStarting': 'Starting {agent} sign-in…',
  'subscription.guidedSaving': 'Saving your {account} sign-in…',
  'subscription.guidedDone': 'Signed in to {account}',
  'subscription.guidedCodeLabel': 'One-time code',
  'subscription.guidedCopy': 'Copy',
  'subscription.guidedCopied': 'Copied',
  'subscription.guidedClose': 'Close',
  'subscription.guidedCancel': 'Cancel',
  'subscription.guidedCopyAndOpen': 'Copy code & open {account} ↗',
  'subscription.guidedOpen': 'Open {account} to sign in ↗',
  'subscription.guidedCodeCopied': 'Code copied to clipboard',
  'subscription.guidedCodexDeviceAuthNote':
    'If ChatGPT refuses device sign-in, enable Device code sign-in in ChatGPT’s Security settings first.',
  'subscription.guidedWaiting': 'Waiting for confirmation in {account}…',
  'subscription.guidedStepOpen': '1. Sign in at {account} and copy the code it shows',
  'subscription.guidedStepPaste': '2. Paste the authorization code from {account}',
  'subscription.guidedPastePlaceholder': 'Paste authorization code…',
  'subscription.guidedSubmit': 'Continue',
  'subscription.guidedSubmitting': 'Sending…',
  'subscription.guidedShowTerminal': 'View terminal output',
  'subscription.guidedHideTerminal': 'Hide terminal output',
  'subscription.guidedStartFailed': 'Could not start sign-in. Try again.',
  'subscription.guidedExitedError':
    '{agent} sign-in did not complete. Check the terminal output and try again.',
  'subscription.guidedReplaced':
    'This sign-in ended because you started another one. Finish that one, or try again here.',
  'subscription.guidedBeingReplaced':
    'This sign-in is ending because you started another one. Try again in a moment.',
  'subscription.guidedSaveFailed': 'Could not save your {account} sign-in. Try again.',
});
