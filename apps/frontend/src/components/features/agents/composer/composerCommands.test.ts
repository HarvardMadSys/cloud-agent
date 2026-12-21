// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import {
  ACTION_COMMANDS,
  composerCommandMatches,
  GOAL_COMMAND_PREFIX,
  parseActionCommand,
  parseContextCommand,
  parseGoalCommand,
  withGoalCommand,
} from './composerCommands';

// The composer takes prose and commands in the same box, so the rule that tells
// them apart is the whole feature. Every case here is a message someone could
// plausibly type and would be furious to lose.

describe('parseGoalCommand', () => {
  it('recognises the bare command, with or without an argument', () => {
    // `empty` is not an objective. The composer consumes it and asks for the
    // rest of the sentence rather than creating a goal with no content or
    // sending the token to the model as prose.
    expect(parseGoalCommand('/goal')).toEqual({ kind: 'empty' });
    expect(parseGoalCommand('/goal   ')).toEqual({ kind: 'empty' });
    // Leading whitespace is still the start of the input: refusing it would be
    // a rule about a stray space rather than about what the input is.
    expect(parseGoalCommand('  /goal')).toEqual({ kind: 'empty' });
    expect(parseGoalCommand('/goal fix the flaky test')).toEqual({
      kind: 'set',
      objective: 'fix the flaky test',
    });
  });

  it('takes the whole remainder as the objective, newlines included', () => {
    // An objective is prose, and a second paragraph is part of what done means.
    expect(parseGoalCommand('/goal  ship it\n\nand leave the tree clean')).toEqual({
      kind: 'set',
      objective: 'ship it\n\nand leave the tree clean',
    });
  });

  it('accepts the command in either case', () => {
    expect(parseGoalCommand('/Goal ship it')).toEqual({ kind: 'set', objective: 'ship it' });
  });

  it('does not match a longer word that merely starts the same way', () => {
    // `/goals` is a name no command has. Reading it as `/goal` would swallow a
    // message about goals.
    expect(parseGoalCommand('/goals are tracked per conversation')).toBeNull();
    expect(parseGoalCommand('/goalfish')).toBeNull();
    expect(parseGoalCommand('/ goal of this task')).toBeNull();
  });

  it('does not match the command anywhere but the start of the input', () => {
    expect(parseGoalCommand('please run /goal when you are done')).toBeNull();
    expect(parseGoalCommand('first line\n/goal second line')).toBeNull();
    // A quoted or fenced example is text the owner is *showing* the model, not
    // an instruction to the platform.
    expect(parseGoalCommand('```\n/goal make pytest pass\n```')).toBeNull();
    expect(parseGoalCommand('> /goal make pytest pass')).toBeNull();
  });
});

describe('composerCommandMatches', () => {
  it('offers the commands from the first slash, and narrows as it is typed', () => {
    expect(composerCommandMatches('/').map((command) => command.name)).toEqual([
      'goal',
      'context',
      'stop',
      'retry',
      'fork',
      'model',
      'diff',
      'export',
    ]);
    for (const typed of ['/g', '/go', '/goa', '/goal', '/GOAL']) {
      expect(composerCommandMatches(typed).map((command) => command.name)).toEqual(['goal']);
    }
    for (const typed of ['/c', '/con', '/context', '/CONTEXT']) {
      expect(composerCommandMatches(typed).map((command) => command.name)).toEqual(['context']);
    }
  });

  it('offers only the commands a composer wires', () => {
    expect(composerCommandMatches('/', ['goal']).map((command) => command.name)).toEqual(['goal']);
    expect(composerCommandMatches('/con', ['goal'])).toEqual([]);
  });

  it('stands down once the command has been chosen', () => {
    // A space ends the choice and starts the argument: the box is prose now,
    // and the menu has nothing left to offer.
    expect(composerCommandMatches('/goal ')).toEqual([]);
    expect(composerCommandMatches('/goal fix the flaky test')).toEqual([]);
  });

  it('offers nothing when the slash is not the whole input', () => {
    // `/` in the middle of a sentence is a path, a division, or an address.
    expect(composerCommandMatches('run /')).toEqual([]);
    expect(composerCommandMatches('src/lib/api/')).toEqual([]);
    expect(composerCommandMatches('')).toEqual([]);
  });
});

describe('parseContextCommand', () => {
  it('is the whole first token, and hands back the rest of the draft', () => {
    expect(parseContextCommand('/context')).toEqual({ rest: '' });
    expect(parseContextCommand('  /CONTEXT  ')).toEqual({ rest: '' });
    expect(parseContextCommand('/context fix the login bug\nthen test')).toEqual({
      rest: 'fix the login bug\nthen test',
    });
  });

  it('leaves prose that only mentions it alone', () => {
    expect(parseContextCommand('/contexts')).toBeNull();
    expect(parseContextCommand('explain /context')).toBeNull();
    expect(parseContextCommand('```\n/context\n```')).toBeNull();
  });
});

describe('the commands that act on the task', () => {
  it('narrows to each by its name', () => {
    for (const name of ACTION_COMMANDS) {
      expect(composerCommandMatches(`/${name}`).map((command) => command.name)).toEqual([name]);
    }
    expect(composerCommandMatches('/re').map((command) => command.name)).toEqual(['retry']);
    expect(composerCommandMatches('/st').map((command) => command.name)).toEqual(['stop']);
  });

  it('is the whole draft, whitespace aside', () => {
    expect(parseActionCommand('/stop', ACTION_COMMANDS)).toBe('stop');
    expect(parseActionCommand('  /Retry  ', ACTION_COMMANDS)).toBe('retry');
    expect(parseActionCommand('/export\n', ACTION_COMMANDS)).toBe('export');
  });

  it('leaves a message that only starts with a command’s name', () => {
    expect(parseActionCommand('/diff is wrong', ACTION_COMMANDS)).toBeNull();
    expect(parseActionCommand('/export the table to csv', ACTION_COMMANDS)).toBeNull();
    expect(parseActionCommand('/retry now', ACTION_COMMANDS)).toBeNull();
    expect(parseActionCommand('/fork\nthen fix the parser', ACTION_COMMANDS)).toBeNull();
  });

  it('leaves prose and commands the composer does not run alone', () => {
    expect(parseActionCommand('/stopped early', ACTION_COMMANDS)).toBeNull();
    expect(parseActionCommand('please /stop', ACTION_COMMANDS)).toBeNull();
    expect(parseActionCommand('```\n/diff\n```', ACTION_COMMANDS)).toBeNull();
    expect(parseActionCommand('/goal ship it', ACTION_COMMANDS)).toBeNull();
    expect(parseActionCommand('/compact', ACTION_COMMANDS)).toBeNull();
    // Only the commands this composer was given an action for.
    expect(parseActionCommand('/stop', ['diff'])).toBeNull();
  });
});

describe('withGoalCommand', () => {
  it('starts the command in an empty box', () => {
    expect(withGoalCommand('')).toBe(GOAL_COMMAND_PREFIX);
    expect(withGoalCommand('   ')).toBe('/goal ');
  });

  it('completes a command name still being typed', () => {
    expect(withGoalCommand('/')).toBe('/goal ');
    expect(withGoalCommand('/go')).toBe('/goal ');
    expect(withGoalCommand('/GO')).toBe('/goal ');
    expect(withGoalCommand('/goal')).toBe('/goal ');
  });

  it('leaves a box that already holds the command alone', () => {
    // Prefixing again would make `/goal /goal …` an objective nobody wrote.
    expect(withGoalCommand('/goal ship it')).toBe('/goal ship it');
    expect(withGoalCommand('  /Goal ship it')).toBe('  /Goal ship it');
    expect(withGoalCommand('/goal\nship it')).toBe('/goal\nship it');
  });

  it('makes what was typed the objective', () => {
    expect(withGoalCommand('fix the flaky test')).toBe('/goal fix the flaky test');
    expect(withGoalCommand('ship it\n\nand leave the tree clean')).toBe(
      '/goal ship it\n\nand leave the tree clean',
    );
    // A longer word that starts the same way is prose, so it is prefixed too.
    expect(withGoalCommand('/goals are tracked')).toBe('/goal /goals are tracked');
  });
});
