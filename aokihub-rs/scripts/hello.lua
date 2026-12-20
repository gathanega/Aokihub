-- aokihub sample: hello from the selected live bot
print("aokihub " .. tostring(now()) .. " ms")
local bot = getBot()
if not bot then
    print("no bot bound")
    return
end

print("bot " .. bot.name .. " online=" .. tostring(bot:isOnline()))
print("world " .. bot:getWorld() .. " tile " .. bot:getX() .. "," .. bot:getY())
print("size " .. worldWidth() .. "x" .. worldHeight())

if bot:isOnline() then
    bot:say("hello from hello.lua")
end

local ok, err = file.append("out/hello.txt", "ran hello.lua at " .. now() .. " ms\n")
print("file.append -> " .. tostring(ok) .. (err ~= "" and (" (" .. err .. ")") or ""))
