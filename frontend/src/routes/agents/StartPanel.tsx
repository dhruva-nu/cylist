/** What is inside the first node: how the lineup starts. */

import type { RunPlace } from '../../api/client'
import type { Board } from './LineupDialog'
import styles from './LineupDialog.module.css'
import { Pick, PickGroup } from './Pick'

/** One column that starts it. No id until it has been saved. */
export interface Rule {
  id: string | null
  enabled: boolean
  to_column_id: string
  needs_pr: boolean
  template_id: string | null
  place: RunPlace
}

/** Chosen where the columns were saved with different answers, until one is given for all. */
const MIXED = 'mixed'

export function StartPanel({
  rules,
  board,
  hasServer,
  onChange,
}: {
  rules: Rule[]
  board: Board
  hasServer: boolean
  onChange: (rules: Rule[]) => void
}) {
  const gone = rules.filter((rule) => !board.columns.some((each) => each.id === rule.to_column_id))

  function toggle(columnId: string) {
    const rest = rules.filter((rule) => rule.to_column_id !== columnId)
    if (rest.length < rules.length) return onChange(rest)
    const like = rules[0]
    onChange([
      ...rules,
      {
        id: null,
        enabled: true,
        to_column_id: columnId,
        needs_pr: like?.needs_pr ?? false,
        template_id: like?.template_id ?? null,
        place: like?.place ?? 'machine',
      },
    ])
  }

  /** The same for every column. Two for one column that now say the same are one. */
  function all(change: Partial<Rule>) {
    const changed = rules.map((rule) => ({ ...rule, ...change }))
    const key = (rule: Rule) =>
      [rule.to_column_id, rule.template_id, rule.needs_pr, rule.place].join()
    onChange(
      changed.filter((rule, at) => changed.findIndex((each) => key(each) === key(rule)) === at),
    )
  }

  const shared = <Key extends keyof Rule>(key: Key) => {
    const [first] = rules
    return first && rules.every((rule) => rule[key] === first[key]) ? first[key] : MIXED
  }
  const template = shared('template_id')
  const place = shared('place')
  const needsPr = shared('needs_pr')

  return (
    <>
      <h3>How does it start?</h3>
      <PickGroup>
        <Pick on={!rules.length} onClick={() => onChange([])}>
          By hand, from a card
        </Pick>
      </PickGroup>
      <PickGroup title="When a card reaches">
        {board.columns.map((column) => (
          <Pick
            key={column.id}
            on={rules.some((rule) => rule.to_column_id === column.id)}
            onClick={() => toggle(column.id)}
          >
            {column.name}
          </Pick>
        ))}
        {gone.length ? (
          <Pick on onClick={() => onChange(rules.filter((rule) => !gone.includes(rule)))}>
            A column that is gone
          </Pick>
        ) : null}
      </PickGroup>
      {rules.length ? (
        <div className={styles.more}>
          <select
            aria-label="Which cards"
            value={template ?? ''}
            onChange={(event) => all({ template_id: event.target.value || null })}
          >
            {template === MIXED ? <option value={MIXED}>Differs by column</option> : null}
            <option value="">Any card</option>
            {board.templates.map((each) => (
              <option key={each.id} value={each.id}>
                Only {each.name} cards
              </option>
            ))}
          </select>
          {hasServer || place !== 'machine' ? (
            <select
              aria-label="Where it runs"
              value={place ?? ''}
              onChange={(event) =>
                all({ place: event.target.value === 'server' ? 'server' : 'machine' })
              }
            >
              {place === MIXED ? <option value={MIXED}>Differs by column</option> : null}
              <option value="machine">Runs on my machine</option>
              <option value="server">Runs on the server</option>
            </select>
          ) : null}
          <label>
            <input
              type="checkbox"
              checked={needsPr === true}
              onChange={(event) => all({ needs_pr: event.target.checked })}
            />
            Only with a pull request
          </label>
          <p className={styles.hint}>
            Runs as whoever saved it last, at most five times a day on one card.
          </p>
        </div>
      ) : null}
    </>
  )
}
