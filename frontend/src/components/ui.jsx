import React, { useEffect, useId, useRef } from 'react'

function classes(...values) {
  return values.filter(Boolean).join(' ')
}

export function Card({ as: Component = 'div', className, ...props }) {
  return <Component className={classes('rs-card', className)} {...props} />
}

export function Button({ className, variant = 'default', size = 'default', ...props }) {
  return <button className={classes('rs-button', `rs-button--${variant}`, `rs-button--${size}`, className)} {...props} />
}

export function Badge({ className, variant = 'default', ...props }) {
  return <span className={classes('rs-badge', `rs-badge--${variant}`, className)} {...props} />
}

export function Table({ className, ...props }) {
  return <table className={classes('rs-table', className)} {...props} />
}

export function TableHeader({ className, ...props }) {
  return <thead className={classes('rs-table-header', className)} {...props} />
}

export function TableBody({ className, ...props }) {
  return <tbody className={classes('rs-table-body', className)} {...props} />
}

export function TableRow({ className, ...props }) {
  return <tr className={classes('rs-table-row', className)} {...props} />
}

export function TableHead({ className, ...props }) {
  return <th className={classes('rs-table-head', className)} {...props} />
}

export function TableCell({ className, ...props }) {
  return <td className={classes('rs-table-cell', className)} {...props} />
}

export function TableCaption({ className, ...props }) {
  return <caption className={classes('sr-only', className)} {...props} />
}

export function Dialog({ children, title, onClose, className = '' }) {
  const ref = useRef(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    dialog.showModal()
    dialog.querySelector('[data-dialog-focus]')?.focus()
    return () => { if (dialog.open) dialog.close() }
  }, [])
  return <dialog ref={ref} className={`trade-dialog ${className}`} aria-labelledby={id}
    onCancel={event => { event.preventDefault(); onClose() }}>
    <header><h2 id={id}>{title}</h2><Button variant="stone" size="sm" onClick={onClose}>Close</Button></header>
    {children}
  </dialog>
}
