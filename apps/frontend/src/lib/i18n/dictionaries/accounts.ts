export const accountsEn = {
  'common.loading': 'Loading…',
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

  'account.login': 'Sign in',
  'signup.stepAccount': 'Account',
  'signup.stepVerify': 'Verify email',
  'signup.stepAccess': 'Get access',
  'account.loginDescription': 'Continue to your workspace.',
  'account.signup': 'Create account',
  'account.email': 'Email',
  'account.password': 'Password',
  'account.confirmPassword': 'Confirm password',
  'account.passwordRules':
    'Use 8–1024 characters, including uppercase and lowercase letters and a number.',
  'account.passwordMismatch': 'Passwords do not match.',
  'account.ruleLength': '8+ characters',
  'account.ruleUpper': 'Uppercase',
  'account.ruleLower': 'Lowercase',
  'account.ruleNumber': 'Number',
  'account.showPassword': 'Show password',
  'account.backLogin': 'Back to sign in',
  'account.signingIn': 'Signing in…',
  'account.saving': 'Submitting…',
  'account.resend': 'Resend verification email',
  'account.forgot': 'Forgot password?',
  'account.sendLink': 'Send email',
  'account.checkEmail': 'Check your email',
  'account.signupSent':
    'If this email can be registered, a verification link is on its way. After verifying, sign in to submit your application. If you already have an account, sign in or reset your password.',
  // Mail to a listed administrator address or `domains` domain shows no code, and an
  // answer to sign-up must not tell which addresses those are, so no text promises one.
  'account.signupSentCode':
    'If this email can be registered, a verification email with a link is on its way. Open the link, or, if the email shows a code, enter it below. After verifying, sign in to submit your application. If you already have an account, sign in or reset your password.',
  'account.mailSent':
    'If this account is eligible, an email is on its way. Check your inbox and spam folder.',
  'account.mailUnavailable':
    'This deployment cannot send email, so it cannot send this link. Ask the service administrator for help.',
  'account.resetPassword': 'Reset password',
  'account.verifyEmail': 'Verify email',
  'account.verifyDescription': 'Confirm this email address to finish creating your account.',
  'account.verifyDone': 'Email verified. Sign in to apply for {app_name} access.',
  'account.verifyNeedsPassword':
    'Enter the password you chose for this account, or open the link in the email in the browser you signed up or signed in with. Forgot the password? Reset it by email: the reset link works in any browser and verifies this address too.',
  'account.resetDone':
    'Password updated. Previous sessions have been signed out. Sign in with your new password.',
  'account.missingToken': 'This link is incomplete. Request a new email and open its link.',
  'account.missingTokenCode':
    'This link is incomplete. If the email shows a code, enter it instead, or request a new email.',
  'account.emailCode': 'Code from the email',
  'account.emailCodeHint':
    'Open the link in the verification email, or, if the email shows a code, enter it here.',
  'account.emailCodeNeedsPassword':
    'Enter the password you chose for this account with the code, or enter the code in the browser you signed up or signed in with. Forgot the password? Reset it by email: the reset link works in any browser and verifies this address too.',
  'account.emailCodeInvalid':
    'That code is not valid. Enter the code from the latest verification email, or open its link. After five wrong tries, request a new email.',
  'account.emailCodeLinkOnly':
    'A code cannot verify this address. Open the link in the latest verification email, or request a new email and open its link.',
  'account.newLink': 'Request a new link',
  'account.unavailable': 'Account registration unavailable',
  'account.registrationClosed':
    'This deployment does not currently offer local account registration.',
  'account.signout': 'Sign out',
  'waitlist.title': '{app_name} access',
  'waitlist.description': 'Your account is ready. Agent access is reviewed separately.',
  'waitlist.status.not_applied': 'Apply for access',
  'waitlist.status.pending': 'Waiting for review',
  'waitlist.status.approved': 'Access approved',
  'waitlist.status.rejected': 'Application declined',
  'waitlist.status.revoked': 'Access withdrawn',
  'waitlist.body.not_applied':
    'Tell us how you plan to use {app_name}. An administrator will review your application.',
  'waitlist.body.pending':
    'Your application has been received. You can sign in here to check its status.',
  'waitlist.body.approved': 'You can now use {app_name}. Configure your model connection to begin.',
  'waitlist.body.rejected': 'You can update your use case and submit a new application.',
  'waitlist.body.revoked':
    'New Agent work is blocked. You can submit a new application for review.',
  'waitlist.purpose': 'How will you use {app_name}?',
  'waitlist.purposeHint': 'Optional · up to 2,000 characters. Do not include secrets.',
  'waitlist.apply': 'Submit application',
  'waitlist.reapply': 'Submit a new application',
  'waitlist.refresh': 'Refresh status',
  'waitlist.openAgent': 'Open {app_name}',
  'waitlist.loadFailed': 'Could not load your application. Try refreshing its status.',
  'integrations.refused.busy':
    'Earlier connection changes are still in progress. Nothing was changed. Try again in a minute.',
  'integrations.refused.connectBusy':
    'Earlier connection changes are still in progress. Nothing was changed. Start connecting again in a minute.',
  'integrations.refused.expired': 'The source-control authorization expired or is invalid.',
  'integrations.refused.failed':
    'The source-control authorization could not be completed. Please try again.',
} as const;
