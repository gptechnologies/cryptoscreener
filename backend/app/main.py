import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timezone
import logging
import json
from typing import Annotated, Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, Field

from .mini_chart import mini_chart
from .pair_timeline import pair_timeline
from .pool_signals import attach_signals
from .audit_indicators import colored_indicators
from .chart_review import backup_before_review_migration
from .config import settings
from .db import Database
from .discovery_history import HISTORY_SORT_FIELDS, history_csv, history_page
from .liquidity_audit import LiquidityAudits
from .market_data.streaming import StreamingService
from .scanner import Scanner
from .trade_examples import TradeExamples, router as trade_examples_router
from .trading import Trading, backup_before_trading_migration, router as trading_router


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


class PinUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    pinned: StrictBool


class WatchlistObservation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    observation: str = Field(max_length=500)


class ChainUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    watched_chains: list[StrictStr] = Field(max_length=100)


class SelectedRows(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scope: Literal['unpinned', 'pinned', 'watchlist', 'discovery', 'streaming']
    ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(min_length=1, max_length=10000)


class FrontendFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.media_type == 'text/html':
            # HTML selects the hashed assets; always retrieve the current shell.
            response.headers['Cache-Control'] = 'no-store'
        return response


async def scanner_events(scanner):
    queue = scanner.events.subscribe()
    try:
        # Every connection, including reconnections, fetches a complete snapshot.
        yield 'data: {"type":"snapshot"}\n\n'
        while True:
            try:
                topics = {await asyncio.wait_for(queue.get(), timeout=10)}
                # Coalesce bursts of market/candidate updates into one notification.
                await asyncio.sleep(0.25)
                while not queue.empty():
                    topics.add(queue.get_nowait())
                yield 'data: ' + json.dumps({'type': 'update', 'topics': sorted(topics)}) + '\n\n'
            except asyncio.TimeoutError:
                yield 'data: {"type":"heartbeat"}\n\n'
    finally:
        scanner.events.unsubscribe(queue)


def create_app(config=settings):
    @asynccontextmanager
    async def lifespan(app):
        backup_before_trading_migration(config.database_path)
        backup_before_review_migration(config.database_path)
        db = Database(config.database_path)
        db.set_watched_chains(db.load_watched_chains(), persist=False)
        streaming = StreamingService(config, db)
        scanner = Scanner(config, db, streaming)
        audits = LiquidityAudits(config, db, scanner.events, scanner.audit_quote)
        app.state.db, app.state.scanner, app.state.streaming = db, scanner, streaming
        app.state.liquidity_audits = audits
        app.state.trade_examples = TradeExamples(db, config.database_path)
        app.state.trading = Trading(db)
        try:
            await streaming.start()
            scanner.start()
            audits.start()
            yield
        finally:
            try:
                await audits.stop()
            finally:
                await scanner.stop()
                await streaming.stop()
                db.close()

    app = FastAPI(title="ChainIdeas Live Scanner", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST", "DELETE", "PATCH"],
        allow_headers=["*"],
    )

    app.include_router(trade_examples_router)
    app.include_router(trading_router)

    def qualified_rows(compact):
        rows = app.state.db.qualified(compact=compact)
        for row in rows:
            summary = row.pop('indicators_json')
            if summary:
                row['liquidity_audit_indicators'] = colored_indicators(json.loads(summary), config)
        return rows

    @app.get('/api/snapshot')
    async def snapshot(include_candidates: bool = False, candidate_limit: int = Query(50, ge=1, le=100),
                       include_watchlist: bool = False):
        result = {"candidates": app.state.db.candidates(candidate_limit) if include_candidates else [],
                  "qualified": qualified_rows(compact=True), "trending": app.state.db.trending_screener(), "health": await health()}
        attach_signals(app.state.db.conn, result['qualified'], result['trending'])
        if config.scanner_source != 'helius':
            result['pending_sightings'] = app.state.db.pending_screener_sightings(
                max(30_000, int(config.discovery_interval * 3000)))
        if include_watchlist:
            result['watchlist'] = app.state.db.watchlist_rows()
        return result

    @app.get('/api/events')
    async def events():
        return StreamingResponse(scanner_events(app.state.scanner), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @app.get('/api/mini-chart')
    def chart_preview(chain: str = Query(min_length=1, max_length=64),
                      pool: str = Query(min_length=1, max_length=256)):
        return mini_chart(config.database_path, chain, pool)

    @app.get('/api/discovery-history')
    def discovery_history(q: str = Query('', max_length=256), sort: str = 'discovered_at',
                          direction: Literal['asc', 'desc'] = 'desc', page: int = Query(1, ge=1),
                          limit: int = Query(50, ge=1, le=100)):
        if sort not in HISTORY_SORT_FIELDS:
            raise HTTPException(status_code=422, detail='Unknown discovery history sort column')
        return history_page(config.database_path, q, sort, direction, page, limit)

    @app.get('/api/discovery-history/timeline')
    def discovery_timeline(chain: str = Query(min_length=1, max_length=64),
                           pool: str = Query(min_length=1, max_length=256)):
        timeline = pair_timeline(config.database_path, chain, pool)
        if timeline is None:
            raise HTTPException(status_code=404, detail='Discovery record unavailable')
        return timeline

    @app.get('/api/discovery-history.csv')
    async def export_history(start_date: Optional[date] = Query(None, alias='from'),
                             end_date: Optional[date] = Query(None, alias='to')):
        if start_date and end_date and start_date > end_date:
            raise HTTPException(status_code=422, detail='The from date must be on or before the to date')
        start = int(datetime.combine(start_date, time.min, timezone.utc).timestamp() * 1000) if start_date else None
        end = int(datetime.combine(end_date, time(23, 59, 59, 999000), timezone.utc).timestamp() * 1000) if end_date else None
        return StreamingResponse(history_csv(config.database_path, start, end), media_type='text/csv',
                                 headers={'Content-Disposition': 'attachment; filename="chainideas-discovery-history.csv"',
                                          'Cache-Control': 'no-store'})

    @app.get('/api/chains')
    async def chains():
        return app.state.scanner.chain_settings()

    @app.patch('/api/chains')
    async def update_chains(update: ChainUpdate):
        try:
            return app.state.scanner.set_watched_chains(update.watched_chains)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/candidates")
    async def candidates(limit: int = Query(50, ge=1, le=100), before: Optional[int] = Query(None, ge=1)):
        rows = app.state.db.candidates(limit + 1, before)
        return {"pairs": rows[:limit], 'total': app.state.db.discovery_count(),
                'next_cursor': rows[limit - 1]['id'] if len(rows) > limit else None}

    @app.get("/api/qualified")
    async def qualified(compact: bool = False):
        return {"pairs": qualified_rows(compact=compact)}

    @app.delete('/api/rows')
    async def delete_selected_rows(selection: SelectedRows):
        removed = app.state.db.delete_selected(selection.scope, selection.ids)
        if selection.scope != 'watchlist':
            for row in removed:
                if row['chain'] == 'solana':
                    app.state.streaming.unregister_pair(row['pair_address'])
        app.state.scanner.events.publish('qualified_updated' if selection.scope == 'watchlist' else 'qualified_removed')
        if selection.scope != 'watchlist':
            app.state.scanner.events.publish('candidates_updated')
        return {'deleted_ids': [row['id'] for row in removed],
                'skipped_ids': sorted(set(selection.ids) - {row['id'] for row in removed})}

    @app.post('/api/qualified/{pair_id}/watchlist')
    async def promote_watchlist(pair_id: int, request: Request):
        if request.headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
            raise HTTPException(415, 'Unsupported request format.')
        if not app.state.db.add_to_watchlist(pair_id):
            raise HTTPException(404, 'This verified screener pair is no longer available.')
        app.state.scanner.market_wake.set()
        app.state.scanner.events.publish('qualified_updated')
        return {'saved': True}

    @app.patch('/api/watchlist/{entry_id}/observation')
    async def note_watchlist(entry_id: int, data: WatchlistObservation):
        note = data.observation.strip()
        if not app.state.db.save_watchlist_observation(entry_id, note):
            raise HTTPException(404, 'Watchlist entry not found.')
        app.state.scanner.events.publish('qualified_updated')
        return {'observation': note}

    @app.delete('/api/watchlist/{entry_id}')
    async def delete_watchlist(entry_id: int):
        if not app.state.db.remove_watchlist(entry_id):
            raise HTTPException(status_code=404, detail='Watchlist entry not found')
        app.state.scanner.events.publish('qualified_updated')
        return {'deleted': True}

    @app.get('/api/qualified/{pair_id}/liquidity-audit')
    async def liquidity_audit(pair_id: int):
        report = app.state.liquidity_audits.report(pair_id)
        if report is None:
            raise HTTPException(status_code=404, detail="Qualified pair not found")
        return report

    @app.get("/api/streaming")
    async def streaming_snapshot():
        return app.state.streaming.snapshot()

    @app.websocket("/ws/streaming")
    async def streaming_socket(websocket: WebSocket):
        await websocket.accept()
        streaming = app.state.streaming
        queue = streaming.subscribe()
        try:
            await websocket.send_json({"type": "stream_status", "stream": streaming.health(),
                                       "sequence": streaming.broadcaster.sequence})
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    message = {"type": "stream_status", "stream": streaming.health(),
                               "sequence": streaming.broadcaster.sequence}
                await websocket.send_json(message)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            streaming.unsubscribe(queue)

    @app.get('/healthz')
    async def liveness():
        # Process liveness, separate from upstream feed health. A challenge must
        # not cause restart loops that destroy the session needed to resolve it.
        return {'status': 'ok', 'service': 'chainideas'}

    @app.get("/health")
    async def health():
        scanner = app.state.scanner
        return {**scanner.health(), 'liquidity_audits': app.state.liquidity_audits.health(),
                'watchlist_analytics': scanner.watchlist_analytics.health()}

    @app.patch("/api/qualified/{pair_id}")
    async def pin_qualified(pair_id: int, update: PinUpdate):
        pair = app.state.db.set_pinned(pair_id, update.pinned)
        if pair is None:
            raise HTTPException(status_code=404, detail="Qualified pair not found")
        app.state.scanner.events.publish('qualified_updated')
        return pair

    @app.delete("/api/qualified/{pair_id}")
    async def delete_qualified(pair_id: int):
        pair = app.state.db.get_pair(pair_id)
        if not app.state.db.delete_qualified(pair_id):
            raise HTTPException(status_code=404, detail="Qualified pair not found")
        if pair:
            app.state.streaming.unregister_pair(pair["pair_address"])
        app.state.scanner.events.publish('qualified_removed')
        return {"deleted": True}

    @app.delete("/api/qualified")
    async def clear_qualified(scope: Literal["unpinned", "pinned", "all"] = "all"):
        addresses = app.state.db.clear_qualified(scope)
        for address in addresses:
            app.state.streaming.unregister_pair(address)
        app.state.scanner.events.publish('qualified_removed')
        return {"deleted": len(addresses)}

    # Register after API routes so all assets and API traffic share one origin.
    if (config.frontend_path / 'index.html').is_file():
        app.mount('/', FrontendFiles(directory=config.frontend_path, html=True), name='frontend')
    return app


app = create_app()
