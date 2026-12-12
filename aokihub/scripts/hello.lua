-- aokihub sample script: local Lua sandbox demo
-- No networking, no game client, no credentials. Pure local computation.

print(aokihubVersion())
print("running on worker: " .. worker.name .. " (id " .. tostring(worker.id) .. ")")

worker.log("info", "computing sum 1..100")
local total = 0
for i = 1, 100 do
    total = total + i
end
print("sum(1..100) = " .. total)

-- Local file I/O is confined to the scripts folder.
local ok, err = file.write("out/hello.txt",
    "worker " .. worker.name .. " ran hello.lua at " .. now() .. " ms\n")
print("file.write -> " .. tostring(ok) .. (err and (" (" .. err .. ")") or ""))

worker.progress(100)
worker.setStatus("done")
print("done")
