import asyncio


class Broadcaster:
    def __init__(self):
        self.listeners: set[asyncio.Queue] = set()
        self.sequence = 0

    def subscribe(self) -> asyncio.Queue:
        queue = asyncio.Queue(maxsize=64)
        self.listeners.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue):
        self.listeners.discard(queue)

    def publish(self, payload: dict):
        self.sequence += 1
        message = {**payload, "sequence": self.sequence}
        for queue in tuple(self.listeners):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(message)
