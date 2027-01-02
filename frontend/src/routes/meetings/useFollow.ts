import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'

/** How near the end counts as reading along. */
const NEAR_PX = 60

/**
 * Keep the end of a growing list in view until its reader scrolls up.
 *
 * `rows` holds the rows and grows with them. `end` is an empty element after
 * the last: on a narrow window the whole page scrolls, and there is more of it
 * below the list.
 */
export function useFollow(
  rows: RefObject<HTMLElement>,
  end: RefObject<HTMLElement>,
  active: boolean,
): { behind: boolean; catchUp: () => void } {
  const following = useRef(true)
  /** Something has come that the reader has not gone down to. */
  const [behind, setBehind] = useState(false)

  // At once, never smoothly: a smooth scroll is a hundred scroll events, each
  // looking like somebody who has not reached the end.
  const toEnd = useCallback(() => {
    end.current?.scrollIntoView({ block: 'end', behavior: 'instant' })
  }, [end])

  useEffect(() => {
    const list = rows.current
    const last = end.current
    if (!active || !list || !last) return
    following.current = true
    toEnd()

    // Heard from the document, on the way down to whatever it is that scrolls:
    // the list's own box, or, where the page is stacked, the frame round it all.
    const tops = new WeakMap<Element, number>()
    const onScroll = ({ target: scroller }: Event) => {
      if (!(scroller instanceof Element) || !scroller.contains(list)) return
      const up = scroller.scrollTop < (tops.get(scroller) ?? 0)
      tops.set(scroller, scroller.scrollTop)
      const left = scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop
      // Up by any amount, however near the end it leaves them: a wheel turns in
      // small steps, and the first must not be taken back. Already at the very
      // bottom it was not the reader who moved, but the page that got shorter.
      if (up && left > 1) {
        following.current = false
        return
      }
      const below = last.getBoundingClientRect().top - scroller.getBoundingClientRect().bottom
      if (below < NEAR_PX) {
        following.current = true
        setBehind(false)
      }
    }
    // Its height rather than the number of its rows: a line grows while it is
    // being said, and a change arrives beside one that is already there.
    let height = list.offsetHeight
    const growth = new ResizeObserver(() => {
      const grew = list.offsetHeight > height
      height = list.offsetHeight
      if (following.current) toEnd()
      else if (grew) setBehind(true)
    })
    growth.observe(list)
    // What it is seen through changes too, when a banner takes some of it.
    const page = list.closest('main')
    for (const box of [list.parentElement, page]) if (box) growth.observe(box)
    document.addEventListener('scroll', onScroll, { passive: true, capture: true })
    return () => {
      growth.disconnect()
      document.removeEventListener('scroll', onScroll, { capture: true })
    }
  }, [active, end, rows, toEnd])

  const catchUp = useCallback(() => {
    following.current = true
    setBehind(false)
    toEnd()
  }, [toEnd])

  return { behind: behind && active, catchUp }
}
