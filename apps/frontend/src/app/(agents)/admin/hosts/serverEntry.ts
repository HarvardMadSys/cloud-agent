// One server as the Servers page lists it, for its dials and its table.

import type { ReactNode } from 'react';

import type { ServerLease } from './serverCells';
import type { ServerLoad } from './serverLoad';
import type { SandboxCount } from './serverStatus';

/** One machine of a server that is a group of them. */
export interface ServerNodeEntry {
  id: string;
  name: string;
  /** A host on it, which its server's page opens on; null while none has reported. */
  host: string | null;
  status: string;
  /** Null until they are read. */
  sandboxes: SandboxCount | null;
  load: ServerLoad | null;
  /** It takes new sandboxes. */
  open: boolean;
  /** A host of the server on none of its machines, and so no machine to count. */
  apart?: boolean;
}

/** The menu of a server, by its `id`. */
export type MenuOf = (id: string) => ReactNode;

export interface ServerEntry {
  /** What the address of its page names it by. */
  id: string;
  name: string;
  source: string;
  /** Read again as time passes: it may say how long ago something started. */
  status: () => string;
  /** New sandboxes are sent to it. */
  selected: boolean;
  /** Null until they are read. */
  sandboxes: SandboxCount | null;
  load: ServerLoad | null;
  lease?: ServerLease;
  warning?: string;
  /** Where the warning is dealt with, if that is not the server's own page. */
  warningHref?: string;
  /** At least one of its hosts takes new sandboxes. */
  open: boolean;
  /** It is being created. */
  making: boolean;
  /** Its machines, where it has several: `load` adds up their turns and is the busiest one's. */
  nodes?: ServerNodeEntry[];
}

/** The machine's key among the rows of the list, beside the servers' own ids. */
export const nodeKey = (server: ServerEntry, node: ServerNodeEntry) => `${server.id}/${node.id}`;
