'use client';

import { useMemo } from 'react';

import { useLocale } from '@/components/providers';
import { TOKEN_CLASS } from '@/design/colors/code';
import { highlightCode, type CodeToken } from '@/lib/codeHighlight';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

/** Rows rendered at once; the API already caps a preview at 512 KB. */
export const MAX_PREVIEW_LINES = 4000;

export function PreviewLimit() {
  const { locale, t } = useLocale();
  return (
    <p className="px-4 py-3 text-[12px] text-secondary">
      {t('workspaceFiles.previewLimited', {
        count: MAX_PREVIEW_LINES.toLocaleString(LOCALE_HTML_LANG[locale]),
      })}
    </p>
  );
}

/** Plain runs stay bare text so lines read as one string. */
export function TokenLine({ tokens }: { tokens: CodeToken[] }) {
  return (
    <>
      {tokens.map((token, index) =>
        token.kind === 'plain' ? (
          token.text
        ) : (
          <span key={index} className={TOKEN_CLASS[token.kind]}>
            {token.text}
          </span>
        ),
      )}
    </>
  );
}

export function CodeView({ path, content }: { path: string; content: string }) {
  const lines = useMemo(
    () =>
      highlightCode(content, path).map((tokens) => ({
        tokens,
        // A token too long to fit has to break mid-token, or the browser breaks at the indent and
        // leaves the row visibly empty.
        breakAnywhere: /\S{60,}/.test(tokens.map((token) => token.text).join('')),
      })),
    [content, path],
  );
  const shown = lines.slice(0, MAX_PREVIEW_LINES);

  return (
    <div className="py-2 font-mono text-[12px] leading-[1.7]">
      {shown.map(({ tokens, breakAnywhere }, index) => (
        <div key={index} className="flex hover:bg-gray-50 dark:hover:bg-white/5">
          <span aria-hidden="true" className="w-12 shrink-0 select-none pr-4 text-right text-muted">
            {index + 1}
          </span>
          {/* Wrapped continuations hang under the line, as an editor would. */}
          <span
            className={`min-w-0 flex-1 whitespace-pre-wrap pl-6 pr-4 -indent-6 text-gray-700 dark:text-gray-300 ${
              breakAnywhere ? 'break-all' : 'break-words'
            }`}
          >
            {tokens.length ? <TokenLine tokens={tokens} /> : ' '}
          </span>
        </div>
      ))}
      {lines.length > shown.length ? <PreviewLimit /> : null}
    </div>
  );
}
