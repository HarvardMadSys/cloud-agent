import { useEffect, useRef, useState } from 'react';

import { ListHead } from '@/components/features/admin/list/ListHead';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { MenuButton } from '@/components/ui/MenuButton';
import { saveFile } from '@/lib/saveFile';
import { getErrorMessage } from '@/lib/utils/errors';

import { FINE_PRINT } from '../console';
import { number } from '../shared';
import { auditCsv, auditJson, collectAuditRows, EXPORT_LIMIT, exportFilename } from './exportRows';
import { auditFiltersFromQuery, auditQuery } from './filters';
import { readRecordNames } from './useRecordNames';

type Format = 'csv' | 'json';

type ExportState =
  | { kind: 'idle' }
  | { kind: 'reading'; read: number }
  | { kind: 'naming'; read: number }
  | { kind: 'saved'; count: number; truncated: boolean; filename: string }
  | { kind: 'failed'; message: string };

const TYPES: Record<Format, string> = {
  csv: 'text/csv;charset=utf-8',
  json: 'application/json',
};

function rows(count: number): string {
  return count === 1 ? '1 row' : `${number(count)} rows`;
}

function ExportStatus({ state }: { state: ExportState }) {
  if (state.kind === 'reading') return <>Reading rows… {number(state.read)} so far.</>;
  if (state.kind === 'naming') return <>Read {rows(state.read)}. Waiting for the names…</>;
  if (state.kind === 'failed') {
    return <span className="text-status-error">Export failed: {state.message}</span>;
  }
  if (state.kind === 'saved')
    return state.truncated ? (
      <>
        Exported the newest {rows(state.count)} to {state.filename}. More rows match: narrow the
        filters, such as the dates, to export older ones.
      </>
    ) : (
      <>
        Exported {rows(state.count)} to {state.filename}.
      </>
    );
  return null;
}

/**
 * The page's title, and at its end the button that saves the rows the filters match. How that goes
 * is said beside the button, and under the title on a phone.
 */
export function AuditHead({
  query,
  since,
}: {
  /** The filters, as the address has them. Another query ends what an export has to say. */
  query: string;
  /** Where the period of the rows on screen begins, once there are any. */
  since: string | null | undefined;
}) {
  const account = useSignedInAccount();
  const [state, setState] = useState<ExportState>({ kind: 'idle' });
  const [asked, setAsked] = useState(query);
  if (asked !== query) {
    setAsked(query);
    setState({ kind: 'idle' });
  }
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), [query]);

  async function run(format: Format) {
    const controller = new AbortController();
    request.current = controller;
    setState({ kind: 'reading', read: 0 });
    try {
      const filters = auditQuery(auditFiltersFromQuery(query));
      const rowsAsked = since === undefined ? filters : { ...filters, since };
      const collected = await collectAuditRows(rowsAsked, controller.signal, (read) => {
        if (!controller.signal.aborted) setState({ kind: 'reading', read });
      });
      if (controller.signal.aborted) return;
      const { entries } = collected;
      setState({ kind: 'naming', read: entries.length });
      const { names, definitions } = await readRecordNames(account, entries, controller.signal);
      if (controller.signal.aborted) return;
      const filename = exportFilename(format);
      const text =
        format === 'csv'
          ? auditCsv(entries, definitions, names)
          : auditJson(collected, rowsAsked, definitions, names);
      saveFile(new Blob([text], { type: TYPES[format] }), filename);
      setState({
        kind: 'saved',
        count: entries.length,
        truncated: collected.truncated,
        filename,
      });
    } catch (cause) {
      if (controller.signal.aborted) return;
      setState({ kind: 'failed', message: getErrorMessage(cause) });
    }
  }

  const reading = state.kind === 'reading' || state.kind === 'naming';
  return (
    <div className="relative flex flex-col gap-1">
      <ListHead
        title="Audit log"
        beside
        actions={
          <MenuButton
            label="Export"
            note={`The rows these filters match, newest first, up to ${number(EXPORT_LIMIT)}.`}
            busy={reading}
            items={[
              { label: 'CSV', name: 'Export CSV', onSelect: () => void run('csv') },
              { label: 'JSON', name: 'Export JSON', onSelect: () => void run('json') },
            ]}
          />
        }
      />
      <p
        role="status"
        className={`${FINE_PRINT} empty:-mt-1 sm:absolute sm:right-28 sm:top-0 sm:flex sm:min-h-9 sm:max-w-md sm:flex-wrap sm:items-center sm:justify-end sm:gap-x-2 sm:text-right sm:empty:mt-0`}
      >
        <ExportStatus state={state} />
        {reading ? (
          <button
            type="button"
            onClick={() => {
              request.current?.abort();
              setState({ kind: 'idle' });
            }}
            className="ui-button ui-button-ghost ml-1 !px-2 text-xs [@media(pointer:fine)]:min-h-7"
          >
            Cancel
          </button>
        ) : null}
      </p>
    </div>
  );
}
