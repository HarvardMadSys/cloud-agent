import '@/lib/i18n/dictionaries/mcpService';
import { ENGLISH } from './english';
import type { TranslationKey, Translator } from './translate';

/** The key of a fixed sentence of the service, within `area`; undefined for any other text. */
export function serviceSentence(text: string, area = 'mcpService.'): TranslationKey | undefined {
  return (Object.keys(ENGLISH) as TranslationKey[]).find(
    (key) => key.startsWith(area) && ENGLISH[key] === text,
  );
}

/** What the service sent, in the reader's language where it is a sentence known here. */
export function serviceText(t: Translator, text: string): string {
  const key = serviceSentence(text);
  return key ? t(key) : text;
}
