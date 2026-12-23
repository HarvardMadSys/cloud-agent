'use client';

// The product window's workspace: the panel beside the chat, with its Git,
// Terminal and Files views. Its tabs are the one part of the window a visitor
// can work, by pointer or keyboard.

import { useEffect, useId, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import {
  changedFiles,
  visibleTerminal,
  type DemoExample,
  type DemoFrame,
  type TermTone,
} from './demoScript';
import {
  ChevronIcon,
  CloseIcon,
  ExpandIcon,
  PlusIcon,
  SplitIcon,
  TerminalIcon,
  TrashIcon,
} from './ProductWindowIcons';
import styles from './ProductDemo.module.css';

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
    // Alt and an arrow are the browser's Back and Forward.
    if (!step || event.altKey || event.ctrlKey || event.metaKey) return;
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
      {/* The app's fourth view and the panel's own controls, drawn for the likeness. */}
      <span aria-hidden="true" className={styles.tab}>
        {t('landing.demo.environment')}
      </span>
      <span aria-hidden="true" className={styles.tabTools}>
        <PlusIcon />
        <ExpandIcon />
        <CloseIcon />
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
        <span className={styles.gitRefresh} aria-hidden="true">
          {t('landing.demo.refresh')}
        </span>
      </div>
      <div className={styles.gitViews} aria-hidden="true">
        <span className={styles.gitSegments}>
          <span data-on="true">{t('landing.demo.diff')}</span>
          <span>{t('landing.demo.review')}</span>
          <span>{t('landing.demo.commits')}</span>
        </span>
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
                    {line.text}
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

/** The Terminal view: a bar with the open terminals and their controls, then what one printed. */
function TerminalView({ frame, example }: { frame: DemoFrame; example: DemoExample }) {
  const t = useT();
  return (
    <div className={styles.terminalCard}>
      <div className={styles.terminalBar} aria-hidden="true">
        <TerminalIcon />
        <span className={styles.terminalTab}>{t('landing.demo.terminalTab')}</span>
        <span className={styles.terminalTools}>
          <PlusIcon size={13} />
          <SplitIcon />
          <TrashIcon />
        </span>
      </div>
      <div className={`${styles.terminal} ${styles.mono}`}>
        {visibleTerminal(example, frame).map((line, key) => (
          <div key={key} className={TERM_TONE[line.tone]}>
            {line.text}
          </div>
        ))}
      </div>
    </div>
  );
}

export function Workspace({ frame, example }: { frame: DemoFrame; example: DemoExample }) {
  const [manualPane, setManualPane] = useState<Pane | null>(null);
  useEffect(() => {
    setManualPane(null);
  }, [frame.pane, example.agent]);
  const activePane = manualPane ?? frame.pane;
  const id = useId();
  const changed = changedFiles(example, frame);
  return (
    <div className={styles.workspace} data-open={frame.sent}>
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
          <TerminalView frame={frame} example={example} />
        </ViewPanel>
        <ViewPanel id={id} pane="changes" active={activePane}>
          <GitView example={example} />
        </ViewPanel>
      </div>
    </div>
  );
}
