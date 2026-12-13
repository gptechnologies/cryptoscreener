import React, { useEffect, useRef, useState } from 'react'
import { Button, Card } from './ui.jsx'

export const DEFAULT_CHAINS = [
  ['solana', 'Solana'], ['ethereum', 'Ethereum'], ['base', 'Base'], ['bsc', 'BNB Chain'],
  ['arbitrum', 'Arbitrum'], ['polygon', 'Polygon'], ['avalanche', 'Avalanche'],
  ['optimism', 'Optimism'], ['sui', 'Sui'], ['ton', 'TON'],
].map(([id, name]) => ({ id, name, available: true }))

export default function ChainSelector({ chains, options = DEFAULT_CHAINS, pending, disabled, error, onChange }) {
  const [open, setOpen] = useState(false)
  const container = useRef(null)
  const trigger = useRef(null)
  const panel = useRef(null)
  const summary = chains.length === 1 ? options.find(option => option.id === chains[0])?.name || chains[0]
    : chains.length ? `${chains.length} selected` : 'None'

  useEffect(() => {
    if (!open) return undefined
    function dismiss(event) {
      if (!container.current?.contains(event.target)) setOpen(false)
    }
    function onKey(event) {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
        trigger.current?.focus()
      }
    }
    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', dismiss)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  return <div className="chain-selector" ref={container} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
  }}>
    <Button ref={trigger} variant="stone" size="sm" className="chain-trigger"
      aria-expanded={open} aria-controls="chain-options" disabled={disabled}
      onClick={() => setOpen(value => !value)} onKeyDown={event => {
        if (event.key === 'ArrowDown') {
          event.preventDefault()
          setOpen(true)
          requestAnimationFrame(() => panel.current?.querySelector('input:not(:disabled)')?.focus())
        }
      }}>
      CHAINS: {summary} <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d={open ? 'm3 7 3-3 3 3' : 'm3 5 3 3 3-3'} stroke="currentColor" strokeWidth="1.5" /></svg>
    </Button>
    {open && <Card className="chain-dropdown" id="chain-options" ref={panel}>
      <fieldset aria-busy={pending}>
        <legend>Chains to watch</legend>
        <p className="chain-help">Toggle chains to update your screeners.</p>
        <div className="chain-options">{options.map(option => <label key={option.id} className="chain-option" title={option.available === false ? 'Available with browser discovery. Helius supports Solana only.' : undefined}>
          <input type="checkbox" checked={chains.includes(option.id)} disabled={option.available === false && !chains.includes(option.id)}
            aria-disabled={pending || undefined} onClick={event => { if (pending) event.preventDefault() }}
            onChange={() => { if (!pending) onChange(chains.includes(option.id) ? chains.filter(chain => chain !== option.id) : [...chains, option.id]) }} />
          <span>{option.name}</span>{option.available === false && <small>Browser only</small>}
        </label>)}</div>
      </fieldset>
      <p className="chain-help chain-save-state" role="status">{pending ? 'Saving…' : chains.length ? 'Changes save automatically.' : 'Select a chain to resume watching.'}</p>
      {error && <p className="chain-error" role="alert">{error}</p>}
    </Card>}
  </div>
}
