// The strings of the not-found screen (`PageNotFound`). The server sends them with every page, as
// it does the screen, since only Next knows which addresses match none. The browser most often has
// its language's chunk before the screen's own file, and React drops what the server drew when the
// two say different things. `server-only` keeps these imports out of the client bundle.

import 'server-only';

import type { Dictionary } from './translate';
import type { Locale } from './locales';
import { avatarZhCN } from './dictionaries/avatar.zh-CN';
import { notFoundZhCN } from './dictionaries/notFound.zh-CN';

export const NOT_FOUND_STRINGS: Record<Exclude<Locale, 'en'>, Partial<Dictionary>> = {
  'zh-CN': { ...notFoundZhCN, 'composer.nimbo': avatarZhCN['composer.nimbo'] },
};
