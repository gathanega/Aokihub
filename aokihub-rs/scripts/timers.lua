-- aokihub sample: timers keep firing after the script body returns
local bot = getBot()
if not bot then
    print("no bot bound")
    return
end

local ticks = 0
local handle = every(5000, function()
    ticks = ticks + 1
    print("tick " .. ticks .. " world=" .. bot:getWorld() .. " tile=" .. bot:getX() .. "," .. bot:getY())
    if bot:isOnline() then
        bot:say("tick " .. ticks)
    end
    if ticks >= 12 then
        stopTimer(handle)
        print("stopped timer")
    end
end)

after(2000, function()
    print("one-shot timer fired")
end)

print("timers armed; press Stop or wait for them to finish")
