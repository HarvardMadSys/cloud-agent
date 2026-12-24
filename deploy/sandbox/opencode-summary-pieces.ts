// Limits what OpenCode puts into one summary, so that a chat too long to be summarized at
// once can be summarized in pieces. `http-agent-live-bridge` asks for each piece and names
// it in a file beside OpenCode's data. Without that file the plugin changes nothing.
//
// OpenCode 1.18.9 calls both hooks in `session/compaction.ts`, the second one with a copy
// of the messages: the stored ones stay whole.
import { existsSync, readFileSync, writeFileSync } from "node:fs"

const file = `${process.env.XDG_DATA_HOME}/summary-piece.json`

const length = (part: any): number =>
  (part.text?.length ?? 0) +
  (part.type === "tool" ? JSON.stringify(part.state?.input ?? "").length : 0)

function withoutMiddle(text: string, most: number): string {
  if (text.length <= most) return text
  const kept = Math.floor(most / 2)
  const leftOut = text.length - 2 * kept
  return `${text.slice(0, kept)}\n[${leftOut} characters left out]\n${text.slice(-kept)}`
}

export const SummaryPieces = async () => {
  // Tells the bridge that it can ask for pieces.
  writeFileSync(`${file}.loaded`, "")
  // The other hook is also called for every request of the agent, without the session's id.
  const summarized = new Set<string>()
  return {
    "experimental.session.compacting": async (input: any) => {
      summarized.add(input?.sessionID)
    },
    "experimental.chat.messages.transform": async (_input: any, output: any) => {
      try {
        const messages = output.messages
        const session = messages[0]?.info.sessionID
        if (!summarized.delete(session) || !existsSync(file)) return
        const piece = JSON.parse(readFileSync(file, "utf8"))
        if (piece.session !== session) return
        const end = messages.findIndex((message: any) => message.info.id === piece.until)
        if (end >= 0) messages.splice(end)
        for (const { parts } of messages) {
          const whole = parts.reduce((sum: number, part: any) => sum + length(part), 0)
          if (whole <= piece.most) continue
          const most = piece.most / parts.length
          for (const part of parts) {
            if (part.text) part.text = withoutMiddle(part.text, most)
            else if (length(part) > most)
              part.state.input = { input: withoutMiddle(JSON.stringify(part.state.input), most) }
          }
        }
        // Tells the bridge that the hooks still work.
        writeFileSync(`${file}.read`, "")
      } catch (error) {
        console.error(`summary pieces: ${error}`)
      }
    },
  }
}
