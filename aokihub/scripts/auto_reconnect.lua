-- auto_reconnect.lua
--
-- Retry a login a bounded number of times with a delay between attempts.
-- Demonstrates the retry limit pattern: never loop forever.
--
-- This is a *local* lab. It does not connect to, and cannot connect to, any
-- real service.

local port = nil            -- set to the lab's port, or nil to reuse GUI state
local MAX_ATTEMPTS = 5
local DELAY_MS = 300

local user = "demo"
local pass = "demopass1"

if port then
  local ok, msg = client.connect(port)
  print("connect:", tostring(ok), msg)
  if not ok then return end
end

local attempt = 0
local last_state = ""

while attempt < MAX_ATTEMPTS do
  attempt = attempt + 1
  print(string.format("attempt %d/%d ...", attempt, MAX_ATTEMPTS))

  local ok, why = client.login(user, pass)
  if ok then
    print("logged in on attempt", attempt, "state:", client.get_state())
    break
  end

  print("failed:", why)
  last_state = why or "unknown"

  -- If locked out, retrying will not help; stop early.
  if why and string.find(string.lower(why), "locked") then
    print("account is locked out; stopping (retry would not help)")
    break
  end

  if attempt < MAX_ATTEMPTS then
    client.sleep(DELAY_MS)
  end
end

if client.get_state() == "LOGGED_IN" then
  client.logout()
  print("logged out cleanly")
else
  print("gave up after", attempt, "attempts; last:", last_state)
end
