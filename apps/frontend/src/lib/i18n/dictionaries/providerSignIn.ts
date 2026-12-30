import { english } from '../english';

export const providerSignInEn = english({
  'providerSignIn.continue': 'Continue with {name}',
  'providerSignIn.leaving': 'Opening {name}…',
  // One sentence around a link to the Terms.
  'providerSignIn.termsBefore': 'By continuing with {name}, you agree to the',
  'providerSignIn.termsLink': 'Terms of Service',
  'providerSignIn.termsAfter': '.',
  'providerSignIn.existingHint':
    'Have an account here already? Sign in to it first, then link {name} on your Account page.',
  'providerSignIn.startFailed': 'Could not start signing in with {name}. Try again.',

  'providerSignIn.finishing': 'Finishing signing in…',
  'providerSignIn.finishingLink': 'Linking your account…',
  'providerSignIn.failedTitle': 'Could not sign in',
  'providerSignIn.linkFailedTitle': 'Could not link the account',
  'providerSignIn.incomplete':
    'This page was opened without the details the sign-in provider sends back. Start again.',
  'providerSignIn.denied': 'The sign-in provider did not sign you in. Start again to continue.',
  'providerSignIn.expired': 'This sign-in expired or was already used. Start again.',
  'providerSignIn.refused': 'The sign-in provider could not confirm who you are. Start again.',
  'providerSignIn.accountUnavailable':
    'The sign-in provider does not let that account sign in. Ask the provider about it, or sign in another way.',
  'providerSignIn.unavailable':
    'The sign-in provider cannot be reached right now. Try again in a few minutes, or sign in another way.',
  'providerSignIn.signupClosed':
    'No account here is linked to the account you signed in with, and new accounts cannot be created right now. Sign in another way, or ask an administrator.',
  'providerSignIn.notLinkedHere':
    'No account here is linked to the account you signed in with. Sign in to your account here another way, then link it on your Account page.',
  'providerSignIn.identityLinked':
    'The account you signed in with is already linked to another account here. To use that account, sign out and continue with the provider again. To link it to this one instead, delete that account first.',
  'providerSignIn.identityInUse':
    'The account you signed in with is already linked to another account here. To link it to this one instead, unlink it there first. If that account has no other way to sign in, add one before you unlink, or ask an administrator.',
  'providerSignIn.identityNotAccepted':
    'The account you signed in with is linked to another account here whose access was turned down or withdrawn, so it stays linked there. Sign out and continue with the provider to apply again with that account, or ask an administrator.',
  'providerSignIn.identityOutOfUse':
    'The account you signed in with is linked to an account here that is closed or suspended. An administrator can restore that account, or erase it so that you can link to this one.',
  'providerSignIn.alreadyLinked':
    'This account is already linked to an account at the sign-in provider. Unlink it on your Account page first.',
  'providerSignIn.accountChanged': 'Your account changed while this was in progress. Start again.',
  'providerSignIn.notOffered': 'Signing in with this provider is not available right now.',
  'providerSignIn.finishFailed': 'Could not finish signing in. Try again.',
  'providerSignIn.backToAccount': 'Back to Account',

  'providerSignIn.linked': 'Linked',
  'providerSignIn.notLinked': 'Not linked',
  'providerSignIn.link': 'Link',
  'providerSignIn.linkName': 'Link an account at {name}',
  'providerSignIn.linkExplain':
    'Confirm it is you, then sign in at {name} with the account to link. It can then sign in to this one.',
  'providerSignIn.linkContinue': 'Continue to {name}',
  'providerSignIn.linkStartFailed': 'Could not start linking. Try again.',
  'providerSignIn.linkedNotice': '{name} is linked. You can now continue with {name} to sign in.',
  'providerSignIn.modelsLabel': '{name} models',
  'providerSignIn.modelsGiven': 'Use the linked account',
  'providerSignIn.modelsNeeded': 'Not allowed yet',
  'providerSignIn.allow': 'Allow',
  'providerSignIn.allowName': 'Allow models from {name}',
  'providerSignIn.allowExplain':
    'Confirm it is you, then sign in at {name} with the linked account and allow it to run your models here. They will use its credit.',
  'providerSignIn.open': 'Open account',
  'providerSignIn.openName': 'Open your {name} account',
  'providerSignIn.openExplain':
    'Confirm it is you. If this account was made for you, {name} then asks for your email and a password, so you can sign in there too.',
  'providerSignIn.openFailed': 'Could not open your account. Try again.',
  'providerSignIn.unlink': 'Unlink',
  'providerSignIn.unlinkName': 'Unlink {name}',
  'providerSignIn.unlinkExplain':
    'Continue with {name} will no longer sign in to this account, and its other sessions are signed out. You can link it again later.',
  'providerSignIn.unlinked': '{name} is unlinked. This account’s other sessions were signed out.',
  'providerSignIn.lastMethod':
    'Add an email address and a password first, or a phone number where phone sign-in is offered: without them this account could not sign in.',
  'providerSignIn.notLinkedNow': 'This account is not linked any more.',
  'providerSignIn.signInAgain': 'Sign in again with {name}',
} as const);
