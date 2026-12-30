import Link from 'next/link';

import { ErrorText } from '@/components/ui/ErrorText';

import type { Needed, SettingField } from './types';

const LINK =
  'ui-focus-ring rounded-sm font-medium underline underline-offset-2 [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:-inset-x-2 [@media(pointer:coarse)]:after:-inset-y-1';

/** The name of what is needed, which leads there, and the message after it. */
function NeededOne({
  of: { field, place, message },
  onGo,
}: {
  of: Needed;
  onGo?: (field: SettingField) => void;
}) {
  if (place) {
    return (
      <>
        <Link href={place.href} prefetch={false} className={LINK}>
          {place.label}
        </Link>
        : {message}
      </>
    );
  }
  if (!field || !onGo) return message;
  return (
    <>
      <button type="button" onClick={() => onGo(field)} className={LINK}>
        {field.label}
      </button>
      {/* Many messages begin with the name. */}
      {message.startsWith(`${field.label}:`) ? message.slice(field.label.length) : `: ${message}`}
    </>
  );
}

/** What a change needs from elsewhere, each with the way to it. */
export function NeededSettings({
  id,
  needs,
  quiet = false,
  onGo,
  className = '',
}: {
  id?: string;
  needs: Needed[];
  /** While nothing is entered that needs them. */
  quiet?: boolean;
  onGo?: (field: SettingField) => void;
  className?: string;
}) {
  return (
    <div id={id} role={quiet ? undefined : 'alert'} className={`min-w-0 break-words ${className}`}>
      {needs.map((one) =>
        quiet || one.unsure ? (
          <p key={one.id} className={quiet ? 'text-secondary' : 'text-status-warning'}>
            <NeededOne of={one} onGo={onGo} />
          </p>
        ) : (
          <ErrorText key={one.id}>
            <NeededOne of={one} onGo={onGo} />
          </ErrorText>
        ),
      )}
    </div>
  );
}
