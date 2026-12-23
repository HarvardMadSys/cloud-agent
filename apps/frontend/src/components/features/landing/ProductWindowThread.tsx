'use client';

// The product window's chat: the request, a row for each call the agent makes, on one ground, its
// answer and the quiet row a turn ends with, then the turn that opens the pull request.

import {
  useLayoutEffect,
  useRef,
  useState,
  type ReactElement,
  type ReactNode,
  type RefObject,
} from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ReasoningMark } from '../agents/conversation/ReasoningMark';
import type { DemoExample, DemoFrame, DemoStep } from './demoScript';
import {
  ChangesIcon,
  CheckIcon,
  CopyIcon,
  ForkIcon,
  OpenPageIcon,
  PullRequestIcon,
  StepIcon,
} from './ProductWindowIcons';
import { PromptText } from './ProductWindowParts';
import styles from './ProductDemo.module.css';

function withCode(text: string): ReactNode[] {
  return text.split('`').map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part));
}

const STEP_TITLES: Record<DemoStep['kind'], TranslationKey> = {
  read: 'landing.demo.stepRead',
  create: 'landing.demo.stepCreate',
  edit: 'landing.demo.stepEdit',
  run: 'landing.demo.stepRun',
  tool: 'landing.demo.stepMemory',
};

function changed({ added, removed }: { added?: number; removed?: number }): string {
  return [added ? `+${added}` : '', removed ? `−${removed}` : ''].filter(Boolean).join(' ');
}

/** A call: what it does, then what came of it and how long it took. */
function StepRow({ step, started, done }: { step: DemoStep; started: boolean; done: boolean }) {
  const t = useT();
  const failed = done && step.failed === true;
  return (
    <li
      className={styles.step}
      data-started={started}
      data-done={done}
      data-shown={started}
      data-failed={failed}
    >
      <span className={styles.stepIcon}>
        {done ? <StepIcon kind={step.kind} failed={failed} /> : <i className={styles.liveDot} />}
      </span>
      <span className={styles.stepLine}>
        <b>{t(STEP_TITLES[step.kind], { target: step.path })}</b>
        <span className={styles.stepResult}>
          {done ? (step.diff ? changed(step.diff) : step.result) : t('landing.demo.running')}
        </span>
      </span>
      <span className={styles.stepTook}>
        {done && step.took ? t('landing.demo.seconds', { count: step.took }) : null}
      </span>
      {step.note ? <span className={styles.stepNote}>{step.note}</span> : null}
    </li>
  );
}

/**
 * The line at the end of the chat while the agent works and runs no call. `live` stops the mark of
 * a line that is laid out but does not show.
 */
function Thinking({ live = true }: { live?: boolean }) {
  const t = useT();
  return (
    <>
      <span className={styles.stepIcon}>
        {/* The app's own mark, at the size of the icons here. */}
        <ReasoningMark thinking={live} className="scale-[0.875] text-accent" />
      </span>
      {t('landing.demo.thinkingLine')}
    </>
  );
}

/** What every turn ends with, after the actions of its own: copy, fork, and what it ran. */
function TurnActions({ children }: { children?: ReactNode }): ReactElement {
  const t = useT();
  return (
    <span className={styles.quiet}>
      {children}
      <CopyIcon />
      <ForkIcon />
      <span>{t('landing.demo.viewExecution')}</span>
    </span>
  );
}

function ViewChanges() {
  const t = useT();
  return (
    <span>
      <ChangesIcon />
      {t('landing.demo.viewChanges')}
    </span>
  );
}

interface TurnProps {
  example: DemoExample;
  frame: DemoFrame;
}

/** The pull request has been asked for, which starts the task's second turn. */
const isAsked = (frame: DemoFrame) => frame.row === 'busy' || frame.row === 'opened';

/** The task's turn ends with the way to its changes, until a later turn has it. */
function RunFooter({ frame }: { frame: DemoFrame }) {
  return (
    <div
      className={styles.row}
      data-state={frame.row}
      data-shown={frame.row !== 'hidden'}
      data-demo="pr-row"
    >
      <TurnActions>{isAsked(frame) ? null : <ViewChanges />}</TurnActions>
    </div>
  );
}

/** The pull request: its owner asks for it, and the agent opens it. */
function PullRequestTurn({ frame, example }: TurnProps) {
  const t = useT();
  const asked = isAsked(frame);
  return (
    <>
      <p className={styles.message} data-in={asked} data-shown={asked} data-demo="ask">
        {t('landing.demo.askPr')}
      </p>
      <div className={styles.opened} data-state={frame.row} data-demo="pr">
        <span
          className={`${styles.thinking} ${styles.openedBusy}`}
          data-shown={frame.row === 'busy'}
        >
          <Thinking live={frame.row === 'busy'} />
        </span>
        <span className={styles.openedDone} data-shown={frame.row === 'opened'}>
          <span className={styles.prLine}>
            <PullRequestIcon />
            {t('landing.demo.prOpened', { number: example.pr.number })}
            <span className={styles.checks} data-passed={frame.checksPassed}>
              <span className={styles.checksRunning}>
                <i className={styles.checksSpin} />
                {t('landing.demo.checksRunning')}
              </span>
              <span className={styles.checksPassed}>
                <CheckIcon />
                {t('landing.demo.checksPassed')}
              </span>
            </span>
          </span>
          <TurnActions>
            <ViewChanges />
            <span>
              <OpenPageIcon />
              {t('landing.demo.openPr')}
            </span>
            <span>{t('landing.demo.review')}</span>
            <span>{t('landing.demo.watchMerge')}</span>
          </TurnActions>
        </span>
      </div>
    </>
  );
}

/**
 * Where a line ends inside the thread, wherever its entrance has got to. A part that is still
 * sliding in is its lines' offset parent, so the offsets are added up to the thread.
 */
function bottomWithin(thread: HTMLElement, line: HTMLElement): number {
  let bottom = line.offsetHeight;
  for (let at: Element | null = line; at instanceof HTMLElement && at !== thread; ) {
    bottom += at.offsetTop;
    at = at.offsetParent;
  }
  return bottom;
}

/**
 * How far the thread moves up so its latest shown line stays in view. Only lines marked
 * `data-shown` count: the rest are laid out but not yet faded in. `watch` changes whenever a line
 * is shown or the text changes.
 */
function useFollowLatest(watch: string): [RefObject<HTMLDivElement>, number] {
  const thread = useRef<HTMLDivElement>(null);
  const [shift, setShift] = useState(0);
  useLayoutEffect(() => {
    const element = thread.current;
    const body = element?.parentElement;
    if (!element || !body) return;
    const measure = () => {
      let bottom = 0;
      element.querySelectorAll<HTMLElement>('[data-shown="true"]').forEach((line) => {
        bottom = Math.max(bottom, bottomWithin(element, line));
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

export function Thread({ frame, example }: TurnProps) {
  const thinking = frame.worked === 'running' && frame.stepsDone === frame.stepsStarted;
  const shown = [frame.sent, frame.worked, frame.stepsStarted, thinking, frame.answer, frame.row];
  const [thread, shift] = useFollowLatest([example.prompt, ...shown].join('|'));
  // What has moved above the top edge fades out, as in a scrolled chat.
  const fade = `linear-gradient(to bottom, transparent ${shift - 16}px, #000 ${shift + 8}px)`;
  return (
    <div
      ref={thread}
      className={styles.thread}
      style={
        shift
          ? { transform: `translateY(-${shift}px)`, maskImage: fade, WebkitMaskImage: fade }
          : undefined
      }
    >
      <p
        className={styles.message}
        data-in={frame.sent}
        data-shown={frame.sent}
        data-demo="message"
      >
        <PromptText text={example.prompt} sections={example.draft !== undefined} />
      </p>
      <ol className={styles.steps} data-ground={frame.stepsStarted > 0}>
        {example.steps.map((step, index) => (
          <StepRow
            key={index}
            step={step}
            started={index < frame.stepsStarted}
            done={index < frame.stepsDone}
          />
        ))}
        {/* The next call takes this line's place, at the same height and on the same ground. */}
        {thinking ? (
          <li className={styles.thinking} data-shown="true">
            <Thinking />
          </li>
        ) : null}
      </ol>
      <p className={styles.answer} data-in={frame.answer} data-shown={frame.answer}>
        {withCode(example.answer)}
      </p>
      <RunFooter frame={frame} />
      <PullRequestTurn frame={frame} example={example} />
    </div>
  );
}
