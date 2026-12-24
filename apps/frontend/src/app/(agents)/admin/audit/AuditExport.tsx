import { useEffect, useRef, useState } from 'react';

import type { AdminAuditLogQuery, HostSettingDefinition } from '@/lib/api/admin';
import { About } from '@/components/ui/About';
import { saveFile } from '@/lib/saveFile';
import { getErrorMessage } from '@/lib/utils/errors';

import { FINE_PRINT } from '../console';
import { BUTTON, number } from '../shared';
import { auditCsv, auditJson, collectAuditRows, EXPORT_LIMIT, exportFilename } from './exportRows';

type Format = 'csv' | 'json';

type ExportState =
  | { kind: 'idle' }
  | { kind: 'reading'; format: Format; read: number }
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
      const text =
        format === 'csv'
          ? auditCsv(collected.entries, definitions)
          : auditJson(collected, query, definitions);
      saveFile(new Blob([text], { type: TYPES[format] }), filename);
      setState({
        kind: 'saved',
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
    <div className="flex min-w-0 flex-col gap-1 sm:items-end">
      <div className="flex flex-wrap items-center gap-2">
        {(['csv', 'json'] as const).map((format) => (
          <button
            key={format}
            type="button"
            className={`${BUTTON} ui-button-held`}
            aria-disabled={reading}
            onClick={() => {
              if (!reading) void run(format);
            }}
          >
            {reading && state.format === format ? 'Exporting…' : `Export ${format.toUpperCase()}`}
          </button>
        ))}
        <About name="export">
          The rows these filters match, newest first, up to {number(EXPORT_LIMIT)}.
        </About>
        {reading && (
          <button type="button" className={BUTTON} onClick={cancel}>
            Cancel
          </button>
        )}
      </div>
      <p role="status" className={`${FINE_PRINT} max-w-md empty:-mt-1 sm:text-right`}>
        <ExportStatus state={state} />
      </p>
    </div>
  );
}
