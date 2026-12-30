'use client';

import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
} from 'react';

import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import { stepKind, stepLabel } from './trajectoryStepText';
import { LaneLabel } from './TrajectoryFilters';
import type { StepFilter } from './trajectoryNavigation';
import type { TrajectoryLane } from './trajectorySteps';
import { formatDuration } from '@/lib/metricFormat';
import { BreakMarkers, OverviewAxis, OverviewControls, OverviewGrid } from './OverviewParts';
import { LANE_TONE } from '@/design/colors/trajectory';
import { axisTicks } from './trajectoryAxis';
import {
  nearestSpan,
  type DomainRange,
  type TimelineMode,
  type TimelineModel,
} from './trajectoryTimeline';
import {
  activeWindow,
  clampFraction,
  committedRange,
  orderedRange,
  rangeFraction,
  sameZoom,
  shiftedWindow,
  valueAtFraction,
  viewportAfterWheel,
  viewportWithSpan,
  windowDuration,
  type TimelineViewport,
} from './trajectoryViewport';

const LANES: { key: TrajectoryLane; tone: string }[] = [
  { key: 'input', tone: LANE_TONE.input },
  { key: 'model', tone: LANE_TONE.model },
  { key: 'tools', tone: LANE_TONE.tools },
  { key: 'other', tone: LANE_TONE.other },
];

/** One lane row: 20 pixels of rail and 6 of air. */
const LANE_PITCH_PX = 26;
const LANE_HEIGHT_PX = 20;
const MARK_HEIGHT_PX = 14;
/** Width of a mark whose interval is a single instant. */
const POINT_MARK_WIDTH_PX = 2;
/**
 * Past about a hundred steps a slot is narrower than this, and the marks of one lane meet in a
 * band rather than thinning to hairlines.
 */
const STEP_MARK_MIN_WIDTH_PX = 4;
/** A click that moved less than this selects; more than this drags a range. */
const MINIMUM_DRAG_PX = 3;
/** While dragging past an edge, the window follows at this strength and speed. */
const EDGE_PAN_ZONE_FRACTION = 0.08;
/** Window widths walked per animation frame, so about 0.6 a second at 60fps. */
const EDGE_PAN_FRAME_FRACTION = 0.01;
const MAXIMUM_EDGE_PAN_PX = 32;

function capturePointer(element: HTMLElement, pointerId: number): void {
  try {
    element.setPointerCapture?.(pointerId);
  } catch {
    // A synthetic pointer has no active pointer to capture; jsdom has no capture at all.
  }
}

/**
 * A mark's name, kind and duration. A width whose start or end is not recorded has a line that
 * says so; one with neither has a dash.
 */
function markTitle(t: Translator, span: TimelineModel['spans'][number]): string {
  const title = t('trajectory.spanTitle', {
    label: stepLabel(t, span),
    kind: stepKind(t, span.kind),
  });
  if (span.durationMs === null) return span.approximate ? `${title} · —` : title;
  const timed = `${title} · ${formatDuration(span.durationMs)}`;
  return span.floor ? `${timed}\n${t('trajectory.spanPartial')}` : timed;
}

function markEmphasis(open: boolean, muted: boolean, anySelected: boolean): string {
  if (open) {
    return 'z-10 opacity-100 ring-1 ring-gray-700 ring-offset-1 dark:ring-gray-200 dark:ring-offset-gray-900';
  }
  if (muted) return 'opacity-20';
  return anySelected ? 'opacity-50' : 'opacity-80';
}

function spanKeyAt(target: EventTarget | null): string | null {
  const element =
    target instanceof HTMLElement ? target.closest<HTMLElement>('[data-span-key]') : null;
  return element?.dataset.spanKey ?? null;
}

/**
 * The step list as a picture: one mark per step, projected onto four lanes by order (`steps`) or
 * recorded time (`time`). Not a scroll area: zoom and pan move a window over the projection, so a
 * deep zoom never fights the page for the wheel. The right button pans.
 */
export function ExecutionOverview({
  model,
  mode,
  onModeChange,
  compressed,
  onCompressedChange,
  timed,
  range,
  onRangeChange,
  selectedKey,
  searchMatchKeys,
  onSelect,
  laneFilter,
  onLaneFilter,
}: {
  model: TimelineModel;
  mode: TimelineMode;
  onModeChange: (mode: TimelineMode) => void;
  /** `time` only: whether idle gaps are taken out of the picture. */
  compressed: boolean;
  onCompressedChange: (compressed: boolean) => void;
  /** Whether this run recorded any timing the `time` projection could use. */
  timed: boolean;
  range: DomainRange | null;
  onRangeChange: (range: DomainRange | null) => void;
  selectedKey: string | null;
  /** Steps the active search matches, or null without a query. */
  searchMatchKeys: ReadonlySet<string> | null;
  onSelect: (key: string) => void;
  /** The list's chip, which each lane's name applies. */
  laneFilter?: StepFilter | null;
  onLaneFilter?: (filter: StepFilter | null) => void;
}) {
  const t = useT();
  const lanes = LANES.map((lane) => {
    const count = model.spans.filter((span) => span.lane === lane.key).length;
    const tip = t('trajectory.laneSteps', { count });
    // In `time` a model bar is drawn between records, so its lane says how.
    const modelTime = model.mode === 'time' && lane.key === 'model';
    const note = modelTime
      ? t('trajectory.modelLaneTime')
      : lane.key === 'other'
        ? t('trajectory.filter.otherTitle')
        : '';
    return { ...lane, count, tip: note ? `${tip}\n${note}` : tip };
  }).filter((lane) => lane.count > 0);
  const laneIndex = new Map(lanes.map((lane, index) => [lane.key, index] as const));

  const trackRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{
    pointerId: number;
    anchorValue: number;
    anchorClientX: number;
    key: string | null;
  } | null>(null);
  const panRef = useRef<{
    pointerId: number;
    anchorClientX: number;
    /**
     * The window at pointer-down: measured from the window the last move produced, a pan would
     * apply the same displacement again on every move.
     */
    anchorStart: number;
    span: number;
    moved: boolean;
  } | null>(null);
  /** The edge the pointer is held past while dragging, and at what strength. */
  const edgeRef = useRef<{
    direction: -1 | 0 | 1;
    strength: number;
    fraction: number;
  } | null>(null);
  const edgeFrameRef = useRef<number | null>(null);
  const [viewport, setViewport] = useState<TimelineViewport>(null);
  // The edge-pan frame loop runs between renders, so it reads the window and the projection through
  // these refs: a step appended over SSE must reach a gesture in flight.
  const viewportRef = useRef<TimelineViewport>(null);
  const modelRef = useRef<TimelineModel>(model);
  const [animate, setAnimate] = useState(false);
  const [hover, setHover] = useState<{ fraction: number; key: string | null } | null>(null);
  const [draft, setDraft] = useState<DomainRange | null>(null);
  const [panning, setPanning] = useState(false);

  useEffect(() => {
    viewportRef.current = viewport;
  }, [viewport]);

  useEffect(() => {
    modelRef.current = model;
  }, [model]);

  const window_ = activeWindow(viewport, model, model.minimumWindow);
  const windowSpan = windowDuration(window_);
  const fullSpan = windowDuration(model);
  const activeRange = draft ?? range;
  const painted = activeRange === null ? null : rangeFraction(activeRange, window_);
  const selectedSpan =
    selectedKey === null ? null : (model.spans.find((span) => span.key === selectedKey) ?? null);
  const plotHeight = Math.max(
    LANE_HEIGHT_PX,
    lanes.length * LANE_PITCH_PX - (LANE_PITCH_PX - LANE_HEIGHT_PX),
  );
  const ticks = axisTicks(model, window_);
  const minimumMarkPx = mode === 'steps' ? STEP_MARK_MIN_WIDTH_PX : POINT_MARK_WIDTH_PX;

  // The projection's own layer, wider than the track by exactly the zoom: marks are positioned by
  // their place in the whole run.
  const domainStyle: CSSProperties = {
    left: `${(-(window_.start - model.start) / windowSpan) * 100}%`,
    width: `${(fullSpan / windowSpan) * 100}%`,
  };

  // Attached by hand: React registers `wheel` as passive, and the handler has to be able to
  // preventDefault.
  useEffect(() => {
    const element = trackRef.current;
    if (element === null) return undefined;
    const onWheel = (event: WheelEvent): void => {
      // A trackpad's horizontal swipe is a pan, and stays native.
      if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
      const rect = element.getBoundingClientRect();
      const fraction = clampFraction((event.clientX - rect.left) / Math.max(1, rect.width));
      const anchor = valueAtFraction(window_, fraction);
      const next = viewportAfterWheel(
        viewport,
        event.deltaY,
        anchor,
        fraction,
        model,
        model.minimumWindow,
      );
      // A step with nowhere to go leaves the wheel to the page.
      if (sameZoom(next, viewport, model)) return;
      event.preventDefault();
      setAnimate(false);
      setViewport(next);
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => {
      element.removeEventListener('wheel', onWheel);
    };
  }, [model, viewport, window_]);

  // A window from the old projection would point at nothing a reader chose.
  useEffect(() => {
    setViewport(null);
    setDraft(null);
    setHover(null);
  }, [mode]);

  // A selection made anywhere has to be on screen. Only a new selection moves the window: an event
  // arriving over SSE must not drag the reader back.
  const followedKey = useRef<string | null>(null);
  useEffect(() => {
    if (selectedSpan === null) {
      followedKey.current = null;
      return;
    }
    if (followedKey.current === selectedSpan.key) return;
    followedKey.current = selectedSpan.key;
    setAnimate(true);
    setViewport((current) => viewportWithSpan(current, selectedSpan, model, model.minimumWindow));
  }, [model, selectedSpan]);

  const commitRange = (next: DomainRange | null): void => {
    setAnimate(false);
    onRangeChange(next);
  };

  const fitAll = (): void => {
    setAnimate(false);
    setViewport(null);
    commitRange(null);
  };

  const fractionAt = (event: PointerEvent<HTMLDivElement>): number => {
    const rect = event.currentTarget.getBoundingClientRect();
    return clampFraction((event.clientX - rect.left) / Math.max(1, rect.width));
  };

  const stopEdgePan = (): void => {
    edgeRef.current = null;
    if (edgeFrameRef.current !== null) {
      cancelAnimationFrame(edgeFrameRef.current);
      edgeFrameRef.current = null;
    }
  };

  /**
   * Walk the window while the pointer is held past an edge, since a pointermove only arrives when
   * the pointer moves.
   */
  const runEdgePan = (): void => {
    if (edgeFrameRef.current !== null) return;
    const step = (): void => {
      edgeFrameRef.current = null;
      const edge = edgeRef.current;
      if (edge === null || edge.direction === 0) return;
      const current = viewportRef.current;
      if (current === null) return;
      const live = modelRef.current;
      const next = shiftedWindow(
        current,
        -edge.direction * EDGE_PAN_FRAME_FRACTION * edge.strength,
        live,
        live.minimumWindow,
      );
      if (next.start !== current.start) {
        viewportRef.current = next;
        setAnimate(false);
        setViewport(next);
      }
      const drag = dragRef.current;
      if (drag !== null) {
        setDraft(orderedRange(drag.anchorValue, valueAtFraction(next, edge.fraction)));
      }
      // Held at the end of the domain, the loop keeps its frame: the projection can grow under the
      // same gesture.
      edgeFrameRef.current = requestAnimationFrame(step);
    };
    edgeFrameRef.current = requestAnimationFrame(step);
  };

  useEffect(() => stopEdgePan, []);

  const onPointerDown = (event: PointerEvent<HTMLDivElement>): void => {
    if (event.button === 2) {
      panRef.current = {
        pointerId: event.pointerId,
        anchorClientX: event.clientX,
        anchorStart: window_.start,
        span: windowSpan,
        moved: false,
      };
      setAnimate(false);
      setPanning(true);
      capturePointer(event.currentTarget, event.pointerId);
      return;
    }
    if (event.button !== 0) return;
    const fraction = fractionAt(event);
    const anchor = valueAtFraction(window_, fraction);
    const key = spanKeyAt(event.target);
    dragRef.current = {
      pointerId: event.pointerId,
      anchorValue: anchor,
      anchorClientX: event.clientX,
      key,
    };
    setHover({ fraction, key });
    setDraft({ start: anchor, end: anchor });
    capturePointer(event.currentTarget, event.pointerId);
  };

  const onPointerMove = (event: PointerEvent<HTMLDivElement>): void => {
    const fraction = fractionAt(event);
    setHover({ fraction, key: spanKeyAt(event.target) });
    const rect = event.currentTarget.getBoundingClientRect();
    const pan = panRef.current;
    if (pan !== null && pan.pointerId === event.pointerId) {
      if (Math.abs(event.clientX - pan.anchorClientX) >= MINIMUM_DRAG_PX) pan.moved = true;
      if (viewport === null) return;
      setViewport(
        shiftedWindow(
          { start: pan.anchorStart, end: pan.anchorStart + pan.span },
          (event.clientX - pan.anchorClientX) / Math.max(1, rect.width),
          model,
          model.minimumWindow,
        ),
      );
      return;
    }
    const drag = dragRef.current;
    if (drag === null || drag.pointerId !== event.pointerId) return;
    const localX = event.clientX - rect.left;
    const edge = Math.min(MAXIMUM_EDGE_PAN_PX, Math.max(1, rect.width * EDGE_PAN_ZONE_FRACTION));
    const direction: -1 | 0 | 1 =
      viewport === null ? 0 : localX < edge ? -1 : localX > rect.width - edge ? 1 : 0;
    if (direction === 0) {
      stopEdgePan();
    } else {
      const distance = direction < 0 ? edge - localX : localX - (rect.width - edge);
      edgeRef.current = {
        direction,
        strength: Math.max(0.2, clampFraction(distance / edge)),
        fraction,
      };
      runEdgePan();
    }
    setDraft(orderedRange(drag.anchorValue, valueAtFraction(window_, fraction)));
  };

  const onPointerEnd = (event: PointerEvent<HTMLDivElement>): void => {
    stopEdgePan();
    const pan = panRef.current;
    if (pan !== null && pan.pointerId === event.pointerId) {
      panRef.current = null;
      setPanning(false);
      // A right click that did not pan clears the selection.
      if (!pan.moved && Math.abs(event.clientX - pan.anchorClientX) < MINIMUM_DRAG_PX) {
        commitRange(null);
      }
      return;
    }
    const drag = dragRef.current;
    if (drag === null || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    const fraction = fractionAt(event);
    // The edge loop may have walked the window since this handler's render.
    const endWindow = activeWindow(viewportRef.current, model, model.minimumWindow);
    const point = valueAtFraction(endWindow, fraction);
    const selected = orderedRange(drag.anchorValue, point);
    setDraft(null);
    const click = Math.abs(event.clientX - drag.anchorClientX) < MINIMUM_DRAG_PX;
    if (click && drag.key !== null) {
      // A mark is selected, not a range.
      commitRange(null);
      onSelect(drag.key);
      return;
    }
    commitRange(committedRange(drag.anchorValue, point, model, model.minimumWindow));
    if (click) {
      const nearest = nearestSpan(model, selected.start);
      if (nearest !== null) onSelect(nearest.key);
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.key !== 'Escape') return;
    // Escape cancels the gesture in flight too, or the release would commit the selection just
    // cancelled.
    const gesture = dragRef.current !== null || panRef.current !== null;
    stopEdgePan();
    dragRef.current = null;
    panRef.current = null;
    setPanning(false);
    setDraft(null);
    // Cancelling the gesture claims the key, so it cannot also stop the run.
    if (gesture) event.preventDefault();
    if (range !== null) {
      event.preventDefault();
      commitRange(null);
      return;
    }
    if (viewport !== null) {
      event.preventDefault();
      setAnimate(false);
      setViewport(null);
    }
  };

  return (
    <div className="space-y-2">
      <OverviewControls
        mode={mode}
        onModeChange={onModeChange}
        timed={timed}
        compressed={compressed}
        onCompressedChange={onCompressedChange}
      />
      <div className="flex gap-4">
        <div className="w-24 shrink-0 space-y-1.5">
          {lanes.map((lane) => (
            <LaneLabel
              key={lane.key}
              lane={lane.key}
              tone={lane.tone}
              count={lane.count}
              tip={lane.tip}
              filter={laneFilter}
              onFilter={onLaneFilter}
            />
          ))}
        </div>
        <div
          ref={trackRef}
          role="group"
          aria-label={t('trajectory.track')}
          tabIndex={0}
          data-panning={panning || undefined}
          onKeyDown={onKeyDown}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerEnd}
          onPointerCancel={onPointerEnd}
          onPointerLeave={() => {
            if (dragRef.current === null && panRef.current === null) setHover(null);
          }}
          onDoubleClick={fitAll}
          onContextMenu={(event) => {
            event.preventDefault();
          }}
          className={`relative min-w-0 flex-1 touch-none select-none overflow-hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-2 dark:focus-visible:ring-offset-gray-900 ${
            panning ? 'cursor-grabbing' : 'cursor-crosshair'
          }`}
          style={{ height: plotHeight }}
        >
          {lanes.map((lane, index) => (
            <div
              key={lane.key}
              aria-hidden="true"
              className="absolute inset-x-0 rounded-md bg-surface-muted"
              style={{ top: index * LANE_PITCH_PX, height: LANE_HEIGHT_PX }}
            />
          ))}
          <OverviewGrid ticks={ticks} window={window_} />
          <div
            data-timeline-domain="true"
            data-marks=""
            data-animate-viewport={animate || undefined}
            className={`absolute inset-y-0 ${
              animate ? 'motion-safe:transition-[left,width] motion-safe:duration-enter' : ''
            }`}
            style={domainStyle}
          >
            {model.turns.map((turn) => (
              <span
                key={turn.turnNo}
                aria-hidden="true"
                data-turn-boundary={turn.turnNo}
                className="absolute inset-y-0 w-px bg-gray-200 dark:bg-white/10"
                style={{ left: `${((turn.at - model.start) / fullSpan) * 100}%` }}
              />
            ))}
            <BreakMarkers model={model} />
            {model.spans
              .filter(
                (span) =>
                  span.key === selectedKey ||
                  (span.end >= window_.start && span.start <= window_.end),
              )
              .map((span) => {
                const label = stepLabel(t, span);
                const kind = stepKind(t, span.kind);
                const open = selectedKey === span.key;
                const inRange =
                  activeRange === null ||
                  (span.start <= activeRange.end && span.end >= activeRange.start);
                const matches = searchMatchKeys === null || searchMatchKeys.has(span.key);
                const muted = !inRange || !matches;
                // One operation wide in `steps`, its recorded interval in `time`.
                const share = (span.end - span.start) / fullSpan;
                const width = share > 0 ? `${share * 100}%` : `${POINT_MARK_WIDTH_PX}px`;
                // A point mark at the end of the window is anchored by its right edge, or it would
                // be drawn past the clip edge.
                const point = span.end <= span.start;
                const atWindowEnd = point && span.start >= window_.end;
                const lane = laneIndex.get(span.lane) ?? 0;
                return (
                  <button
                    key={span.key}
                    type="button"
                    data-span-key={span.key}
                    data-equal-duration={mode === 'steps' ? 'true' : undefined}
                    data-recorded-width={
                      mode !== 'steps' && span.end > span.start ? 'true' : undefined
                    }
                    data-edge-anchored={atWindowEnd ? 'true' : undefined}
                    aria-label={t('trajectory.span', { label, kind, step: span.stepNo })}
                    aria-pressed={open}
                    title={markTitle(t, span)}
                    onClick={() => onSelect(span.key)}
                    className={`absolute rounded-[3px] border-r border-transparent bg-clip-padding transition-opacity hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-2 dark:focus-visible:ring-offset-gray-900 ${
                      span.isError
                        ? 'bg-status-error-mark'
                        : LANES.find((entry) => entry.key === span.lane)?.tone
                    } ${markEmphasis(open, muted, selectedKey !== null)}`}
                    style={{
                      left: `${((span.start - model.start) / fullSpan) * 100}%`,
                      width,
                      minWidth: minimumMarkPx,
                      top: lane * LANE_PITCH_PX + (LANE_HEIGHT_PX - MARK_HEIGHT_PX) / 2,
                      height: MARK_HEIGHT_PX,
                      transform: atWindowEnd ? 'translateX(-100%)' : undefined,
                    }}
                  />
                );
              })}
          </div>
          {painted !== null ? (
            <div
              aria-hidden="true"
              data-timeline-selection="true"
              data-dragging={draft === null ? undefined : 'true'}
              className="pointer-events-none absolute inset-y-0 z-20 border-x border-gray-400/70 bg-gray-900/[0.06] dark:border-gray-300/50 dark:bg-white/[0.06]"
              style={{
                left: `${painted.start * 100}%`,
                width: `${Math.max(0.5, (painted.end - painted.start) * 100)}%`,
              }}
            />
          ) : null}
          {hover !== null && draft === null && hover.key === null ? (
            <div
              aria-hidden="true"
              data-timeline-hover-line="true"
              className="pointer-events-none absolute inset-y-0 z-20 w-px bg-gray-400 dark:bg-gray-500"
              style={{ left: `calc(${hover.fraction * 100}% - 1px)` }}
            />
          ) : null}
        </div>
      </div>
      <div className="-mt-1 flex gap-4">
        <div className="w-24 shrink-0" />
        <OverviewAxis ticks={ticks} window={window_} />
      </div>
    </div>
  );
}
