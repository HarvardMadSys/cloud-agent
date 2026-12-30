'use client';

import Link from 'next/link';
import { useCallback, useState } from 'react';

import { ListHead } from '@/components/features/admin/list/ListHead';

import { AdminPage } from '../AdminPage';
import { Notice } from '../console';
import { AdminRequired } from '../shared';
import { useQueryFilters } from '../useQueryFilters';
import {
  linkedTo,
  linkFromQuery,
  openRow,
  queryFromLink,
  SAMPLES_PATH,
  type MeasurementView,
} from './measurementLink';
import { TITLE } from './MeasurementsHead';
import { MEASUREMENTS_PATH, type MeasurementSelection } from './selection';
import { SamplesView } from './SamplesView';
import { StartupView } from './startups/StartupView';
import type { StartupSelection } from './startups/startupSelection';

const VIEWS: { value: MeasurementView; label: string }[] = [
  { value: 'startup', label: 'Startup' },
  { value: 'samples', label: 'Terminals and files' },
];

/** Where an address that cannot be read leads on to: all that its view has. */
const ALL: Record<MeasurementView, { href: string; label: string }> = {
  startup: { href: MEASUREMENTS_PATH, label: 'Show all startups' },
  samples: { href: SAMPLES_PATH, label: 'Show all measurements' },
};

/**
 * How long the service takes: how turns start, which every turn records, and what is timed while
 * measurement is turned on. Only the view on screen reads anything.
 */
export default function AdminMeasurementsPage() {
  const [link, setLink] = useQueryFilters(linkFromQuery, queryFromLink, openRow, linkedTo);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const changeStartups = useCallback(
    (patch: Partial<StartupSelection>) =>
      setLink((last) => ({ ...last, startups: { ...last.startups, ...patch }, error: null })),
    [setLink],
  );
  const changeSamples = useCallback(
    (patch: Partial<MeasurementSelection>) =>
      setLink((last) => ({ ...last, samples: { ...last.samples, ...patch }, error: null })),
    [setLink],
  );
  if (denied) return <AdminRequired />;
  const tabs = {
    label: 'Views',
    items: VIEWS,
    current: link.view,
    onChange: (view: MeasurementView) => setLink((last) => ({ ...last, view, error: null })),
  };
  const of = { tabs, onDenied };
  const all = ALL[link.view];
  return (
    <AdminPage section="measurements">
      {link.error !== null ? (
        <>
          <ListHead title={TITLE} tabs={tabs} />
          <Notice error>
            {link.error} Nothing was read.{' '}
            <Link className="underline" href={all.href}>
              {all.label}
            </Link>
          </Notice>
        </>
      ) : link.view === 'startup' ? (
        <StartupView selection={link.startups} change={changeStartups} {...of} />
      ) : (
        <SamplesView selection={link.samples} change={changeSamples} {...of} />
      )}
    </AdminPage>
  );
}
