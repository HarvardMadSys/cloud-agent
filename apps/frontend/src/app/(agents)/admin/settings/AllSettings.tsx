'use client';

import Link from 'next/link';

import { Bone } from '@/components/ui/Bone';
import { ForwardIcon } from '@/components/ui/icons';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { StatusText } from '@/components/ui/StatusText';
import { AskAgain, onDemand } from '@/lib/onDemand';

import { useAdminView } from '../adminKept';
import { autoScaling } from '../reads/servers';
import { useAdminRead } from '../useAdminRead';
import { fieldsOf, isChanged, type ServerChoices, type Subject } from './catalogue';
import type { RecentChangesProps } from './RecentChanges';
import { RecentChangesSection } from './RecentChangesSection';
import type { SetupLeft } from './setupLeft';
import { subjectHref } from './subjects';
import type { summaryOf } from './summaries';
import type { ConfigurationState } from './useConfiguration';

/** No subject needs their code. */
const RecentChanges = onDemand<RecentChangesProps>(
  async () => (await import('./RecentChanges')).RecentChanges,
  (_, waiting) => (
    <RecentChangesSection loading={!waiting.retry}>
      <PartWaiting {...waiting} />
    </RecentChangesSection>
  ),
);

type Said = (of: typeof summaryOf) => string | null;

const COMING = <Bone className="my-1 h-3 w-48" />;

/** What one page is set to. `said` is null until that is read. */
export const Summary = onDemand<{ said: Said }>(
  async () => {
    const { summaryOf: of } = await import('./summaries');
    return function SummaryText({ said }) {
      const text = said(of);
      return text === null ? COMING : <span title={text}>{text}</span>;
    };
  },
  (_, { failed, retry }) => (
    <>
      {COMING}
      {failed && retry ? <AskAgain retry={retry} /> : null}
    </>
  ),
);

const ignoreDenied = () => {};

/** What there is to say at the end of a subject's row. */
function Count({ toSetUp, changed }: { toSetUp: number; changed: number }) {
  if (toSetUp) {
    return (
      <StatusText tone="warning" className="text-foreground">
        {toSetUp} to set up
      </StatusText>
    );
  }
  return changed ? <span>{changed} changed</span> : null;
}

function SubjectRow({
  subject: { key, title },
  summary,
  count,
}: {
  subject: Pick<Subject, 'key' | 'title'>;
  summary: Said;
  count: { toSetUp: number; changed: number };
}) {
  return (
    <li>
      <Link
        href={subjectHref(key)}
        prefetch={false}
        className="ui-focus-ring group grid min-h-[49px] grid-cols-[168px_minmax(0,1fr)_auto] items-center gap-x-4 border-b border-border/60 py-2 text-sm leading-5 max-[899px]:grid-cols-[minmax(0,1fr)_auto] max-[899px]:gap-x-3"
      >
        <span className="font-medium group-hover:underline">{title}</span>
        <span className="min-h-5 truncate text-secondary max-[899px]:col-span-full max-[899px]:row-start-2">
          <Summary said={summary} />
        </span>
        <span className="flex items-center gap-2 whitespace-nowrap text-xs text-muted">
          <Count {...count} />
          <ForwardIcon size={14} />
        </span>
      </Link>
    </li>
  );
}

/** The settings' own page: what each subject is set to, and what was changed last. */
export function AllSettings({
  subjects,
  settings,
  servers,
  left,
}: {
  subjects: readonly Pick<Subject, 'key' | 'title'>[];
  settings: ConfigurationState;
  servers: ServerChoices;
  /** Null while it is not known. */
  left: SetupLeft | null;
}) {
  const { configuration, catalogue, editor, savedOf, failed } = settings;
  const { data: scaling, answered } = useAdminRead(useAdminView(autoScaling), 0, ignoreDenied);
  const beside = {
    servers: servers.count ?? null,
    autoScaling: scaling?.policy ?? null,
    left,
  };
  const applying = new Set(editor.fields);
  const changedIn = (key: string) => {
    const subject = catalogue.subjects.find((one) => one.key === key);
    if (!subject) return { toSetUp: 0, changed: 0 };
    const fields = fieldsOf(subject);
    return {
      toSetUp: fields.filter((field) => left?.keys.has(field.key)).length,
      changed: fields.filter((field) => applying.has(field) && isChanged(field, savedOf(field)))
        .length,
    };
  };
  const counts = new Map(subjects.map(({ key }) => [key, changedIn(key)]));
  const summary = (key: string, of: typeof summaryOf) => {
    if (!configuration) return failed ? '' : null;
    if (key === 'auto-scaling' && !answered) return null;
    if (key === 'servers' && servers.count === null) return null;
    return of(key, catalogue, savedOf, beside);
  };
  const documents = Object.values(configuration?.documents ?? {});
  const revision = documents.reduce((sum, document) => sum + (document?.revision ?? 0), 0);
  return (
    <>
      <ul aria-label="Subjects">
        {subjects.map((subject) => (
          <SubjectRow
            key={subject.key}
            subject={subject}
            summary={(of) => summary(subject.key, of)}
            count={counts.get(subject.key)!}
          />
        ))}
      </ul>
      <RecentChanges catalogue={configuration && catalogue} servers={servers} revision={revision} />
    </>
  );
}
