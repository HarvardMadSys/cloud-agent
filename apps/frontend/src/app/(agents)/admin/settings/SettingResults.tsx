'use client';

import Link from 'next/link';
import { useState, type ReactNode } from 'react';

import type { SettingField } from '@/components/features/admin/values/types';
import { countOf, idOf } from '@/components/features/admin/values/words';
import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { ForwardIcon } from '@/components/ui/icons';
import { Section } from '@/components/ui/Section';
import { ShowMore } from '@/components/ui/ShowMore';

import { Outlined } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { governorOf, hrefIn, isChanged } from './catalogue';
import type { Only } from './ListChips';
import { findSettings, type Found } from './searchSettings';
import type { SearchPlace } from './searchWords';
import type { SetupLeft } from './setupLeft';
import { AT_RULE, GROUP, Rows, SubjectOutline } from './SubjectGroups';
import type { ConfigurationState } from './useConfiguration';

const PAGE = 40;

export interface Search {
  /** What is typed, without the spaces around it. */
  asked: string;
  only: Only | null;
}

/** What the search or a chip of All settings leaves. */
export function found(
  { asked, only }: Search,
  { catalogue, editor, savedOf }: ConfigurationState,
  left: SetupLeft | null,
): Found[] {
  const applying = new Map(editor.fields.map((field) => [idOf(field), field]));
  const kept = (field: SettingField) => {
    if (only === 'setup') return left?.keys.has(field.key) ?? false;
    return only !== 'changed' || isChanged(field, savedOf(field));
  };
  if (!asked) {
    return catalogue.fields
      .filter((field) => (only === 'setup' || applying.has(idOf(field))) && kept(field))
      .map((field) => ({ field: applying.get(idOf(field)) ?? field }));
  }
  const hits = findSettings(
    catalogue,
    asked,
    (field) => applying.get(idOf(field)) ?? governorOf(catalogue, field, editor.valueOf),
  );
  return only ? hits.filter((hit) => 'field' in hit && kept(hit.field)) : hits;
}

/** What is said of the results, on screen and by a screen reader. */
export function foundInWords(
  { asked, only }: Search,
  hits: Found[],
  left: SetupLeft | null,
): string {
  if (only === 'setup' && !left) return 'To set up';
  if (asked || !only) return countOf(hits.length, 'setting');
  return only === 'changed' ? `${hits.length} changed` : `${left?.count} to set up`;
}

/** Something in the settings that has a form of its own. */
function PlaceRow({ label, path, href }: SearchPlace) {
  return (
    <div className="relative flex min-h-[57px] items-center border-b border-border/60 py-2 text-sm leading-5">
      <div className="min-w-0 flex-1">
        <Link
          href={href}
          prefetch={false}
          className="ui-focus-ring rounded-sm font-medium after:absolute after:inset-0 hover:underline"
        >
          {label}
        </Link>
        <p className="text-xs leading-4 text-muted">{path}</p>
      </div>
      <span className="text-muted">
        <ForwardIcon size={14} />
      </span>
    </div>
  );
}

interface ResultsProps {
  settings: ConfigurationState;
  /** The keys of the settings something waits for. */
  missing: ReadonlySet<string>;
}

function Hits({ hits, settings, missing }: ResultsProps & { hits: Found[] }) {
  const { catalogue } = settings;
  const placeOf = (former?: string) => (field: SettingField) => ({
    href: hrefIn(catalogue, field),
    former,
  });
  return hits.map((hit) =>
    'place' in hit ? (
      <PlaceRow key={hit.place.href} {...hit.place} />
    ) : (
      <Rows
        key={idOf(hit.field)}
        fields={[hit.field]}
        settings={settings}
        missing={missing}
        placeOf={placeOf(hit.former)}
      />
    ),
  );
}

/** What is left to set up, under the part of the service that waits for it. */
function SetupGroups({ left, settings, missing }: ResultsProps & { left: SetupLeft }) {
  const { fields } = settings.catalogue;
  const seen = new Set<string>();
  return (
    <>
      {left.groups.map((group) => {
        const own = group.missing.filter(({ key }) => !seen.has(key));
        const again = group.missing.filter(({ key }) => seen.has(key));
        own.forEach(({ key }) => seen.add(key));
        const known = fields.filter((field) => own.some(({ key }) => key === field.key));
        // One that this page does not know, or that stands in a group above.
        const named = [
          ...own.filter(({ key }) => !fields.some((one) => one.key === key)),
          ...again,
        ];
        return (
          <Section key={group.key} title={group.label} level={3} className={GROUP}>
            <div className={AT_RULE}>
              <Hits
                hits={known.map((field) => ({ field }))}
                settings={settings}
                missing={missing}
              />
              {named.length ? (
                <p className="pt-3 text-sm text-secondary">
                  {known.length ? 'Also needs ' : 'Needs '}
                  {named.map(({ label }) => label).join(', ')}.
                </p>
              ) : null}
            </div>
          </Section>
        );
      })}
      {left.outside.map(({ key, label }) => (
        <p key={key} className="mt-6 text-sm text-secondary first:mt-0">
          Ask the deployment administrator to configure {label} before saving credentials.
        </p>
      ))}
    </>
  );
}

/** In place of what is left to set up, until the server has said it. */
function SetupUnread({ failed, retry }: { failed: string | null; retry: () => void }) {
  if (failed) {
    return (
      <ReadNotice error={`Could not read what is left to set up: ${failed}`} onRetry={retry} />
    );
  }
  return (
    <Outlined
      name="admin:settings"
      loading
      label="Loading what is left to set up…"
      outline={<SubjectOutline />}
    >
      {null}
    </Outlined>
  );
}

/** Settings of any subject, each with the place it stands in, to be edited here. */
export function SettingResults({
  search,
  hits,
  left,
  setup,
  onShowAll,
  ...rows
}: ResultsProps & {
  search: Search;
  /** Null until the settings are read. */
  hits: Found[] | null;
  /** Null while it is not known, which `setup` says more of. */
  left: SetupLeft | null;
  setup: { failed: string | null; retry: () => void };
  onShowAll: () => void;
}) {
  const [pages, setPages] = useState({ of: search.asked, count: 1 });
  const shown = PAGE * (pages.of === search.asked ? pages.count : 1);
  if (!hits) {
    if (rows.settings.failed) return null;
    return (
      <Outlined
        name="admin:settings"
        loading
        label="Loading settings…"
        outline={<SubjectOutline />}
      >
        {null}
      </Outlined>
    );
  }
  const more = hits.length - shown;
  const grouped = !search.asked && search.only === 'setup';
  let body: ReactNode;
  if (search.only === 'setup' && !left) body = <SetupUnread {...setup} />;
  else if (grouped && left?.count) body = <SetupGroups left={left} {...rows} />;
  else if (hits.length) body = <Hits hits={hits.slice(0, shown)} {...rows} />;
  else {
    body = (
      <EmptyState>
        {search.asked
          ? 'No setting matches.'
          : grouped
            ? 'Nothing is left to set up.'
            : 'Every setting is at its default.'}
      </EmptyState>
    );
  }
  return (
    <>
      <div className="mb-5 flex min-h-8 items-center gap-3">
        <h2 className="text-lg font-semibold leading-6 tracking-[-0.012em]">
          {foundInWords(search, hits, left)}
        </h2>
        <Button look="ghost" onClick={onShowAll} className="ml-auto px-2.5 text-xs">
          Show all
        </Button>
      </div>
      {body}
      {!grouped && more > 0 ? (
        <ShowMore
          onClick={() => setPages({ of: search.asked, count: shown / PAGE + 1 })}
          className="mt-3"
        >
          Show {Math.min(PAGE, more)} more
        </ShowMore>
      ) : null}
    </>
  );
}
