import { createModelAccount, SETUP_RUNNING, type SetupProgress } from '@/lib/api/modelSetup';
import { listModelConnections, type ModelSignInResult } from '@/lib/api/modelConnections';
import { failure } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { announceModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';
import { accountSession } from '@/components/features/profile/accountResource';
import { setModelSetup, type ModelSetup } from './modelSetup';

/** How long the finished setup is shown before it goes. */
const DONE_MS = 1800;
/** How often a setup that does not report to this page is looked at, and for how long. */
const LOOK_MS = 2500;
const LOOK_FOR_MS = 120_000;
/** No model joins this long after the last one: a check that gets no answer ends in a minute. */
const QUIET_MS = 75_000;

/** What a setup reports with: every page draws it, and reads the models again as each is saved. */
function shown(createsAccount: boolean, focus: boolean) {
  const session = accountSession();
  const mine = () => session === accountSession();
  let setup: ModelSetup = { createsAccount, progress: { stage: 'key' }, done: false, focus };
  let saved: string[] = [];
  const put = (next: Partial<ModelSetup>) => {
    if (!mine()) return;
    setup = { ...setup, ...next };
    setModelSetup({ setup });
  };
  put({});
  return {
    mine,
    saved: () => saved,
    clear() {
      if (mine()) setModelSetup({});
    },
    tell(progress: SetupProgress) {
      put({ progress });
      if (progress.stage !== 'models' || progress.saved.length <= saved.length) return;
      if (!mine()) return;
      saved = progress.saved;
      announceModelConnectionsChanged();
    },
    /** The connection lists `models` now. Of the others being checked, what was last known. */
    found(models: string[]) {
      const known = setup.progress.stage === 'models' ? setup.progress.models : [];
      const checking = known.map(({ model, state }) => ({
        model,
        state: models.includes(model) ? ('checked' as const) : state,
      }));
      this.tell({ stage: 'models', models: checking, saved: models });
      return checking.length > 0 && checking.every(({ state }) => state === 'checked');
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

/**
 * Follows a setup that goes on at the server without telling this page: another tab's, one from
 * before a reload, or one whose answer was lost. Its connection says which models it has.
 */
async function follow(
  show: ReturnType<typeof shown>,
  baseUrl?: string,
): Promise<'ready' | 'gone' | 'none'> {
  let there = show.saved().length > 0;
  let news = Date.now();
  while (show.mine() && Date.now() - news < (there ? QUIET_MS : LOOK_FOR_MS)) {
    const list = await listModelConnections().catch(() => null);
    const made = list?.connections.find(
      ({ base_url: url, models }) =>
        url === baseUrl || models.some((model) => show.saved().includes(model)),
    );
    if (made) {
      const before = show.saved().length;
      if (show.found(made.models)) return 'ready';
      if (!there || show.saved().length > before) news = Date.now();
      there = true;
    } else if (list && there) {
      return 'gone';
    }
    await new Promise((resolve) => setTimeout(resolve, LOOK_MS));
  }
  return there ? 'ready' : 'none';
}

/**
 * Runs `work`, showing how far it is. A setup whose answer is lost once a model is saved goes on
 * without this page, and answers null at its end.
 */
export async function showSetup(
  createsAccount: boolean,
  focus: boolean,
  work: (tell: (progress: SetupProgress) => void) => Promise<ModelSignInResult>,
  baseUrl?: string,
): Promise<ModelSignInResult | null> {
  const show = shown(createsAccount, focus);
  let result: ModelSignInResult | null = null;
  try {
    result = await work(show.tell);
  } catch (cause) {
    const running = cause instanceof APIError && cause.code === SETUP_RUNNING;
    if (running) show.tell({ stage: 'models', models: [], saved: [] });
    const end = running || show.saved().length ? await follow(show, baseUrl) : 'none';
    if (end === 'none') {
      show.clear();
      throw cause;
    }
    if (end === 'gone') {
      // The owner deleted it meanwhile.
      show.clear();
      if (show.mine()) announceModelConnectionsChanged();
      return null;
    }
  }
  show.finish();
  return result;
}

/** One click: the provider at `baseUrl` makes the account. A failure is shown, and thrown. */
export async function setUpModels(baseUrl: string, focus: boolean): Promise<void> {
  const session = accountSession();
  try {
    await showSetup(true, focus, createModelAccount, baseUrl);
  } catch (cause) {
    if (session === accountSession()) {
      const message = failure(cause, 'modelSignIn.setUpFailed');
      setModelSetup({ failure: { message, focus, at: Date.now() } });
      // A failed answer may still have saved.
      announceModelConnectionsChanged();
    }
    throw cause;
  }
}
