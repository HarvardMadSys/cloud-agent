// What the server says of one thing that an attempt did.

import type { ApiSchemas } from '../generated';
import type { Sent } from '../sent';

type SpanView = ApiSchemas['SpanView'];

/** The server leaves out a fact that is not known, so `facts` is not `Sent`. */
export type Span = Omit<Sent<SpanView>, 'facts'> & Pick<SpanView, 'facts'>;
