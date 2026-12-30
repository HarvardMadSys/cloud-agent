'use client';

import { useMemo, type ReactNode } from 'react';

import { ListTable, RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { LIST_AREA, PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { About } from '@/components/ui/About';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { amountInWords } from '@/lib/amounts';
import type { CloudLabPreferredNodesSnapshot } from '@/lib/api/compute';
import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../../adminKept';
import { DETAIL_LINK } from '../../console';
import { ReadNotice } from '../../ReadNotice';
import { freeNodeTypes } from '../../reads/servers';
import { ago, Time } from '../../shared';
import { useAdminRead } from '../../useAdminRead';
import type { OnlyType } from './FreeNodesButton';

const POLL_MS = 60_000;
/** CloudLab's own page of its hardware. */
const HARDWARE = 'https://www.cloudlab.us/portal-hardware.php';

type NodeType = CloudLabPreferredNodesSnapshot['nodes'][number];

/** The settings' own read says so. */
const ignoreDenied = () => {};
const keyOf = ({ site, node_type }: NodeType) => `${site}:${node_type}`;
const EMPTY = <p>No node type fits these limits.</p>;

function useColumns(
  chosen: readonly string[],
  onChange: (chosen: string[]) => void,
  only: OnlyType | undefined,
) {
  const { type: used = null, broken = false, onOnly } = only ?? {};
  return useMemo<ListColumn<NodeType>[]>(() => {
    const toggle = (type: string) => {
      const has = chosen.includes(type);
      return (
        <Button
          size="sm"
          look={has ? 'ghost' : 'secondary'}
          aria-label={has ? `Remove ${type}` : `Add ${type}`}
          onClick={() => onChange(has ? chosen.filter((one) => one !== type) : [...chosen, type])}
        >
          {has ? 'Remove' : 'Add'}
        </Button>
      );
    };
    const actions = ({ node_type: type }: NodeType) => {
      if (!onOnly) return toggle(type);
      const alone = used === type;
      return (
        <span className="flex flex-wrap justify-end gap-1.5">
          <Button
            size="sm"
            look={alone ? 'secondary' : 'ghost'}
            disabled={broken}
            aria-pressed={alone}
            aria-label={`Use only ${type}`}
            onClick={() => onOnly(alone ? null : type)}
          >
            Use only
          </Button>
          {toggle(type)}
        </span>
      );
    };
    const column = (
      key: string,
      label: string,
      width: string,
      cell: (node: NodeType) => ReactNode,
    ): ListColumn<NodeType> => ({ key, label, width, cell, folds: 'phone', end: key !== 'site' });
    return [
      {
        key: 'type',
        label: 'Node type',
        cell: (node) => (
          <>
            <span className="font-medium text-foreground">{node.node_type}</span>
            <RowLine className={PHONE_LINE}>
              {node.site}, {node.introduced_year}
            </RowLine>
            <RowLine className={PHONE_LINE}>
              {amountInWords(node.physical_cores, 'cores')}, {node.logical_threads} threads,{' '}
              {amountInWords(node.memory_gib, 'GiB')}
            </RowLine>
          </>
        ),
      },
      {
        key: 'free',
        label: 'Free',
        width: 'w-[14%] list-phone:w-[32%]',
        end: true,
        cell: ({ available, total }) => (
          <span className={`whitespace-nowrap ${available ? '' : 'text-muted'}`}>
            {available} of {total}
          </span>
        ),
      },
      column('site', 'Site', 'w-[14%]', ({ site }) => site),
      column('cores', 'Cores', 'w-[9%]', ({ physical_cores }) => physical_cores),
      column('threads', 'Threads', 'w-[10%]', ({ logical_threads }) => logical_threads),
      column('memory', 'Memory', 'w-[12%]', ({ memory_gib }) => amountInWords(memory_gib, 'GiB')),
      column('year', 'Since', 'w-[9%]', ({ introduced_year }) => introduced_year),
      {
        key: 'actions',
        label: 'Actions',
        labelHidden: true,
        width: onOnly ? 'w-[11rem] max-[919px]:w-[6.5rem]' : 'w-[5.5rem]',
        end: true,
        cell: actions,
      },
    ];
  }, [chosen, onChange, used, broken, onOnly]);
}

/** Which types are listed, from the server's own limits. */
function Limits({ filters }: { filters: CloudLabPreferredNodesSnapshot['filters'] }) {
  const { total_greater_than: total, minimum_introduced_year: year } = filters;
  const { minimum_physical_cores: cores, minimum_memory_gib: memory } = filters;
  return (
    <About name="Free node types">
      <p>
        {filters.general_purpose_only ? 'General-purpose types' : 'Types'} from {year} on, with more
        than {total} nodes in all and at least {amountInWords(cores, 'cores')} and{' '}
        {amountInWords(memory, 'GiB')} of memory. One stays listed while none is free.
      </p>
      <p>
        The counts are from{' '}
        <a className={DETAIL_LINK} href={HARDWARE} target="_blank" rel="noreferrer">
          CloudLab’s list of its hardware
        </a>
        .
      </p>
    </About>
  );
}

/** What new servers ask for with what is chosen in the table. */
function asked(chosen: readonly string[], only: OnlyType | undefined) {
  if (only?.type) return `Only ${only.type}, and not the list`;
  return chosen.length ? `In order: ${chosen.join(', ')}` : 'No node type in the list';
}

/** How many nodes of each type CloudLab has free now, each to be put in the list or out of it. */
export function FreeNodeTypes({
  chosen,
  only,
  onChange,
  onClose,
}: {
  /** The list of node types, in its order. */
  chosen: readonly string[];
  /** Where one type alone can be asked for. Its function is to be a stable one as well. */
  only?: OnlyType;
  /** Pass a stable function: every row is drawn again when it changes. */
  onChange: (chosen: string[]) => void;
  onClose: () => void;
}) {
  const { data, error, loading, stale, retry } = useAdminRead(
    useAdminView(freeNodeTypes),
    0,
    ignoreDenied,
  );
  usePoll(retry, POLL_MS);
  return (
    <DialogFrame
      title="Free node types"
      size={only ? '4xl' : '3xl'}
      closeLabel="Close"
      onClose={onClose}
      lang="en"
      headerEnd={data ? <Limits filters={data.filters} /> : null}
      // Its line is there from the start, so that the table does not move when it is known.
      description={
        data ? (
          <>
            At CloudLab, <Time value={data.observed_at}>{ago(data.observed_at)}</Time>
          </>
        ) : (
          'At CloudLab'
        )
      }
      footer={
        <>
          <p className="mr-auto min-w-0 flex-[1_1_16rem] text-sm text-secondary [overflow-wrap:anywhere]">
            {asked(chosen, only)}
          </p>
          <Button onClick={onClose}>Done</Button>
        </>
      }
    >
      {stale ? (
        <ReadNotice
          error={`Could not read which nodes are free: ${error}`}
          stale
          what="counts"
          className="mb-3"
        />
      ) : null}
      {only?.broken ? (
        <ErrorText className="mb-3 text-sm">
          Parameters is no JSON object. Correct it before you choose one type alone.
        </ErrorText>
      ) : null}
      <div className={LIST_AREA}>
        <ListTable
          name="free-node-types"
          what="node types"
          label="Free node types"
          columns={useColumns(chosen, onChange, only)}
          rows={data?.nodes ?? null}
          rowKey={keyOf}
          loading={loading}
          error={stale ? null : error}
          onRetry={retry}
          empty={EMPTY}
        />
      </div>
    </DialogFrame>
  );
}
