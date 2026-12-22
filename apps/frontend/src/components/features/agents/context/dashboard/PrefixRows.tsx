'use client';

// The Context Browser's system prompt and tool schemas rows: what the request
// sent ahead of the conversation, as the member's request meter measured it
// (`composition.prefix`). Sizes only, estimated from characters; the platform
// stores neither text. Both count in the request's ledger (`requestLedger`), so
// each row shows its share of it. Without a measurement (as for a CLI on its
// vendor's own host) each row says it was not recorded. The system prompt row
// opens to say so in words, since there is no text to show.

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import type { MeasuredPrefixApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import { shareText } from './DashCard';
import { labelOf, swatchOf } from './palette';

function NotRecordedRow({ category }: { category: string }) {
  const { t } = useLocale();
  return (
    <li
      className="flex items-center justify-between gap-2 px-2 py-1.5"
      title={t('dashboard.notRecordedTip')}
    >
      <span className="flex items-center gap-1.5">
        <span
          aria-hidden="true"
          className="h-2 w-2 shrink-0 rounded-full border border-dashed border-muted"
        />
        <span className="text-secondary">{t(labelOf(category))}</span>
      </span>
      <span className={`text-muted ${TERM_CLASS}`}>{t('dashboard.notRecorded')}</span>
    </li>
  );
}

/**
 * The system prompt's row. It opens to what is known about the text: its
 * measured size, or that nothing measured it, and that the platform never
 * stores the text itself.
 */
function SystemPromptRow({ prefix, total }: { prefix: MeasuredPrefixApi | null; total?: number }) {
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
          {prefix ? (
            <Label category="system_prompt" />
          ) : (
            <span className="flex items-center gap-1.5">
              <span
                aria-hidden="true"
                className="h-2 w-2 shrink-0 rounded-full border border-dashed border-muted"
              />
              <span className="text-secondary">{t(labelOf('system_prompt'))}</span>
            </span>
          )}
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

function Label({ category, count }: { category: string; count?: string }) {
  const { t } = useLocale();
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      <span
        aria-hidden="true"
        className={`h-2 w-2 shrink-0 rounded-full ${swatchOf(category).bg}`}
      />
      <span className="truncate text-foreground">{t(labelOf(category))}</span>
      {count ? <span className="tabular-nums text-foreground">{count}</span> : null}
    </span>
  );
}

/** A measured row's size, with its share of the ledger when one is given. */
function Size({ tokens, total }: { tokens: number; total?: number }) {
  return (
    <span className="shrink-0 tabular-nums text-foreground">
      {formatTokens(tokens)}
      {total ? <span className="ml-1.5">{shareText(tokens, total)}</span> : null}
    </span>
  );
}

function ToolSchemasRow({ prefix, total }: { prefix: MeasuredPrefixApi; total?: number }) {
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
          <Label category="tool_schemas" count={count} />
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

/** The two rows every request carries beside its conversation. */
export function PrefixRows({
  prefix,
  total,
}: {
  prefix: MeasuredPrefixApi | null | undefined;
  /** The request's ledger estimate, which the rows' shares are of. */
  total?: number;
}) {
  const { t } = useLocale();
  if (!prefix) {
    return (
      <>
        <SystemPromptRow prefix={null} />
        <NotRecordedRow category="tool_schemas" />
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
