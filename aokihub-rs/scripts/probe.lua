-- aokihub sample: inspect the bot's real world and punch nearby tiles
local bot = getBot()
if not bot then
    print("no bot bound")
    return
end

bot:warp("EXIT")
sleep(1500)

local w, h = worldWidth(), worldHeight()
print("world " .. bot:getWorld() .. " " .. w .. "x" .. h)

local x, y = bot:getX(), bot:getY()
for dx = -1, 1 do
    local tx = x + dx
    if tx >= 0 and tx < w and y >= 0 and y < h then
        local fg, bg = getTile(tx, y)
        print(string.format("tile %d,%d fg=%d bg=%d walkable=%s", tx, y, fg, bg, tostring(isWalkable(tx, y))))
    end
end

if bot:isOnline() then
    bot:punch(x, y + 1)
end
