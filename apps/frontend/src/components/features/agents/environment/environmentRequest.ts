import type { Action } from '@/lib/useAction';

/** What the dialog's filled buttons send, so that only the one pressed is busy. */
export type EnvironmentRequest = 'save' | 'import' | 'older' | `restore ${number}`;

export type Perform = Action<EnvironmentRequest>['run'];
