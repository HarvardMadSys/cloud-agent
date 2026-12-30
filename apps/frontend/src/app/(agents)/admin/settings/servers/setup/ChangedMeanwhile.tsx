import { agoInWords } from '@/components/features/admin/values/words';
import { Button } from '@/components/ui/Button';
import type { ChangedSetting } from '@/lib/api/compute';

const firstName = (name: string) => name.trim().split(/\s+/)[0];

/** Somebody else saved another value while the form was open. Which one the run takes is asked. */
export function ChangedMeanwhile({
  label,
  changed: { value, by, at },
  onMine,
  onTheirs,
}: {
  label: string;
  changed: ChangedSetting;
  onMine: () => void;
  onTheirs: () => void;
}) {
  const now = value === null || value === '' ? 'not set' : String(value);
  return (
    <div
      role="group"
      aria-label={`${label} was changed meanwhile`}
      className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-status-warning-tint py-2 pl-3 pr-2 text-[13px] leading-5"
    >
      <p className="min-w-0 [overflow-wrap:anywhere]">
        {by
          ? `${by} changed this to ${now}${at ? `, ${agoInWords(at)}` : ''}.`
          : `This was changed to ${now} meanwhile.`}
      </p>
      <span className="ml-auto flex flex-wrap justify-end gap-1.5">
        <Button data-answer="" onClick={onMine}>
          Keep mine
        </Button>
        <Button onClick={onTheirs}>{by ? `Keep ${firstName(by)}’s` : 'Keep theirs'}</Button>
      </span>
    </div>
  );
}
