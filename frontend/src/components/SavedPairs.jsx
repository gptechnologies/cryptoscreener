import React, { useRef } from 'react'
import { pairName } from '../tradeExamples.js'
import { addedTime } from '../formatting.js'
import { venueName } from '../screener.js'
import Icon from './Icon.jsx'
import { anchor } from './ReviewControls.jsx'
import { Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui.jsx'

const shortDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' })
const columns = [['pair', 'Pair'], ['image_count', 'Charts'], ['saved_at', 'Saved']]

export default function SavedPairs({ rows, selected, select, mark, marked, limit, setLimit, layout, sort, setSort,
  api, openMenu, clear, chains }) {
  const list = useRef(null)
  const visible = rows.slice(0, limit)
  function keyboard(event) {
    if (event.metaKey || event.ctrlKey || event.altKey) return
    const row = event.target.closest('[data-example]')
    if (!row) return
    const index = Number(row.dataset.example)
    if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
      event.preventDefault()
      openMenu(visible[index], anchor(event.target))
      return
    }
    if (!['ArrowUp', 'ArrowDown'].includes(event.key)) return
    event.preventDefault()
    const next = index + (event.key === 'ArrowDown' ? 1 : -1)
    if (!rows[next]) return
    if (next >= limit) setLimit(limit + 50)
    select(rows[next].id)
    requestAnimationFrame(() => {
      const button = list.current?.querySelector('[data-example="' + next + '"] button')
      button?.focus({ preventScroll: true })
      button?.scrollIntoView({ block: 'nearest' })
    })
  }
  function rowProps(example, index) {
    return {
      'data-example': index, 'data-active': selected === example.id || undefined,
      onContextMenu(event) {
        event.preventDefault()
        openMenu(example, { clientX: event.clientX, clientY: event.clientY })
      },
    }
  }
  function selection(example) {
    return <input type="checkbox" checked={marked.includes(example.id)} onChange={() => mark(example.id)}
      aria-label={`Select ${pairName(example)} for comparison or export`} />
  }
  function title(example) {
    return <strong>
      {example.favorite && <span aria-label="Favorite" title="Favorite" className="pair-star">★</span>}
      {pairName(example)}
      {example.reviewed_at && <span aria-label="Reviewed" title="Reviewed" className="pair-reviewed"><Icon name="check" size={13} /></span>}
    </strong>
  }
  const subtitle = example => [chains > 1 && example.chain, example.dex_id && venueName(example.dex_id)].filter(Boolean).join(' · ')
  return <div ref={list} className="trade-library-scroll" onKeyDown={keyboard}>
    {layout === 'gallery' ? <div className="review-gallery">
      {visible.map((example, index) => <article className="review-gallery-card" key={example.id} {...rowProps(example, index)}>
        <button type="button" onClick={() => select(example.id)}>
          {example.cover_id ? <img loading="lazy" alt="" src={`${api}/api/trade-examples/${example.id}/images/${example.cover_id}/thumbnail`} />
            : <span className="review-gallery-empty">No chart</span>}
          {title(example)}
          <small>{[subtitle(example), example.image_count + ' charts', ...example.tags].filter(Boolean).join(' · ')}</small>
        </button>
        <label>{selection(example)} Select</label>
      </article>)}
    </div> : <Table className="trade-table">
      <TableHeader><TableRow>
        <TableHead scope="col" className="review-selection-column"><span className="sr-only">Select</span></TableHead>
        {columns.map(([key, name]) => <TableHead key={key} scope="col" aria-sort={sort.key === key ? (sort.asc ? 'ascending' : 'descending') : undefined}>
          <button onClick={() => setSort({ key, asc: sort.key === key ? !sort.asc : key === 'pair' })}>{name}
            {sort.key === key && <Icon name={sort.asc ? 'ascending' : 'descending'} size={12} />}</button>
        </TableHead>)}
      </TableRow></TableHeader>
      <TableBody>{visible.map((example, index) => <TableRow key={example.id} {...rowProps(example, index)}
        onClick={event => {
          if (event.target.closest('input')) return
          event.currentTarget.querySelector('button').focus({ preventScroll: true })
          select(example.id)
        }}>
        <TableCell>{selection(example)}</TableCell>
        <TableCell><button className="trade-pair-button" type="button"
          aria-current={selected === example.id || undefined} aria-label={`${pairName(example)}, ${example.chain}, ${example.pair_address}`}
          title={[pairName(example), example.pair_address, ...example.tags].join(' · ')}>
          {title(example)}
          <span>{subtitle(example)}</span>
        </button></TableCell>
        <TableCell>{example.image_count}</TableCell>
        <TableCell title={new Date(example.saved_at).toLocaleString()}>{new Date(example.saved_at).toDateString() === new Date().toDateString()
          ? addedTime(new Date(example.saved_at)) : shortDate.format(example.saved_at)}</TableCell>
      </TableRow>)}</TableBody>
    </Table>}
    {visible.length < rows.length && <Button size="sm" onClick={() => setLimit(limit + 50)}>Show more</Button>}
    {rows.length === 0 && <div className="trade-empty">No saved pairs match.
      <Button size="sm" onClick={clear}>Clear search and filters</Button>
    </div>}
  </div>
}
