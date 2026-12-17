import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { router } from '../../router'
import { internalAddress, readCommand } from './commands'

describe('readCommand', () => {
  it('opens one of our own addresses, query and all', () => {
    expect(
      readCommand({ command: 'navigate', payload: { path: '/p/ATL/board?q=voice%20mic' } }),
    ).toEqual({
      kind: 'navigate',
      pathname: '/p/ATL/board',
      search: { q: 'voice mic' },
    })
  })

  it.each([
    'https://evil.example/p/ATL/board',
    '//evil.example/p/ATL/board',
    '/\\evil.example',
    'javascript:alert(1)',
    'p/ATL/board',
    '/p/ATL/vault',
    '/p/ATL/vault/trees',
  ])('refuses %s', (path) => {
    expect(readCommand({ command: 'navigate', payload: { path } })).toBeNull()
  })

  it('opens a card whose reference is on the project it names', () => {
    expect(
      readCommand({ command: 'open_card', payload: { project: 'ATL', reference: 'ATL-41-2' } }),
    ).toEqual({ kind: 'open_card', projectKey: 'ATL', reference: 'ATL-41-2' })
  })

  it.each([
    { project: 'ATL', reference: 'CYL-41' },
    { project: 'ATL', reference: 'ATL-' },
    { project: 'ATL', reference: '../ATL-41' },
    { project: 'atl', reference: 'atl-41' },
    { project: 'ATL' },
  ])('refuses the card %o', (payload) => {
    expect(readCommand({ command: 'open_card', payload })).toBeNull()
  })

  it('refuses what it does not know', () => {
    expect(readCommand({ command: 'delete_everything', payload: {} })).toBeNull()
    expect(readCommand({ command: 'navigate' })).toBeNull()
  })
})

describe('the brain’s list of places', () => {
  const commands = JSON.parse(
    readFileSync(resolve(__dirname, '../../../../voice/cylist_voice/commands.json'), 'utf8'),
  ) as { areas: { id: string; path: string }[]; goal_path: string; board_search_path: string }

  const routePaths = Object.keys(router.routesByPath)

  function routeFor(template: string): string {
    return template.split('?')[0]!.replace('{project}', '$projectKey').replace('{goal}', '$goalRef')
  }

  it.each([
    ...commands.areas.map((area) => area.path),
    commands.goal_path,
    commands.board_search_path,
  ])('is a page the router has: %s', (template) => {
    expect(routePaths).toContain(routeFor(template))
  })

  it('never includes the vault', () => {
    expect(commands.areas.map((area) => area.id)).not.toContain('vault')
    expect(internalAddress('/p/ATL/vault')).toBeNull()
  })
})
