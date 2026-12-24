import { createModelAccount, SETUP_RUNNING, type SetupProgress } from '@/lib/api/modelSetup';
import { listModelConnections, type ModelSignInResult } from '@/lib/api/modelConnections';
import { failure } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { announceModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { accountSession } from '../profile/accountResource';
import { setModelSetup, type ModelSetup } from './modelSetup';

/** How long the finished setup is shown before it goes. */
const DONE_MS = 1800;
/** How often, and how long, another tab's setup is looked for. */
const LOOK_MS = 2500;
const LOOK_FOR_MS = 120_000;

/** What a setup reports with: every page draws it, and reads the models again as each is saved. */
function shown(createsAccount: boolean, focus: boolean) {
  const session = accountSession();
  const mine = () => session === accountSession();
  let setup: ModelSetup = { createsAccount, progress: { stage: 'key' }, done: false, focus };
  let saved = 0;
  const put = (next: Partial<ModelSetup>) => {
    if (!mine()) return;
    setup = { ...setup, ...next };
    setModelSetup({ setup });
  };
  put({});
  return {
    mine,
    anySaved: () => saved > 0,
    tell(progress: SetupProgress) {
      put({ progress });
      if (progress.stage !== 'models' || progress.saved.length <= saved || !mine()) return;
      saved = progress.saved.length;
      announceModelConnectionsChanged();
    },
    finish() {
      put({ done: true });
      if (mine()) announceModelConnectionsChanged();
      const last = setup;
      setTimeout(() => {
        if (last === setup && mine()) setModelSetup({});
      }, DONE_MS);
    },
  };
}

/** Waits for the setup that another tab, or this one before a reload, has running. */
async function follow(
  baseUrl: string,
  mine: () => boolean,
  tell: (progress: SetupProgress) => void,
): Promise<boolean> {
  tell({ stage: 'models', models: [], saved: [] });
  const until = Date.now() + LOOK_FOR_MS;
  while (Date.now() < until && mine()) {
    const list = await listModelConnections().catch(() => null);
    const made = list?.connections.find((connection) => connection.base_url === baseUrl);
    if (made) {
      tell({
        stage: 'models',
        models: made.models.map((model) => ({ model, state: 'checked' })),
        saved: made.models,
      });
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, LOOK_MS));
  }
  return false;
}

/**
 * Runs `work`, showing how far it is. A setup whose answer is lost once a model is saved has
 * worked, and answers null.
 */
export async function showSetup(
  createsAccount: boolean,
  focus: boolean,
  work: (tell: (progress: SetupProgress) => void) => Promise<ModelSignInResult>,
): Promise<ModelSignInResult | null> {
  const show = shown(createsAccount, focus);
  try {
    const result = await work(show.tell);
    show.finish();
    return result;
  } catch (cause) {
    if (show.anySaved()) {
      show.finish();
      return null;
    }
    if (show.mine()) setModelSetup({});
    throw cause;
  }
}

/** One click: the provider at `baseUrl` makes the account. A failure is shown, and thrown. */
export async function setUpModels(baseUrl: string, focus: boolean): Promise<void> {
  const show = shown(true, focus);
  try {
    await createModelAccount(show.tell);
  } catch (cause) {
    const running = cause instanceof APIError && cause.code === SETUP_RUNNING;
    const made = show.anySaved() || (running && (await follow(baseUrl, show.mine, show.tell)));
    if (!made) {
      if (show.mine()) {
        setModelSetup({ failure: { message: failure(cause, 'modelSignIn.setUpFailed'), focus } });
        // A failed answer may still have saved.
        announceModelConnectionsChanged();
      }
      throw cause;
    }
  }
  show.finish();
}
