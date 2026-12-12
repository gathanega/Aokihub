-- two_accounts.lua
--
-- Run TWO independent sessions at once, from one script.
--
-- `client.*` drives the GUI's session. `client.session(port)` returns a
-- separate session with its own connection and its own state, so you can hold
-- two accounts simultaneously and compare them.
--
-- Everything is local (127.0.0.1). This does not, and cannot, reach a real
-- service — the transport refuses any non-loopback host.

local port = nil      -- set to the lab's port; required for this example

if not port then
  print("set `port` to the Login Lab server port to run this example")
  return
end

-- Primary session (the GUI's core).
local okA, msgA = client.connect(port)
print("A connect:", tostring(okA), msgA)

-- Secondary session: its own LoginCore + transport.
local b = client.session(port)
if not b then
  print("could not create a second session")
  return
end
print("B state:", b.get_state())

-- Register two distinct accounts so the login is real.
local ra = client.register("labuser_a", "passwordAA1")
print("A register:", tostring(ra))
local rb = b.register("labuser_b", "passwordBB1")
print("B register:", tostring(rb))

-- Log both in.
local la, whyA = client.login("labuser_a", "passwordAA1")
local lb, whyB = b.login("labuser_b", "passwordBB1")

print("A login:", tostring(la), whyA, "state:", client.get_state())
print("B login:", tostring(lb), whyB, "state:", b.get_state())

-- Both are live at the same time.
print(string.format("concurrent: A=%s B=%s", client.get_state(),
                    b.get_state()))

client.sleep(200)

-- Log out the second, leave the first.
b.logout()
print("after B logout: A=", client.get_state(), " B=", b.get_state())
