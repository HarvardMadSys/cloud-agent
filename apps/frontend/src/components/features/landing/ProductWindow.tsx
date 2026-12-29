'use client';

import { useEffect, useState } from 'react';
import { BrandMark } from '@/components/BrandMark';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { StatusGlyph } from '@/components/ui/StatusGlyph';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import {
  AGENT_IDS,
  AGENT_MODELS,
  AGENT_NAMES,
  MEMORY_RULE,
  changedFiles,
  isLive,
  type DemoExample,
  type DemoFrame,
  type AgentId,
  type DemoStep,
} from './demoScript';
import {
  ArchiveIcon,
  CheckMark,
  ChevronIcon,
  DotsIcon,
  EnterIcon,
  GitHubIcon,
  ListPanelIcon,
  NewProjectIcon,
  OptionsIcon,
  PanelIcon,
  PencilIcon,
  PlusIcon,
  SearchIcon,
  SendIcon,
  SlidersIcon,
  TodosIcon,
} from './ProductWindowIcons';
import {
  NewTaskScreen,
  NimboOnDemoBox,
  PromptText,
  RewriteRow,
  Suggestion,
} from './ProductWindowParts';
import { Thread } from './ProductWindowThread';
import { Workspace } from './ProductWindowWorkspace';
import styles from './ProductDemo.module.css';

const RESULTS: Record<string, TranslationKey> = {
  failed: 'landing.demo.stepFailed',
  passed: 'landing.demo.stepPassed',
  lines: 'landing.demo.stepLines',
};

function localizeResult(result: string | undefined, t: Translator): string | undefined {
  if (result === 'saved') return t('landing.learnMemorySaved');
  const [, count, what] = /^(\d+) (\w+)$/.exec(result ?? '') ?? [];
  return what in RESULTS ? t(RESULTS[what], { count: Number(count) }) : result;
}

function localizeStep(step: DemoStep, t: Translator): DemoStep {
  const note = step.note === MEMORY_RULE ? t('landing.learnMemoryRule1') : step.note;
  return { ...step, note, result: localizeResult(step.result, t) };
}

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

/** Part of the draft until Improve prompt replaces it, else the prompt. */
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
    // Back to the value on screen before the fade finished: the pending swap was cancelled, so end
    // the fade here.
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

type ListedTask = { title: TranslationKey; unread?: boolean };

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
          {task.unread ? <StatusGlyph mark="unread" /> : null}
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
 * sent. As in the app a row has one mark at most: at work, or a result to read.
 */
function Sidebar({ frame, example }: WindowProps) {
  const t = useT();
  const { branding } = useSiteConfig();
  const running = isLive(frame);
  return (
    <aside aria-hidden="true" className={styles.sidebar}>
      <span className={styles.brand}>
        <BrandMark className="h-[18px] w-[18px]" />
        <b>{branding.appName}</b>
        <ListPanelIcon />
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
        {running ? <StatusGlyph mark="running" /> : null}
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

/** How much the agent has done, on the top edge of a task's box. */
function ToolCalls({ frame }: { frame: DemoFrame }) {
  const t = useT();
  const count = frame.stepsStarted;
  return (
    <span className={styles.calls} data-on={count > 0}>
      {isLive(frame) ? <i className={styles.statusDot} /> : null}
      {t(count === 1 ? 'landing.demo.toolCalls.one' : 'landing.demo.toolCalls.other', { count })}
    </span>
  );
}

/**
 * The one box a task is written in. On the new-task page it sits in the middle
 * with the agent and Run in its bar, and the project and the branch in a row
 * under it; once the task is sent it is the chat's box at the foot, with the
 * model and the reasoning. Its lists open under it, as in the app.
 */
function Composer({ frame, instant }: WindowProps) {
  const t = useT();
  const ready = frame.typed.length > 0;
  return (
    <div className={styles.dock} data-task={frame.sent}>
      <ToolCalls frame={frame} />
      <NimboOnDemoBox frame={frame} />
      <div className={styles.box}>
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
              <OptionsIcon />
            </span>
            <span
              className={`${styles.pill} ${styles.barNew} ${styles.barAgent}`}
              data-on={frame.picker}
            >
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
            <span className={`${styles.pill} ${styles.barTask} ${styles.barEffort}`}>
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
              data-queue={isLive(frame)}
              data-pressed={frame.sendPressed}
            >
              {isLive(frame) ? t('landing.demo.queue') : <SendIcon />}
            </span>
          </div>
        </div>
        <div className={`${styles.float} ${styles.options}`} data-show={frame.rewrite !== 'idle'}>
          <RewriteRow state={frame.rewrite} ready={ready} />
        </div>
        <Picker frame={frame} />
      </div>
      <div className={styles.taskRow}>
        <span className={styles.pill}>
          <GitHubIcon />
          web
          <ChevronIcon />
        </span>
        <span className={styles.pill}>
          <span className={styles.pillLabel}>{t('landing.demo.branch')}</span>
          main
          <ChevronIcon />
        </span>
      </div>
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

const PICKER_ROW = 26;

/**
 * The agent, model and reasoning list: the agents, beside them the chosen one's model, and the
 * reasoning under both.
 */
function Picker({ frame }: { frame: DemoFrame }) {
  const t = useT();
  const offset = AGENT_IDS.indexOf(frame.highlight) * PICKER_ROW;
  return (
    <div className={`${styles.float} ${styles.picker}`} data-show={frame.picker}>
      <div className={styles.pickerList}>
        <i className={styles.pickerHighlight} style={{ transform: `translateY(${offset}px)` }} />
        {AGENT_IDS.map((agent) => (
          <span key={agent} className={styles.pickerItem} aria-pressed={agent === frame.agent}>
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
      <div className={styles.pickerReasoning}>
        {t('landing.demo.reasoning')}
        <span>{t('landing.demo.effortAuto')}</span>
      </div>
    </div>
  );
}

interface WindowProps {
  example: DemoExample;
  frame: DemoFrame;
  instant: boolean;
}

/** How the task stands, in the words of the app's own pill. */
function stateWord(frame: DemoFrame): TranslationKey {
  if (!isLive(frame)) return 'landing.demo.done';
  return frame.stepsStarted > frame.stepsDone
    ? 'landing.demo.runningTool'
    : 'landing.demo.thinking';
}

/**
 * The task's two bars over the chat and the workspace: its name, project and
 * state, then its views, Stop while it runs, its to-dos and its changes. The
 * new-task page has neither.
 */
function TaskHeader({ frame, example }: WindowProps) {
  const t = useT();
  const live = isLive(frame);
  return (
    <div aria-hidden="true" className={styles.head} data-task={frame.sent}>
      <div className={styles.headRow}>
        <b className={styles.headTitle}>{example.title}</b>
        <span className={styles.headRepo}>your-org/web</span>
        <span className={styles.headEnd}>
          <span className={styles.state}>
            <i className={styles.statusDot} data-done={!live} />
            {t(stateWord(frame))}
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
          {live ? (
            <span className={styles.stop}>
              <i />
              {t('landing.demo.stop')}
              <kbd>Esc</kbd>
            </span>
          ) : null}
          <span className={styles.headTodos}>
            <TodosIcon />
            0/0
          </span>
          <SlidersIcon />
          <span className={styles.headChanges}>
            {t('landing.demo.changes')}
            <i>{changedFiles(example, frame)}</i>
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
 * The app, drawn at one frame of the demo. Decorative, except for the workspace's views, which a
 * visitor can switch.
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
          <div className={styles.main} data-task={frame.sent}>
            <TaskHeader {...props} />
            <div className={styles.cols}>
              <section aria-hidden="true" className={styles.conversation}>
                <div className={styles.body}>
                  <NewTaskScreen frame={frame} />
                  <Thread frame={localizedFrame} example={localized} />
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
