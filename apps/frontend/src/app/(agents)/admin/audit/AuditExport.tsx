// Export what the Audit log's filters match, as CSV or JSON, and say how many
// rows went into the file and whether the limit cut it short.

import { useEffect, useRef, useState } from 'react';

import type { AdminAuditLogQuery, HostSettingDefinition } from '@/lib/api/admin';
import { saveFile } from '@/lib/saveFile';
import { getErrorMessage } from '@/lib/utils/errors';

import { FINE_PRINT } from '../console';
import { BUTTON, number } from '../shared';
import {
  auditCsv,
  auditJson,
  collectAuditRows,
  EXPORT_LIMIT,
  exportFilename,
  type CollectedRows,
} from './exportRows';

type Format = 'csv' | 'json';

type ExportState =
  | { kind: 'idle' }
  | { kind: 'reading'; format: Format; read: number }
  | { kind: 'saved'; format: Format; count: number; truncated: boolean; filename: string }
  | { kind: 'failed'; message: string };

const TYPES: Record<Format, string> = {
  csv: 'text/csv;charset=utf-8',
  json: 'application/json',
};

function fileText(
  format: Format,
  collected: CollectedRows,
  query: AdminAuditLogQuery,
  definitions: HostSettingDefinition[],
): string {
  return format === 'csv'
    ? auditCsv(collected.entries, definitions)
    : auditJson(collected, query, definitions);
}

function rows(count: number): string {
  return count === 1 ? '1 row' : `${number(count)} rows`;
}

/** What the export did, or what it is about to do. */
function ExportStatus({ state }: { state: ExportState }) {
  if (state.kind === 'reading') return <>Reading rows… {number(state.read)} so far.</>;
  if (state.kind === 'failed') {
    return <span className="text-status-error">Export failed: {state.message}</span>;
  }
  if (state.kind === 'saved' && state.truncated) {
    return (
      <>
        Exported the newest {rows(state.count)} to {state.filename}. More rows match: narrow the
        filters, such as the dates, to export older ones.
      </>
    );
  }
  if (state.kind === 'saved')
    return (
      <>
        Exported {rows(state.count)} to {state.filename}.
      </>
    );
  return <>The rows these filters match, newest first, up to {number(EXPORT_LIMIT)}.</>;
}

export function AuditExport({
  query,
  definitions,
}: {
  query: AdminAuditLogQuery;
  definitions: HostSettingDefinition[];
}) {
  const [state, setState] = useState<ExportState>({ kind: 'idle' });
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function run(format: Format) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setState({ kind: 'reading', format, read: 0 });
    try {
      const collected = await collectAuditRows(query, controller.signal, (read) =>
        setState({ kind: 'reading', format, read }),
      );
      if (controller.signal.aborted) return;
      const filename = exportFilename(format);
      const text = fileText(format, collected, query, definitions);
      saveFile(new Blob([text], { type: TYPES[format] }), filename);
      setState({
        kind: 'saved',
        format,
        count: collected.entries.length,
        truncated: collected.truncated,
        filename,
      });
    } catch (cause) {
      if (controller.signal.aborted) return;
      setState({ kind: 'failed', message: getErrorMessage(cause) });
    }
  }

  function cancel() {
    request.current?.abort();
    setState({ kind: 'idle' });
  }

  const reading = state.kind === 'reading';
  return (
    <div className="flex min-w-0 flex-col gap-1 sm:ml-auto sm:items-end">
      <div className="flex flex-wrap items-center gap-2">
        {(['csv', 'json'] as const).map((format) => (
          <button
            key={format}
            type="button"
            className={BUTTON}
            disabled={reading}
            onClick={() => void run(format)}
          >
            {reading && state.format === format ? 'Exporting…' : `Export ${format.toUpperCase()}`}
          </button>
        ))}
        {reading && (
          <button type="button" className={BUTTON} onClick={cancel}>
            Cancel
          </button>
        )}
      </div>
      <p role="status" className={`${FINE_PRINT} max-w-md sm:text-right`}>
        <ExportStatus state={state} />
      </p>
    </div>
  );
}
