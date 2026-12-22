'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { Disclosing } from '@/components/ui/Disclosing';

// How the avatar is made, beside the profile image it stands in for (My
// Settings → Profile). New task shows the avatar small and leaves the page to
// the task box, so the explanation lives here.

const WORK_AREAS = [
  ['backend', 'bg-[#5268A0]', 'M8 5L3 12L8 19M16 5L21 12L16 19M14 4L10 20'],
  [
    'frontend',
    'bg-[#A05E7D]',
    'M6 4h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3ZM3 9H21M10 9V20',
  ],
  ['testing', 'bg-[#377968]', 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM7 12L11 16L17 8'],
  [
    'debugging',
    'bg-[#8D7944]',
    'M12 8a4 4 0 0 1 4 4v4a4 4 0 0 1-8 0v-4a4 4 0 0 1 4-4ZM9 8V6L7 4M15 8V6L17 4M4 10H8M16 10H20M4 15H8M16 15H20M5 20L8 18M16 18L19 20M12 9V18',
  ],
  ['security', 'bg-[#7B609A]', 'M12 3L20 6V11Q20 17 12 21Q4 17 4 11V6ZM8 11L11 14L16 9'],
  [
    'data',
    'bg-[#3F7787]',
    'M20 6a8 3 0 1 1-16 0 8 3 0 0 1 16 0ZM4 6V18C4 22 20 22 20 18V6M4 12C4 16 20 16 20 12',
  ],
  [
    'deployment',
    'bg-[#AF684B]',
    'M7 19H18C24 19 24 10 19 9C18 2 8 2 6 9C0 9 1 19 7 19ZM12 16V8M9 11L12 8L15 11',
  ],
] as const;

export function AvatarGuide() {
  const t = useT();
  const [open, setOpen] = useState(false);
  return (
    // A row of the Profile group, as `SettingsRow` draws one, that opens in place.
    <Disclosing open={open} className="bg-surface">
      <details
        className="group"
        open={open}
        onToggle={(event) => setOpen(event.currentTarget.open)}
      >
        <summary
          // Opened with the rest of the page's update, so what it moves is seen moving.
          onClick={(event) => {
            event.preventDefault();
            setOpen(!open);
          }}
          className="ui-focus-ring ui-press-wide flex min-h-[3.25rem] cursor-pointer list-none items-center justify-between gap-3 px-4 py-2.5 text-sm font-medium leading-5 text-foreground -outline-offset-2 hover:bg-surface-hover [&::-webkit-details-marker]:hidden"
        >
          {t('avatarGuide.title')}
          <svg
            aria-hidden="true"
            viewBox="0 0 12 12"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.4}
            strokeLinecap="round"
            strokeLinejoin="round"
            className="h-3 w-3 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy group-open:rotate-180 motion-reduce:transition-none"
          >
            <path d="m3 4.5 3 3 3-3" />
          </svg>
        </summary>
        <div data-disclosure-body="" hidden={!open} className="px-4 pb-4 pt-1">
          <p className="mb-3 max-w-xl text-[13px] leading-5 text-secondary">
            {t('avatarGuide.choice')}
          </p>
          <p className="max-w-xl text-[13px] leading-5 text-secondary">
            {t('avatarGuide.generation')}
          </p>
          <dl className="mt-4 grid gap-4 text-[13px] leading-5 sm:grid-cols-2">
            {(['character', 'theme', 'badges', 'default'] as const).map((aspect) => (
              <div key={aspect}>
                <dt className="font-medium text-foreground">{t(`avatarGuide.${aspect}`)}</dt>
                <dd className="mt-0.5 text-secondary">{t(`avatarGuide.${aspect}Description`)}</dd>
              </div>
            ))}
          </dl>
          <h3 className="mt-5 text-[13px] font-medium leading-5 text-foreground">
            {t('avatarGuide.legend')}
          </h3>
          <ul className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
            {WORK_AREAS.map(([area, color, path]) => (
              <li key={area} className="flex items-center gap-2 text-secondary">
                <span
                  aria-hidden="true"
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-white ${color}`}
                >
                  <svg
                    width="20"
                    height="20"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d={path} />
                  </svg>
                </span>
                <span>{t(`avatarGuide.legend.${area}`)}</span>
              </li>
            ))}
          </ul>
          <p className="mt-4 max-w-xl text-xs leading-5 text-secondary">
            {t('avatarGuide.controls')}
          </p>
        </div>
      </details>
    </Disclosing>
  );
}
