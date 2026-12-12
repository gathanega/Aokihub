"""
aokihub local simulation sandbox — a self-contained grid arena.

This is a *toy* multi-robot grid simulator that runs entirely inside aokihub.
It provides the same *shape* as the documented scripting APIs (a scriptable
object with methods/properties, a world of tiles, an inventory, events and
pathfinding) but with NO networking, NO game protocol, NO credentials and no
ability to reach any external service.

It exists so the Lua sandbox has a local "world" to move around and learn with.
"""

import heapq


class Tile:
    __slots__ = ("fg", "bg")

    def __init__(self, fg=0, bg=0):
        self.fg = fg
        self.bg = bg

    def is_empty(self):
        return self.fg == 0 and self.bg == 0


class Arena:
    def __init__(self, width=24, height=14):
        self.width = width
        self.height = height
        self.tiles = [[Tile() for _ in range(width)] for _ in range(height)]

    def in_bounds(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    def get(self, x, y):
        return self.tiles[y][x] if self.in_bounds(x, y) else None

    def is_walkable(self, x, y):
        return self.in_bounds(x, y)

    def clear(self):
        for row in self.tiles:
            for t in row:
                t.fg = 0
                t.bg = 0


class Robot:
    def __init__(self, name, x, y, arena):
        self.name = name
        self.x = x
        self.y = y
        self.arena = arena
        self.status = "idle"
        self.inventory = {}

    def add_item(self, item, count=1):
        self.inventory[item] = self.inventory.get(item, 0) + count

    def item_count(self, item):
        return self.inventory.get(item, 0)


def _astar(arena, sx, sy, tx, ty):
    """8-direction A* over walkable tiles. Returns list of steps or None."""
    if not arena.in_bounds(tx, ty):
        return None
    if (sx, sy) == (tx, ty):
        return []
    open_heap = [(0.0, 0, (sx, sy))]
    came = {}
    cost = {(sx, sy): 0.0}
    counter = 1
    while open_heap:
        _, _, cur = heapq.heappop(open_heap)
        if cur == (tx, ty):
            path = []
            while cur != (sx, sy):
                path.append(cur)
                cur = came[cur]
            path.reverse()
            return path
        cx, cy = cur
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1),
                       (1, 1), (1, -1), (-1, 1), (-1, -1)):
            nxt = (cx + dx, cy + dy)
            if not arena.is_walkable(*nxt):
                continue
            step = 1.4 if (dx and dy) else 1.0
            ng = cost[cur] + step
            if nxt not in cost or ng < cost[nxt]:
                cost[nxt] = ng
                h = max(abs(nxt[0] - tx), abs(nxt[1] - ty))
                came[nxt] = cur
                heapq.heappush(open_heap, (ng + h, counter, nxt))
                counter += 1
    return None


class Simulation:
    """Owns the arena, the robots, and the event bus for subscribers."""

    def __init__(self, width=24, height=14):
        self.arena = Arena(width, height)
        self.robots = {}
        self._subscribers = []

    # ---------------------------- robots --------------------------------
    def add_robot(self, name=None):
        if not name:
            i = 1
            while ("robot%d" % i) in self.robots:
                i += 1
            name = "robot%d" % i
        robot = Robot(name, 0, 0, self.arena)
        self.robots[name] = robot
        return robot

    def get_robot(self, name=None):
        if name is None:
            if len(self.robots) == 1:
                return next(iter(self.robots.values()))
            return None
        return self.robots.get(name)

    def remove_robot(self, name):
        return self.robots.pop(name, None) is not None

    # ---------------------------- events --------------------------------
    def subscribe(self, sandbox):
        if sandbox not in self._subscribers:
            self._subscribers.append(sandbox)

    def unsubscribe(self, sandbox):
        if sandbox in self._subscribers:
            self._subscribers.remove(sandbox)

    def emit(self, event, payload):
        for sub in list(self._subscribers):
            sub.push_event(event, payload)

    def astar(self, sx, sy, tx, ty):
        return _astar(self.arena, sx, sy, tx, ty)
