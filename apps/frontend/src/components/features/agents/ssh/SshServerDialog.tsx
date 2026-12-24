'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import {
  createSshServer,
  updateSshServer,
  type SshServerApi,
  type SshServerInput,
} from '@/lib/api/sshServers';
import { getErrorMessage } from '@/lib/utils/errors';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import { BUTTON, PRIMARY } from './sshStyles';
import { ErrorText } from '@/components/ui/ErrorText';

/** Changing how to reach a server sends it back to checking. */
export function SshServerDialog({
  server,
  onClose,
  onSaved,
}: {
  /** Null adds a new server. */
  server: SshServerApi | null;
  onClose: () => void;
  onSaved: (server: SshServerApi, created: boolean) => void;
}) {
  const t = useT();
  const [name, setName] = useState(server?.name ?? '');
  const [address, setAddress] = useState(server?.address ?? '');
  const [port, setPort] = useState(String(server?.port ?? 22));
  const [username, setUsername] = useState(server?.username ?? '');
  const [description, setDescription] = useState(server?.description ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    if (busy) return;
    setBusy(true);
    setError(null);
    const input: SshServerInput = {
      name: name.trim(),
      address: address.trim(),
      port: Number(port),
      username: username.trim(),
      description: description.trim(),
    };
    try {
      if (server) {
        const changes = Object.fromEntries(
          Object.entries(input).filter(
            ([key, value]) => value !== server[key as keyof SshServerInput],
          ),
        ) as Partial<SshServerInput>;
        onSaved(
          Object.keys(changes).length ? await updateSshServer(server, changes) : server,
          false,
        );
      } else {
        onSaved(await createSshServer(input), true);
      }
    } catch (cause) {
      setError(getErrorMessage(cause));
      setBusy(false);
    }
  }

  return (
    <DialogFrame
      size="lg"
      title={server ? t('ssh.formEditTitle', { name: server.name }) : t('ssh.formAddTitle')}
      closeLabel={t('ssh.close')}
      busy={busy}
      onClose={onClose}
      initialFocus="input"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy} className={BUTTON}>
            {t('ssh.cancel')}
          </button>
          <button type="submit" disabled={busy} className={PRIMARY}>
            {t('ssh.save')}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <FormField
          label={t('ssh.name')}
          hint={
            <>
              <span className="block">{t('ssh.nameHint')}</span>
              <span className="block">{t('ssh.nameRule')}</span>
            </>
          }
        >
          <input
            name="name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
            maxLength={32}
            pattern="[a-z][a-z0-9\-]{1,31}"
            title={t('ssh.nameRule')}
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
            className="ui-input w-full"
          />
        </FormField>
        <div className="grid grid-cols-[1fr_6rem] gap-3">
          <FormField label={t('ssh.address')}>
            <input
              name="address"
              value={address}
              onChange={(event) => setAddress(event.target.value)}
              required
              maxLength={253}
              autoComplete="off"
              spellCheck={false}
              placeholder={t('ssh.addressHint')}
              disabled={busy}
              className="ui-input w-full"
            />
          </FormField>
          <FormField label={t('ssh.port')}>
            <input
              name="port"
              type="number"
              min={1}
              max={65535}
              value={port}
              onChange={(event) => setPort(event.target.value)}
              required
              disabled={busy}
              className="ui-input w-full"
            />
          </FormField>
        </div>
        <FormField label={t('ssh.username')} hint={t('ssh.usernameRule')}>
          <input
            name="username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            required
            maxLength={32}
            pattern="[A-Za-z0-9._][A-Za-z0-9._\-]{0,31}"
            title={t('ssh.usernameRule')}
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
            className="ui-input w-full"
          />
        </FormField>
        <FormField label={t('ssh.note')}>
          <input
            name="description"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            maxLength={200}
            placeholder={t('ssh.notePlaceholder')}
            disabled={busy}
            className="ui-input w-full"
          />
        </FormField>
        <p className="text-xs text-secondary">{t(server ? 'ssh.reachChanged' : 'ssh.userRisk')}</p>
        {error ? (
          <ErrorText role="alert" className="text-sm">
            {error}
          </ErrorText>
        ) : null}
      </div>
    </DialogFrame>
  );
}
