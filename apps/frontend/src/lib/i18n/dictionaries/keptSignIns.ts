import { english } from '../english';

export const keptSignInsEn = english({
  'subscription.signInAgain': 'Sign in again',
  'subscription.keptTitle': 'Your subscriptions',
  'subscription.keptDescription':
    'Run supported agents on your own vendor plan using their official CLIs. Kept sign-ins are encrypted for your tasks and can be forgotten anytime; per-task sign-ins stay only in each task’s sandbox memory.',
  'subscription.keptItem': '{agent} · your {account} plan',
  'subscription.keptPerTaskNote':
    'Credentials stay only in each task’s sandbox memory (never stored by this service).',
  'subscription.keptNotSignedInNote': 'Sign in once so new {agent} tasks start ready to run.',
  'subscription.keptSignedInNote': 'Encrypted sign-in is synced across your {agent} tasks.',
  'subscription.keptForget': 'Forget',
  'subscription.keptForgetLabel': 'Forget your {account} sign-in for {agent}',
  'subscription.keptForgetFailed': 'The sign-in could not be forgotten. Try again.',
  'subscription.keptNone': 'No sign-ins are kept for your tasks now.',
});
