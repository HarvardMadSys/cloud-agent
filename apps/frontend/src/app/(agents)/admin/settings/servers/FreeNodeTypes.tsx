'use client';

import { useMemo, type ReactNode } from 'react';

import { ListTable, RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { LIST_AREA, PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { About } from '@/components/ui/About';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import type { CloudLabPreferredNodesSnapshot } from '@/lib/api/compute';
import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../../adminKept';
import { DETAIL_LINK } from '../../console';
import { ReadNotice } from '../../ReadNotice';
import { freeNodeTypes } from '../../reads/servers';
import { ago, Time } from '../../shared';
import { useAdminRead } from '../../useAdminRead';

const POLL_MS = 60_000;
/** CloudLab's own page of its hardware. */
const HARDWARE = 'https://www.cloudlab.us/portal-hardware.php';

type NodeType = CloudLabPreferredNodesSnapshot['nodes'][number];

/** The settings' own read says so. */
const ignoreDenied = () => {};
const keyOf = ({ site, node_type }: NodeType) => `${site}:${node_type}`;
const EMPTY = <p>No node type is worth asking for now.</p>;

function useColumns(chosen: readonly string[], onChange: (chosen: string[]) => void) {
  return useMemo<ListColumn<NodeType>[]>(() => {
    const toggle = ({ node_type: type }: NodeType) => {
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
              {node.physical_cores} cores, {node.logical_threads} threads, {node.memory_gib} GiB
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
      column('memory', 'Memory', 'w-[12%]', ({ memory_gib }) => `${memory_gib} GiB`),
      column('year', 'Since', 'w-[9%]', ({ introduced_year }) => introduced_year),
      {
        key: 'actions',
        label: 'Actions',
        labelHidden: true,
        width: 'w-[5.5rem]',
        end: true,
        cell: toggle,
      },
    ];
  }, [chosen, onChange]);
}

/** Which types are listed, from the server's own limits. */
function Limits({ filters }: { filters: CloudLabPreferredNodesSnapshot['filters'] }) {
  const { total_greater_than: total, minimum_introduced_year: year } = filters;
  const { minimum_physical_cores: cores, minimum_memory_gib: memory } = filters;
  return (
    <About name="Free node types">
      <p>
        {filters.general_purpose_only ? 'General-purpose types' : 'Types'} from {year} on, with more
        than {total} nodes in all and at least {cores} cores and {memory} GiB of memory. One stays
        listed while none is free.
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

/** How many nodes of each type CloudLab has free now, each to be put in the list or out of it. */
export function FreeNodeTypes({
  chosen,
  onChange,
  onClose,
}: {
  /** The list of node types, in its order. */
  chosen: readonly string[];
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
      size="3xl"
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
            {chosen.length ? `In order: ${chosen.join(', ')}` : 'No node type in the list'}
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
      <div className={LIST_AREA}>
        <ListTable
          name="free-node-types"
          what="node types"
          label="Free node types"
          columns={useColumns(chosen, onChange)}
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
