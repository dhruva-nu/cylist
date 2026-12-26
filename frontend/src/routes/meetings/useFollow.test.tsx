// @vitest-environment jsdom
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { scrollIntoView } from '../../test/dom'
import { useFollow } from './useFollow'

/** A window 100px tall onto rows of a height the test sets. */
const VIEW = 100
let height: number
let resized: () => void

beforeEach(() => {
  height = 500
  window.ResizeObserver = class implements ResizeObserver {
    constructor(callback: ResizeObserverCallback) {
      resized = () => callback([], this)
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  }
})

function List({ active }: { active: boolean }) {
  const rows = useRef<HTMLDivElement>(null)
  const end = useRef<HTMLDivElement>(null)
  const { behind, catchUp } = useFollow(rows, end, active)
  return (
    <div data-testid="scroller">
      <div ref={rows} data-testid="rows">
        <div ref={end} data-testid="end" />
      </div>
      {behind ? <button onClick={catchUp}>New lines below</button> : null}
    </div>
  )
}

function show(active = true) {
  const view = render(<List active={active} />)
  const scroller = screen.getByTestId('scroller')
  Object.defineProperties(scroller, {
    clientHeight: { value: VIEW },
    scrollHeight: { get: () => height },
  })
  scroller.getBoundingClientRect = () => ({ bottom: VIEW }) as DOMRect
  screen.getByTestId('end').getBoundingClientRect = () =>
    ({ top: height - scroller.scrollTop }) as DOMRect
  Object.defineProperty(screen.getByTestId('rows'), 'offsetHeight', { get: () => height })
  act(() => resized?.())
  scrollTo(height - VIEW)
  scrollIntoView.mockClear()
  return view
}

function scrollTo(top: number) {
  const scroller = screen.getByTestId('scroller')
  scroller.scrollTop = top
  fireEvent.scroll(scroller)
}

function grow() {
  height += 80
  act(() => resized())
}

const pill = () => screen.queryByRole('button', { name: 'New lines below' })

describe('following a list as it grows', () => {
  it('goes to each new row while its reader is at the end', () => {
    show()
    grow()
    expect(scrollIntoView).toHaveBeenCalledTimes(1)
    expect(pill()).toBeNull()
  })

  it('stops at the first step up, however small, and says there is more', () => {
    show()
    scrollTo(height - VIEW - 5)
    grow()
    expect(scrollIntoView).not.toHaveBeenCalled()
    expect(pill()).toBeTruthy()
  })

  it('goes on when the reader comes back down, or presses the button', () => {
    show()
    scrollTo(200)
    grow()
    scrollTo(height - VIEW)
    expect(pill()).toBeNull()
    grow()
    expect(scrollIntoView).toHaveBeenCalledTimes(1)

    scrollTo(200)
    grow()
    fireEvent.click(pill() as HTMLElement)
    expect(scrollIntoView).toHaveBeenCalledTimes(2)
    expect(pill()).toBeNull()
  })

  it('leaves a meeting that is over where it is', () => {
    render(<List active={false} />)
    expect(scrollIntoView).not.toHaveBeenCalled()
  })
})
