import type { Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';

/** The size of a request's input, or that it was not reported. */
export function requestSize(tokens: number | null, t: Translator): string {
  return tokens === null ? t('context.sizeNotReported') : formatTokens(tokens);
}
