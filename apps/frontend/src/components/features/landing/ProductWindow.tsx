'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { BrandMark } from '@/components/BrandMark';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { AgentMark } from './AgentMarks';
import {
  AGENT_IDS,
  AGENT_MODELS,
  AGENT_NAMES,
  MEMORY_RULE,
  type DemoExample,
  type DemoFrame,
  type AgentId,
  type DemoStep,
} from './demoScript';
import {
  ArchiveIcon,
  CheckIcon,
  CheckMark,
  ChevronIcon,
  DotsIcon,
  EnterIcon,
  GitHubIcon,
  NewProjectIcon,
  PanelIcon,
  PencilIcon,
  PlusIcon,
  PullRequestIcon,
  SearchIcon,
  SendIcon,
  SlidersIcon,
  StepIcon,
} from './ProductWindowIcons';
import {
  NewTaskScreen,
  PromptText,
  RewriteRow,
  Suggestion,
  useFollowLatest,
} from './ProductWindowParts';
import { Diffstat, Workspace } from './ProductWindowWorkspace';
import styles from './ProductDemo.module.css';

function localizeResult(result: string | undefined, t: Translator): string | undefined {
  if (result === 'saved') return t('landing.learnMemorySaved');
  const failed = result && /^(\d+) failed$/.exec(result);
  if (failed) return t('landing.demo.stepFailed', { count: Number(failed[1]) });
  const passed = result && /^(\d+) passed$/.exec(result);
  if (passed) return t('landing.demo.stepPassed', { count: Number(passed[1]) });
  return result;
}

function localizeStep(step: DemoStep, t: Translator): DemoStep {
  const path = step.path === '3 callers' ? t('landing.demo.callers', { count: 3 }) : step.path;
  const note = step.note === MEMORY_RULE ? t('landing.learnMemoryRule1') : step.note;
  return { ...step, path, note, result: localizeResult(step.result, t) };
}

/** The text of each example that starts from a draft. */
const DRAFTS: Partial<Record<DemoExample['id'], TranslationKey>> = {
  agentability: 'landing.demo.agentability.draft',
};

function localizeExample(example: DemoExample, t: Translator): DemoExample {
  const draft = DRAFTS[example.id];
  return {
    ...example,
    title: t(`landing.demo.${example.id}.title`),
    prompt: t(`landing.demo.${example.id}.prompt`),
    draft: example.draft !== undefined && draft ? t(draft) : undefined,
    answer: t(`landing.demo.${example.id}.answer`),
    steps: example.steps.map((step) => localizeStep(step, t)),
  };
}

function localizeTyped(rawPrompt: string, localizedPrompt: string, typed: string): string {
  if (!typed) return '';
  if (localizedPrompt === rawPrompt || !rawPrompt.length) return typed;
  const count = Math.max(1, Math.round((typed.length / rawPrompt.length) * localizedPrompt.length));
  return localizedPrompt.slice(0, count);
}

/**
 * What the composer holds: part of the draft until Improve prompt
 * replaces it, else the prompt.
 */
function composerText(example: DemoExample, localized: DemoExample, frame: DemoFrame): string {
  const drafting = example.draft !== undefined && frame.rewrite !== 'done';
  return drafting
    ? localizeTyped(example.draft ?? '', localized.draft ?? '', frame.typed)
    : localizeTyped(example.prompt, localized.prompt, frame.typed);
}

/** Show `value`, fading the old one out first when it changes. */
function useCrossfade<T>(value: T, instant: boolean): [T, boolean] {
  const [shown, setShown] = useState(value);
  const [fading, setFading] = useState(false);
  useEffect(() => {
    // Back to the value on screen before the fade finished (a replay, say):
    // the pending swap was cancelled, so nothing will end the fade but this.
    if (Object.is(value, shown)) {
      setFading(false);
      return;
    }
    if (instant) {
      setShown(value);
      setFading(false);
      return;
    }
    setFading(true);
    const timer = window.setTimeout(() => {
      setShown(value);
      setFading(false);
    }, 170);
    return () => window.clearTimeout(timer);
  }, [value, shown, instant]);
  return [shown, fading];
}

function Crossfade({ value, instant }: { value: string; instant: boolean }) {
  const [shown, fading] = useCrossfade(value, instant);
  return (
    <span className={styles.swap} data-fading={fading}>
      {shown}
    </span>
  );
}

function withCode(text: string): ReactNode[] {
  return text.split('`').map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part));
}

/** How a task in the list stands: at work, or finished. */
function TaskGlyph({ running }: { running: boolean }) {
  return running ? <i className={styles.taskSpin} /> : <CheckMark className={styles.taskDone} />;
}

type ListedTask = { title: TranslationKey; unread?: boolean };

// The other tasks in the list, under each project.
const WEB_TASKS: ListedTask[] = [
  { title: 'landing.demo.sidebarTask1', unread: true },
  { title: 'landing.demo.sidebarTask2' },
];
const SIMULATOR_TASKS: ListedTask[] = [
  { title: 'landing.demo.sidebarTask3', unread: true },
  { title: 'landing.demo.sidebarTask4' },
];

function ListedTasks({ tasks }: { tasks: ListedTask[] }) {
  const t = useT();
  return (
    <>
      {tasks.map((task) => (
        <span key={task.title} className={styles.task}>
          <span>{t(task.title)}</span>
          <TaskGlyph running={false} />
          <span className={styles.dot} data-on={task.unread === true} />
        </span>
      ))}
    </>
  );
}

function Project({ name }: { name: string }) {
  return (
    <span className={styles.project}>
      <ChevronIcon />
      {name}
    </span>
  );
}

/**
 * The app's task list: its name, New task, the projects and their tasks, and
 * under them the archive and the account. A task joins the list when it is
 * sent.
 */
function Sidebar({ frame, example }: WindowProps) {
  const t = useT();
  const { branding } = useSiteConfig();
  return (
    <aside aria-hidden="true" className={styles.sidebar}>
      <span className={styles.brand}>
        <BrandMark className="h-[18px] w-[18px]" />
        <b>{branding.appName}</b>
        <PanelIcon />
      </span>
      <span className={styles.newTask}>
        <PencilIcon />
        {t('landing.demo.newTask')}
      </span>
      <span className={styles.label}>
        {t('landing.demo.projects')}
        <SearchIcon />
        <NewProjectIcon />
      </span>
      <Project name="web" />
      <span className={`${styles.task} ${styles.taskHere}`} data-in={frame.sent}>
        <span>{example.title}</span>
        <TaskGlyph running={frame.dot === 'running'} />
        <span className={styles.dot} data-on={frame.dot === 'review'} />
      </span>
      <ListedTasks tasks={WEB_TASKS} />
      <Project name="simulator" />
      <ListedTasks tasks={SIMULATOR_TASKS} />
      <span className={styles.sideFoot}>
        <span>
          <ArchiveIcon />
          {t('landing.demo.archived')}
        </span>
        <span className={styles.account}>
          <span className={styles.avatar}>Y</span>
          {t('landing.demo.you')}
          <DotsIcon />
        </span>
      </span>
    </aside>
  );
}

/** The tool a step calls, as the app's chips name it; a tool call is named by its path. */
const STEP_TOOLS: Record<DemoStep['kind'], string> = {
  read: 'Read',
  edit: 'Edit',
  run: 'Bash',
  tool: '',
};

/** One tool call, as the chip the app draws for it, with what the call was given under it. */
function StepRow({ step, started, done }: { step: DemoStep; started: boolean; done: boolean }) {
  const tone = step.tone === 'ok' ? styles.ok : step.tone === 'bad' ? styles.bad : '';
  return (
    <li
      className={styles.step}
      data-started={started}
      data-done={done}
      data-shown={started}
      data-failed={step.tone === 'bad'}
    >
      <span className={styles.stepChip}>
        <StepIcon kind={step.kind} />
        {STEP_TOOLS[step.kind] ? <b>{STEP_TOOLS[step.kind]}</b> : null}
        <span className={step.kind === 'tool' ? styles.stepTool : styles.stepPath}>
          {step.path}
        </span>
        <span className={styles.stepResult}>
          <i className={styles.stepSpin} />
          <span className={`${styles.stepValue} ${tone}`}>
            {step.diff ? <Diffstat {...step.diff} /> : step.result}
          </span>
        </span>
      </span>
      {step.note ? <span className={styles.stepNote}>{step.note}</span> : null}
    </li>
  );
}

/** What a run left: the way to its changes and to what it ran. */
function RunFooter({ frame }: WindowProps) {
  const t = useT();
  return (
    <div
      className={styles.row}
      data-state={frame.row}
      data-shown={frame.row !== 'hidden'}
      data-demo="pr-row"
    >
      <span className={styles.rowActions}>
        <span className={styles.button}>{t('landing.demo.viewChanges')}</span>
        <span className={styles.rowLink}>{t('landing.demo.viewExecution')}</span>
      </span>
    </div>
  );
}

/**
 * The pull request, opened the way the app opens one: its owner asks for it,
 * and the agent does it. Then the turn's own actions, as the app orders them.
 */
function PullRequestTurn({ frame, example }: WindowProps) {
  const t = useT();
  const asked = frame.row === 'busy' || frame.row === 'opened';
  return (
    <>
      <p className={styles.message} data-in={asked} data-shown={asked} data-demo="ask">
        {t('landing.demo.askPr')}
      </p>
      <div className={styles.opened} data-state={frame.row} data-shown={asked} data-demo="pr">
        <span className={styles.openedBusy}>
          <span className={styles.spin} />
          {t('landing.demo.working')}
        </span>
        <span className={styles.openedDone}>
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
          <span className={styles.rowActions}>
            <span className={`${styles.button} ${styles.buttonDark}`}>
              {t('landing.demo.openPr')}
            </span>
            <span className={styles.button}>{t('landing.demo.review')}</span>
            <span className={styles.button}>{t('landing.demo.watchMerge')}</span>
          </span>
        </span>
      </div>
    </>
  );
}

/** The chat: the request, the agent's tool calls and its answer, then what the run left. */
function Thread(props: WindowProps) {
  const { frame, example } = props;
  const t = useT();
  const shown = [frame.sent, frame.worked, frame.stepsStarted, frame.answer, frame.row];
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
      <ol className={styles.steps}>
        {example.steps.map((step, index) => (
          <StepRow
            key={index}
            step={step}
            started={index < frame.stepsStarted}
            done={index < frame.stepsDone}
          />
        ))}
      </ol>
      <span
        className={styles.worked}
        data-state={frame.worked}
        data-shown={frame.worked === 'running'}
      >
        <span className={styles.spin} />
        {t('landing.demo.working')}
      </span>
      <p className={styles.answer} data-in={frame.answer} data-shown={frame.answer}>
        {withCode(example.answer)}
      </p>
      <RunFooter {...props} />
      <PullRequestTurn {...props} />
    </div>
  );
}

/**
 * The one box a task is written in. On the new-task page it sits in the middle
 * with the project, the branch and the agent in its bar, and Run; once the
 * task is sent it is the chat's box at the foot, with the model and the
 * reasoning. Its lists open under it, as in the app.
 */
function Composer({ frame, instant }: WindowProps) {
  const t = useT();
  const ready = frame.typed.length > 0;
  return (
    <div className={styles.dock} data-task={frame.sent}>
      <div className={styles.composer} data-focus={frame.focus} data-rewrite={frame.rewrite}>
        <p className={styles.composerText} data-demo="composer">
          {frame.focus ? (
            <>
              <span className={styles.typed}>
                <PromptText text={frame.typed} sections={frame.rewrite === 'done'} />
              </span>
              <span className={styles.caret} />
            </>
          ) : (
            t(frame.sent ? 'landing.demo.placeholder' : 'landing.demo.describe')
          )}
        </p>
        <div className={styles.composerBar}>
          <span className={styles.barIcon}>
            <PlusIcon />
          </span>
          <span className={styles.barIcon} data-on={frame.rewrite !== 'idle'}>
            <SlidersIcon />
          </span>
          <span className={`${styles.pill} ${styles.barNew} ${styles.barExtra}`}>
            <GitHubIcon />
            web
            <ChevronIcon />
          </span>
          <span className={`${styles.pill} ${styles.barNew} ${styles.barExtra}`}>
            <span className={styles.pillLabel}>{t('landing.demo.branch')}</span>
            main
            <ChevronIcon />
          </span>
          <span className={`${styles.pill} ${styles.barNew}`} data-on={frame.picker}>
            <AgentPill agent={frame.agent} instant={instant} />
            <span className={styles.pillModel}>
              <Crossfade value={AGENT_MODELS[frame.agent]} instant={instant} />
            </span>
            <ChevronIcon />
          </span>
          <span className={`${styles.pill} ${styles.barTask}`}>
            {AGENT_MODELS[frame.agent]}
            <ChevronIcon />
          </span>
          <span className={`${styles.pill} ${styles.barTask}`}>
            {t('landing.demo.effortAuto')}
            <ChevronIcon />
          </span>
          <span
            className={`${styles.run} ${styles.barNew}`}
            data-ready={ready}
            data-pressed={frame.sendPressed}
          >
            {t('landing.demo.run')}
            <EnterIcon />
          </span>
          <span
            className={`${styles.send} ${styles.barTask}`}
            data-ready={ready}
            data-pressed={frame.sendPressed}
          >
            <SendIcon />
          </span>
        </div>
      </div>
      <div className={`${styles.float} ${styles.options}`} data-show={frame.rewrite !== 'idle'}>
        <RewriteRow state={frame.rewrite} ready={ready} />
      </div>
      <Picker frame={frame} />
    </div>
  );
}

function AgentPill({ agent, instant }: { agent: AgentId; instant: boolean }) {
  const [shown, fading] = useCrossfade(agent, instant);
  return (
    <b className={styles.swap} data-fading={fading}>
      {AGENT_NAMES[shown]}
    </b>
  );
}

/** The agent, model and reasoning list: the agents, and beside them the chosen one's model. */
function Picker({ frame }: { frame: DemoFrame }) {
  const t = useT();
  const offset = AGENT_IDS.indexOf(frame.highlight) * 30;
  return (
    <div className={`${styles.float} ${styles.picker}`} data-show={frame.picker}>
      <div className={styles.pickerList}>
        <i className={styles.pickerHighlight} style={{ transform: `translateY(${offset}px)` }} />
        {AGENT_IDS.map((agent) => (
          <span key={agent} className={styles.pickerItem} aria-pressed={agent === frame.agent}>
            <AgentMark agent={agent} className="h-3.5 w-3.5" />
            {AGENT_NAMES[agent]}
            <CheckMark className={styles.check} />
          </span>
        ))}
      </div>
      <div className={styles.pickerModels}>
        <p className={styles.pickerCaption}>{t('landing.demo.connection')}</p>
        <span className={styles.pickerModel}>
          {AGENT_MODELS[frame.highlight]}
          <CheckMark />
        </span>
      </div>
    </div>
  );
}

interface WindowProps {
  example: DemoExample;
  frame: DemoFrame;
  instant: boolean;
}

/**
 * The task's two bars over the chat and the workspace: its name, project and
 * state, then its views and its changes. The new-task page has neither.
 */
function TaskHeader({ frame, example }: WindowProps) {
  const t = useT();
  const done = frame.worked === 'done';
  return (
    <div aria-hidden="true" className={styles.head} data-task={frame.sent}>
      <div className={styles.headRow}>
        <b className={styles.headTitle}>{example.title}</b>
        <span className={styles.headRepo}>your-org/web</span>
        <span className={styles.headEnd}>
          <span className={styles.state} data-state={done ? 'done' : 'running'}>
            <i />
            {t(done ? 'landing.demo.done' : 'landing.demo.running')}
          </span>
          <DotsIcon />
        </span>
      </div>
      <div className={styles.headRow}>
        <span className={styles.views}>
          <span data-on="true">{t('landing.demo.chat')}</span>
          <span>{t('landing.demo.trajectory')}</span>
          <span>{t('landing.demo.context')}</span>
        </span>
        <span className={styles.headEnd}>
          <SlidersIcon />
          <span className={styles.headChanges} data-on={done}>
            {t('landing.demo.changes')}
            <i>{example.pr.files}</i>
          </span>
          <span className={styles.panelButton}>
            <PanelIcon />
          </span>
        </span>
      </div>
    </div>
  );
}

/**
 * The app, drawn at one frame of the demo. Decorative, as the page around it
 * says the same, except for the workspace's views, which a visitor can switch.
 */
export function ProductWindow({ example, frame, instant }: WindowProps) {
  const t = useT();
  const localized = localizeExample(example, t);
  // Once the run has ended, its owner asks for the pull request in the same box.
  const asking = frame.row === 'shown' || frame.row === 'pressed';
  const localizedFrame: DemoFrame = {
    ...frame,
    typed: asking ? t('landing.demo.askPr') : composerText(example, localized, frame),
    focus: frame.focus || asking,
    sendPressed: frame.sendPressed || frame.row === 'pressed',
  };
  const props = { example: localized, frame: localizedFrame, instant };
  return (
    <>
      <div className={styles.shadow} />
      <div className={styles.app} data-demo="window">
        <div className={styles.grid}>
          <Sidebar {...props} />
          <div className={styles.main}>
            <TaskHeader {...props} />
            <div className={styles.cols}>
              <section aria-hidden="true" className={styles.conversation}>
                <div className={styles.body}>
                  <NewTaskScreen frame={frame} />
                  <Thread {...props} />
                </div>
                <Composer {...props} />
                <div
                  className={styles.after}
                  data-task={frame.sent}
                  data-covered={frame.picker || frame.rewrite !== 'idle'}
                >
                  <Suggestion frame={frame} />
                </div>
              </section>
              <Workspace {...props} />
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
