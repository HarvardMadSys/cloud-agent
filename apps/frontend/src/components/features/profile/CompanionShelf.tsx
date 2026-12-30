'use client';

import { useEffect, useId, useRef, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers';
import { useRead } from '@/components/providers/useRead';
import {
  pageLanguage,
  popoverContainer,
  useAnchoredPopover,
} from '@/components/ui/anchoredPopover';
import { Bone } from '@/components/ui/Bone';
import { CheckIcon } from '@/components/ui/icons';
import { moveWithoutChoosing } from '@/components/ui/radioKeys';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import type { CompanionName } from '@/lib/api/companions';
import '@/lib/i18n/dictionaries/companions';
import { announceShelf } from './companionEvents';
import { companionPictures, pickCompanion } from './companionChoice';
import { useLastUserProfile } from './useUserProfile';

/** In the order they are offered, so that the shelf has its places before the pictures come. */
const COMPANIONS = [
  'pikachu',
  'bulbasaur',
  'charmander',
  'squirtle',
  'eevee',
  'gengar',
  'jigglypuff',
] as const satisfies readonly CompanionName[];

/** One row of seven, its padding and border included; four and three on a phone. */
const WIDTH = 556;

const DISC =
  'relative h-14 w-14 rounded-full transition-transform duration-snappy ease-spring-snappy peer-focus-visible:ring-2 peer-focus-visible:ring-focus peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-surface-raised motion-safe:group-hover:scale-105';

/**
 * The companions, to pick one. A press picks, saves and closes: nothing is left to confirm, and
 * the avatar it opened from shows the pick. The one the account has is ticked, whether or not its
 * owner picked it, and picking it keeps it.
 */
export function CompanionShelf({
  userId,
  trigger,
  under,
  onClose,
}: {
  userId: string;
  trigger: RefObject<HTMLButtonElement | null>;
  /** What the trigger stands in: the shelf opens under it and keeps to its sides. */
  under?: RefObject<HTMLElement | null>;
  onClose: () => void;
}) {
  const t = useT();
  const name = useId();
  const panel = useRef<HTMLDivElement>(null);
  const { data, error, refreshing, refresh } = useRead(companionPictures, []);
  const failed = error !== null && data === null;
  const current = useLastUserProfile(userId)?.companion;
  const style = useAnchoredPopover(true, trigger, panel, {
    align: 'center',
    gap: 8,
    width: WIDTH,
    maxHeight: 360,
    keepClear: under,
  });
  // A hidden element cannot take focus, so wait for the placement.
  const placed = style.visibility === 'visible';
  useEffect(() => {
    if (!placed) return;
    const first = panel.current?.querySelector<HTMLElement>('input:checked, button');
    (first ?? panel.current)?.focus({ preventScroll: true });
    // Again as the companions and the notice that they could not be read take each other's place.
  }, [placed, failed]);

  useEffect(() => (placed ? announceShelf(panel.current!) : undefined), [placed]);

  const closeAndReturn = () => {
    onClose();
    trigger.current?.focus({ preventScroll: true });
  };
  useDismissOutside(true, [panel, trigger], onClose);
  useTopLayerEscape(true, onClose, trigger);

  const pick = (companion: CompanionName, picture: string) => {
    closeAndReturn();
    void pickCompanion(userId, companion, picture, () => toast.error(t('companions.saveFailed')));
  };

  const container = popoverContainer(trigger.current);
  if (!container) return null;
  return createPortal(
    <div
      ref={panel}
      role="dialog"
      aria-label={t('companions.choose')}
      lang={pageLanguage(trigger.current)}
      tabIndex={-1}
      style={style}
      onKeyDown={(event) => {
        // The radio group is one stop, and the only one.
        if (event.key !== 'Tab' || failed) return;
        event.preventDefault();
        closeAndReturn();
      }}
      className={`ui-pop z-[110] rounded-xl border border-border bg-surface-raised p-3 text-foreground shadow-card outline-none ${SCROLL_AREA}`}
    >
      {failed ? (
        <RetryNotice
          message={t('companions.loadFailed')}
          busy={refreshing}
          onRetry={() => void refresh()}
        />
      ) : (
        <div
          role="radiogroup"
          aria-label={t('companions.choose')}
          aria-busy={!data}
          onKeyDown={moveWithoutChoosing}
          className="flex flex-wrap justify-center gap-x-1 gap-y-2"
        >
          {COMPANIONS.map((companion) => {
            const picture = data?.companions.find((item) => item.companion === companion)?.data_url;
            const ticked = companion === current;
            return (
              <label
                key={companion}
                className="group relative flex w-[4.5rem] cursor-pointer flex-col items-center gap-1.5 rounded-lg py-1.5"
              >
                <input
                  type="radio"
                  name={name}
                  value={companion}
                  checked={ticked}
                  readOnly
                  // A click, not a change: the ticked one can be picked too.
                  onClick={() => picture && pick(companion, picture)}
                  className="peer sr-only"
                />
                <span className={DISC}>
                  {picture ? (
                    // Drawn by the server as inline SVG.
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={picture} alt="" className="h-full w-full rounded-full" />
                  ) : (
                    <Bone className="h-full w-full !rounded-full" />
                  )}
                  {ticked ? (
                    <>
                      <span className="absolute -inset-[3px] rounded-full border-2 border-accent" />
                      <span className="absolute -bottom-0.5 -right-0.5 flex h-5 w-5 items-center justify-center rounded-full border-2 border-surface-raised bg-accent-fill text-accent-fill-foreground">
                        <CheckIcon size={10} />
                      </span>
                    </>
                  ) : null}
                </span>
                <span
                  className={`text-xs leading-4 ${ticked ? 'font-medium text-foreground' : 'text-secondary group-hover:text-foreground'}`}
                >
                  {t(`companion.${companion}`)}
                </span>
              </label>
            );
          })}
        </div>
      )}
    </div>,
    container,
  );
}
