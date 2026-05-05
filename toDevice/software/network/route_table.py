# SPDX-License-Identifier: MIT

# dB advantage that compensates for 1 additional hop in the composite route metric.
# A 3-hop route at -50 dBm scores better than a 2-hop route at -115 dBm.
ROUTE_RSSI_PER_HOP = 15


def _route_score(hops, rssi):
    """Composite route metric. Lower = better.
    ROUTE_RSSI_PER_HOP dB of link quality offsets 1 extra hop.
    """
    if rssi is None or int(rssi) <= -999:
        return int(hops) * ROUTE_RSSI_PER_HOP + 100
    rssi_clamped = max(-130, min(-30, int(rssi)))
    return int(hops) * ROUTE_RSSI_PER_HOP - rssi_clamped


class RouteTable:
    """Distance-vector route table with composite hop+RSSI metric and hysteresis.

    Composite score = hops * ROUTE_RSSI_PER_HOP - link_rssi.
    Lower score wins. rssi_margin_db is the minimum score improvement to switch.
    """

    def __init__(self, expire_s=90.0, switch_margin=0, rssi_margin_db=4):
        self.expire_s = float(expire_s)
        self.switch_margin = int(switch_margin)
        self.rssi_margin_db = int(rssi_margin_db)
        self._items = {}

    def update(self, dest, next_hop, advertised_hops, link_rssi=None, now_s=0.0):
        dest = int(dest)
        next_hop = int(next_hop)
        total_hops = int(advertised_hops) + 1
        rssi = int(link_rssi) if link_rssi is not None else -999
        current = self._items.get(dest)

        improved = False
        if current is None:
            improved = True
        else:
            new_score = _route_score(total_hops, rssi)
            cur_score = _route_score(current["hops"], current["link_rssi"])
            # rssi_margin_db reused as score hysteresis: new route must beat current by this much.
            if new_score + self.rssi_margin_db < cur_score:
                improved = True

        if improved:
            self._items[dest] = {
                "next_hop": next_hop,
                "hops": total_hops,
                "link_rssi": rssi,
                "seen": float(now_s),
            }
            return True

        if current is not None and current["next_hop"] == next_hop:
            current["seen"] = float(now_s)
            current["link_rssi"] = rssi
        return False

    def next_hop(self, dest):
        route = self._items.get(int(dest))
        return route["next_hop"] if route else None

    def get(self, dest):
        return self._items.get(int(dest))

    def expire(self, now_s, dead_neighbors=None):
        dead_neighbors = set(dead_neighbors or [])
        dead_routes = []
        for dest, route in list(self._items.items()):
            stale = float(now_s) - route["seen"] > self.expire_s
            broken_next_hop = route["next_hop"] in dead_neighbors
            if stale or broken_next_hop:
                dead_routes.append(dest)
                del self._items[dest]
        return dead_routes

    def items(self):
        return self._items.items()
