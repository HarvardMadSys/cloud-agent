import type { PaletteItem } from '@/components/features/admin/palette/Palette';
import type { ValueReader } from '@/components/features/admin/values/useValueEditor';
import { idOf } from '@/components/features/admin/values/words';
import type { Configuration } from '@/lib/api/adminConfiguration';

import {
  appliesIn,
  catalogueOf,
  governorOf,
  hrefIn,
  savedIn,
  type ServerChoices,
} from '../settings/catalogue';
import { findSettings, type Found } from '../settings/searchSettings';
import { SETTINGS } from '../settings/subjects';
import { FOUND } from './bestFirst';
import { isSettingsPage } from './pagesFound';

/** No name of a server is shown here, nor is one chosen. */
const NO_SERVERS: ServerChoices = { names: new Map(), available: null };

/** Where a setting stands: "Sandboxes settings › Size". There is a page Sandboxes as well. */
function placeOf([subject, ...rest]: string[]): string {
  return [`${subject} settings`, ...rest].join(' › ');
}

/**
 * What finds the settings of `configuration`, as Find a setting does. One that does not apply gives
 * the setting that has to be changed first. `onScreen` has the values with what is not saved, where
 * the settings are on screen.
 */
export function settingsIn(
  configuration: Configuration,
  onScreen: ValueReader = () => undefined,
): (asked: string) => PaletteItem[] {
  const catalogue = catalogueOf(configuration, NO_SERVERS);
  const byId = new Map(catalogue.published.map((field) => [idOf(field), field]));
  const valueOf: ValueReader = (setting) => {
    const field = byId.get(idOf(setting));
    return (
      onScreen(setting) ?? (field && savedIn(configuration, catalogue, NO_SERVERS, field).value)
    );
  };
  const itemOf = (hit: Found): PaletteItem => {
    if ('field' in hit) {
      const { field, former } = hit;
      const href = hrefIn(catalogue, field);
      return { label: field.label, former, href, kind: placeOf(field.path) };
    }
    const { label, href, path } = hit.place;
    // Some have moved to the page that their things are on.
    return { label, href, kind: href.startsWith(SETTINGS) ? placeOf(path.split(' › ')) : path };
  };
  return (asked) =>
    findSettings(catalogue, asked, (field) =>
      appliesIn(catalogue, field, valueOf) ? field : governorOf(catalogue, field, valueOf),
    )
      .filter((hit) => 'field' in hit || !isSettingsPage(hit.place.href))
      .slice(0, FOUND)
      .map(itemOf);
}
