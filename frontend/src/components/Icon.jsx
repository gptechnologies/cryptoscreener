import React from 'react'

const paths = {
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v5m0-9v.5',
  pan: 'M7 12V5a1.5 1.5 0 0 1 3 0v6-8a1.5 1.5 0 0 1 3 0v8-7a1.5 1.5 0 0 1 3 0v8-5a1.5 1.5 0 0 1 3 0v8a7 7 0 0 1-12 5l-5-7a1.8 1.8 0 0 1 3-2l2 3Z',
  comment: 'M6 4h12a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H9l-6 4V7a3 3 0 0 1 3-3ZM12 8v6m-3-3h6',
  eye: 'M2 12Q12-4 22 12Q12 28 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  hidden: 'M3 3l18 18M9 5q7-2 13 7l-3 4M6 7l-4 5q6 9 14 6',
  fit: 'M3 8V4h4m10 0h4v4m0 8v4h-4M7 20H3v-4M7 9h10v6H7Z',
  fullscreen: 'M3 9V3h6m6 0h6v6m0 6v6h-6M9 21H3v-6',
  restore: 'M9 3v6H3m18 0h-6V3m0 18v-6h6M3 15h6v6',
  more: 'M5 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2m7 0a1 1 0 1 0 0 2 1 1 0 1 0 0-2m7 0a1 1 0 1 0 0 2 1 1 0 1 0 0-2',
  filters: 'M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M17 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  table: 'M3 4h18v16H3ZM3 9h18M3 14h18M9 4v16',
  gallery: 'M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h7v7h-7Z',
  star: 'M12 3l3 6 6.6 1-4.8 4.6 1.2 6.6-6-3.1-6 3.1 1.2-6.6L2.4 10 9 9Z',
  check: 'M4 12l5 5L20 6',
  plus: 'M5 12h14M12 5v14',
  minus: 'M5 12h14',
  external: 'M13 4h7v7m0-7L10 14M9 5H4v15h15v-5',
  close: 'M6 6l12 12M18 6 6 18',
  brand: 'M4 19v-5m5 5V9m5 10v-8m5 8V4',
  workspace: 'm3 8 9-5 9 5-9 5-9-5Zm0 4 9 5 9-5M3 16l9 5 9-5',
  volume: 'M4 20v-6m5 6V9m5 11v-8m5 8V4',
  watchlist: 'M6 4h12v16l-6-4-6 4V4Z',
  examples: 'M12 6c-3-2-6-3-10-2v14c4-1 7 0 10 2 3-2 6-3 10-2V4c-4-1-7 0-10 2Zm0 0v14',
  discovery: 'M3 10a9 9 0 1 1 1 7M3 4v6h6m3-3v5l3 2',
  plan: 'M8 4h8l3 3v13H5V4h3Zm1 7h6m-6 4h6',
  analysis: 'm3 17 6-6 4 3 7-8m-4 0h4v4',
  trades: 'M20 6c0 2-4 3-8 3S4 8 4 6m16 0c0-2-4-3-8-3S4 4 4 6m16 0v12c0 2-4 3-8 3s-8-1-8-3V6m0 6c0 2 4 3 8 3s8-1 8-3',
  collapse: 'm14 6-6 6 6 6',
  expand: 'm10 6 6 6-6 6',
  chevron: 'm6 9 6 6 6-6',
  sound: 'M3 9h4l5-4v14l-5-4H3V9Zm13 0a4 4 0 0 1 0 6m3-9a8 8 0 0 1 0 12',
  mute: 'M3 9h4l5-4v14l-5-4H3V9Zm13 1 5 5m0-5-5 5',
  reset: 'M3 10a9 9 0 1 1 1 7M3 4v6h6',
  sort: 'm8 9 4-4 4 4m-8 6 4 4 4-4',
  ascending: 'm6 14 6-6 6 6',
  descending: 'm6 10 6 6 6-6',
}

export default function Icon({ name, size = 16 }) {
  return <svg className="ui-icon" width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={paths[name]} />
  </svg>
}
