'use client';

// The parts of the product window that show what the hero leads with: the
// new-task screen with its owner's portrait, a suggestion for the next
// request, Improve prompt among the composer's prompt options, and a prompt
// that keeps the rewrite's sections. Like the rest of the window, they are drawn for the
// likeness and hidden from assistive technology; the page says the same.

import { Fragment, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { DemoFrame } from './demoScript';
import styles from './ProductDemo.module.css';

// The app's own colours and badge icons for the two work areas drawn
// (`AvatarGuide.tsx`): testing leads, so the habitat takes its colour.
const AREAS = [
  {
    area: 'testing',
    color: '#377968',
    path: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM7 12L11 16L17 8',
  },
  { area: 'backend', color: '#5268A0', path: 'M8 5L3 12L8 19M16 5L21 12L16 19M14 4L10 20' },
] as const;

const SPARK = 'm8 1 1.8 5.2L15 8l-5.2 1.8L8 15l-1.8-5.2L1 8l5.2-1.8L8 1Z';

/** A generic companion, not the product's own avatar art, with badges for two work areas. */
function Portrait() {
  return (
    <span className={styles.portrait}>
      <span className={styles.portraitTile}>
        <span className={styles.companion}>
          <i />
          <i />
        </span>
      </span>
      {AREAS.map(({ area, color, path }) => (
        <span
          key={area}
          className={styles.portraitBadge}
          data-area={area}
          style={{ backgroundColor: color }}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d={path} />
          </svg>
        </span>
      ))}
      <svg className={styles.portraitSpark} viewBox="0 0 20 20" fill="currentColor">
        <path d={SPARK} />
      </svg>
    </span>
  );
}

/**
 * The app's new-task screen: the portrait over the question and the line
 * under it. The composer sits right below, in the middle of the page.
 */
export function NewTaskScreen({ frame }: { frame: DemoFrame }) {
  const t = useT();
  return (
    <div className={styles.empty} data-out={frame.sent}>
      <Portrait />
      <strong>{t('landing.demo.emptyTitle')}</strong>
      <span>{t('landing.demo.emptyLede')}</span>
    </div>
  );
}

/**
 * Under the composer, a suggestion drawn from the owner's recent requests,
 * which lights up while an example follows it.
 */
export function Suggestion({ frame }: { frame: DemoFrame }) {
  const t = useT();
  return (
    <span className={styles.tip} data-lit={frame.suggestion} data-demo="suggestion">
      <span className={styles.tipHead}>
        <svg viewBox="0 0 20 20" fill="currentColor">
          <path d={SPARK} />
        </svg>
        {t('landing.demo.suggestions')}
      </span>
      <b className={styles.tipTitle}>{t('landing.learnPortraitTip')}</b>
      <span className={styles.tipReason}>{t('landing.learnPortraitTipReason')}</span>
    </span>
  );
}

/**
 * The composer's prompt options, as the list the app opens under the box:
 * Improve prompt, which shows its progress inside the button, the choice to be
 * asked questions first, and what it did once done, in the app's words.
 */
export function RewriteRow({ state, ready }: { state: DemoFrame['rewrite']; ready: boolean }) {
  const t = useT();
  return (
    <div className={styles.rewrite} data-state={state} data-demo="rewrite">
      <span className={styles.rewriteButton} data-ready={ready} data-pressed={state === 'pressed'}>
        <span className={styles.rewriteIdle}>
          <svg
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.5}
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="m4 16 9-9 3-3-2-2-3 3-9 9v2h2Zm6-10 2 2M5 2v4M3 4h4M15 12v5M12.5 14.5h5" />
          </svg>
          {t('landing.learnPromptRewrite')}
        </span>
        <span className={styles.rewriteBusy}>
          <i className={styles.rewriteSpin} />
          {t('landing.demo.rewriting')}
        </span>
      </span>
      <span className={styles.rewriteCheck}>
        <i />
        {t('landing.demo.clarify')}
      </span>
      <span className={styles.rewriteApplied}>
        {t('landing.demo.rewriteApplied')} <u>{t('landing.demo.revert')}</u>
      </span>
    </div>
  );
}

/** A layout effect in the browser; on the server, where nothing is laid out, a plain one. */
const useBrowserLayoutEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect;

/** A section label a rewrite starts its lines with, such as "Objective:". */
const SECTION = /^[^:：\n]{1,24}[:：]/;

/**
 * A prompt as written. A rewritten one keeps its lines, and its section labels
 * are set in bold so the structure reads at a glance.
 */
export function PromptText({ text, sections }: { text: string; sections: boolean }) {
  if (!sections) return <>{text}</>;
  return (
    <>
      {text.split('\n').map((line, index) => {
        const label = SECTION.exec(line)?.[0] ?? '';
        return (
          <Fragment key={index}>
            {index ? '\n' : null}
            {label ? <b>{label}</b> : null}
            {line.slice(label.length)}
          </Fragment>
        );
      })}
    </>
  );
}

/**
 * How far the thread moves up so its latest shown line stays in view, as the
 * app's own thread follows new output. Only lines marked `data-shown` count:
 * the rest are laid out already but not yet faded in. `watch` changes
 * whenever a line is shown or the text changes.
 */
export function useFollowLatest(watch: string): [RefObject<HTMLDivElement>, number] {
  const thread = useRef<HTMLDivElement>(null);
  const [shift, setShift] = useState(0);
  useBrowserLayoutEffect(() => {
    const element = thread.current;
    const body = element?.parentElement;
    if (!element || !body) return;
    const measure = () => {
      let bottom = 0;
      element.querySelectorAll<HTMLElement>('[data-shown="true"]').forEach((line) => {
        bottom = Math.max(bottom, line.offsetTop + line.offsetHeight);
      });
      const style = window.getComputedStyle(body);
      const room =
        body.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
      setShift(Math.max(0, Math.ceil(bottom - room)));
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(body);
    return () => observer.disconnect();
  }, [watch]);
  return [thread, shift];
}
