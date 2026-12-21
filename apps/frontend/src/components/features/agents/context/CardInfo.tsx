'use client';

// A Context card's notes behind its (i): what each number counts, how it was
// made and what it does not cover. The card itself keeps one short caption.

import { useLocale } from '@/components/providers';
import { InfoPopover } from '@/components/ui/InfoPopover';

export interface CardNote {
  /** What the note explains; left out where the sentence names it itself. */
  term?: string;
  text: string;
}

export function CardInfo({ card, notes }: { card: string; notes: CardNote[] }) {
  const { t } = useLocale();
  // A card keeps its notes while its data reloads: a button that went away
  // under an open panel would drop the focus, and the next Escape would stop
  // the run instead of closing the panel.
  if (notes.length === 0) return null;
  return (
    <InfoPopover label={t('context.about', { card })}>
      <ul className="space-y-2">
        {notes.map((note) => (
          <li key={`${note.term ?? ''}:${note.text}`}>
            {note.term ? (
              <b className="font-semibold">{t('context.noteTerm', { term: note.term })}</b>
            ) : null}
            {note.text}
          </li>
        ))}
      </ul>
    </InfoPopover>
  );
}
