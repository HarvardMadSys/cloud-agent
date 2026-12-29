'use client';

import { useEffect, useRef, useState } from 'react';

import { ModelStatusList } from '@/components/features/settings/ModelStatusList';
import { connectionAgentNames } from '@/components/features/settings/modelConnectionDisplay';
import { useT } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { Bone } from '@/components/ui/Bone';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { ErrorText } from '@/components/ui/ErrorText';
import { Switch } from '@/components/ui/Switch';
import { TableScroll } from '@/components/ui/TableScroll';
import { setOperatorModelNotes, type OperatorModelConnection } from '@/lib/api/adminOperatorModels';
import type { ModelStatus } from '@/lib/api/modelConnections';
import type { Translator } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';

import {
  inOutPrice,
  isAccessDenied,
  pricesText,
  providedFailure,
  withRecommended,
} from './connectionForm';

/** Where the table is too narrow for every column, a model's (i) says what the others would. */
const WIDE_COLUMN = 'hidden [@container(min-width:640px)]:table-column';
const WIDE_CELL = 'hidden [@container(min-width:640px)]:table-cell';
const CELL = `${DATA_TD} !py-1`;

function Head() {
  const t = useT();
  return (
    <>
      <colgroup>
        <col />
        <col className={`${WIDE_COLUMN} w-[24%]`} />
        <col className={`${WIDE_COLUMN} w-[25%]`} />
        <col className="w-28 [@container(min-width:640px)]:w-[15%]" />
      </colgroup>
      <thead>
        <tr>
          <th scope="col" className={`${DATA_TH} pl-0`}>
            {t('adminModels.accounts.model')}
          </th>
          <th scope="col" className={`${DATA_TH} ${WIDE_CELL}`}>
            {t('adminModels.table.price')}
          </th>
          <th scope="col" className={`${DATA_TH} ${WIDE_CELL}`}>
            {t('adminModels.table.agents')}
          </th>
          <th scope="col" className={`${DATA_TH} pr-0 text-right`}>
            {t('adminModels.notes.recommended')}
          </th>
        </tr>
      </thead>
    </>
  );
}

export function ModelTableOutline({ rows }: { rows: number }) {
  const t = useT();
  return (
    <TableScroll localized label={t('adminModels.accounts.model')} container>
      <table className={`${DATA_TABLE} table-fixed`}>
        <Head />
        <tbody>
          {Array.from({ length: rows }, (_, index) => (
            <tr key={index} className="h-[41px] [&:last-child>*]:border-b-0">
              <td className={`${CELL} pl-0`}>
                <Bone className="h-2.5 w-28" />
              </td>
              <td className={`${CELL} ${WIDE_CELL}`}>
                <Bone className="h-2.5 w-24" />
              </td>
              <td className={`${CELL} ${WIDE_CELL}`}>
                <Bone className="h-2.5 w-20" />
              </td>
              <td className={`${CELL} pr-0`}>
                <Bone className="ml-auto h-5 w-9" />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

/** The agents a model works with. Without `unavailable` it is not known whether they are all. */
function agentsText(status: ModelStatus, t: Translator): string {
  if (status.runtimes.length === 0) return t('connections.summary.none');
  const complete =
    status.unavailable !== undefined &&
    status.status === 'ready' &&
    Object.keys(status.unavailable).every((runtime) => status.runtimes.includes(runtime));
  return complete ? t('connections.summary.all') : connectionAgentNames(status.runtimes);
}

/**
 * Which models are recommended. A press shows at once. Saving replaces every note of the
 * connection, so one request is out at a time, and what is pressed meanwhile goes with the next.
 */
function useRecommended({
  connection,
  onChange,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  onChange: (connection: OperatorModelConnection) => void;
  onAccessDenied: () => void;
}) {
  const t = useT();
  const { error, run } = useAction((cause) => providedFailure(cause, t));
  /** Pressed, and not saved yet. */
  const pressed = useRef<Record<string, boolean>>({});
  const [shown, setShown] = useState(pressed.current);
  const latest = useRef(connection);
  useEffect(() => {
    latest.current = connection;
  }, [connection]);
  const keep = (next: Record<string, boolean>) => {
    pressed.current = next;
    setShown(next);
  };

  async function save() {
    try {
      while (Object.keys(pressed.current).length > 0) {
        const sent = pressed.current;
        const notes = withRecommended(latest.current.model_notes, sent);
        latest.current = await setOperatorModelNotes(connection.id, notes);
        onChange(latest.current);
        keep(
          Object.fromEntries(
            Object.entries(pressed.current).filter(([model, wanted]) => sent[model] !== wanted),
          ),
        );
      }
    } catch (cause) {
      keep({});
      if (isAccessDenied(cause)) onAccessDenied();
      throw cause;
    }
  }

  return {
    error,
    recommended: (model: string) =>
      shown[model] ?? connection.model_notes?.[model]?.recommended ?? false,
    recommend: (model: string, wanted: boolean) => {
      keep({ ...pressed.current, [model]: wanted });
      void run(save);
    },
  };
}

/** Everything known of a model: its prices, its agents, why others cannot use it, its levels. */
function ModelDetails({
  connection,
  status,
}: {
  connection: OperatorModelConnection;
  status: ModelStatus;
}) {
  const t = useT();
  const { model } = status;
  const description = connection.model_notes?.[model]?.description;
  return (
    <About name={model}>
      <ModelStatusList
        className="-my-2"
        statuses={[status]}
        notUsable={t('adminModels.card.notUsable')}
        detail={() =>
          pricesText(connection.prices[model], t) ?? t('adminModels.card.noListedPrice')
        }
      />
      {description ? <p>{t('adminModels.notes.shown', { description })}</p> : null}
    </About>
  );
}

/** What a connection offers. The models and their prices are the provider's list for its key. */
export function ModelTable({
  connection,
  onChange,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  onChange: (connection: OperatorModelConnection) => void;
  onAccessDenied: () => void;
}) {
  const t = useT();
  const { error, recommended, recommend } = useRecommended({
    connection,
    onChange,
    onAccessDenied,
  });
  const label = t('adminModels.table.label', { name: connection.name });
  return (
    <>
      <TableScroll localized label={label} container>
        <table className={`${DATA_TABLE} table-fixed`}>
          <caption className="sr-only">{label}</caption>
          <Head />
          <tbody>
            {connection.model_status.map((status) => {
              const { model } = status;
              const usable = status.runtimes.length > 0;
              const price = inOutPrice(connection.prices[model]);
              const agents = agentsText(status, t);
              return (
                <tr key={model} className={DATA_ROW}>
                  <th scope="row" className={`${CELL} pl-0 font-normal`}>
                    <span className="flex min-w-0 items-center gap-1">
                      <span className="min-w-0 break-words font-mono text-[13px]">{model}</span>
                      <ModelDetails connection={connection} status={status} />
                    </span>
                    {usable ? null : (
                      <span className="block pb-1 text-xs text-status-warning [@container(min-width:640px)]:hidden">
                        {agents}
                      </span>
                    )}
                  </th>
                  <td className={`${CELL} ${WIDE_CELL} tabular-nums`}>
                    {price ?? (
                      <span className="text-muted">{t('adminModels.card.noListedPrice')}</span>
                    )}
                  </td>
                  <td
                    className={`${CELL} ${WIDE_CELL} ${usable ? 'text-secondary' : 'text-status-warning'}`}
                  >
                    {agents}
                  </td>
                  <td className={`${CELL} pr-0`}>
                    <div className="flex justify-end">
                      <Switch
                        aria-label={t('adminModels.notes.recommendedLabel', { model })}
                        checked={recommended(model)}
                        onChange={(wanted) => recommend(model, wanted)}
                      />
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </TableScroll>
      {error ? (
        <ErrorText role="alert" className="pt-2 text-sm">
          {error}
        </ErrorText>
      ) : null}
    </>
  );
}
