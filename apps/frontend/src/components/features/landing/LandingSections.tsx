'use client';

import { useState, type ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import { AgentMark } from './AgentMarks';
import { AGENT_IDS, AGENT_NAMES, EXAMPLES } from './demoScript';
import { SupporterLogo } from './SupporterLogos';

const SECTION = 'mx-auto max-w-[1200px] px-[18px] pt-[72px] sm:px-7 md:pt-[84px] lg:pt-28';
/** Phones go below 30px, so a line such as “Free LLM inference.” still fits at 320px. */
const HEADING =
  'mt-3.5 text-[clamp(26px,8vw,30px)] font-semibold leading-[1.1] tracking-[-0.035em] text-foreground sm:text-[clamp(30px,3.4vw,42px)]';
const LEDE = 'mt-4 max-w-[420px] text-pretty text-[16.5px] leading-relaxed text-muted';
const CARD = 'rounded-[10px] border border-border-strong/50 bg-surface shadow-card';
/** Every card's picture has the same width, centred in its frame. */
const PICTURE = 'mx-auto w-full max-w-[360px]';
/** One row of a small list drawn in a card: a label, and a value or tag at its end. */
const ROW = 'flex min-h-8 items-center gap-2 rounded-[7px] px-[9px] py-1 leading-tight';
/** A row's text wraps to a second line in a narrow card instead of being cut short. */
const WRAP = 'min-w-0 line-clamp-2 text-balance';
const TAG = 'shrink-0 whitespace-nowrap font-mono text-[10.5px] not-italic';

function Eyebrow({ number, children }: { number?: string; children: ReactNode }) {
  return (
    <p className="font-mono text-xs tracking-[0.02em] text-muted">
      {number && <b className="font-medium text-accent">{number}</b>}
      {number && ' / '}
      {children}
    </p>
  );
}

export function AgentStrip() {
  const t = useT();
  return (
    <section
      aria-label={t('landing.agentsLabel')}
      className="mx-auto max-w-[1200px] px-[18px] sm:px-7"
    >
      <div className="grid items-center gap-4 border-y border-border py-[26px] min-[1101px]:grid-cols-[minmax(0,300px)_minmax(0,1fr)] min-[1101px]:gap-8">
        <p className="text-sm leading-normal text-muted">
          <b className="block font-medium text-foreground">{t('landing.agentsTitle')}</b>
          {t('landing.agentsDetail')}
        </p>
        <ul className="flex flex-wrap items-center gap-x-[22px] gap-y-3.5 min-[1101px]:justify-between">
          {AGENT_IDS.map((agent) => (
            <li
              key={agent}
              className="inline-flex items-center gap-2.5 whitespace-nowrap text-base font-semibold tracking-[-0.02em] text-foreground/85 sm:text-lg"
            >
              <AgentMark agent={agent} className="h-[19px] w-[19px] sm:h-[22px] sm:w-[22px]" />
              {AGENT_NAMES[agent]}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

type Mode = 'follow' | 'fork';

const MODES: Record<
  Mode,
  { label: TranslationKey; text: TranslationKey; note: TranslationKey; keep: TranslationKey[] }
> = {
  follow: {
    label: 'landing.nextMessage',
    text: 'landing.nextMessageText',
    note: 'landing.followNote',
    keep: ['landing.sameFiles', 'landing.sameEnvironment', 'landing.sameSession'],
  },
  fork: {
    label: 'landing.secondConversation',
    text: 'landing.secondConversationText',
    note: 'landing.forkNote',
    keep: ['landing.sharedFiles', 'landing.sharedRepo', 'landing.ownAgent'],
  },
};

/** A conversation keeps its workspace; a fork shares it. */
export function ContinuitySection() {
  const t = useT();
  const [mode, setMode] = useState<Mode>('follow');
  const shown = MODES[mode];
  return (
    <section
      aria-labelledby="landing-continue"
      className={`${SECTION} grid items-center gap-10 min-[1101px]:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] min-[1101px]:gap-[72px]`}
    >
      <div>
        <Eyebrow number="03">{t('landing.continueEyebrow')}</Eyebrow>
        <h2 id="landing-continue" className={HEADING}>
          {t('landing.continueTitleLead')}
          <br />
          {t('landing.continueTitleTail')}
        </h2>
        <p className={LEDE}>{t('landing.continueLede')}</p>
        <div
          role="group"
          aria-label={t('landing.continueModes')}
          className="mt-[26px] inline-flex gap-0.5 rounded-[10px] bg-surface-hover p-[3px]"
        >
          {(['follow', 'fork'] as const).map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={mode === value}
              onClick={() => setMode(value)}
              className="ui-focus-ring h-8 rounded-lg px-[13px] text-[13.5px] text-muted transition-colors aria-pressed:bg-surface aria-pressed:font-medium aria-pressed:text-foreground aria-pressed:shadow-subtle"
            >
              {t(value === 'follow' ? 'landing.followUp' : 'landing.fork')}
            </button>
          ))}
        </div>
        <p
          aria-live="polite"
          className="mt-3.5 min-h-[66px] max-w-[420px] text-sm leading-relaxed text-muted"
        >
          {t(shown.note)}
        </p>
      </div>
      <div
        aria-hidden="true"
        className="rounded-[18px] border border-border bg-surface-muted p-5 sm:p-7"
      >
        <div className="flex justify-between gap-3 font-mono text-[11.5px] text-muted">
          <span>your-org/web</span>
          <span>{t('landing.workspaceKept')}</span>
        </div>
        <div className={`${CARD} mt-5 flex max-w-[420px] flex-col gap-1.5 px-4 py-3.5`}>
          <span className="flex justify-between font-mono text-[11px] uppercase text-muted">
            <span>{t('landing.firstTask')}</span>
            <span className="text-status-success">✓ {EXAMPLES[0].seconds}s</span>
          </span>
          <p className="text-[14.5px] text-foreground">{t('landing.firstTaskText')}</p>
        </div>
        <div
          key={mode}
          className={`${CARD} relative ml-[34px] mt-5 flex max-w-[420px] animate-[landing-fade_.25s_ease] flex-col motion-reduce:animate-none gap-1.5 px-4 py-3.5 sm:ml-[52px]`}
        >
          <span
            className="absolute -left-6 -top-5 h-12 w-4 rounded-bl-[9px] border-b-[1.5px] border-l-[1.5px] border-dashed border-border-strong/70 sm:-left-8 sm:w-6"
            aria-hidden="true"
          />
          <span className="flex justify-between font-mono text-[11px] uppercase text-accent">
            <span>{t(shown.label)}</span>
            <span>↳</span>
          </span>
          <p className="text-[14.5px] text-foreground">{t(shown.text)}</p>
        </div>
        <div className="mt-6 flex flex-wrap gap-2">
          {shown.keep.map((key) => (
            <span
              key={key}
              className="inline-flex h-7 items-center gap-[7px] rounded-full border border-border bg-surface px-[11px] text-[12.5px] text-muted"
            >
              <i className="h-1.5 w-1.5 rounded-full bg-status-success" />
              {t(key)}
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}

function Shot({ children }: { children: ReactNode }) {
  return (
    <div
      aria-hidden="true"
      className="flex h-[172px] flex-col justify-center overflow-hidden rounded-[14px] border border-border bg-surface-muted p-4"
    >
      {children}
    </div>
  );
}

type Feature = { shot: ReactNode; title: TranslationKey; detail: TranslationKey };

/** Cards of a picture, a title and a line of detail. */
function FeatureGrid({ items, className }: { items: Feature[]; className: string }) {
  const t = useT();
  return (
    <div className={`mt-11 grid grid-cols-1 gap-x-5 gap-y-8 ${className}`}>
      {items.map((item) => (
        <div key={item.title}>
          <Shot>{item.shot}</Shot>
          <h3 className="mt-4 text-balance text-base font-semibold tracking-[-0.015em] text-foreground">
            {t(item.title)}
          </h3>
          <p className="mt-1.5 text-pretty text-sm leading-relaxed text-muted">{t(item.detail)}</p>
        </div>
      ))}
    </div>
  );
}

/**
 * A section's eyebrow and two-line heading, with its lede beside them on wider
 * screens. `accent` sets the heading's second line in the accent colour, as the
 * hero sets its own: the sections of the two features the hero names use it.
 */
function SectionHeader(props: {
  id: string;
  number: string;
  eyebrow: TranslationKey;
  lead: TranslationKey;
  tail: TranslationKey;
  lede: TranslationKey;
  accent?: boolean;
}) {
  const t = useT();
  return (
    <div className="flex flex-col items-start gap-3.5 md:flex-row md:flex-wrap md:items-end md:justify-between md:gap-x-10">
      {/* The heading keeps its lines; a lede that does not fit beside it goes below. */}
      <div className="md:shrink-0">
        <Eyebrow number={props.number}>{t(props.eyebrow)}</Eyebrow>
        <h2 id={props.id} className={HEADING}>
          {t(props.lead)}
          <br />
          <span className={props.accent ? 'text-accent' : undefined}>{t(props.tail)}</span>
        </h2>
      </div>
      <p className="max-w-[420px] text-pretty text-[16.5px] leading-relaxed text-muted">
        {t(props.lede)}
      </p>
    </div>
  );
}

function MemoryShot() {
  const t = useT();
  return (
    <div className={`${CARD} ${PICTURE} p-[5px] text-[12.5px]`}>
      <div className={`${ROW} justify-between bg-surface-hover font-medium text-foreground`}>
        <span className={WRAP}>{t('landing.learnMemoryRule1')}</span>
        <em className={`${TAG} text-status-success`}>{t('landing.learnMemorySaved')}</em>
      </div>
      <div className={`${ROW} text-muted`}>
        <span className={WRAP}>{t('landing.learnMemoryRule2')}</span>
      </div>
      <div
        className={`${ROW} justify-between border border-dashed border-border-strong/60 text-muted opacity-60`}
      >
        <span className={`${WRAP} line-through`}>{t('landing.learnMemoryRule3')}</span>
        <em className={TAG}>{t('landing.learnMemoryArchived')}</em>
      </div>
    </div>
  );
}

/** The memories that go ahead of a request, and the short request after them. */
function ContextShot() {
  const t = useT();
  const memories: TranslationKey[] = ['landing.learnMemoryRule1', 'landing.learnMemoryRule2'];
  return (
    <div className={`${CARD} ${PICTURE} p-[5px] text-[12.5px]`}>
      {memories.map((key) => (
        <div key={key} className={`${ROW} text-muted`}>
          <em className={`${TAG} w-[52px] text-accent`}>{t('landing.learnContextMemory')}</em>
          <span className={WRAP}>{t(key)}</span>
        </div>
      ))}
      <div className={`${ROW} bg-surface-hover font-medium text-foreground`}>
        <em className={`${TAG} w-[52px] text-muted`}>{t('landing.learnContextRequest')}</em>
        <span className={WRAP}>{t('landing.learnPromptDraft')}</span>
      </div>
    </div>
  );
}

function PromptShot() {
  const t = useT();
  return (
    <div className={`${PICTURE} flex flex-col gap-2`}>
      <div className="flex items-center gap-2">
        <span className="min-w-0 truncate rounded-full border border-border-strong/50 bg-surface px-3 py-1.5 text-xs text-muted shadow-card">
          {t('landing.learnPromptDraft')}
        </span>
        <span className="inline-flex h-6 shrink-0 items-center whitespace-nowrap rounded-md border border-accent/40 px-2 text-[11.5px] font-medium text-accent">
          {t('landing.learnPromptRewrite')}
        </span>
      </div>
      <div className={`${CARD} flex flex-col gap-1.5 px-3 py-2.5`}>
        <b className="text-[11px] font-medium text-accent">{t('landing.learnPromptObjective')}</b>
        <i className="h-[5px] w-4/5 rounded-full bg-border" />
        <b className="mt-1 text-[11px] font-medium text-accent">
          {t('landing.learnPromptCriteria')}
        </b>
        <i className="h-[5px] w-3/5 rounded-full bg-border" />
        <i className="h-[5px] w-2/3 rounded-full bg-border" />
      </div>
    </div>
  );
}

/** A generic companion, not the product's own avatar art, beside its work areas and a tip. */
function PortraitShot() {
  const t = useT();
  const areas: TranslationKey[] = ['landing.learnPortraitArea1', 'landing.learnPortraitArea2'];
  return (
    <div className={`${PICTURE} flex items-center gap-3.5`}>
      <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-accent/10 ring-1 ring-accent/30">
        <span className="flex h-8 w-6 items-center justify-center gap-1 rounded-full border border-border-strong/70 bg-surface">
          <i className="h-1 w-1 rounded-full bg-foreground" />
          <i className="h-1 w-1 rounded-full bg-foreground" />
        </span>
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-2">
        <span className="flex flex-wrap gap-1.5">
          {areas.map((key) => (
            <span
              key={key}
              className="inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-full border border-border bg-surface px-2 text-[11px] text-muted"
            >
              <i className="h-1.5 w-1.5 rounded-full bg-accent" />
              {t(key)}
            </span>
          ))}
        </span>
        <span className="flex flex-col gap-0.5 rounded-lg border border-status-warning/30 bg-status-warning/5 px-2.5 py-2">
          <b className="text-xs font-medium text-foreground">{t('landing.learnPortraitTip')}</b>
          <span className="text-balance text-[11px] leading-snug text-muted">
            {t('landing.learnPortraitTipReason')}
          </span>
        </span>
      </span>
    </div>
  );
}

const MEMORY: Feature[] = [
  { shot: <MemoryShot />, title: 'landing.learnMemory', detail: 'landing.learnMemoryDetail' },
  { shot: <ContextShot />, title: 'landing.learnContext', detail: 'landing.learnContextDetail' },
];

const AGENTABILITY: Feature[] = [
  {
    shot: <PortraitShot />,
    title: 'landing.learnPortrait',
    detail: 'landing.learnPortraitDetail',
  },
  { shot: <PromptShot />, title: 'landing.learnRewrite', detail: 'landing.learnRewriteDetail' },
];

/**
 * Auto-memory, the first feature the hero names: the rules agents save as they
 * work, kept current for them, and carried into every later request.
 */
export function MemorySection() {
  return (
    <section aria-labelledby="landing-memory" className={SECTION}>
      <SectionHeader
        id="landing-memory"
        number="01"
        eyebrow="landing.featureMemory"
        lead="landing.learnTitleLead"
        tail="landing.learnTitleTail"
        lede="landing.learnLede"
        accent
      />
      <FeatureGrid items={MEMORY} className="sm:grid-cols-2" />
    </section>
  );
}

/**
 * Agentability, the second: how the portrait and Automatic prompt optimization help the owner
 * get better at directing agents.
 */
export function AgentabilitySection() {
  return (
    <section aria-labelledby="landing-agentability" className={SECTION}>
      <SectionHeader
        id="landing-agentability"
        number="02"
        eyebrow="landing.featureAgentability"
        lead="landing.agentabilityTitleLead"
        tail="landing.agentabilityTitleTail"
        lede="landing.agentabilityLede"
        accent
      />
      <FeatureGrid items={AGENTABILITY} className="sm:grid-cols-2" />
    </section>
  );
}

/** A task's sandbox, on the deployment's servers and at no cost to its owner. */
function SandboxShot() {
  const t = useT();
  return (
    <div className={`${CARD} ${PICTURE} p-[5px] text-[12.5px]`}>
      <div className={`${ROW} justify-between bg-surface-hover font-medium text-foreground`}>
        <span className="min-w-0 truncate font-mono text-[11.5px]">your-org/web</span>
        <em className={`${TAG} inline-flex items-center gap-1.5 text-status-success`}>
          <i className="h-1.5 w-1.5 rounded-full bg-status-success" />
          {t('landing.freeSandboxReady')}
        </em>
      </div>
      <div className={`${ROW} justify-between text-muted`}>
        <span className="shrink-0 whitespace-nowrap">{t('landing.freeSandboxHost')}</span>
        <span className={`${WRAP} text-right text-foreground`}>
          {t('landing.freeSandboxHostValue')}
        </span>
      </div>
      <div className={`${ROW} justify-between text-muted`}>
        <span className="shrink-0 whitespace-nowrap">{t('landing.freeSandboxCost')}</span>
        <em className={`${TAG} text-status-success`}>{t('landing.freeSandboxCostValue')}</em>
      </div>
    </div>
  );
}

/** The model picker: a model the deployment provides, free, before the owner's own key. */
function ModelsShot() {
  const t = useT();
  return (
    <div className={`${PICTURE} flex flex-col gap-2.5`}>
      <span className="font-mono text-[11px] text-muted">{t('landing.freeModelPick')}</span>
      <div className={`${CARD} p-[5px] text-[12.5px]`}>
        <div className={`${ROW} justify-between bg-surface-hover font-medium text-foreground`}>
          <span className={WRAP}>{t('landing.freeModelProvided')}</span>
          <em className={`${TAG} text-status-success`}>{t('landing.freeModelFree')}</em>
        </div>
        <div className={`${ROW} justify-between text-muted`}>
          <span className={WRAP}>{t('landing.freeModelOwnKey')}</span>
          <em className={TAG}>{t('landing.freeModelOptional')}</em>
        </div>
      </div>
    </div>
  );
}

const FREE: Feature[] = [
  { shot: <SandboxShot />, title: 'landing.freeSandbox', detail: 'landing.freeSandboxDetail' },
  { shot: <ModelsShot />, title: 'landing.freeModel', detail: 'landing.freeModelDetail' },
];

/**
 * What a task costs its owner. The sandbox runs on the deployment's servers;
 * the model is free where the deployment provides one. The page is the same on
 * every deployment, so the second claim says where it holds.
 */
export function FreeSection() {
  return (
    <section aria-labelledby="landing-free" className={SECTION}>
      <SectionHeader
        id="landing-free"
        number="04"
        eyebrow="landing.freeEyebrow"
        lead="landing.freeTitleLead"
        tail="landing.freeTitleTail"
        lede="landing.freeLede"
      />
      <FeatureGrid items={FREE} className="sm:grid-cols-2" />
    </section>
  );
}

export function ClosingSection({
  actions,
  signupOpen,
}: {
  actions: ReactNode;
  signupOpen: boolean;
}) {
  const t = useT();
  return (
    <section
      aria-labelledby="landing-closing"
      className="mx-auto max-w-[1200px] px-[18px] pb-14 pt-20 sm:px-7 lg:pb-24 lg:pt-[120px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-6 rounded-[18px] bg-[#0a0a0a] px-6 py-8 text-white sm:px-11 sm:py-10 dark:bg-surface-raised dark:ring-1 dark:ring-border">
        <div>
          <h2
            id="landing-closing"
            className="text-[30px] font-semibold leading-tight tracking-[-0.03em]"
          >
            {t('landing.closingTitle')}
          </h2>
          <p className="mt-2 break-keep font-mono text-[12.5px] text-neutral-400 dark:text-muted">
            {t(signupOpen ? 'landing.closingSteps' : 'landing.closingStepsSignIn')}
          </p>
        </div>
        <div className="flex flex-wrap gap-3">{actions}</div>
      </div>
    </section>
  );
}

// Who supports the project, each shown by its logo. Organization names are
// proper nouns and stay as written in every language; they name each link for
// screen readers. Heights differ so the marks look the same size: the SEAS
// logo has three lines of text beside its shield.
const SUPPORTERS = [
  { id: 'seas', name: 'Harvard SEAS', href: 'https://seas.harvard.edu/', size: 'h-9 sm:h-11' },
  { id: 'nvidia', name: 'NVIDIA', href: 'https://www.nvidia.com/', size: 'h-[18px] sm:h-[22px]' },
  { id: 'google', name: 'Google', href: 'https://about.google/', size: 'h-6 sm:h-7' },
  { id: 'lambda', name: 'Lambda', href: 'https://lambda.ai/', size: 'h-[22px] sm:h-[26px]' },
] as const;

export function AcknowledgementsSection() {
  const t = useT();
  return (
    <section
      aria-labelledby="landing-acknowledgements"
      className="mx-auto max-w-[1200px] px-[18px] pb-14 sm:px-7 lg:pb-20"
    >
      <div className="flex flex-col items-center gap-3 border-t border-border pt-8 text-center">
        <h2
          id="landing-acknowledgements"
          className="font-mono text-xs tracking-[0.02em] text-muted"
        >
          {t('landing.acknowledgementsTitle')}
        </h2>
        <ul className="flex flex-wrap items-center justify-center gap-x-10 gap-y-5 sm:gap-x-14">
          {SUPPORTERS.map(({ id, name, href, size }) => (
            <li key={id}>
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="ui-focus-ring block rounded-md p-1 text-foreground/70 transition-colors hover:text-foreground"
              >
                <SupporterLogo supporter={id} className={size} />
                <span className="sr-only">{name}</span>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
