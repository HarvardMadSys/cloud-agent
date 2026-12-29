# The design system

Every colour, shadow, duration, spacing token and typeface of the web app is in this folder. To
change how the app looks, change it here; no page writes a value of its own
(`tests/oneHome.test.ts`).

| To change                                                                                        | Edit                                                        |
| ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------- |
| A colour, light or dark                                                                          | `tokens/colors.css`                                         |
| The name a class uses for a colour, such as `bg-status-info-tint`                                | `tokens/tailwindColors.ts`                                  |
| Which colour stands for a part of Context, a file kind, a kind of code, a lane of the trajectory | the list of that name in `colors/`                          |
| A shadow                                                                                         | `tokens/shadows.css`                                        |
| A duration, an easing, how far things move                                                       | `tokens/motion.css`, repeated for script in `lib/motion.ts` |
| Edges of a phone's screen                                                                        | `tokens/edges.css`                                          |
| The look of buttons, fields, dialogs and other classes shared by pages                           | the file of that name in `styles/`                          |
| A typeface                                                                                       | `styles/fonts.css` and `fonts/`                             |

`globals.css` puts the stylesheets together. The React parts pages are built from, such as `Button`
and `Badge`, are in `components/ui`.

## What the colours mean

| Colour                    | Means                                                                | Not for              |
| ------------------------- | -------------------------------------------------------------------- | -------------------- |
| Crimson, `accent`         | The brand: links, the selected item, the main button (`accent-fill`) | States, data         |
| Blue, `status-info`       | At work: a running turn or command                                   | Waiting for a person |
| Green, `status-success`   | Done, online                                                         |                      |
| Amber, `status-warning`   | Waits for the reader, nearly full, ends soon                         |                      |
| Vermilion, `status-error` | Failed, offline, destructive                                         | Links                |
| Blue, `focus`             | The focus ring                                                       | Anything else        |

Data has colours of its own, so that a chart never looks like a warning:

| Colours               | Mean                                                                                                                   | List                          |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------- | ----------------------------- |
| `context-*`           | Parts of a request: teal the reader, gold the agent, blue its tools, plum what the platform adds, grey the fixed parts | `context.ts`, `trajectory.ts` |
| `data-*`              | Turns and tokens (blue), CPU (teal), memory (plum), money (gold), leases and idle places (grey)                        | `charts.ts`                   |
| `ramp-1` to `ramp-7`  | Amounts, from little to much                                                                                           | `charts.ts`                   |
| `hue-*`, `hue-*-tint` | Kinds told apart by hue: file kinds, kinds of code                                                                     | `chips.ts`, `code.ts`         |

A state has parts. The plain name is the ink of words, and of a dot that pulses. `-mark` is for
dots, glyphs and bars. `-tint` is the ground under that state's own words. `-line` is for a thin
amber outline. Colour is never the only sign: a word, a figure or a shape stands beside it.

## Changing a colour

1. Change its light and its dark value in `tokens/colors.css`.
2. Run `npx vitest run src/design`. The tests measure the contrast of text and marks on every
   ground, and how far apart neighbours in a chart are, also with red-green colour blindness.
3. Look at the pages in both themes with `npm run look`.
