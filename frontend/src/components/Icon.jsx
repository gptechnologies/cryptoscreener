import React from 'react'

const paths = {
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
