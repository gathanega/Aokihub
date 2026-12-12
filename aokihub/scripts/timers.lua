-- aokihub sample: after/every timers keep firing after the body returns.

print("timers demo on " .. worker.name)

local ticks = 0
local handle = every(1000, function()
    ticks = ticks + 1
    print("tick " .. ticks .. " at " .. now() .. " ms")
    worker.progress(ticks * 10)
    if ticks >= 10 then
        stopTimer(handle)
        print("stopped the repeating timer after 10 ticks")
    end
end)

after(5000, function()
    print("one-shot timer fired at 5s")
end)

print("script body finished; timers keep running until stopped")
