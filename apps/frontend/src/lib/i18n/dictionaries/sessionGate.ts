// What the gate in front of every signed-in page (`ProtectedRoute`) says when
// it cannot open the page: the service cannot confirm the session, the
// deployment is set up wrong, or it cannot sign anyone in.

export const sessionGateEn = {
  'sessionGate.unavailableTitle': 'Agent temporarily unavailable',
  'sessionGate.unavailable': 'We cannot confirm your access right now. Please try again shortly.',
  'sessionGate.tryAgain': 'Try again',
  'sessionGate.brokenTitle': 'Agent unavailable',
  'sessionGate.configuration':
    'Agent sign-in is not configured correctly. Contact the service administrator.',
  'sessionGate.invalidResponse':
    'Agent returned an unexpected response. Contact the service administrator.',
  'sessionGate.signInUnavailableTitle': 'Sign-in unavailable',
  'sessionGate.signInUnavailable': 'Sign-in is not configured for this deployment.',
  'sessionGate.setup': 'Administrator setup',
} as const;
