'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_DIVIDER,
  MENU_EMPTY,
  MENU_FOOTER_ACTION,
  MENU_ROW_STATIC,
  MENU_SCROLL,
  MENU_SEARCH,
  MENU_SEARCH_INPUT,
  MENU_SURFACE,
} from '@/components/ui/menuStyles';
import { SkillSwitch } from '../skills/SkillDialog';
import type { McpChoice } from './useComposerMcp';
import { ErrorText } from '@/components/ui/ErrorText';

// Which servers this one task may call, chosen the same way the servers
// themselves are listed elsewhere: by label, with a switch.
//
// Connecting a server and letting a task call it are two separate decisions,
// which is why nothing here is on by default — the control plane reads an
// omitted selection as none rather than as "all of them".

/** A list shorter than this shows whole, so it needs no search field. */
const SEARCH_FROM = 6;

function ServerMark({ label }: { label: string }) {
  return (
    <span
      aria-hidden="true"
      className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-surface-muted text-[12px] font-semibold uppercase text-muted"
    >
      {label.trim().slice(0, 1) || '?'}
    </span>
  );
}

/** No server yet: adding one is the only thing to do here, so it is the main action. */
function NoServers() {
  const t = useT();
  return (
    <div className="flex flex-col items-center gap-3 px-2.5 py-5 text-center">
      <p className="text-[13px] text-secondary">{t('attach.mcpEmpty')}</p>
      <Link
        href="/settings/plugins"
        className="ui-button ui-button-primary min-h-9 text-[13px] [@media(pointer:coarse)]:min-h-11"
      >
        {t('attach.mcpAdd')}
      </Link>
    </div>
  );
}

/** Tool permissions, and adding a server once the list above is known not to offer it. */
function SubmenuFooter({
  onPermissions,
  addServer,
}: {
  onPermissions?: () => void;
  addServer: boolean;
}) {
  const t = useT();
  if (!onPermissions && !addServer) return null;
  return (
    <>
      <div className={`${MENU_DIVIDER} m-0`} role="presentation" />
      <div className="p-1.5">
        {onPermissions ? (
          <button type="button" onClick={onPermissions} className={MENU_FOOTER_ACTION}>
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.8}
              aria-hidden="true"
              className="h-4 w-4"
            >
              <path strokeLinecap="round" d="M4 7h10M18 7h2M4 17h4M12 17h8" />
              <circle cx="16" cy="7" r="2" />
              <circle cx="10" cy="17" r="2" />
            </svg>
            {t('attach.mcpPermissions')}
          </button>
        ) : null}
        {addServer ? (
          <Link href="/settings/plugins" className={MENU_FOOTER_ACTION}>
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.8}
              aria-hidden="true"
              className="h-4 w-4"
            >
              <path strokeLinecap="round" d="M12 5v14M5 12h14" />
            </svg>
            {t('attach.mcpAdd')}
          </Link>
        ) : null}
      </div>
    </>
  );
}

export function McpSubmenu({
  choices,
  loading,
  error,
  onToggle,
  onRetry,
  onPermissions,
  embedded = false,
}: {
  embedded?: boolean;
  /** Opens this conversation's per-tool Allow and Deny; absent hides it. */
  onPermissions?: () => void;
  choices: McpChoice[];
  loading: boolean;
  error: string | null;
  onToggle: (choice: McpChoice, on: boolean) => void;
  onRetry: () => void;
}) {
  const t = useT();
  const [query, setQuery] = useState('');
  // Once shown the field stays until the submenu closes: a list that shrinks
  // must not take it from under the text or the focus in it.
  const [searchable, setSearchable] = useState(false);
  if (!searchable && choices.length >= SEARCH_FROM) setSearchable(true);
  const empty = !loading && !error && choices.length === 0;
  const shown = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return choices;
    return choices.filter((choice) => choice.connection.label.toLowerCase().includes(needle));
  }, [choices, query]);

  return (
    <div
      className={`flex max-h-[320px] flex-col overflow-hidden ${embedded ? 'w-full' : `w-[280px] ${MENU_SURFACE}`}`}
    >
      {searchable ? (
        <div className={`${MENU_SEARCH} !m-0 rounded-none border-0 border-b border-border`}>
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            aria-label={t('attach.mcpSearch')}
            placeholder={t('attach.mcpSearch')}
            className={MENU_SEARCH_INPUT}
          />
        </div>
      ) : null}

      <div className={MENU_SCROLL}>
        {loading ? (
          <p role="status" className={MENU_EMPTY}>
            {t('common.loading')}
          </p>
        ) : error ? (
          <div className="px-2 py-3">
            <ErrorText className="text-[13px]">{error}</ErrorText>
            <button
              type="button"
              onClick={onRetry}
              className="mt-1.5 text-[12.5px] text-secondary underline"
            >
              {t('attach.mcpRetry')}
            </button>
          </div>
        ) : empty ? (
          <NoServers />
        ) : shown.length === 0 ? (
          <p className={MENU_EMPTY}>{t('attach.mcpNoMatch')}</p>
        ) : (
          <ul>
            {shown.map((choice) => (
              <li key={choice.connection.id} className={MENU_ROW_STATIC}>
                <ServerMark label={choice.connection.label} />
                <span className="min-w-0 flex-1">
                  <span
                    className="block truncate text-[13px] font-medium text-foreground"
                    title={choice.connection.label}
                  >
                    {choice.connection.label}
                  </span>
                  <span
                    className={`block truncate text-[12px] ${
                      choice.error ? 'text-status-warning' : 'text-secondary'
                    }`}
                  >
                    {choice.busy
                      ? t('common.loading')
                      : (choice.error ??
                        t(choice.toolCount === 1 ? 'attach.mcpToolsOne' : 'attach.mcpTools', {
                          count: choice.toolCount,
                        }))}
                  </span>
                  {choice.error || choice.blocked ? (
                    <Link
                      href="/settings/plugins"
                      className="ui-focus-ring block w-fit text-[12px] text-secondary underline"
                    >
                      {t('attach.mcpManage')}
                    </Link>
                  ) : null}
                </span>
                {choice.blocked ? null : (
                  <SkillSwitch
                    label={choice.connection.label}
                    checked={choice.selected}
                    busy={choice.busy}
                    onChange={(on) => onToggle(choice, on)}
                  />
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      <SubmenuFooter
        onPermissions={onPermissions}
        addServer={choices.length > 0 || Boolean(error)}
      />
    </div>
  );
}
