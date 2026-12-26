/** The attribute that says what an element on screen is *of*, for the voice to point at. */
export const TARGET_ATTRIBUTE = 'data-voice-target'

/**
 * Spread on an element the voice may outline: `{...voiceTarget('card:ATL-41')}`.
 *
 * It takes several names because one element can be several things: a row of
 * the day's report is both that card and that report's entry for it. A name
 * is a kind and a reference, and holds no space, so the names share one
 * attribute the way classes do. The attribute is there whether or not voice is
 * on; it costs nothing, and a component need not know.
 */
export function voiceTarget(...names: (string | null | undefined)[]): {
  [TARGET_ATTRIBUTE]: string | undefined
} {
  return { [TARGET_ATTRIBUTE]: names.filter(Boolean).join(' ') || undefined }
}
