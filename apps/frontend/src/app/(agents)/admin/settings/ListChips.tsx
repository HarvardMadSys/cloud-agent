import { FilterChip } from '@/components/ui/FilterChip';

import { ReadNotice } from '../ReadNotice';
import { isChanged } from './catalogue';
import type { SetupLeft } from './setupLeft';
import type { ConfigurationState } from './useConfiguration';

/** One of the two lists that All settings can be narrowed to. */
export type Only = 'changed' | 'setup';

/** The two lists, on All settings and over the one that is open, where the chip keeps the focus. */
export function ListChips({
  only,
  settings: { configuration, editor, savedOf, failed, retry },
  left,
  onOnly,
}: {
  only: Only | null;
  settings: ConfigurationState;
  /** Null while it is not known. */
  left: SetupLeft | null;
  onOnly: (only: Only | null) => void;
}) {
  const changed = editor.fields.filter((field) => isChanged(field, savedOf(field))).length;
  const chip = (list: Only) => ({
    size: 'md' as const,
    pressed: only === list,
    onClick: () => onOnly(only === list ? null : list),
  });
  return (
    // Its room is kept, so that nothing below moves as the counts or a failure arrive.
    <div className="mb-3 flex min-h-9 items-center gap-0.5 [@media(pointer:coarse)]:min-h-11">
      {configuration ? (
        <FilterChip {...chip('changed')} count={changed} className="-ml-2.5">
          Changed
        </FilterChip>
      ) : (
        <ReadNotice
          error={failed && `Could not read the settings: ${failed}`}
          onRetry={() => void retry()}
        />
      )}
      {/* Last, since its answer comes by itself. */}
      {configuration && (!left || left.count || only === 'setup') ? (
        <FilterChip
          {...chip('setup')}
          count={
            left ? (
              <span className={left.count ? 'font-semibold text-status-info' : undefined}>
                {left.count}
              </span>
            ) : undefined
          }
        >
          To set up
        </FilterChip>
      ) : null}
    </div>
  );
}
