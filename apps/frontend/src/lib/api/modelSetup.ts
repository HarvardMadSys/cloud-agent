// Setting up the sign-in provider's models, which takes a while and says how far it is. Kept out of
// `modelConnections.ts`, which every page that starts or shows a task loads first.

import { worded } from '@/lib/utils/errors';
import { fetchWithProgress } from './progressAnswer';
import { modelChecks, type ModelCheckState } from './modelConnectionEdits';
import {
  connectionJson,
  MODEL_SIGN_IN,
  SIGN_IN_REFUSALS,
  type ModelSignInResult,
} from './modelConnections';
import { jsonRequest } from './request';

/** Refused: another setup of the owner's, in another tab or before a reload, still runs. */
export const SETUP_RUNNING = 'model_sign_in_in_progress';

/**
 * `key`: the provider is asked for the owner's key. `models`: each model is checked with it. The
 * connection can be used from the first model in `saved` on.
 */
export type SetupProgress =
  | { stage: 'key' }
  | { stage: 'models'; models: { model: string; state: ModelCheckState }[]; saved: string[] };

function setupProgress(data: Record<string, unknown>): SetupProgress | null {
  if (data.stage === 'key') return { stage: 'key' };
  if (data.stage !== 'models') return null;
  const models = Object.entries(modelChecks(data)).map(([model, state]) => ({ model, state }));
  const saved = Array.isArray(data.saved) ? data.saved : [];
  return { stage: 'models', models, saved: saved.filter((model) => typeof model === 'string') };
}

async function setUp(
  path: string,
  init: RequestInit,
  onProgress: (progress: SetupProgress) => void,
): Promise<ModelSignInResult> {
  const answer = fetchWithProgress(`${MODEL_SIGN_IN}${path}`, init, (data) => {
    const progress = setupProgress(data);
    if (progress) onProgress(progress);
  });
  return connectionJson<ModelSignInResult>(await answer).catch(worded(SIGN_IN_REFUSALS));
}

/** Has the provider make the owner's account. */
export function createModelAccount(
  onProgress: (progress: SetupProgress) => void,
): Promise<ModelSignInResult> {
  return setUp('/account', { method: 'POST' }, onProgress);
}

/** Exchanges what the provider sent back. Works once per state. */
export function finishModelSignIn(
  code: string,
  state: string,
  onProgress: (progress: SetupProgress) => void,
): Promise<ModelSignInResult> {
  return setUp('/finish', jsonRequest('POST', { code, state }), onProgress);
}
