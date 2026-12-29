import type { Action } from '@/lib/useAction';

/** What the dialog's filled buttons send, by name, so that only the one pressed is busy. */
export type EnvironmentRequest = 'save' | 'import' | 'restore';

export type Perform = Action<EnvironmentRequest>['run'];
