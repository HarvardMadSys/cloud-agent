'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';

import { ValueEditing } from '@/components/features/admin/values/ValueEditing';
import { Button } from '@/components/ui/Button';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { SectionList } from '@/components/ui/SectionList';

import type { ServerChoices } from './catalogue';
import { IssuerConsequence } from './IssuerChangeImpact';
import { missingIn, SetupRequired, type SetupStatus } from './SetupRequired';
import { setupStatus } from './setupReads';
import { SubjectGroups } from './SubjectGroups';
import { useConfiguration } from './useConfiguration';

const COUNTS = { provider_links: IssuerConsequence };

/** Setup reads no servers: a new deployment has none. */
const NO_SERVERS: ServerChoices = { names: new Map(), available: null };

/**
 * The settings for administrator setup, before anyone can sign in. The recovery token is the only
 * access, so nothing here has an address, and a subject is chosen in place.
 */
export function ConfigurationSetup({
  recoveryToken,
  onDenied,
}: {
  recoveryToken: string;
  onDenied: () => void;
}) {
  const [chosen, setChosen] = useState<string | null>(null);
  const settings = useConfiguration({
    servers: NO_SERVERS,
    onDenied,
    onSubject: ({ key }) => setChosen(key),
    recoveryToken,
  });
  const { configuration, catalogue, editor, failed, reading, retry, reveal } = settings;
  const [setup, setSetup] = useState<SetupStatus>();
  const revision = configuration?.documents.application?.revision;
  const readSetup = useCallback(async () => {
    const status = await setupStatus(recoveryToken).catch(() => undefined);
    if (status) setSetup(status);
  }, [recoveryToken]);
  useEffect(() => {
    if (revision !== undefined) void readSetup();
  }, [revision, readSetup]);
  const missing = useMemo(() => missingIn(setup), [setup]);

  const subject = catalogue.subjects.find(({ key }) => key === chosen) ?? catalogue.subjects[0];
  return (
    <section className="ui-card mt-6 p-4 sm:p-6" aria-label="Settings" lang="en">
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">Settings</h2>
        <Button look="ghost" size="sm" busy={reading} onClick={() => void retry()}>
          Refresh settings
        </Button>
      </div>
      {configuration || failed ? null : <LoadingLine>Loading settings…</LoadingLine>}
      {failed ? (
        <RetryNotice
          className="my-4 break-words text-sm leading-6"
          message={failed}
          label="Retry"
          busy={reading}
          onRetry={() => void retry()}
        />
      ) : null}
      <SetupRequired setup={setup} hrefOf={(key) => `#${key}`} onFollow={reveal} />
      {setup && !setup.required ? (
        <p role="status" className="my-4 text-sm leading-6 text-status-success">
          Required setup is complete. You can return to sign-in.
        </p>
      ) : null}
      {subject ? (
        <div className="mt-6 grid gap-6 lg:grid-cols-[180px_minmax(0,1fr)]">
          <nav aria-label="Subjects of the settings" className="lg:self-start">
            <SectionList
              kind="pressed"
              items={catalogue.subjects
                // A subject whose settings are saved another way has none here.
                .filter(({ groups, advanced }) => groups.length || advanced.length)
                .map(({ key, title }) => ({
                  value: key,
                  label: title,
                  unsaved: editor.unsaved.filter(({ field }) => field.path[0] === title).length,
                }))}
              current={subject.key}
              onChange={setChosen}
            />
          </nav>
          <div className="min-w-0">
            <h3 className="mb-5 text-lg font-semibold tracking-tight">{subject.title}</h3>
            <SubjectGroups
              key={subject.key}
              subject={subject}
              settings={settings}
              missing={missing}
            />
            <ValueEditing editor={editor} counts={COUNTS} takesNote />
          </div>
        </div>
      ) : null}
    </section>
  );
}
