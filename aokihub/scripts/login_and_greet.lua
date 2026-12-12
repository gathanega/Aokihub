-- login_and_greet.lua
--
-- Simplest flow: connect, log in, greet, log out.
-- Everything is local (127.0.0.1). There is no real service.
--
-- Usage: set `port` to the Login Lab's server port (the GUI seeds it for you),
-- or leave it nil to log in with the already-connected core.

local port = nil      -- e.g. 51234, or nil to reuse the GUI's connection

local ok, msg
if port then
  ok, msg = client.connect(port)
  print("connect:", tostring(ok), msg)
  if not ok then return end
end

print("state before login:", client.get_state())

local logged, why = client.login("demo", "demopass1")
if not logged then
  print("login failed:", why)
  return
end
print("login ok; state:", client.get_state())
print("greeting the lobby as", client.get_state())

client.sleep(200)

client.logout()
print("state after logout:", client.get_state())
