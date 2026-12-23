'use client';

import type { ComponentProps } from 'react';

import { GoalRoundNote } from '../goal/GoalRoundNote';
import type { GoalTurn } from '../types';
import { UserMessage } from './MessageBubbles';

/** What a turn opens with: its owner's message, or a note where the platform started the turn. */
export function TurnPrompt({
  goalTurn,
  ...message
}: ComponentProps<typeof UserMessage> & { goalTurn?: GoalTurn }) {
  return goalTurn ? (
    <GoalRoundNote goalTurn={goalTurn} prompt={message.text} blockKey={message.blockKey} />
  ) : (
    <UserMessage {...message} />
  );
}
