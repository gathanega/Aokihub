-- aokihub simulation sample: walk a route and build a trail in the local arena
-- Schedules a route with findPath, places a block each stop, and reports over
-- the "moved" event. Local only: no game, no network.

local r = getRobot()
if not r then
    print("no robot bound to this worker")
    return
end

print("patrolling as " .. r.name .. " in a " .. simWidth() .. "x" .. simHeight() .. " arena")

-- stock some blocks (item id 2 in the sample catalog)
r.addItem(2, 100)

-- react to movement via the event bus
listen("moved", function(e)
    if e.x % 5 == 0 then
        print("at " .. e.x .. "," .. e.y)
    end
end)

local w, h = simWidth(), simHeight()
local stops = {
    { x = w - 1, y = 1 },
    { x = w - 1, y = h - 1 },
    { x = 1,      y = h - 1 },
    { x = 1,      y = 1 },
}

for i, s in ipairs(stops) do
    local ok, why = r.findPath(s.x, s.y)
    if not ok then
        print("path failed: " .. tostring(why))
        return
    end
    print("reached stop " .. i .. " at " .. r:getX() .. "," .. r:getY())
    if r.itemCount(2) > 0 then
        r.place(r:getX(), r:getY(), 2)
    end
    worker.progress(math.floor(i / #stops * 100))
end

print("patrol finished; leaving a timer to keep the worker alive")
every(3000, function()
    r.say("still here at " .. r:getX() .. "," .. r:getY())
end)
