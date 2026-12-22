'use client';

// What a request sent ahead of the conversation, as the member's request meter measured it: sizes
// estimated from characters, since the platform stores neither text. Without a measurement each row
// says it was not recorded.

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import type { MeasuredPrefixApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import { shareText } from './DashCard';
import { labelOf, swatchOf } from './palette';

/** A part's name; its mark is dashed when nothing measured it. */
function Label({
  category,
  measured,
  count,
}: {
  category: string;
  measured: boolean;
  count?: string;
}) {
  const { t } = useLocale();
  const mark = measured ? swatchOf(category).bg : 'border border-dashed border-muted';
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${mark}`} />
      <span className={measured ? 'truncate text-foreground' : 'text-secondary'}>
        {t(labelOf(category))}
      </span>
      {count ? <span className="tabular-nums text-foreground">{count}</span> : null}
    </span>
  );
}

/**
 * It opens to what is known: the text's measured size, and that the platform never stores the text.
 */
function SystemPromptRow({ prefix, total }: { prefix: MeasuredPrefixApi | null; total: number }) {
  const { t, locale } = useLocale();
  const [open, setOpen] = useState(false);
  let known = t('dashboard.notRecordedTip');
  if (prefix) {
    const size = {
      chars: prefix.system_chars.toLocaleString(locale),
      parts: prefix.system_parts.toLocaleString(locale),
    };
    known =
      prefix.system_parts === 1
        ? t('dashboard.browser.prefix.systemMeasuredOne', size)
        : t('dashboard.browser.prefix.systemMeasured', size);
  }
  return (
    <li title={t(prefix ? 'dashboard.browser.prefix.measuredTip' : 'dashboard.notRecordedTip')}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="ui-focus-ring flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left [@media(pointer:coarse)]:min-h-11"
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <span aria-hidden="true" className="text-muted">
            {open ? '▾' : '▸'}
          </span>
          <Label category="system_prompt" measured={prefix !== null} />
        </span>
        {prefix ? (
          <Size tokens={prefix.system_tokens} total={total} />
        ) : (
          <span className="text-muted">{t('dashboard.notRecorded')}</span>
        )}
      </button>
      {open ? (
        <div className="border-t border-border px-2 pb-2 text-[12px] text-secondary">
          <p className="mt-1">{known}</p>
          <p className="mt-1">{t('dashboard.browser.prefix.systemNoText')}</p>
        </div>
      ) : null}
    </li>
  );
}

/** A measured row's size, with its share of the ledger. */
function Size({ tokens, total }: { tokens: number; total: number }) {
  return (
    <span className="shrink-0 tabular-nums text-foreground">
      {formatTokens(tokens)}
      {total ? <span className="ml-1.5">{shareText(tokens, total)}</span> : null}
    </span>
  );
}

function ToolSchemasRow({ prefix, total }: { prefix: MeasuredPrefixApi; total: number }) {
  const { t, locale } = useLocale();
  const [open, setOpen] = useState(false);
  const count = t('dashboard.browser.prefix.tools', {
    count: prefix.tool_count.toLocaleString(locale),
  });
  return (
    <li title={t('dashboard.browser.prefix.measuredTip')}>
      <button
        type="button"
        aria-expanded={open}
        disabled={prefix.tools.length === 0}
        onClick={() => setOpen(!open)}
        className="ui-focus-ring flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left [@media(pointer:coarse)]:min-h-11"
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <span aria-hidden="true" className="text-muted">
            {open ? '▾' : '▸'}
          </span>
          <Label category="tool_schemas" measured count={count} />
        </span>
        <Size tokens={prefix.tool_tokens} total={total} />
      </button>
      {open ? (
        <div className="border-t border-border px-2 pb-2">
          <p className="mt-1 text-[12px] text-secondary">
            {t('dashboard.browser.prefix.toolList')}
          </p>
          <ul className="mt-1 space-y-0.5">
            {prefix.tools.map((tool, index) => (
              <li key={`${tool.label}-${index}`} className="flex justify-between gap-2">
                <span className="min-w-0 truncate font-mono text-[12px] text-foreground">
                  {tool.label}
                </span>
                <span className="shrink-0 tabular-nums text-foreground">
                  {formatTokens(tool.tokens)}
                </span>
              </li>
            ))}
          </ul>
          {prefix.tools_omitted > 0 ? (
            <p className="mt-1 text-[12px] text-secondary">
              {t('dashboard.browser.prefix.omitted', { count: prefix.tools_omitted })}
            </p>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

export function PrefixRows({
  prefix,
  total,
}: {
  prefix: MeasuredPrefixApi | null | undefined;
  /** The request's ledger estimate, which the rows' shares are of. */
  total: number;
}) {
  const { t } = useLocale();
  if (!prefix) {
    return (
      <>
        <SystemPromptRow prefix={null} total={total} />
        <li
          className="flex items-center justify-between gap-2 px-2 py-1.5"
          title={t('dashboard.notRecordedTip')}
        >
          <Label category="tool_schemas" measured={false} />
          <span className={`text-muted ${TERM_CLASS}`}>{t('dashboard.notRecorded')}</span>
        </li>
      </>
    );
  }
  return (
    <>
      <SystemPromptRow prefix={prefix} total={total} />
      <ToolSchemasRow prefix={prefix} total={total} />
      {prefix.other_prefixes > 0 ? (
        <li className="px-2 py-1 text-[12px] text-muted">
          {t('dashboard.browser.prefix.othersShort', { count: prefix.other_prefixes })}
        </li>
      ) : null}
    </>
  );
}
