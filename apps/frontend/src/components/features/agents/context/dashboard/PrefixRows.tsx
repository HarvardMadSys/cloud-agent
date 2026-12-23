'use client';

// What a request sent ahead of the conversation, as the member's request meter measured it: sizes
// estimated from characters, since the platform stores neither text. Without a measurement each row
// says it was not recorded.

import type { RefObject } from 'react';
import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import type { MeasuredPrefixApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import { useLoadWhen } from '@/lib/onDemand';
import { DeferredMcpSessionPanel } from '../../mcp/DeferredMcpSessionPanel';
import { signedTokens } from '../contextPresent';
import { shareText } from './DashCard';
import { labelOf, swatchOf } from './palette';
import { PartRow } from './PartRow';

interface PrefixRowProps {
  prefix: MeasuredPrefixApi | null;
  /** What the compared request measured; null without one, or where nothing measured it. */
  before: MeasuredPrefixApi | null;
  /** The request's ledger estimate, which the rows' shares are of. */
  total: number;
  /** The largest part's size, which the lines under the rows are drawn to. */
  largest: number;
  open: boolean;
  onToggle: () => void;
}

/** The numbers of a measured row, or that nothing measured it. */
function useSize(
  { prefix, before, total, largest }: PrefixRowProps,
  key: 'system_tokens' | 'tool_tokens',
) {
  const { t } = useLocale();
  const tokens = prefix?.[key] ?? null;
  if (tokens === null) {
    return {
      title: t('dashboard.notRecordedTip'),
      tokens: <span className={TERM_CLASS}>{t('dashboard.notRecorded')}</span>,
      length: 0,
    };
  }
  return {
    title: t('dashboard.browser.prefix.measuredTip'),
    change:
      before && before[key] !== tokens ? signedTokens(tokens - before[key], formatTokens) : null,
    tokens: formatTokens(tokens),
    share: shareText(tokens, total),
    length: tokens / Math.max(1, largest),
  };
}

/**
 * It opens to what is known: the text's measured size, and that the platform never stores the text.
 */
export function SystemPromptRow(props: PrefixRowProps) {
  const { prefix, open, onToggle } = props;
  const { t, locale } = useLocale();
  const size = useSize(props, 'system_tokens');
  let known = t('dashboard.notRecordedTip');
  if (prefix) {
    const counts = {
      chars: prefix.system_chars.toLocaleString(locale),
      parts: prefix.system_parts.toLocaleString(locale),
    };
    known =
      prefix.system_parts === 1
        ? t('dashboard.browser.prefix.systemMeasuredOne', counts)
        : t('dashboard.browser.prefix.systemMeasured', counts);
  }
  return (
    <PartRow
      part="system_prompt"
      glideKey="system_prompt"
      bg={prefix ? swatchOf('system_prompt').bg : null}
      name={t(labelOf('system_prompt'))}
      open={open}
      onToggle={onToggle}
      {...size}
    >
      <div className="space-y-1 text-secondary">
        <p>{known}</p>
        <p>{t('dashboard.browser.prefix.systemNoText')}</p>
      </div>
    </PartRow>
  );
}

/** The dialog of the task's per-tool Allow and Deny, and where focus returns when it closes. */
export interface PermissionsLink {
  open: () => void;
  button: RefObject<HTMLButtonElement>;
}

/**
 * Opens the task's per-tool Allow and Deny: a denied tool's schema is no longer sent once the agent
 * has read its tool list again.
 */
function ToolPermissions({ open, button }: PermissionsLink) {
  const { t } = useLocale();
  useLoadWhen(true, DeferredMcpSessionPanel);
  return (
    <button
      ref={button}
      type="button"
      onClick={open}
      className="ui-focus-ring rounded ui-link [@media(pointer:coarse)]:min-h-11"
    >
      {t('attach.mcpPermissions')}
    </button>
  );
}

/** It opens to the tools by size, where the meter kept them. */
export function ToolSchemasRow({
  permissions,
  ...props
}: PrefixRowProps & { permissions?: PermissionsLink }) {
  const { prefix, open, onToggle } = props;
  const { t, locale } = useLocale();
  const size = useSize(props, 'tool_tokens');
  const tools = prefix?.tools ?? [];
  return (
    <PartRow
      part="tool_schemas"
      glideKey="tool_schemas"
      bg={prefix ? swatchOf('tool_schemas').bg : null}
      name={t(labelOf('tool_schemas'))}
      detail={
        prefix
          ? t('dashboard.browser.prefix.tools', { count: prefix.tool_count.toLocaleString(locale) })
          : undefined
      }
      action={permissions ? <ToolPermissions {...permissions} /> : null}
      open={open && tools.length > 0}
      onToggle={tools.length > 0 ? onToggle : undefined}
      {...size}
    >
      <p className="text-secondary">{t('dashboard.browser.prefix.toolList')}</p>
      <ul className="mt-1.5 space-y-1">
        {tools.map((tool, index) => (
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
      {prefix && prefix.tools_omitted > 0 ? (
        <p className="mt-1.5 text-secondary">
          {t('dashboard.browser.prefix.omitted', { count: prefix.tools_omitted })}
        </p>
      ) : null}
    </PartRow>
  );
}

/** That the run's requests also sent prefixes of another kind, which no row counts. */
export function OtherPrefixes({ prefix }: { prefix: MeasuredPrefixApi | null | undefined }) {
  const { t } = useLocale();
  if (!prefix || prefix.other_prefixes <= 0) return null;
  return (
    <p className="mt-2 text-[12px] text-muted">
      {t('dashboard.browser.prefix.othersShort', { count: prefix.other_prefixes })}
    </p>
  );
}
