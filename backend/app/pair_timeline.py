"""Reconstruct one pool's history from recorded milestones and current memberships."""
import json

from .db import TRENDING_FILTER, TRENDING_MAX_AGE_MS, now_ms, visible_screener
from .discovery_history import history_reader


def pair_timeline(path, chain, pool):
    key = chain, pool
    now = now_ms()
    with history_reader(path) as conn:
        conn.execute('BEGIN')
        history = conn.execute('SELECT * FROM discovery_history WHERE chain=? AND pool_address=?', key).fetchone()
        if not history:
            return None
        pair = conn.execute(f"""SELECT p.status, p.pinned_at, p.staging_removed_at, p.exceptional_volume_at,
            p.qualification_volume, {visible_screener('p')} AS in_volume,
            m.updated_at AS market_updated_at, m.market_cap, m.liquidity_usd, m.volume_h24
            FROM pairs p LEFT JOIN qualified_market_snapshot m ON p.id=m.pair_id
            WHERE p.chain=? AND p.pair_address=?""", key).fetchone()
        trend = conn.execute(f"""SELECT t.*, ({TRENDING_FILTER}) AS eligible FROM trending_pools t
            LEFT JOIN pairs p USING(chain, pair_address) LEFT JOIN qualified_market_snapshot m ON p.id=m.pair_id
            WHERE t.chain=? AND t.pair_address=?""", (now-TRENDING_MAX_AGE_MS, now, *key)).fetchone()
        watch = conn.execute("""SELECT added_at,reason,removed_at,removal_reason,snapshot
            FROM watchlist WHERE chain=? AND pair_address=?""", key).fetchone()
        events = []

        def add(at, kind, reason=None):
            event = dict(at=at, kind=kind, reason=reason)
            if at is not None and event not in events:
                events.append(event)

        add(history['pool_created_at'], 'created')
        add(history['discovered_at'], 'discovered', history['first_source'])
        for source, at in conn.execute("""SELECT source, first_seen_at FROM discovery_history_sources
                WHERE chain=? AND pool_address=? ORDER BY first_seen_at,source""", key):
            if source != history['first_source']:
                add(at, 'seen', source)
        add(history['initial_quote_at'], 'quote')
        add(history['admitted_at'], 'admitted')
        add(history['qualified_at'], 'qualified', history['qualification_reason'])
        add(history['watchlist_at'], 'tracked', history['watchlist_reason'])
        if history['screener_removed_at']:
            add(history['screener_removed_at'], 'exited', history['screener_removal_reason'])
        elif pair:
            add(pair['staging_removed_at'], 'exited')
            add(pair['exceptional_volume_at'], 'exited', 'promoted_to_watchlist')
        archived = None
        for row in conn.execute("""SELECT occurred_at,kind,reason,last_quote FROM discovery_transitions
                WHERE chain=? AND pool_address=? ORDER BY occurred_at,rowid""", key):
            add(*row[:3])
            if row['last_quote']:
                archived = json.loads(row['last_quote'])
        if not pair and not any(e['kind'] == 'removed' for e in events):
            ignored = conn.execute("""SELECT ignored_at FROM ignored_pairs
                WHERE chain=? AND discovery_key=? AND legacy_casefold=0""", key).fetchone()
            if ignored:
                add(ignored[0], 'removed')

        locations = []
        if pair and pair['in_volume']:
            locations.append('Pinned' if pair['pinned_at'] else 'New Pair Volume')
            add(pair['pinned_at'], 'pinned')
        trending_block = None
        if trend:
            if trend['eligible']:
                locations.append('24H Trending Pairs')
            if trend['last_trending_at'] > trend['first_trending_at']:
                add(trend['last_trending_at'], 'last_trending')
            cutoff = trend['pair_created_at'] + TRENDING_MAX_AGE_MS
            if cutoff <= now:
                add(cutoff, 'age_cutoff')
            elif pair and not trend['eligible']:
                trending_block = 'missing_volume' if pair['volume_h24'] is None else 'low_volume'
        if watch:
            add(watch['added_at'], 'tracked', watch['reason'])
            add(watch['removed_at'], 'untracked', watch['removal_reason'])
            if watch['removed_at'] is None:
                locations.append('Watchlist' if watch['reason'] in ('manual', 'survival') else 'Tracked Pools')

        # Archived watchlist snapshots may outlive the corresponding pairs row.
        latest = None
        for snapshot in (archived, pair, json.loads(watch['snapshot']) if watch else None):
            if not snapshot:
                continue
            fields = dict(snapshot)
            stamp = fields.get('market_updated_at')
            if stamp and (not latest or stamp > latest['market_updated_at']):
                latest = {k: fields.get(k) for k in ('market_updated_at', 'market_cap', 'liquidity_usd', 'volume_h24')}
        intake = None
        if not pair and not locations and not history['admitted_at']:
            # Restrict intake lookup to this chain and canonical identity or its aliases.
            identifiers = [pool, *(r[0] for r in conn.execute("""SELECT identifier FROM discovery_history_aliases
                WHERE chain=? AND pool_address=?""", key))]
            for address in identifiers:
                for identifier in ([chain+'/'+address, address] if chain == 'solana' else [chain+'/'+address]):
                    receipt = conn.execute("""SELECT status,last_error FROM discovery_observations
                        WHERE identifier=? AND status IN ('pending','expired','ignored')
                        ORDER BY last_seen_at DESC LIMIT 1""", (identifier,)).fetchone()
                    if receipt:
                        intake = dict(receipt)
                        break
                if intake:
                    break
        return dict(events=sorted(events, key=lambda e: e['at']), locations=locations, trending_block=trending_block,
                    verification=pair['status'] if pair else None, intake=intake, latest=latest,
                    qualification_volume=pair['qualification_volume'] if pair else None,
                    candles={tf: history[f'first_{tf}_volume_usd'] for tf in ('1m', '5m', '1h')})
