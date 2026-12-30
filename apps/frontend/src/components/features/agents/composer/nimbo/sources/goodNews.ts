'use client';

import { useEffect } from 'react';
import { hop } from '../hop';
import { newsForNimbo, newsShown, onNimboNews } from '@/components/features/profile/nimboNews';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import { noteSeen, recallSeen } from '../seen';
import type { NimboRoom } from '.';

/** The page has come to rest by then, or the dialog over it has gone. */
export const SETTLES_MS = 600;

const GITHUB: NimboReaction = {
  id: 'news.github',
  mood: 'happy',
  moodMs: 1_800,
  repeats: true,
  priority: BAND.GREETING + 30,
};

/**
 * Nimbo is glad of good news from elsewhere in the app (`nimboNews.ts`). GitHub connected gets a
 * hop and no words, since a toast says it. The first sign-in to each plan that is kept is tucked
 * under its scarf, and it says so once. A renewed one gets a glad face alone.
 */
export function useGoodNews({ account }: Pick<NimboRoom, 'account'>): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  useEffect(() => {
    let settles: number | undefined;
    const show = () => {
      // In a hidden tab it waits for the reader.
      const news = document.hidden ? null : newsForNimbo();
      if (!news) return;
      newsShown();
      if (news.kind === 'github') {
        fire(GITHUB);
        hop();
        return;
      }
      const { runtime } = news;
      const seen = recallSeen(account);
      const renewed = seen?.plans?.includes(runtime) === true;
      fire({
        ...GITHUB,
        id: `news.plan.${runtime}`,
        moodMs: renewed ? GITHUB.moodMs : 2_600,
        wears: renewed ? undefined : 'keepsake',
        // Where nothing is kept it would say so at every sign-in, so it does not.
        says: renewed || !seen ? undefined : 'nimbo.news.plan',
        values: { account: news.account },
        onSaid: () =>
          noteSeen(account, (kept) => ({ ...kept, plans: [...(kept.plans ?? []), runtime] })),
      });
      if (!renewed) hop();
    };
    const soon = () => {
      window.clearTimeout(settles);
      if (newsForNimbo()) settles = window.setTimeout(show, SETTLES_MS);
    };
    soon();
    const unlisten = onNimboNews(soon);
    document.addEventListener('visibilitychange', soon);
    return () => {
      window.clearTimeout(settles);
      unlisten();
      document.removeEventListener('visibilitychange', soon);
    };
  }, [account, fire]);
  return moment;
}
