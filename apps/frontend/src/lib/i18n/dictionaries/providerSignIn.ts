// Signing in with the deployment's identity provider: the Continue button on
// the sign-in and sign-up pages, the page the provider sends the browser back
// to, and the provider's row on the Account page. `{name}` is the provider's
// name as the deployment configured it.

export const providerSignInEn = {
  'providerSignIn.continue': 'Continue with {name}',
  'providerSignIn.leaving': 'Opening {name}…',
  // One sentence around a link to the Terms: before it, the link, after it.
  'providerSignIn.termsBefore': 'By continuing with {name}, you agree to the',
  'providerSignIn.termsLink': 'Terms of Service',
  'providerSignIn.termsAfter': '.',
  'providerSignIn.or': 'or',
  'providerSignIn.existingHint':
    'Have an account here already? Sign in below and link {name} from your Account page instead, so you do not get a second account.',
  'providerSignIn.startFailed': 'Could not start signing in with {name}. Try again.',
  // The sign-up page where only the provider can make the account.
  'providerSignIn.signupDescription': 'Create your account by continuing with {name}.',

  'providerSignIn.finishing': 'Finishing signing in…',
  'providerSignIn.finishingLink': 'Linking your account…',
  'providerSignIn.failedTitle': 'Could not sign in',
  'providerSignIn.linkFailedTitle': 'Could not link the account',
  'providerSignIn.incomplete':
    'This page was opened without the details the sign-in provider sends back. Start again.',
  'providerSignIn.denied': 'The sign-in provider did not sign you in. Start again to continue.',
  'providerSignIn.expired': 'This sign-in expired or was already used. Start again.',
  'providerSignIn.refused': 'The sign-in provider could not confirm who you are. Start again.',
  'providerSignIn.unavailable':
    'The sign-in provider cannot be reached right now. Try again in a few minutes, or sign in another way.',
  'providerSignIn.signupClosed':
    'No account here is linked to the account you signed in with, and new accounts cannot be created right now. Sign in another way, or ask an administrator.',
  'providerSignIn.identityLinked':
    'The account you signed in with is already linked to another account here. To use that account, sign out and continue with the provider again.',
  'providerSignIn.alreadyLinked':
    'This account is already linked to an account at the sign-in provider. Unlink it on your Account page first.',
  'providerSignIn.accountChanged': 'Your account changed while this was in progress. Start again.',
  'providerSignIn.notOffered': 'Signing in with this provider is not available right now.',
  'providerSignIn.finishFailed': 'Could not finish signing in. Try again.',
  'providerSignIn.backToAccount': 'Back to Account',

  'providerSignIn.linked': 'Linked',
  'providerSignIn.notLinked': 'Not linked',
  'providerSignIn.link': 'Link',
  'providerSignIn.linkName': 'Link a {name} account',
  'providerSignIn.linkExplain':
    'Confirm it is you, then sign in at {name}. The {name} account you sign in with is linked to this one, and can then sign in to it.',
  'providerSignIn.linkContinue': 'Continue to {name}',
  'providerSignIn.linkStartFailed': 'Could not start linking. Try again.',
  'providerSignIn.linkedNotice': '{name} is linked. You can now continue with {name} to sign in.',
  'providerSignIn.unlink': 'Unlink',
  'providerSignIn.unlinkName': 'Unlink {name}',
  'providerSignIn.unlinkExplain':
    'Continue with {name} will no longer sign in to this account, and its other sessions are signed out. You can link it again later.',
  'providerSignIn.unlinked': '{name} is unlinked. This account’s other sessions were signed out.',
  'providerSignIn.lastMethod':
    'Add a phone number, or an email address and a password, first: without them this account could not sign in.',
  'providerSignIn.notLinkedNow': 'This account is not linked any more.',
  // A provider-only account proves itself by a recent sign-in with its provider.
  'providerSignIn.signInAgain': 'Sign in again with {name}',
} as const;
