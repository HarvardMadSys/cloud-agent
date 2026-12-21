'use client';

import { useEffect, useId, useState, type KeyboardEvent, type ReactNode } from 'react';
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
  visibleTerminal,
  type DemoExample,
  type DemoFrame,
  type AgentId,
  type DemoStep,
  type TermTone,
} from './demoScript';
import {
  ArchiveIcon,
  CheckIcon,
  CheckMark,
  ChevronIcon,
  DotsIcon,
  FolderIcon,
  PanelIcon,
  PencilIcon,
  PlusIcon,
  PullRequestIcon,
  SendIcon,
  SlidersIcon,
  StepIcon,
} from './ProductWindowIcons';
import { NewTaskScreen, PromptText, RewriteRow, useFollowLatest } from './ProductWindowParts';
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

function workedFor(seconds: number): string {
  return seconds >= 60 ? `${Math.floor(seconds / 60)}m ${seconds % 60}s` : `${seconds}s`;
}

function withCode(text: string): ReactNode[] {
  return text.split('`').map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part));
}

function Diffstat({ added, removed }: { added?: number; removed?: number }) {
  return (
    <span>
      {added ? <span className={styles.ok}>+{added}</span> : null}
      {added && removed ? ' ' : null}
      {removed ? <span className={styles.removedText}>−{removed}</span> : null}
    </span>
  );
}

const TERM_TONE: Record<TermTone, string> = {
  command: styles.termCommand,
  ok: styles.termOk,
  bad: styles.termBad,
  dim: styles.termDim,
};

/** How a task in the list stands: at work, or finished. */
function TaskGlyph({ running }: { running: boolean }) {
  return running ? <i className={styles.taskSpin} /> : <CheckMark className={styles.taskDone} />;
}

type ListedTask = { title: TranslationKey; dot?: 'review' | 'ask' };

// The other tasks in the list, under each project.
const WEB_TASKS: ListedTask[] = [
  { title: 'landing.demo.sidebarTask1', dot: 'review' },
  { title: 'landing.demo.sidebarTask2' },
];
const SIMULATOR_TASKS: ListedTask[] = [
  { title: 'landing.demo.sidebarTask3', dot: 'ask' },
  { title: 'landing.demo.sidebarTask4' },
];

function ListedTasks({ tasks }: { tasks: ListedTask[] }) {
  const t = useT();
  return (
    <>
      {tasks.map((task) => (
        <span key={task.title} className={styles.task}>
          <TaskGlyph running={false} />
          <span>{t(task.title)}</span>
          {task.dot ? <span className={styles.dot} data-state={task.dot} /> : null}
        </span>
      ))}
    </>
  );
}

function Project({ name }: { name: string }) {
  return (
    <span className={styles.project}>
      <ChevronIcon />
      <FolderIcon />
      {name}
    </span>
  );
}

/**
 * The app's task list: New task, the projects and their tasks, and under them
 * the archive and the account.
 */
function Sidebar({ frame, example, instant }: WindowProps) {
  const t = useT();
  const title = frame.sent ? example.title : t('landing.demo.newTask');
  return (
    <aside aria-hidden="true" className={styles.sidebar}>
      <span className={styles.newTask}>
        <i className={styles.newTaskTile}>
          <PencilIcon />
        </i>
        {t('landing.demo.newTask')}
      </span>
      <span className={styles.label}>{t('landing.demo.projects')}</span>
      <Project name="your-org/web" />
      <span className={styles.tasks}>
        <span className={`${styles.task} ${styles.taskHere}`}>
          {frame.sent ? <TaskGlyph running={frame.dot === 'running'} /> : null}
          <Crossfade value={title} instant={instant} />
          <span className={styles.dot} data-state={frame.dot === 'review' ? 'review' : 'none'} />
        </span>
        <ListedTasks tasks={WEB_TASKS} />
      </span>
      <Project name="lab/simulator" />
      <span className={styles.tasks}>
        <ListedTasks tasks={SIMULATOR_TASKS} />
      </span>
      <span className={styles.sideFoot}>
        <span>
          <ArchiveIcon />
          {t('landing.demo.archived')}
        </span>
        <span>
          <span className={styles.avatar}>Y</span>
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

/** What a run left: how long it took, and the way to its changes. */
function RunFooter({ frame, example }: WindowProps) {
  const t = useT();
  return (
    <div
      className={styles.row}
      data-state={frame.row}
      data-shown={frame.row !== 'hidden'}
      data-demo="pr-row"
    >
      <span className={styles.runSummary}>
        {t('landing.demo.runSummary', {
          time: workedFor(example.seconds),
          count: example.steps.length,
        })}
      </span>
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

function Composer({ frame, instant }: WindowProps) {
  const t = useT();
  const modelName = AGENT_MODELS[frame.agent].split(' · ')[0] ?? AGENT_MODELS[frame.agent];
  return (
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
          t('landing.demo.placeholder')
        )}
      </p>
      <RewriteRow state={frame.rewrite} ready={frame.typed.length > 0} />
      <div className={styles.composerBar}>
        <span className={styles.barIcon}>
          <PlusIcon />
        </span>
        <span className={`${styles.barIcon} ${styles.barExtra}`}>
          <SlidersIcon />
        </span>
        <span className={styles.pill}>
          <AgentPill agent={frame.agent} instant={instant} />
          <ChevronIcon />
        </span>
        <span className={`${styles.pill} ${styles.pillModel}`}>
          <Crossfade value={t('landing.demo.myKey', { model: modelName })} instant={instant} />
        </span>
        <span className={`${styles.pill} ${styles.barExtra}`}>
          {t('landing.demo.effortAuto')}
          <ChevronIcon />
        </span>
        <span
          className={styles.send}
          data-ready={frame.typed.length > 0}
          data-pressed={frame.sendPressed}
        >
          <SendIcon />
        </span>
      </div>
    </div>
  );
}

function AgentPill({ agent, instant }: { agent: AgentId; instant: boolean }) {
  const [shown, fading] = useCrossfade(agent, instant);
  return (
    <span className={styles.swap} data-fading={fading}>
      <AgentMark agent={shown} className="h-[13px] w-[13px]" />
      {AGENT_NAMES[shown]}
    </span>
  );
}

type Pane = DemoFrame['pane'];

// The app's own order. Its Git view shows the task's changes.
const PANES: { pane: Pane; label: TranslationKey }[] = [
  { pane: 'changes', label: 'landing.demo.git' },
  { pane: 'terminal', label: 'landing.demo.terminal' },
  { pane: 'files', label: 'landing.demo.files' },
];

const KEY_STEP: Record<string, (index: number) => number> = {
  ArrowRight: (index) => (index + 1) % PANES.length,
  ArrowLeft: (index) => (index + PANES.length - 1) % PANES.length,
  Home: () => 0,
  End: () => PANES.length - 1,
};

/** The workspace's views: real tabs a visitor can pick, by pointer or keyboard. */
function Tabs({
  id,
  pane,
  changed,
  onSelect,
}: {
  id: string;
  pane: Pane;
  /** How many files the task has changed so far, counted on the Git tab. */
  changed: number;
  onSelect: (pane: Pane) => void;
}) {
  const t = useT();
  const [line, setLine] = useState({ left: 0, width: 0 });
  const first = t(PANES[0].label);
  useEffect(() => {
    const tab = document.getElementById(`${id}-tab-${pane}`);
    if (tab?.offsetWidth) setLine({ left: tab.offsetLeft, width: tab.offsetWidth });
  }, [id, pane, first, changed]);
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = KEY_STEP[event.key];
    if (!step) return;
    event.preventDefault();
    const next = PANES[step(index)].pane;
    onSelect(next);
    document.getElementById(`${id}-tab-${next}`)?.focus();
  };
  return (
    <div className={styles.tabs}>
      <div role="tablist" aria-label={t('landing.demo.views')} className={styles.tabList}>
        {PANES.map((entry, index) => (
          <button
            key={entry.pane}
            id={`${id}-tab-${entry.pane}`}
            type="button"
            role="tab"
            aria-selected={entry.pane === pane}
            aria-controls={`${id}-pane-${entry.pane}`}
            tabIndex={entry.pane === pane ? 0 : -1}
            className={`ui-focus-ring ${styles.tab}`}
            onClick={() => onSelect(entry.pane)}
            onKeyDown={(event) => onKeyDown(event, index)}
          >
            {t(entry.label)}
            {entry.pane === 'changes' ? (
              <i aria-hidden="true" className={styles.tabCount} data-on={changed > 0}>
                {changed || ''}
              </i>
            ) : null}
          </button>
        ))}
      </div>
      {/* The app's fourth view, drawn for the likeness; the demo has nothing to show in it. */}
      <span aria-hidden="true" className={styles.tab}>
        {t('landing.demo.environment')}
      </span>
      <i
        className={styles.tabLine}
        style={{ width: line.width, transform: `translateX(${line.left}px)` }}
      />
    </div>
  );
}

/**
 * One view's panel. The others stay drawn underneath for the crossfade, hidden
 * from assistive technology.
 */
function ViewPanel({
  id,
  pane,
  active,
  className = '',
  children,
}: {
  id: string;
  pane: Pane;
  active: Pane;
  className?: string;
  children: ReactNode;
}) {
  const on = pane === active;
  return (
    <div
      id={`${id}-pane-${pane}`}
      role="tabpanel"
      aria-labelledby={`${id}-tab-${pane}`}
      aria-hidden={!on}
      tabIndex={on ? 0 : -1}
      className={`ui-focus-ring ${styles.pane} ${className}`}
      data-on={on}
    >
      {children}
    </div>
  );
}

/** The Git view: the repository and branch, then each changed file's diff. */
function GitView({ example }: { example: DemoExample }) {
  const t = useT();
  let index = 0;
  return (
    <>
      <div className={styles.gitHead}>
        <span className={styles.gitRepo}>
          <b>your-org/web</b>
          <span className={styles.mono}>{example.branch}</span>
        </span>
        {/* Drawn controls, like the ones below: the panel reads as its branch and its diff. */}
        <span className={styles.button} aria-hidden="true">
          {t('landing.demo.refresh')}
        </span>
      </div>
      <div className={styles.gitViews} aria-hidden="true">
        <span data-on="true">{t('landing.demo.diff')}</span>
        <span>{t('landing.demo.review')}</span>
        <span>{t('landing.demo.commits')}</span>
        <span className={`${styles.gitStat} ${styles.mono}`}>
          <Diffstat added={example.pr.added} removed={example.pr.removed} />
        </span>
      </div>
      <div className={styles.gitCard}>
        <div className={styles.gitCardHead}>
          <span>{t('landing.demo.changedFiles', { count: example.pr.files })}</span>
          <span className={styles.gitJump} aria-hidden="true">
            {t('landing.demo.jumpToFile')}
            <ChevronIcon />
          </span>
        </div>
        <div className={styles.mono}>
          {example.files.map((file) => (
            <div key={file.path}>
              <div className={styles.file} style={{ '--i': index++ } as React.CSSProperties}>
                <span>{file.path}</span>
                <Diffstat added={file.added} removed={file.removed} />
              </div>
              <div className={styles.diff}>
                {file.lines.map((line, key) => (
                  <div
                    key={key}
                    className={
                      line.kind === 'added'
                        ? styles.added
                        : line.kind === 'removed'
                          ? styles.removed
                          : undefined
                    }
                    style={{ '--i': index++ } as React.CSSProperties}
                  >
                    <span className={styles.lineNumber}>{line.number}</span>
                    <span>{line.text}</span>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

function Workspace({ frame, example }: WindowProps) {
  const [manualPane, setManualPane] = useState<Pane | null>(null);
  useEffect(() => {
    setManualPane(null);
  }, [frame.pane, example.agent]);
  const activePane = manualPane ?? frame.pane;
  const id = useId();
  // The Git tab counts the task's changed files once the work is done.
  const changed = frame.worked === 'done' ? example.pr.files : 0;
  return (
    <div className={styles.workspace}>
      <Tabs id={id} pane={activePane} changed={changed} onSelect={setManualPane} />
      <div className={styles.panes}>
        <ViewPanel id={id} pane="files" active={activePane}>
          <div className={`${styles.tree} ${styles.mono}`}>
            {example.tree.map((entry) => (
              <div
                key={entry.name}
                className={entry.folder ? styles.folder : undefined}
                style={{ paddingLeft: entry.depth * 14 }}
              >
                {entry.name}
              </div>
            ))}
          </div>
        </ViewPanel>
        <ViewPanel id={id} pane="terminal" active={activePane}>
          <div className={`${styles.terminal} ${styles.mono}`}>
            {visibleTerminal(example, frame).map((line, key) => (
              <div key={key} className={TERM_TONE[line.tone]}>
                {line.text}
              </div>
            ))}
          </div>
        </ViewPanel>
        <ViewPanel id={id} pane="changes" active={activePane}>
          <GitView example={example} />
        </ViewPanel>
      </div>
    </div>
  );
}

function Picker({ frame }: { frame: DemoFrame }) {
  const t = useT();
  const offset = AGENT_IDS.indexOf(frame.highlight) * 30;
  return (
    <div aria-hidden="true" className={`${styles.float} ${styles.picker}`} data-show={frame.picker}>
      <p className={styles.pickerCaption}>{t('landing.demo.agent')}</p>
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
    </div>
  );
}

interface WindowProps {
  example: DemoExample;
  frame: DemoFrame;
  instant: boolean;
}

/** The bar over the chat and the workspace: the task, its views, and its changes. */
function TaskHeader({ frame, example, instant }: WindowProps) {
  const t = useT();
  const title = frame.sent ? example.title : t('landing.demo.newTask');
  return (
    <div aria-hidden="true" className={styles.head} data-task={frame.sent}>
      <b className={styles.headTitle}>
        <Crossfade value={title} instant={instant} />
      </b>
      <span className={styles.headRepo}>your-org/web</span>
      <span className={styles.headTools}>
        <DotsIcon />
        <span className={styles.segmented}>
          <span data-on="true">{t('landing.demo.chat')}</span>
          <span>{t('landing.demo.trajectory')}</span>
          <span>{t('landing.demo.context')}</span>
        </span>
      </span>
      <span className={styles.headEnd}>
        <span className={styles.headChanges} data-on={frame.worked === 'done'}>
          {t('landing.demo.changes')}
          <i>{example.pr.files}</i>
        </span>
        <span className={styles.panelButton}>
          <PanelIcon />
        </span>
      </span>
    </div>
  );
}

/**
 * The app, drawn at one frame of the demo. Decorative, as the page around it
 * says the same, except for the workspace's views, which a visitor can switch.
 */
export function ProductWindow({ example, frame, instant }: WindowProps) {
  const t = useT();
  const { branding } = useSiteConfig();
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
        <div aria-hidden="true" className={styles.top}>
          <span className={styles.brand}>
            <BrandMark className="h-5 w-5" />
            {branding.appName}
          </span>
          <span className={styles.segmented}>
            <span data-on="true">{t('landing.demo.tasks')}</span>
            <span>{t('landing.demo.settings')}</span>
          </span>
        </div>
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
              </section>
              <Workspace {...props} />
            </div>
          </div>
        </div>
      </div>
      <Picker frame={frame} />
    </>
  );
}
