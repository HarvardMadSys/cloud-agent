import type { Page } from '@playwright/test';
import type { ConfigurationChange } from '../src/lib/api/adminConfiguration';
import { SET_UP, settingsServer } from '../src/test/settings';

type States = Parameters<typeof settingsServer>[0];

const errorOf = (code: string, message: string, settings: object[]) => ({
  detail: { error: { type: code, code, message, settings } },
});

/** The configuration endpoint, over the settings that the control plane publishes. */
export class SettingsServer {
  private readonly server: ReturnType<typeof settingsServer>;
  /** What was saved, in order. */
  saved: ConfigurationChange['documents'][number]['changes'][] = [];
  /** Every save that was asked for, also one that was refused. */
  requests: ConfigurationChange[] = [];
  /** Why the next save is refused, and at which setting. */
  refusal: { key: string; message: string } | null = null;

  constructor(
    states: States = {},
    documents: Record<string, object> = {},
    setup?: Parameters<typeof settingsServer>[2],
  ) {
    this.server = settingsServer(states, documents, setup);
  }

  /** Everything is set up from now on. */
  setUp() {
    this.server.needs(SET_UP);
  }

  valueOf(key: string) {
    return this.server.read().documents.application?.settings[key]?.value;
  }

  /** Another administrator saves `changes`. */
  changeElsewhere(
    changes: ConfigurationChange['documents'][number]['changes'],
    document: ConfigurationChange['documents'][number]['document'] = 'application',
    note?: string,
  ) {
    this.server.save({ note, documents: [{ document, reviewed_revision: 0, changes }] });
  }

  async route(page: Page) {
    await page.route('**/api/admin/agent/configuration', async (route) => {
      if (route.request().method() !== 'PUT') return route.fulfill({ json: this.server.read() });
      const change = route.request().postDataJSON() as ConfigurationChange;
      this.requests.push(change);
      if (this.refusal) {
        const { key, message } = this.refusal;
        this.refusal = null;
        const json = errorOf('settings_refused', message, [
          { document: 'application', key, message },
        ]);
        return route.fulfill({ status: 422, json });
      }
      const changed = this.server.changedSince(change);
      if (changed.length) {
        const json = errorOf('configuration_changed', 'Changed meanwhile.', changed);
        return route.fulfill({ status: 409, json });
      }
      this.saved.push(...change.documents.map(({ changes }) => changes));
      return route.fulfill({ json: this.server.save(change) });
    });
    await page.route('**/api/admin/agent/configuration/history?*', (route) => {
      const { searchParams } = new URL(route.request().url());
      const [document, key] = [searchParams.get('document'), searchParams.get('key')];
      const limit = Number(searchParams.get('limit') ?? 20);
      const before = Number(searchParams.get('before') ?? Infinity);
      const json =
        document && key
          ? this.server.historyOf({ document, key }, { before, limit })
          : this.server.history(document, limit);
      return route.fulfill({ json });
    });
  }
}
