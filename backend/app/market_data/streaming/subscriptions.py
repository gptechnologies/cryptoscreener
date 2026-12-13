from __future__ import annotations


class SubscriptionBook:
    def __init__(self):
        self.by_pair: dict[str, int] = {}
        self.by_subscription: dict[int, str] = {}

    def add(self, pair_address: str, subscription_id: int):
        old = self.by_pair.get(pair_address)
        if old is not None:
            self.by_subscription.pop(old, None)
        self.by_pair[pair_address] = subscription_id
        self.by_subscription[subscription_id] = pair_address

    def remove_pair(self, pair_address: str) -> int | None:
        subscription_id = self.by_pair.pop(pair_address, None)
        if subscription_id is not None:
            self.by_subscription.pop(subscription_id, None)
        return subscription_id

    def clear(self):
        self.by_pair.clear()
        self.by_subscription.clear()
