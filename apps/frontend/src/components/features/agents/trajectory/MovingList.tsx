'use client';

import { Component, createRef, type ReactNode } from 'react';

import { moveRows, noteRows, type NotedRows } from './listMotion';

interface MovingListProps {
  /** The step filter that is on. */
  filter: string | null;
  children: ReactNode;
}

/**
 * Draws a change the reader makes to the step list as movement (`listMotion`):
 * another step filter, or something opened or folded with a press, which calls
 * `expectFold` just before it. What the run or the page does itself, and what a
 * typed search narrows, is drawn as it is: rows that move at every key would be
 * in the way of the next one.
 *
 * The filter can also change from the step inspector, so it is followed as a
 * prop. React gives a class, and only a class, a look at the page before a
 * commit changes it (`getSnapshotBeforeUpdate`).
 */
export class MovingList extends Component<MovingListProps> {
  private readonly list = createRef<HTMLDivElement>();
  private readonly exits = createRef<HTMLDivElement>();
  /** A change was noted and is not laid out yet. */
  private waiting = false;

  /** For the press that opens or folds something in the list or above it, before it does. */
  expectFold = () => this.follow(this.note(), true);

  getSnapshotBeforeUpdate(previous: MovingListProps): NotedRows | null {
    return previous.filter === this.props.filter ? null : this.note();
  }

  componentDidUpdate(_previous: MovingListProps, _state: unknown, noted: NotedRows | null) {
    this.follow(noted, false);
  }

  /** A second change before the first is drawn is drawn with it, from what the reader last saw. */
  private note(): NotedRows | null {
    return this.waiting ? null : noteRows(this.list.current);
  }

  private follow(noted: NotedRows | null, opened: boolean) {
    const list = this.list.current;
    if (!noted || !list) return;
    this.waiting = true;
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
