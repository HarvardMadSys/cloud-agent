'use client';

import Link from 'next/link';

import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { removeComputeSetup, type ComputeSetup } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { LIST_LINK } from '../../../console';
import { serverHref } from '../../../serverName';

/** Asks before a setup goes, and names what stays behind. One that is in use says by what. */
export function RemoveSetup({
  setup,
  name,
  onRemoved,
  onClose,
}: {
  setup: ComputeSetup;
  /** One that no other setup has. */
  name: string;
  onRemoved: () => void;
  onClose: () => void;
}) {
  const { busy, error, run } = useAction();
  if (!setup.removable)
    return (
      <ConfirmDialog
        lang="en"
        title={`${name} is in use`}
        cancelLabel="Close"
        onCancel={onClose}
        onConfirm={onClose}
      >
        <ul className="space-y-1 text-foreground">
          {setup.pending && <li>The prepare run that makes it is not finished</li>}
          {setup.autoscaling && <li>Auto-scaling</li>}
          {setup.servers.map((server) => (
            <li key={server.id}>
              <Link href={serverHref(server.id)} className={LIST_LINK}>
                {server.name}
              </Link>
            </li>
          ))}
        </ul>
      </ConfirmDialog>
    );
  const left = [
    ...(setup.control_plane?.accounts ?? []),
    ...(setup.control_plane?.ssh_policy_files ?? []),
  ];
  return (
    <ConfirmDialog
      lang="en"
      danger
      title={`Remove ${name}?`}
      confirmLabel="Remove"
      cancelLabel="Cancel"
      busy={busy !== false}
      error={error}
      onCancel={onClose}
      onConfirm={() =>
        void run(async () => {
          await removeComputeSetup(setup.id, setup.revision);
          onRemoved();
        })
      }
    >
      <p>No new server can use it. This cannot be undone.</p>
      {left.length > 0 && (
        <>
          <p>These accounts and files stay on the control plane server:</p>
          <ul className="space-y-0.5 font-mono text-xs leading-5 [overflow-wrap:anywhere]">
            {left.map((name) => (
              <li key={name}>{name}</li>
            ))}
          </ul>
        </>
      )}
    </ConfirmDialog>
  );
}
