import { Fragment } from 'react';
import { describe, expect, it } from 'vitest';

import { drawsSame } from './drawsSame';

function Row(_props: Record<string, unknown>) {
  return null;
}

describe('drawsSame', () => {
  const event = { kind: 'message', text: 'Done.' };

  it('reads elements built again with the same props as the same', () => {
    const draw = () => (
      <Fragment key="a">
        <Row event={event} blockKey="a" busy={false} />
        <span data-block-key="b" />
      </Fragment>
    );
    expect(drawsSame(draw(), draw())).toBe(true);
    expect(drawsSame([draw(), 'text', null], [draw(), 'text', null])).toBe(true);
  });

  it('compares a list prop item by item, one level deep', () => {
    const tools = () => [{ event, blockKey: 'a' }];
    expect(drawsSame(<Row tools={tools()} />, <Row tools={tools()} />)).toBe(true);
    expect(
      drawsSame(<Row tools={tools()} />, <Row tools={[{ event: { ...event }, blockKey: 'a' }]} />),
    ).toBe(false);
    expect(drawsSame(<Row tools={tools()} />, <Row tools={[...tools(), ...tools()]} />)).toBe(
      false,
    );
  });

  it('tells apart a changed prop, type, key, child or action', () => {
    const row = <Row event={event} onFork={undefined} />;
    expect(drawsSame(row, <Row event={{ ...event }} onFork={undefined} />)).toBe(false);
    expect(drawsSame(row, <Fragment />)).toBe(false);
    expect(drawsSame(<Row key="a" />, <Row key="b" />)).toBe(false);
    expect(drawsSame(<Row event={event} />, <Row event={event} extra />)).toBe(false);
    expect(drawsSame(<div>{row}</div>, <div>{<Row event={event} busy />}</div>)).toBe(false);
    expect(drawsSame(<Row onFork={() => undefined} />, <Row onFork={() => undefined} />)).toBe(
      false,
    );
    expect(drawsSame('one', 'two')).toBe(false);
  });
});
