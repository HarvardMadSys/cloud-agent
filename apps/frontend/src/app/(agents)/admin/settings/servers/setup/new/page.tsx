'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';

import { LeaveQuestion } from '@/components/features/admin/values/LeaveQuestion';
import { useLeaveGuard } from '@/components/features/admin/values/useLeaveGuard';
import { Button, buttonClass } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { Section } from '@/components/ui/Section';
import { toBase64 } from '@/lib/base64';
import { saveComputeDeploymentProfile } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import Link from 'next/link';

import { SERVER_SETUP } from '../../addresses';
import { ServerSettingsPage } from '../../ServerSettingsPage';

const INPUT = 'ui-input w-full';
const CODE = 'ui-input ui-input-code w-full';

/** The files of the two tunnels. MCP carries the agents' tools, control everything else. */
const TUNNELS = [
  ['mcp.key', 'MCP private key'],
  ['mcp.known_hosts', 'MCP verified hosts'],
  ['control.key', 'Control private key'],
  ['control.known_hosts', 'Control verified hosts'],
] as const;

const NAMES = {
  label: 'Name',
  id: 'ID',
  sha: 'Release revision',
  root: 'Install folder on the server',
  environment: 'Host environment',
} as const;
const BUNDLE = 'Release bundle';

const EMPTY = { label: '', id: '', sha: '', root: '/opt/cloud-agent', environment: '' };

/** A setup whose release, environment and credentials an administrator brings. */
export default function NewSetupPage() {
  const router = useRouter();
  const [fields, setFields] = useState(EMPTY);
  const [bundle, setBundle] = useState<File | null>(null);
  const [files, setFiles] = useState<Record<string, string>>({});
  const { busy, error, run } = useAction();
  const [saved, setSaved] = useState(false);
  // Until the page has gone, so that nothing is saved twice.
  const sending = busy !== false || saved;
  // They are kept nowhere else, since there are keys among them.
  const entered = [
    ...(Object.keys(NAMES) as (keyof typeof NAMES)[])
      .filter((key) => fields[key] !== EMPTY[key])
      .map((key) => NAMES[key]),
    ...(bundle ? [BUNDLE] : []),
    ...TUNNELS.filter(([name]) => files[name]).map(([, label]) => label),
  ];
  const { leave, stay } = useLeaveGuard(!saved && entered.length > 0);
  // An effect, since the guard lets go only once `saved` is drawn, and a full load would meet it.
  useEffect(() => {
    if (saved) router.push(SERVER_SETUP);
  }, [saved, router]);

  const field = (key: keyof typeof EMPTY) => ({
    required: true,
    value: fields[key],
    onChange: (event: { target: { value: string } }) =>
      setFields((current) => ({ ...current, [key]: event.target.value })),
  });
  const save = async (release: File) => {
    await saveComputeDeploymentProfile({
      id: fields.id,
      label: fields.label,
      deployment_sha: fields.sha,
      deploy_root: fields.root,
      environment: fields.environment,
      files: Object.fromEntries(
        TUNNELS.map(([name]) => [`.compute-secrets/${name}`, files[name] ?? '']),
      ),
      source_bundle_base64: toBase64(new Uint8Array(await release.arrayBuffer())),
      install_prerequisites: true,
      timeout_seconds: 3600,
    });
    toast.success('Setup saved');
    setSaved(true);
  };

  return (
    <ServerSettingsPage
      title="Add a setup by hand"
      back={{ href: SERVER_SETUP, label: 'Server setup' }}
      denied={false}
    >
      <form
        className="max-w-[736px] space-y-9"
        onSubmit={(event) => {
          event.preventDefault();
          if (bundle && !saved) void run(() => save(bundle));
        }}
      >
        <fieldset disabled={sending} className="m-0 min-w-0 space-y-9 border-0 p-0">
          <Section title="Setup">
            <FormField layout="setting" label={NAMES.label}>
              <input {...field('label')} className={INPUT} autoComplete="off" />
            </FormField>
            <FormField
              layout="setting"
              label={NAMES.id}
              hint="Starts with a small letter; then letters, digits, - and _."
            >
              <input
                {...field('id')}
                className={CODE}
                pattern="[a-z][a-z0-9_\-]{0,63}"
                autoComplete="off"
                spellCheck={false}
              />
            </FormField>
            <FormField
              layout="setting"
              label={NAMES.sha}
              about="The reviewed revision that this setup installs."
              hint="The full Git commit, 40 characters."
            >
              <input
                {...field('sha')}
                className={CODE}
                pattern="[a-f0-9]{40}"
                autoComplete="off"
                spellCheck={false}
              />
            </FormField>
            <FormField layout="setting" label={BUNDLE}>
              <input
                className={INPUT}
                type="file"
                accept=".tar,.tar.gz,.tgz,application/gzip"
                required
                onChange={(event) => setBundle(event.target.files?.[0] ?? null)}
              />
            </FormField>
            <FormField layout="setting" label={NAMES.root}>
              <input {...field('root')} className={CODE} spellCheck={false} />
            </FormField>
            <FormField
              layout="setting"
              label={NAMES.environment}
              about="Its secrets, and the tunnel credentials below, are encrypted before they are stored and are never shown again."
              hint="The completed compute-host.env template."
            >
              <textarea
                {...field('environment')}
                className={CODE}
                rows={8}
                placeholder="NAME=value"
                spellCheck={false}
              />
            </FormField>
          </Section>
          <Section title="Tunnels">
            {TUNNELS.map(([name, label]) => (
              <FormField layout="setting" label={label} key={name}>
                <textarea
                  className={CODE}
                  rows={3}
                  required
                  spellCheck={false}
                  autoComplete="off"
                  value={files[name] ?? ''}
                  onChange={(event) =>
                    setFiles((current) => ({ ...current, [name]: event.target.value }))
                  }
                />
              </FormField>
            ))}
          </Section>
        </fieldset>
        {error ? (
          <ErrorText role="alert" className="text-sm">
            {error}
          </ErrorText>
        ) : null}
        <div className="flex justify-end gap-2">
          <Link href={SERVER_SETUP} className={buttonClass('ghost')}>
            Cancel
          </Link>
          <Button type="submit" look="primary" busy={sending}>
            Save setup
          </Button>
        </div>
      </form>
      {leave && !saved ? <LeaveQuestion names={entered} onStay={stay} onLeave={leave} /> : null}
    </ServerSettingsPage>
  );
}
