'use client';

import { Component, createRef, type ReactNode } from 'react';

import { moveRows, noteRows, type NotedRows } from './listMotion';

interface MovingListProps {
  /** The step filter that is on. */
  filter: string | null;
  /** How many times the reader has opened or folded something in the list or its header. */
  folds: number;
  children: ReactNode;
}

/**
 * Draws a change the reader makes to the step list as movement (`listMotion`):
 * another step filter, or something opened or folded with a press. What the run
 * or the page does itself, and what a typed search narrows, is drawn as it is:
 * rows that move at every key would be in the way of the next one.
 *
 * React gives a class, and only a class, a look at the page before a commit
 * changes it (`getSnapshotBeforeUpdate`).
 */
export class MovingList extends Component<MovingListProps> {
  private readonly list = createRef<HTMLDivElement>();
  private readonly exits = createRef<HTMLDivElement>();
  /** A change was noted and is not laid out yet. */
  private waiting = false;

  getSnapshotBeforeUpdate(previous: MovingListProps): NotedRows | null {
    const { filter, folds } = this.props;
    if (previous.filter === filter && previous.folds === folds) return null;
    // A second change before the first is drawn is drawn with it, from what the
    // reader last saw.
    if (this.waiting) return null;
    return noteRows(this.list.current);
  }

  componentDidUpdate(previous: MovingListProps, _: unknown, noted: NotedRows | null) {
    const list = this.list.current;
    if (!noted || !list) return;
    this.waiting = true;
    const opened = previous.folds !== this.props.folds;
    const done = () => {
      this.waiting = false;
    };
    moveRows({ list, exits: this.exits.current }, noted, { opened, done });
  }

  render(): ReactNode {
    return (
      <>
        <div ref={this.list}>{this.props.children}</div>
        <div ref={this.exits} className="h-0 [contain:layout_size]" />
      </>
    );
  }
}
