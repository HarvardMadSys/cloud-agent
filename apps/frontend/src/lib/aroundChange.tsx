import { Component } from 'react';

interface AroundChangeProps<Seen> {
  /** The change to look at: when it differs from the last, the two callbacks run. */
  on: string | number | boolean;
  /** Reads the page as it is drawn, before the change. Null to leave this one out. */
  before: () => Seen | null;
  /** Runs with the change made, before it is painted. */
  after: (seen: Seen) => void;
}

/**
 * Looks at the page on both sides of one change, which is what drawing the
 * change as a movement takes. React offers the look before a commit to a
 * class, and only a class (`getSnapshotBeforeUpdate`).
 *
 * `after` runs in the order of the tree, so this goes before the parts it
 * draws: nothing has then measured the page between the change and `after`.
 */
export class AroundChange<Seen> extends Component<AroundChangeProps<Seen>> {
  getSnapshotBeforeUpdate(previous: AroundChangeProps<Seen>): Seen | null {
    return previous.on === this.props.on ? null : this.props.before();
  }

  componentDidUpdate(_props: AroundChangeProps<Seen>, _state: unknown, seen: Seen | null): void {
    if (seen !== null) this.props.after(seen);
  }

  render() {
    return null;
  }
}
