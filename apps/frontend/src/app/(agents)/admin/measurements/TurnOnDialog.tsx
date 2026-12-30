'use client';

import { useState, type FormEvent } from 'react';

import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FIELD_LABEL, FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import {
  measurementOperationsFor,
  type MeasurementOperationGroup,
  type ProfilingControlSnapshot,
} from '@/lib/api/adminMeasurements';

import { useAdminView } from '../adminKept';
import { Notice } from '../console';
import { isReporting } from '../hosts/format';
import { poolHosts } from '../hosts/hostState';
import { runnerPool } from '../reads/servers';
import { INPUT } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { useDistinctNames } from './startups/ServerSelect';
import type { MeasurementChoice } from './useMeasurementControl';

/** The server field's value for "All servers"; the API takes a null target for it. */
const ALL_SERVERS = '\u0000all-servers';

/** Startups are not among them, whatever is offered: every turn records its own. */
const GROUPS: { group: MeasurementOperationGroup; label: string }[] = [
  { group: 'terminal_open', label: 'Terminal opening' },
  { group: 'file_access', label: 'File access' },
];

/** The servers a run can be limited to: read when the dialog is opened, not with every poll. */
function useServerChoices(onDenied: () => void) {
  const { data, error } = useAdminRead(useAdminView(runnerPool), 0, onDenied);
  const servers = (data ? poolHosts(data.pool) : []).filter(
    (item) => item.enrolled && isReporting(item),
  );
  return { servers, serversError: error };
}

/** Asks what to measure, and where, before measurement is turned on. */
export function TurnOnDialog({
  control,
  busy,
  refused,
  onTurnOn,
  onEdit,
  onClose,
  onDenied,
}: {
  control: ProfilingControlSnapshot;
  busy: boolean;
  /** Why the server refused the last try. */
  refused: string | null;
  onTurnOn: (choice: MeasurementChoice) => void;
  /** What was refused is no longer what is asked for. */
  onEdit: () => void;
  onClose: () => void;
  onDenied: () => void;
}) {
  const [groups, setGroups] = useState(GROUPS.map(({ group }) => group));
  const [server, setServer] = useState('');
  const [missing, setMissing] = useState<string | null>(null);
  const { servers, serversError } = useServerChoices(onDenied);
  const names = useDistinctNames();

  function edit(change: () => void) {
    change();
    setMissing(null);
    onEdit();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const operations = measurementOperationsFor(groups, control);
    if (groups.length === 0)
      setMissing('Choose at least one thing to measure. Collection needs a selection.');
    else if (operations.length === 0)
      setMissing(
        'This deployment offers no operation for the groups you chose, so there is nothing to ' +
          'collect. Choose another group.',
      );
    // Nothing is preselected, so an empty value is not an implicit "All servers".
    else if (server === '')
      setMissing('Choose a server, or All servers. Nothing is aimed at a server you did not pick.');
    else {
      setMissing(null);
      onTurnOn({ operations, host: server === ALL_SERVERS ? null : server });
    }
  }

  return (
    <DialogFrame
      size="md"
      title="Turn on measurement"
      closeLabel="Close"
      onClose={onClose}
      busy={busy}
      initialFocus='[role="combobox"]'
      onSubmit={submit}
      lang="en"
      footer={
        <>
          <Button look="ghost" held={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button look="primary" type="submit" busy={busy}>
            {busy ? 'Turning on…' : 'Turn on'}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <FormField
          label="Server"
          hint={
            serversError === null ? null : (
              <span className="text-status-warning">
                {`Couldn’t read the list of servers (${serversError}). All servers is still offered.`}
              </span>
            )
          }
        >
          <Select
            className={INPUT}
            value={server}
            disabled={busy}
            onValueChange={(next) => edit(() => setServer(next))}
            options={[
              { value: '', label: 'Choose a server…' },
              { value: ALL_SERVERS, label: 'All servers' },
              ...servers.map(({ host }) => ({ value: host, label: names.get(host) ?? host })),
            ]}
          />
        </FormField>
        <fieldset disabled={busy}>
          <legend className={FIELD_LABEL}>Measure</legend>
          <div className="mt-1.5 flex flex-col">
            {GROUPS.map(({ group, label }) => (
              <label
                key={group}
                className="flex min-h-8 items-center gap-2.5 text-sm text-foreground [@media(pointer:coarse)]:min-h-11"
              >
                <input
                  type="checkbox"
                  className="h-4 w-4 shrink-0"
                  checked={groups.includes(group)}
                  onChange={({ target }) =>
                    edit(() =>
                      setGroups((current) =>
                        GROUPS.map((item) => item.group).filter((name) =>
                          name === group ? target.checked : current.includes(name),
                        ),
                      ),
                    )
                  }
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
        <Notice error>{missing ?? refused}</Notice>
      </div>
    </DialogFrame>
  );
}
